"""4.5.0 (Lot 5): ``memory-os-admin purge`` — the physical erasure ``memory_forget`` does not do (runbook RB-07).

Operator only, never an MCP tool. SQLite stores only. The server is stopped: the writer lease is taken exclusively for
the whole run, or nothing is read. Preview by default; ``--apply`` needs the digest of that very preview.

The store is never edited in place. Under the lease: verified encrypted backup (``sqlite_backup``), private copy next
to the database, purge of the copy in one transaction, ``VACUUM``, then an exhaustive check (integrity, schema 8,
every other record identical); the registry is written; ONE atomic rename publishes the result. A cut at any point
leaves the store exactly as before, or exactly as after. Cut after the registry was written, the purge is decided: the
startup gate refuses the store until the same command, or ``--resume``, has finished it. ``--resume`` erases only what
the registry names and nobody changed since, and makes its own backup unless the store is, row for row, the one that the
purge was decided and backed up on.

Not covered, and said in every report (``LIMITS``).
"""
from __future__ import annotations

from contextlib import contextmanager, suppress
import datetime as dt
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
from urllib.parse import quote
import uuid

from .. import _winfs
from .. import purge_registry as registry_mod
from .. import purge_rows as rows
from ..config import Config
from ..maintenance import MaintenanceWindow, WritePolicy
from ..projects import ProjectRegistry
from ..purge_registry import PurgeRegistryError
from ..sqlite_engine import SQLiteRequests
from ..sqlite_store import APPLICATION_ID, MIN_SQLITE, SCHEMA_VERSION, SQLiteStore, _json
from ..writer_lock import WriterConflictError, WriterLock
from .backup import BackupError, sha256, verified_archives
from .sqlite_backup import DB, backup, disjoint, inventory, lease as backup_lease, plain_path, register

STAGE = ".purge-stage-"
BACKUP_WORK = "sqlite-s4-purge-"          # the work directories of OUR backups: recognized, hence cleaned
SIDES = ("", "-wal", "-shm", "-journal")
LISTED = 200          # identifiers shown per "other copies" list; the totals are always exact
COPY_PAGES = 256
LIMITS = (
    "The backup made just before the purge, and every older backup, still contain the data until they expire "
    "(7 daily and 4 weekly archives).",
    "Not covered: SSD blocks, APFS snapshots, Time Machine, Markdown exports, a former JSONL store.",
    "Kept in the store: the request_id of each emptied receipt and its scope, which holds the project label; the reason "
    "of a correction on a fact that stays, and a digest of the corrected record; the identifiers of purged items that a "
    "kept record cites; with --item, the fingerprint of a receipt whose result names no purged identifier (a refused "
    "correction, for example).",
    "Kept outside the database: migration.json, next to it, with the SHA-256 of each whole original file of a migration; "
    "the relay journals, with a digest of the arguments of each call.",
    "The salt of the purge registry is in its file: an identifier that the v3 migration computed from a text (v3ep-, "
    "v3sum-) can be guessed by somebody who holds the registry and knows nearly all of that text.",
    "An older copy of the store is refused at startup only if MEMORY_V4_OPS_DIR names the directory of the purge "
    "registry, at the place where a purged store was purged or opened, and by 4.5.0 or later; a store and its registry put "
    "back together to an earlier state are not detected.",
    "same_text_elsewhere finds whole texts (case, accents and spacing ignored), not extracts nor rewordings.",
    "A secret must also be revoked at its source: that is the only certain protection.",
)


class PurgeRefused(Exception):
    """Nothing was changed in the store, unless ``store_modified`` is in the details. ``code`` is stable; the message
    never quotes a text."""

    def __init__(self, code: str, message: str, **details):
        self.code, self.details = code, details
        super().__init__(message)


# ---------------------------------------------------------------------------------------------------- reading
def _store_path(settings) -> Path:
    disjoint(settings)
    directory = plain_path(settings.store_dir)
    if not (directory / DB).is_file():
        if any((directory / name).exists() for name in ("items.jsonl", "blocks.jsonl", "requests.jsonl")):
            raise PurgeRefused("backend_unsupported", "this is a JSONL store: physical purge exists for SQLite stores "
                               "only; migrate it first (its JSONL files then have to be erased separately)")
        raise PurgeRefused("store_missing", "no SQLite store in the configured directory")
    plain_path(directory / DB)
    return directory


@contextmanager
def _lease(directory: Path):
    try:
        lock = WriterLock(directory)
    except WriterConflictError:
        raise PurgeRefused("store_in_use", "the store has an active writer: stop the server, then run this again") from None
    except PermissionError:
        raise PurgeRefused("store_read_only", "the store directory is not writable by this user") from None
    try:
        yield lock
    finally:
        lock.close()


def _read(directory: Path):
    """Read-only, under the lease: no side file is created when the last writer closed cleanly."""
    database = directory / DB
    present = [os.path.lexists(str(database) + suffix) for suffix in ("-wal", "-shm")]
    if present[0] != present[1]:
        raise PurgeRefused("store_side_files_incomplete", "incomplete -wal/-shm pair; open the store once, then stop it")
    uri = "file:" + quote(str(database)) + ("?mode=ro" if present[0] else "?mode=ro&immutable=1")
    con = sqlite3.connect(uri, uri=True, timeout=5)
    con.execute("PRAGMA query_only=ON")
    return con


def _check_schema(con):
    if (con.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
            or con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION):
        raise PurgeRefused("schema_unsupported", "not a schema 8 store: open it once with this version, then stop it")


def _digest(value) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _heads(con) -> dict:
    return {item_id: json.loads(raw) for item_id, raw in con.execute(
        "SELECT i.id,v.record_json FROM items i JOIN item_versions v ON v.item_id=i.id AND v.revision=i.current_revision")}


# ------------------------------------------------------------------------------------------------- the closure
def closure(heads: dict, target: str, include=(), keep=()) -> tuple[dict, dict]:
    """(selected id -> role, held id -> ids that still cite it).

    ``target`` and ``include`` go. Their source episodes (provenance, transitively) and the summaries of the same
    sources are candidates: they usually repeat the information. A candidate that something kept still cites, or that
    belongs to another project, is HELD: shown, never removed silently; ``--include`` takes it."""
    if any(item_id not in heads for item_id in (target, *include, *keep)):
        raise PurgeRefused("item_not_found", "no item with this identifier in this store")
    project = heads[target]["project"]
    if any(heads[i]["project"] != project for i in include):
        raise PurgeRefused("other_project", "--include only takes items of the target's project")
    chosen = {target, *include}
    if chosen & set(keep):
        raise PurgeRefused("invalid_options", "an item cannot be both purged and kept")
    roles = {target: "target", **{i: "included" for i in include if i != target}}
    pending, sources = list(chosen), set()
    while pending:
        for parent in heads[pending.pop()].get("parent_ids") or ():
            if parent in heads and parent not in sources and parent not in chosen:
                sources.add(parent)
                pending.append(parent)
    for item_id in sources:
        roles.setdefault(item_id, "source")
    origin = sources | chosen
    for item_id, record in heads.items():
        if record["kind"] == "summary" and origin & set(record.get("parent_ids") or ()):
            roles.setdefault(item_id, "summary")
    selected = {i for i in roles if i in chosen or (i not in keep and heads[i]["project"] == project)}
    citing = {item_id: rows.references(record) & set(roles) for item_id, record in heads.items()}
    while True:
        held = {i for i in selected - chosen if any(i in cited for other, cited in citing.items() if other not in selected)}
        if not held:
            break
        selected -= held
    return ({i: roles[i] for i in sorted(selected)},
            {i: sorted(other for other, cited in citing.items() if i in cited and other not in selected)
             for i in sorted(set(roles) - selected)})


def _describe(con, heads, item_id) -> dict:
    record = heads[item_id]
    return {"id": item_id, "kind": record["kind"], "project": record["project"],
            "created_at": rows.created(record.get("created_at")),
            "characters": len(record["text"]), "forgotten": bool(record.get("deleted")),
            "versions": con.execute("SELECT count(*) FROM item_versions WHERE item_id=?", (item_id,)).fetchone()[0]}


def _limited(values) -> dict:
    values = sorted(values)
    return {"total": len(values), "identifiers": values[:LISTED]}


def _holds(con, selection) -> bool:
    """Does a project still own anything? Receipts without a replay value come and go with every call, whatever the
    project: they do not count."""
    return bool(selection.items or selection.tasks or selection.blocks or selection.events or selection.pending
                or selection.legacy or rows.plan(con, selection, "0" * 32).explicit_receipts)


def _keys(con, selection) -> list:
    return sorted({key for s, key in con.execute("SELECT sequence,block_key FROM block_versions") if s in selection.blocks})


def _labels(label: str, exact: bool) -> tuple[tuple, list]:
    """(labels, notices). A project registry knows the other names of a project: never left out without a word."""
    if not isinstance(label, str) or not label.strip() or label == "*":
        raise PurgeRefused("project_required", "--project takes one project label; '*' is refused")
    if exact:
        return (label,), ["only this exact label is purged (--exact-label)"]
    registry = ProjectRegistry.load(Config.from_env().project_registry)
    if registry.document is None:
        if label.startswith("prj_"):
            raise PurgeRefused("project_registry_required", "this is an identifier of a project registry, and none is "
                               "configured here: its aliases would be left out. Set MEMORY_V4_PROJECT_REGISTRY as the "
                               "server has it, or use --exact-label")
        return (label,), ["no project registry is configured here (MEMORY_V4_PROJECT_REGISTRY): if the server has one, "
                          "the other names of this project are NOT purged"]
    for project in registry.document.projects:
        if label in (project.id, *project.aliases):
            return (project.id, *project.aliases), []
    return (label,), ["the project registry does not know this label: only this exact label is purged"]


# ------------------------------------------------------------------------------------------------- leftovers
def _stages(directory: Path) -> list:
    """Directories this command made and was cut before removing: our exact names, never a link."""
    return [p for p in sorted(directory.glob(STAGE + "*")) if re.fullmatch(r"[0-9a-f]{32}", p.name[len(STAGE):])
            and not _winfs.is_link(p) and p.is_dir()]


def _backup_works(settings) -> list:
    root = Path(settings.backup_dir)
    return [p for p in sorted(root.glob(BACKUP_WORK + "*")) if not _winfs.is_link(p) and p.is_dir()] if root.is_dir() else []


def _partial_copies(settings, directory) -> list:
    """Clear copies that an interrupted purge, backup or drill left behind: named in every report."""
    found = [*_stages(directory), *_backup_works(settings)]
    for root, pattern in ((settings.backup_dir, "sqlite-s4-*"), (settings.ops_dir, "sqlite-drill-*")):
        if Path(root).is_dir():
            found += [p for p in sorted(Path(root).glob(pattern)) if p.is_dir() and p not in found]
    return [str(p) for p in found]


def _remove(work: Path, files) -> bool:
    """Remove the files we may have written there, then the directory if nothing else is in it. A file that is not ours,
    a link or a directory under one of our names is left alone (False)."""
    for name in files:
        path = work / name
        if not _winfs.is_link(path) and path.is_file():
            path.unlink()
    try:
        work.rmdir()
    except OSError:
        return False
    return True


def _clean(settings, directory: Path) -> tuple[int, list]:
    """(interrupted copies removed, directories kept because they hold something that is not ours). At ANY byte of a cut
    purge its leftovers have these names, and hold no more than the store did then."""
    names = [DB + suffix for suffix in SIDES]
    done, kept = 0, []
    for stage in _stages(directory):
        removed = _remove(stage, names)
        done, kept = done + removed, kept + ([] if removed else [str(stage)])
    works = _backup_works(settings)
    if works:
        fd = backup_lease(settings)             # no backup is running: these are not in use
        try:
            for work in works:
                verify = work / "verify"
                if not _winfs.is_link(verify) and verify.is_dir():
                    _remove(verify, [*names, "MANIFEST.json"])
                removed = _remove(work, [*names, "archive.partial"])
                done, kept = done + removed, kept + ([] if removed else [str(work)])
        finally:
            os.close(fd)
        _winfs.sync_dir(Path(settings.backup_dir))
    registry_mod.clean(registry_mod.directory(settings.ops_dir))
    _winfs.sync_dir(directory)
    return done, kept


# ------------------------------------------------------------------------------------------------- the plan
def _request(request, labels) -> dict:
    """The operator's exact request, as a registry entry binds it (by a salted digest)."""
    return {"mode": request["mode"], "item": request["item"], "projects": sorted(labels),
            "include": request["include"], "keep": request["keep"]}


def _view(settings, directory, con):
    meta = json.loads(con.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()[0])
    lineage = registry_mod.lineage_of(meta)
    return registry_mod.look(registry_mod.directory(settings.ops_dir), registry_mod.commitment_of(con), lineage,
                             registry_mod.location_of(directory)), lineage


def _plan_resume(con, entries) -> dict:
    """What the registry names and this store still holds, version by version; and what stays."""
    purges, cited = [], set()
    for entry in entries:
        selection = rows.resolve(con, entry)
        cited |= rows.citing(con, selection)
        purges.append({"purge_id": entry["purge_id"], "mode": entry["mode"], "decided_at": entry["at"],
                       "will_erase": {"items": sorted(selection.items), "tasks": sorted(selection.tasks),
                                      "blocks": _keys(con, selection)},
                       "counts": rows.plan(con, selection, entry["purge_id"]).counts(selection)})
    later = rows.kept_by_resume(con, entries)
    report = {"purges": purges, "kept_not_in_registry": later["kept"], "kept_because_changed": later["changed"],
              "cited_by": _limited(cited)}
    notices = ["this ERASES the rows of 'will_erase', for good, and nothing else"]
    if any(later["changed"].values()):
        notices.append("the rows of 'kept_because_changed' were purged, but have changed here since: they are KEPT whole, the "
                       "purged content included, with the events and receipts that name them")
    if any(later["kept"][name] for name in later["changed"]):
        notices.append("to erase what is kept too, run a new 'purge --project' or '--item' once this one is done (it shows its "
                       "own preview and makes its own backup first)")
    if cited:
        notices.append("records that stay cite something erased here ('cited_by'): their reference will lead nowhere")
    report["notices"] = notices
    return report


def _unchanged(settings, state: str, waiting) -> dict | None:
    """The archive that already covers this ``--resume``: exactly one purge is waiting, the store is row for row the one it
    was decided on, and the backup made just then is still there, intact."""
    if len(waiting) != 1 or waiting[0]["state"] != state:
        return None
    wanted = waiting[0]["backup_sha256"]
    try:
        for name, record in verified_archives(settings).items():
            if record[0] == wanted and sha256(Path(settings.backup_dir) / name) == wanted:
                return {"archive": name, "sha256": wanted}
    except (OSError, ValueError, BackupError):
        pass
    return None


def _plan(settings, directory, con, request) -> dict:
    """Everything an apply will do, computed from the database; ``confirm`` binds it to this exact store content."""
    _check_schema(con)
    inventoried = inventory(con)
    state = _digest(inventoried)
    view, lineage = _view(settings, directory, con)
    waiting = view.waiting
    report = {"store_instance_id": inventoried["store_instance_id"],
              "purge_registry": {"directory": str(registry_mod.directory(settings.ops_dir)),
                                 "entries_in_store": len(view.contained), "entries_to_apply": len(waiting)}}
    others = sorted({location for location, _ in view.elsewhere})
    if others:
        report["purges_of_other_copies"] = others
    if request["mode"] == "resume" and not waiting:
        # Decided on another copy only: nothing here requires it. Asked for explicitly, it can be applied here as well.
        waiting = tuple(entry for _, entry in view.elsewhere)
    plan = {"report": report, "view": view, "lineage": lineage, "waiting": waiting, "state": state}
    if request["mode"] == "resume":
        if not waiting:
            raise PurgeRefused("nothing_to_resume", "the store already contains every purge of its registry")
        report.update(_plan_resume(con, waiting))
        if not view.waiting:
            report["notices"].insert(0, "these purges were decided on ANOTHER copy of this store ('purges_of_other_copies'): "
                                     "nothing requires them here")
        covered = _unchanged(settings, state, waiting)
        report["backup_before"] = ({"needed": False, "reason": "the store is, row for row, the one this purge was decided on, "
                                    "and the verified backup made then is intact", **covered} if covered else
                                   {"needed": True, "reason": "the store is not the one this purge was backed up on: a "
                                    "verified backup is made first, or nothing is done"})
        plan["covered"] = covered
        bound = {"entries": [e["purge_id"] for e in waiting]}
    else:
        notices, heads = [], _heads(con)
        if request["mode"] == "project":
            labels, notices = _labels(request["project"], request["exact"])
            selection = rows.for_project(con, labels)
            if not _holds(con, selection):
                raise PurgeRefused("project_not_found", "nothing in this store has this project label")
            report.update(project_labels=sorted(labels), identifiers={
                "items": sorted(selection.items), "tasks": sorted(selection.tasks), "blocks": _keys(con, selection)})
        else:
            labels = ()
            selected, held = closure(heads, request["item"], request["include"], request["keep"])
            target = heads[request["item"]]
            selection = rows.for_items(con, selected, target["project"])
            report.update(
                closure=[{**_describe(con, heads, i), "role": role} for i, role in selected.items()],
                held=[{**_describe(con, heads, i), "cited_by": cited, "kept_on_request": i in request["keep"]}
                      for i, cited in held.items()],
                complete_closure=not held)
            if held:
                notices.append("items in 'held' stay because something kept cites them (or on request) and may repeat the "
                               "information: --include ID takes one more, then preview again")
            sources = sum(role == "source" for role in selected.values())
            if target["kind"] != "fact" and sources:
                notices.append(f"the target is a {target['kind']}: the {sources} message(s) or item(s) it was made from are "
                               "purged with it; --keep ID spares one")
        changes = rows.plan(con, selection, "0" * 32)
        same, short = rows.same_text(con, selection)
        report.update(cited_by=_limited(rows.citing(con, selection)), same_text_elsewhere=_limited(same),
                      counts=changes.counts(selection))
        if same:
            notices.append("the same text STAYS in the records of 'same_text_elsewhere': this purge does not touch them")
        if short:
            notices.append(f"{short} purged text(s) are too short to be looked for elsewhere")
        if changes.shared_receipts:
            report["shared_receipts_emptied"] = changes.shared_receipts
            notices.append("the receipts of 'shared_receipts_emptied' belong to no single project (a call on every "
                           "project): their result names a purged item, so it is emptied too")
        if selection.legacy:
            report["legacy_archive"] = ("the original JSONL files kept by the migration hold it and mix every project: they "
                                        "are removed whole, and the byte-exact 'export --original' is no longer possible")
        if notices:
            report["notices"] = notices
        if others:
            notices.append("another copy of this store was purged with the same MEMORY_V4_OPS_DIR ('purges_of_other_copies'): "
                           "that purge does not concern this store")
        size = sum(len(r) for r in selection.rows() if isinstance(r, set)) + changes.item_versions + changes.task_versions
        registry_mod.check_room(view, size)
        bound = {"rows": [sorted(r) if isinstance(r, set) else r for r in selection.rows()], "projects": sorted(labels)}
        plan.update(selection=selection, request=_request(request, labels))
    report["confirm"] = _digest({"format": "memory-os-purge-preview/3", "mode": request["mode"], "state": state,
                                 "registry": view.commitment, "selected": bound, "held": report.get("held", [])})
    return plan


# ------------------------------------------------------------------------------------------------- applying
def apply_entries(store, entries, commitment, *, operator_receipt, authority=None, fault=lambda point: None) -> list:
    """Purge one open database of ``entries``, in one transaction, then rewrite the file without free pages.
    ``authority``: the live store of a recovery, whose archive is purged here."""
    con = store._connection
    con.execute("PRAGMA secure_delete=ON")
    done = []
    with store.transaction():
        for entry in entries:
            selection = rows.resolve(con, entry, archive=authority is not None)
            if authority is not None:
                rows.without_kept(selection, con, authority)
            changes = rows.plan(con, selection, entry["purge_id"])
            rows.execute(store, selection, changes)
            done.append((selection, changes))
        rows.record_commitment(store, commitment)
        if operator_receipt:
            requests = SQLiteRequests(store)
            requests.implicit_limit = len(requests.records) + 1      # a purge never prunes anybody's receipt
            for entry, (selection, changes) in zip(entries, done, strict=True):
                # A fresh identifier: the same purge may be applied again, to an older copy that has its receipt.
                payload = {"purge_id": entry["purge_id"], "mode": entry["mode"], "registry_entry": entry["sha256"]}
                requests.complete("operator:purge", uuid.uuid4().hex, "memory_purge", payload,
                                  {"ok": True, **payload, "counts": changes.counts(selection)},
                                  attestation={"store_instance_id": store.meta.get("store_instance_id"),
                                               "raw_args_sha256": _digest(payload)})
    store.load()
    store.load_chunk_map()
    fault("before_vacuum")
    con.execute("VACUUM")
    fault("after_vacuum")
    if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] or con.execute("PRAGMA freelist_count").fetchone()[0]:
        raise RuntimeError("the purged file still has free pages or a busy WAL")
    if not store.check_integrity():
        raise RuntimeError("the integrity check refuses the purged copy")
    inventory(con)                              # schema 8 identical, every checksum, every table
    return done


def _no_sides(database: Path) -> None:
    if any(os.path.lexists(str(database) + suffix) for suffix in SIDES[1:]):
        raise PurgeRefused("store_in_use", "another process still reads the store (its side files remain); close it")


def _live(directory: Path):
    """The writer's connection, opened only once the preview is confirmed. The online backup reads the live -wal/-shm
    pair, which this connection keeps open."""
    source = sqlite3.connect(directory / DB, isolation_level=None, timeout=5)
    try:
        if source.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise PurgeRefused("store_in_use", "the store cannot be opened in WAL mode")
        source.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except BaseException:
        source.close()
        raise
    return source


def _publish(settings, directory, source, entry, registry, decided, renamed, fault) -> None:
    """Copy, purge the copy of ONE entry, verify, write the registry, rename. ``source``: the live connection, closed
    here. The store then contains the entries of ``registry`` up to this one. ``decided``: what the registry file was before
    this purge wrote in it (one item, once written). ``renamed`` receives the purge id as soon as the store holds it."""
    original = (directory / DB).stat()
    needed = 4 * original.st_size + 64 * 1024 ** 2        # measured peak: 3.05 times the database
    if _winfs.free_bytes(directory) < needed:
        raise PurgeRefused("storage_margin_insufficient", f"{needed} free bytes are needed next to the store")
    stage = directory / f"{STAGE}{uuid.uuid4().hex}"
    _winfs.mkdir_private(stage)
    published = False
    try:
        fd = _winfs.open(stage / DB, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _winfs.O_NOFOLLOW, 0o600)
        os.close(fd)
        content = source.execute("PRAGMA data_version").fetchone()
        copy = sqlite3.connect(stage / DB, timeout=5)
        try:
            source.backup(copy, pages=COPY_PAGES, progress=lambda *_: fault("during_stage_copy"))
        finally:
            copy.close()
        fault("after_stage_copy")
        store = SQLiteStore(stage)
        try:
            store.fault_hook = fault
            position = registry.position(entry["sequence"])
            ((selection, changes),) = apply_entries(store, [entry], registry_mod.record(position), operator_receipt=True,
                                                    fault=fault)
            store.fault_hook = None
            rows.verify(source, store._connection, selection, changes, receipts_added=1)
        finally:
            store.fault_hook = None
            store.close()
        _no_sides(stage / DB)
        if not _winfs.WINDOWS and original.st_gid == (stage / DB).stat().st_gid:
            os.chmod(stage / DB, original.st_mode & 0o777)       # the owner chose these rights; same owner, checked
        _winfs.fsync_file(stage / DB)
        fault("after_stage_verify")
        if source.execute("PRAGMA data_version").fetchone() != content:
            raise PurgeRefused("store_in_use", "another program wrote to the store without its lease; nothing was published")
        if source.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise PurgeRefused("store_in_use", "another process still reads the store; close it")
        source.close()
        _no_sides(directory / DB)
        if not decided:
            decided.append(registry_mod.decide(registry_mod.directory(settings.ops_dir), registry,
                                               registry_mod.location_of(directory), fault))
        fault("after_registry")
        _winfs.replace(stage / DB, directory / DB)
        renamed.append(entry["purge_id"])
        published = True
        _winfs.sync_dir(directory)
        fault("after_swap")
    finally:
        source.close()
        if not published:
            _remove(stage, [DB + suffix for suffix in SIDES])
    stage.rmdir()


def _not_finished(request, confirm, cause) -> PurgeRefused:
    """The store is as before, but the purge is recorded: the server refuses this store until the purge is finished."""
    words = ["memory-os-admin", "purge"]
    if request["mode"] == "resume":
        words.append("--resume")
    else:
        words += [f"--{request['mode']}", request[request["mode"]], *(["--exact-label"] if request["exact"] else [])]
    for option in ("include", "keep"):
        words += [word for item_id in request[option] for word in (f"--{option}", item_id)]
    command = "nice -n 15 " + shlex.join([*words, "--apply", "--confirm", confirm])
    return PurgeRefused("purge_not_finished", f"the store was not changed, but the purge is recorded ({cause}): the server "
                        "refuses to open this store until the purge is finished; run 'finish_with'", finish_with=command)


def _incomplete(report, published, remaining) -> PurgeRefused:
    """Several purges were resumed and one of them failed after others were published: the store IS changed, the
    server refuses it until the rest is applied."""
    return PurgeRefused(
        "resume_incomplete", f"the store is partially purged: {len(published)} purge(s) of the registry were published "
        f"('purge_ids'), {len(remaining)} were not ('not_applied'); the server refuses this store until they are: run "
        "'next_step'", store_modified=True, purge_ids=list(published), not_applied=[e["purge_id"] for e in remaining],
        next_step="memory-os-admin purge --resume (a preview: read 'will_erase'), then the same with --apply --confirm "
                  "and the 'confirm' of that preview",
        **{key: report[key] for key in ("backup", "backup_not_needed", "warnings") if report.get(key)})


def _withdraw(settings, registry, decided, unfinished) -> None:
    """The purge failed before its publication, in a process that is still here to say so: nothing was decided."""
    before = decided[0]
    if before is not None and before.entries == registry.entries:
        return                                  # decided by an earlier run, which was cut: it stays decided
    try:
        registry_mod.withdraw(registry_mod.directory(settings.ops_dir), registry, before)
    except (OSError, PurgeRegistryError) as exc:
        raise unfinished(f"and could not be withdrawn: {getattr(exc, 'code', type(exc).__name__)}") from exc


def _position(directory):
    con = _read(directory)
    try:
        return registry_mod.commitment_of(con)
    finally:
        con.close()


def _applied(directory, registry, entry, renamed) -> bool:
    """Whether the store holds ``entry`` after its publication failed. Our own rename, once returned, is proof enough:
    a store that cannot be read at this moment must not turn a purge that is done into « nothing was changed »."""
    if entry["purge_id"] in renamed:
        return True
    try:
        return registry_mod.at_position(_position(directory), registry.position(entry["sequence"]))
    except Exception:                       # not renamed by us and not readable: as before the purge
        return False


def _check_owner(directory: Path) -> None:
    if not _winfs.WINDOWS and os.geteuid() != (directory / DB).stat().st_uid:
        raise PurgeRefused("not_store_owner", "run this as the user who owns the store (never as root): the server could "
                           "not open the published file")
    if not os.access(directory, os.W_OK) or not os.access(directory / DB, os.W_OK):
        raise PurgeRefused("store_read_only", "the store is not writable by this user; nothing was changed")


def _finished(settings, directory, con, request, confirm) -> list:
    """The same confirmed command, run again after a purge whose end was not seen. True only for EXACTLY the same request,
    and only if this store holds nothing of it any more; otherwise the ordinary checks answer."""
    _check_schema(con)
    if request["mode"] == "resume":
        return []
    view, _ = _view(settings, directory, con)
    labels = _labels(request["project"], request["exact"])[0] if request["mode"] == "project" else ()
    for entry in view.contained:
        if not registry_mod.same_request(entry, confirm, _request(request, labels)):
            continue
        if not rows.resolve(con, entry).empty:
            continue
        if request["mode"] == "project":
            if _holds(con, rows.for_project(con, labels)):
                continue
        elif any(con.execute("SELECT 1 FROM item_versions WHERE item_id=?", (i,)).fetchone()
                 for i in (request["item"], *request["include"])):
            continue
        return [entry["purge_id"]]
    return []


def _new_entry(con, plan, request, confirm) -> dict:
    selection, purge_id = plan["selection"], uuid.uuid4().hex
    return registry_mod.new_entry(
        purge_id=purge_id, mode=request["mode"], store_instance_id=plan["report"]["store_instance_id"],
        named=rows.entry_names(con, selection), legacy_removed=selection.legacy, confirm=confirm, request=plan["request"],
        counts=rows.plan(con, selection, purge_id).counts(selection), state=plan["state"])


def _backup_first(settings, directory, report, fault) -> str:
    saved = backup(settings, apply=True, for_purge=True, work_prefix=BACKUP_WORK, fault=lambda point: fault("backup:" + point))
    if not (saved.get("ok") and saved.get("verified") and saved.get("archive")):
        _, left = _clean(settings, directory)           # the clear copy of the failed backup
        raise PurgeRefused("backup_required", "the verified backup that must precede a purge failed; nothing was changed",
                           backup_error=saved.get("error"), clear_copies_left=left)
    report["backup"] = {"archive": saved["archive"], "sha256": saved["archive_sha256"], "verified": True}
    fault("after_backup")
    return saved["archive_sha256"]


class _Progress:
    """What one ``--apply`` did to the store, kept until the public answer: an error of a later step (the closing of a
    connection or of the lease, the inventory of clear copies) never hides it."""

    def __init__(self):
        self.asked: list[str] = []              # the purges this run has to publish, in order
        self.renamed: list[str] = []            # those the store holds since a rename of this run
        self.report: dict | None = None         # the report of a run that did all of them
        self.failure: Exception | None = None   # what stopped it, before anything was closed


def _apply(settings, directory, request, confirm, fault, progress) -> dict:
    _check_owner(directory)
    WritePolicy(Config.from_env().write_mode).require()
    cleaned, foreign = _clean(settings, directory)
    tidy = {"interrupted_copies_removed": cleaned, **({"not_removed": foreign} if foreign else {})}
    con = _read(directory)
    try:
        finished = _finished(settings, directory, con, request, confirm)
        plan = None if finished else _plan(settings, directory, con, request)
    finally:
        con.close()
    if finished:
        return {"already_purged": True, "store_modified": False, "purge_ids": finished, **tidy}
    report, waiting, view = plan["report"], plan["waiting"], plan["view"]
    if confirm != report["confirm"]:
        raise PurgeRefused("preview_stale", "the store, the selection or the target is not the one of the confirmed "
                           "preview; nothing was changed, preview again")
    again = (request["mode"] != "resume" and len(waiting) == 1
             and registry_mod.same_request(waiting[0], confirm, plan["request"]))
    if not again and request["mode"] != "resume":
        registry_mod.refuse_waiting(view)
    location = registry_mod.location_of(directory)

    def recorded(entries):
        """The registry of this place once ``entries`` are decided; refused here if it could not be read again."""
        registry = view.with_waiting(location, report["store_instance_id"], plan["lineage"], tuple(entries))
        registry_mod.encode(registry)
        return registry

    fault("after_plan")
    source = _live(directory)
    try:
        if waiting:                              # decided already: a cut purge, or an older copy put back
            registry = recorded(waiting)
            covered = plan["covered"] if request["mode"] == "resume" else _unchanged(settings, plan["state"], waiting)
            if covered:
                report["backup_not_needed"] = {"reason": "the store is, row for row, the one this purge was decided on",
                                               **covered}
            else:
                _backup_first(settings, directory, report, fault)
        else:
            entry = _new_entry(source, plan, request, confirm)
            recorded([entry])                    # its size does not depend on the backup: refused before it
            entry["backup_sha256"] = _backup_first(settings, directory, report, fault)
            registry = recorded([entry])
            if rows.resolve(source, registry.entries[-1]).rows() != plan["selection"].rows():
                raise RuntimeError("the registry entry does not name exactly the confirmed selection")
        entries, decided, attempts = registry.entries[len(view.contained):], [], 0
        renamed, progress.asked = progress.renamed, [e["purge_id"] for e in entries]
        try:
            # One atomic publication each; a cut leaves the next ones to --resume. ``renamed`` alone says what is done.
            while entry := next((e for e in entries if e["purge_id"] not in renamed), None):
                try:
                    source = source or _live(directory)     # the next connection too: once one is published, it counts
                    _publish(settings, directory, source, entry, registry, decided, renamed, fault)
                except Exception as exc:
                    attempts += 1
                    if getattr(exc, "code", None) == "purge_registry_shared" and attempts < 3 and not renamed:
                        # Another place joined the file while the copy was purged: start a file of this place, purge it
                        # again.
                        con = _read(directory)
                        try:
                            view, _ = _view(settings, directory, con)
                        finally:
                            con.close()
                        registry = recorded(entries)
                        entries, source = registry.entries[len(view.contained):], None
                        progress.asked = [e["purge_id"] for e in entries]
                        continue
                    if _applied(directory, registry, entry, renamed):
                        # The rename happened: the purge IS done. Only the last tidying failed, and any later run does it.
                        if entry["purge_id"] not in renamed:
                            renamed.append(entry["purge_id"])
                        report.setdefault("warnings", []).append(f"purged, but a closing step failed: {type(exc).__name__}")
                    else:
                        if renamed:
                            raise                   # said below: the store holds the purges published so far
                        unfinished = partial(_not_finished, request, confirm)
                        if getattr(exc, "code", None) == "purge_registry_unsynced":
                            raise unfinished("and its directory could not be synced") from exc
                        if decided:
                            _withdraw(settings, registry, decided, unfinished)
                        raise
                source = None
        except Exception as exc:
            remaining = [e for e in entries if e["purge_id"] not in renamed]
            if not (renamed and remaining):     # nothing was done, or everything: ``_failed`` says which
                raise
            refused = _incomplete(report, renamed, remaining)
            try:                                # what was published is logged as well, as by a complete run
                register(settings, "purge.jsonl", {
                    "ok": False, "operation": "purge", "mode": request["mode"], "code": refused.code,
                    "purge_ids": refused.details["purge_ids"], "not_applied": refused.details["not_applied"],
                    "store_instance_id": report["store_instance_id"], "at": dt.datetime.now(dt.timezone.utc).isoformat()})
            except Exception as failed:
                refused.details.setdefault("warnings", []).append(
                    f"partially purged, but not written to purge.jsonl: {type(failed).__name__}")
            raise refused from exc
    finally:
        if source is not None:
            with suppress(sqlite3.Error):       # a failed closing never replaces the error that is said
                source.close()
    record = {"ok": True, "operation": "purge", "mode": request["mode"], "purge_ids": [e["purge_id"] for e in entries],
              "store_instance_id": report["store_instance_id"], "at": dt.datetime.now(dt.timezone.utc).isoformat(),
              "backup": report.get("backup"), "backup_not_needed": report.get("backup_not_needed")}
    try:
        fault("before_log")
        register(settings, "purge.jsonl", record)
    except Exception as exc:
        report.setdefault("warnings", []).append(f"purged, but not written to purge.jsonl: {type(exc).__name__}")
    report.pop("confirm")
    report.pop("backup_before", None)
    report["purge_registry"].update(entries_in_store=entries[-1]["sequence"], entries_to_apply=0)
    return {**report, "store_modified": True, "purge_ids": record["purge_ids"], **tidy,
            "next_step": "start the server: it computes the vectors again from the remaining texts"}


def _refused(base, exc) -> dict:
    """The answer to an error met while the store is as before, or to a refusal that says itself what was changed."""
    if isinstance(exc, PurgeRefused):
        return {**base, "code": exc.code, "error": str(exc), **exc.details}
    if isinstance(exc, (PurgeRegistryError, MaintenanceWindow)):
        return {**base, "code": exc.code, "error": str(exc)}
    if isinstance(exc, BackupError):
        return {**base, "code": "store_refused", "error": str(exc)}
    # Only messages that cannot quote a stored value: our own, SQLite's and the system's.
    why = (str(exc) if type(exc) is RuntimeError or isinstance(exc, sqlite3.Error)
           else getattr(exc, "strerror", None) or "refused")
    if isinstance(exc, sqlite3.Error) and getattr(exc, "sqlite_errorname", None):
        why += f" ({exc.sqlite_errorname})"         # a constant of SQLite, which tells one disk I/O error from another
    return {**base, "code": "purge_failed", "error": f"{type(exc).__name__}: {why}; nothing was changed in the store"}


def _failed(base, progress, exc) -> dict:
    """The answer once ``exc`` came out of a run, judged on what the run did and not on the step that failed."""
    first = progress.failure or exc
    left = [purge_id for purge_id in progress.asked if purge_id not in progress.renamed]
    if progress.report is not None:
        answer = {**base, "ok": True, **progress.report, "limits": list(LIMITS)}
    elif progress.renamed and not (isinstance(first, PurgeRefused) and first.details.get("store_modified")):
        answer = (_refused(base, _incomplete({}, progress.renamed, [{"purge_id": i} for i in left])) if left else
                  {**base, "ok": True, "store_modified": True, "purge_ids": list(progress.renamed), "limits": list(LIMITS)})
        answer["warnings"] = [f"the run stopped on {type(first).__name__}"]
    else:
        answer = _refused(base, first)
    if first is not exc or progress.report is not None:
        answer["warnings"] = [*answer.get("warnings", ()), f"a closing step failed: {type(exc).__name__}"]
    return answer


def purge(settings, *, item=None, project=None, resume=False, include=(), keep=(), exact=False, apply=False, confirm=None,
          fault=lambda point: None) -> dict:
    """One JSON-ready report. ``store_modified`` is always the truth about the store."""
    mode = "resume" if resume else "project" if project is not None else "item"
    request = {"mode": mode, "item": item, "project": project, "include": sorted(set(include)), "keep": sorted(set(keep)),
               "exact": bool(exact)}
    base = {"ok": False, "operation": "purge", "mode": "apply" if apply else "preview", "scope": mode,
            "store_modified": False}
    progress = _Progress()
    try:
        if (sum((item is not None, project is not None, bool(resume))) != 1 or (mode != "item" and (include or keep))
                or (exact and mode != "project")):
            raise PurgeRefused("invalid_options", "one of --item, --project, --resume; --include/--keep go with --item, "
                               "--exact-label with --project")
        if apply and not confirm:
            raise PurgeRefused("confirmation_required", "--apply needs --confirm with the digest of a preview")
        if sqlite3.sqlite_version_info < MIN_SQLITE:
            raise PurgeRefused("sqlite_unsupported", "SQLite runtime >= 3.51.3 required")
        if mode == "project":
            _labels(project, exact)
        directory = _store_path(settings)
        with _lease(directory):
            if apply:
                try:
                    report = progress.report = _apply(settings, directory, request, confirm, fault, progress)
                except Exception as exc:
                    progress.failure = exc
                    raise
            else:
                con = _read(directory)
                try:
                    plan = _plan(settings, directory, con, request)
                finally:
                    con.close()
                if mode != "resume":
                    registry_mod.refuse_waiting(plan["view"])
                report = plan["report"]
        try:
            copies = _partial_copies(settings, directory)
        except OSError as exc:
            if not apply:
                raise
            copies = []
            report.setdefault("warnings", []).append(
                f"the clear copies left by interrupted runs could not be listed: {type(exc).__name__}")
        if copies:
            report["clear_copies_left"] = copies
            report.setdefault("notices", []).append(
                "'clear_copies_left': an interrupted purge, backup or drill left copies of the store in clear; an --apply "
                "removes those of a purge, the others are yours to check and delete")
        return {**base, "ok": True, **report, "limits": list(LIMITS)}
    except (PurgeRefused, PurgeRegistryError, MaintenanceWindow, BackupError, OSError, ValueError, RuntimeError,
            sqlite3.Error) as exc:
        return _failed(base, progress, exc)


def command(args, settings) -> tuple[int, dict]:
    report = purge(settings, item=args.item, project=args.project, resume=args.resume, include=args.include,
                   keep=args.keep, exact=args.exact_label, apply=args.apply, confirm=args.confirm)
    return (0 if report["ok"] else 2), report
