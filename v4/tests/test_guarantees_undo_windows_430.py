"""4.3.0, W7-P1b: native Windows proofs of the undo / uninstall guarantees (P1 audit, families F2, F3, F4).

Every ``test_windows_*`` runs on a real Windows host only: the P1 gate of ``windows-cell.yml`` (from the sources,
with the whole suite: exact inventory, listed skips only; no step of ``windows-dev.yml`` runs this module): the
accepted Windows clients (D14) under a
test ``%USERPROFILE%``, the product reached by its command (``memory-os-admin quickstart --undo STAMP``,
``memory-os-admin uninstall [--apply]``, a child process) and, where a third party must write at an exact moment, by
the function that command calls. Each docstring names the POSIX test functions whose guarantee it proves on Windows
(``revues/W7P1b_mesures.md`` holds the whole table).

- F2: an undo (and the uninstall of a merged entry) gives back the exact bytes of origin; a file the install
  created is moved into its journal, bytes kept.
- F3: undo and uninstall remove only what the journal proves.
- F4: the proof is revoked, durably, before the entry is removed.

The tests of the other system are not collected at all (removed at the end of this module), never skipped.

PYTEST_DONT_REWRITE (W7-P1b r3, Codex r1 point 4): pytest does not rewrite the assertions of this module, so a
failing assertion shows its explicit message only (names, codes, digests, booleans), never the values of its
expression (a raw output, a planted value). Every planted value is registered (``plant``); the documents of the
command come back cleaned (``Install.cli``: ``out``) and a message shows them through ``said`` only; the raw
streams serve ``leaks`` only.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import clients, quickstart as qs, uninstall
from windows_guarantees_430 import (
    said,
    plant,
    ACCEPTED, FOREIGN_ENTRY, JSON_CLIENTS, OLD_PYTHON, SERVER, WINDOWS, Install, changed, client, leaks, private,
    sha256,
)

# A planted value standing for a secret of someone else's entry; compared by presence only, never printed.
PLANTED = "w7-planted-" + sha256(b"w7p1b-f2")[:24]
DIRECT_HTTP = {"type": "http", "url": "http://127.0.0.1:1/mcp/", "headers": {"Authorization": "Bearer " + PLANTED}}
plant(PLANTED)
LEGACY = {"command": "C:\\old\\python.exe", "args": ["-m", "memory_os_ai.server"]}
CLAUDE_ORIGINAL = json.dumps({"numStartups": 3, "mcpServers": {"other": {"command": "x"}}}, indent=2).encode("ascii")


def _results(document) -> dict:
    return {item["client"]: item["undo"] for item in document["results"]}


def _no_temporary_left(path: Path) -> bool:
    return not [name for name in os.listdir(path.parent) if name.startswith("." + path.name + ".")]


def _data(install) -> dict:
    """Plant what an installation holds beside the clients (store, WAL, token, backup key, a backup), return its
    snapshot: name -> digest."""
    s = install.settings
    for path, data in ((s.store_dir / "memory.sqlite3", b"store"), (s.store_dir / "memory.sqlite3-wal", b"wal"),
                       (s.token_file, b"token-stand-in"), (s.backup_key, b"key-stand-in"),
                       (s.backup_dir / "archive.bin", b"backup")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return {name: digest for name, digest in install.snapshot().items()
            if not name.startswith(".local/state/memory-os/quickstart")
            and not any(name == install.path(key).relative_to(install.home).as_posix() for key in JSON_CLIENTS)
            and name != ".claude.json"}


# ------------------------------------------------------------------------------------------------------- F2
def test_windows_f2_undo_moves_a_file_the_install_created_into_its_journal(tmp_path, monkeypatch):
    """F2. POSIX: test_service_411::test_rollback_removes_a_client_file_the_install_created (each JSON client of
    Windows). ``quickstart --undo``: the file the install created leaves the client's directory, is MOVED into the
    journal with the bytes the install wrote, the directories the install created are removed, the ones that
    existed stay."""
    install = Install(tmp_path, monkeypatch)
    roaming = install.home / "AppData" / "Roaming"
    assert roaming.is_dir() and not any(install.path(key).parent.exists() for key in JSON_CLIENTS)
    _, result = install.install(JSON_CLIENTS)
    created = {key: install.path(key).read_bytes() for key in JSON_CLIENTS}
    done = install.undo(result["stamp"])
    assert done.rc == 0 and done.out["ok"] is True, said(done.out)
    for item in done.out["results"]:
        key, path = item["client"], install.path(item["client"])
        assert item["undo"] == "restored" and item["file"] == "removed-created-by-install", said(item)
        assert not os.path.lexists(path) and not os.path.lexists(path.parent)
        moved = Path(item["file_moved_to"])
        assert moved.parent == install.journal_root / result["stamp"] and moved.read_bytes() == created[key]
        assert item["dirs_removed"][0] == str(path.parent)
    assert sorted(_results(done.out)) == sorted(JSON_CLIENTS)
    assert roaming.is_dir() and (install.home / "AppData" / "Local").is_dir()      # they existed before


def test_windows_f2_each_original_is_backed_up_and_undo_returns_the_exact_bytes(tmp_path, monkeypatch):
    """F2 (and F6: the data is not touched). POSIX:
    test_setup_lifecycle_410_setup::test_install_configures_the_six_clients_and_backs_up_each_original,
    ::test_client_level_backup_is_the_pre_image,
    ::test_default_undo_restores_the_clients_and_leaves_service_and_data,
    ::test_client_level_undo_never_touches_store_token_or_backups,
    test_setup_recovery_410_setup::test_crlf_client_files_keep_their_line_endings,
    test_setup_clients_410_setup::test_json_undo_restores_the_original_bytes.
    The four accepted clients hold a foreign file (CRLF for the JSON ones): each is copied verbatim into the private
    journal before the write, the write keeps CRLF, and ``quickstart --undo`` gives back the bytes of origin; the
    store, the token, the backups and the key are byte for byte what they were, the service is not requested."""
    install = Install(tmp_path, monkeypatch, claude=True)
    originals = {key: install.seed(key).read_bytes() for key in JSON_CLIENTS}
    originals["claude-code"] = install.seed("claude-code", CLAUDE_ORIGINAL).read_bytes()
    _, result = install.install(tuple(originals))
    records = {record["client"]: record for record in result["records"]}
    assert {key: record["status"] for key, record in records.items()} == dict.fromkeys(originals, "applied")
    journal_dir = install.journal_root / result["stamp"]
    for key, record in records.items():
        backup = Path(record["backup"])
        assert backup.parent == journal_dir and backup.read_bytes() == originals[key], key
        assert private(backup) and record["backup_sha256"] == sha256(originals[key])
        assert clients.classify(install.entry(key)[1]) == "relay"
    assert private(journal_dir, directory=True) and private(journal_dir / "journal.json")
    for key in JSON_CLIENTS:
        written = install.path(key).read_bytes()
        assert b"memory-os-ai" in written and b"\n" not in written.replace(b"\r\n", b"") and b'"other"' in written
    data = _data(install)
    done = install.undo(result["stamp"])
    assert done.rc == 0 and _results(done.out) == dict.fromkeys(originals, "restored"), said(done.out)
    assert {key: install.path(key).read_bytes() for key in originals} == originals
    assert done.out["service"] == {"undo": "not-requested"} and done.out["data_restored_from_copy"] is False
    after = {name: digest for name, digest in install.snapshot().items() if name in data}
    assert changed(data, after) == {}


def test_windows_f2_uninstall_returns_the_exact_bytes_of_the_files_that_existed(tmp_path, monkeypatch):
    """F2. POSIX: test_setup_lifecycle_410_setup::test_uninstall_restores_the_original_client_files.
    ``uninstall --apply`` on files that existed before the install (CRLF, foreign server, foreign key): every byte
    of origin is back, the files are still there."""
    install = Install(tmp_path, monkeypatch, claude=True)
    originals = {key: install.seed(key).read_bytes() for key in JSON_CLIENTS}
    originals["claude-code"] = install.seed("claude-code", CLAUDE_ORIGINAL).read_bytes()
    install.install(tuple(originals))
    assert all(install.path(key).read_bytes() != originals[key] for key in originals)
    preview = install.uninstall()
    assert preview.rc == 0 and preview.out["ok"] is True, said(preview.out)
    actions = {item["client"]: item["action"] for item in preview.out["clients"]}
    assert {key: actions.pop(key) for key in originals} == dict.fromkeys(originals, "remove")
    assert set(actions.values()) <= {"missing-config"}, actions        # Windows: none (the accepted clients only)
    done = install.uninstall("--apply")
    assert done.rc == 0 and done.out["ok"] is True, said(done.out)
    assert {key: install.path(key).read_bytes() for key in originals} == originals


def test_windows_f2_undo_after_a_consented_replace_restores_the_previous_entry_from_the_backup(tmp_path, monkeypatch):
    """F2 (and F1: the previous entry's secret is never shown). POSIX:
    test_setup_clients_410_setup::test_undo_after_a_consented_replace_restores_the_exact_previous_entry_from_the_backup,
    ::test_undo_refuses_when_the_backup_no_longer_matches_the_journal.
    A foreign entry replaced with the client's named consent: ``quickstart --undo`` puts back exactly that entry,
    read from the private backup, and prints nothing of it; with a backup that no longer matches the journal the
    undo is refused and our entry stays."""
    for key in JSON_CLIENTS:
        install = Install(tmp_path / key, monkeypatch)
        install.set_entry(key, DIRECT_HTTP)
        _, result = install.install((key,), replace_existing=(key,))
        assert result["records"][0]["status"] == "applied" and clients.classify(install.entry(key)[1]) == "relay"
        done = install.undo(result["stamp"])
        assert done.rc == 0 and done.out["results"] == [{"client": key, "undo": "restored"}], said(done.out)
        assert install.entry(key) == ("ok", DIRECT_HTTP)
        journal = install.journal_root / result["stamp"] / "journal.json"
        assert leaks([PLANTED], done.stdout, done.stderr, files=[journal]) == [], key
    install = Install(tmp_path / "tampered", monkeypatch)
    install.set_entry("vscode", DIRECT_HTTP)
    _, result = install.install(("vscode",), replace_existing=("vscode",))
    backup = Path(result["records"][0]["backup"])
    with open(backup, "r+b") as stream:          # same file, same private DACL, other content
        stream.truncate(0)
        stream.write(json.dumps({"mcpServers": {SERVER: {"command": "evil"}}}).encode("ascii"))
    assert private(backup)
    before = install.path("vscode").read_bytes()
    done = install.undo(result["stamp"])
    assert done.rc == 1 and done.out["results"] == [{"client": "vscode", "undo": "refused-backup-changed"}], said(
        done.out)
    assert install.path("vscode").read_bytes() == before and clients.classify(install.entry("vscode")[1]) == "relay"


def _during_preparation(monkeypatch, path: Path, action):
    """``action`` runs once, while the temporary file of a write of ``path`` is prepared (after every earlier check):
    only the last look, right before the replacement, can see what it did. The product makes that file by
    ``_winfs.mkstemp`` (Windows: a private file)."""
    real, seen = _winfs.mkstemp, []

    def mkstemp(*args, **kwargs):
        made = real(*args, **kwargs)
        if kwargs.get("prefix") == f".{path.name}." and not seen:
            seen.append(made[1])
            action()
        return made
    monkeypatch.setattr(_winfs, "mkstemp", mkstemp)
    return seen


def test_windows_f2_undo_never_overwrites_an_entry_written_while_its_write_is_prepared(tmp_path, monkeypatch):
    """F2 / F9. POSIX:
    test_setup_clients_410_setup::test_undo_never_overwrites_an_entry_written_while_the_temporary_file_is_prepared,
    ::test_undo_never_overwrites_an_entry_written_while_a_json_restoration_is_prepared.
    The function ``quickstart --undo`` calls, with a third party rewriting our entry while the temporary file of the
    removal (then of the restoration of a previous entry) is prepared: refused, the third party's entry stays, no
    temporary file is left."""
    for key in JSON_CLIENTS:
        for previous in (None, LEGACY):
            install = Install(tmp_path / f"{key}-{'restore' if previous else 'remove'}", monkeypatch)
            install.seed(key)
            if previous:
                install.set_entry(key, previous)
            _, result = install.install((key,), **({"replace_existing": (key,)} if previous else {}))
            assert result["records"][0]["status"] == "applied"
            path = install.path(key)
            with monkeypatch.context() as patch:
                seen = _during_preparation(patch, path, lambda: install.set_entry(key, FOREIGN_ENTRY))
                out = qs.undo(result["stamp"], home=install.home)
            assert seen, "the third party must write during the preparation of this very write"
            assert out["results"] == [{"client": key, "undo": "refused-entry-changed-since-apply"}] and not out["ok"]
            assert install.entry(key) == ("ok", FOREIGN_ENTRY) and _no_temporary_left(path)


SUBSTITUTE = r'''
import os
kind, tmp = {kind!r}, {tmp!r}
content = open(CLAUDE_JSON, "rb").read()
if kind in MASKED:
    open(CLAUDE_JSON, "w", encoding="utf-8").write(MASKED[kind])
elif kind == "hardlink":
    os.link(CLAUDE_JSON, os.path.join(tmp, "second-name.json"))
else:
    os.unlink(CLAUDE_JSON)
    if kind == "dangling-symlink":
        os.symlink(os.path.join(tmp, "nowhere"), CLAUDE_JSON)
    elif kind == "symlink-to-a-valid-file":
        open(os.path.join(tmp, "valid.json"), "wb").write(content)
        os.symlink(os.path.join(tmp, "valid.json"), CLAUDE_JSON)
    elif kind == "junction":
        import _winapi
        os.mkdir(os.path.join(tmp, "junction-target"))
        _winapi.CreateJunction(os.path.join(tmp, "junction-target"), CLAUDE_JSON)
    elif kind == "directory":
        os.mkdir(CLAUDE_JSON)
    else:
        open(CLAUDE_JSON, "w", encoding="utf-8").write(json.dumps(
            {{"mcpServers": {{"memory-os-ai": FOREIGN}}}}, indent=2))
'''
# Our name present with a null value, or masked by a duplicated key (the POSIX table MASKED).
MASKED = {
    "json-null": '{"mcpServers": {"other": {"command": "x"}, "memory-os-ai": null}}\n',
    "json-duplicate-table": '{"mcpServers": {"memory-os-ai": {"command": "/theirs"}}, "mcpServers": {}}\n',
    "json-duplicate-name": '{"mcpServers": {"memory-os-ai": {"command": "/theirs"}, "memory-os-ai": null}}\n',
    "json-nested-duplicate": '{"mcpServers": {"other": {"env": {"A": "1", "A": "2"}}}}\n',
    "json-table-not-an-object": '{"mcpServers": ["memory-os-ai"]}\n',
}
# The POSIX list OBJECTS without the FIFO (no such object in a Windows profile), plus the junction of NTFS.
OBJECTS = ["dangling-symlink", "symlink-to-a-valid-file", "hardlink", "directory"] + (["junction"] if WINDOWS else [])


def substitution(kind, tmp) -> str:
    """The code of a third party that puts ``kind`` in place of ``.claude.json`` (``foreign-entry``: its own entry)."""
    return ("import json\nMASKED = " + repr(MASKED) + "\nFOREIGN = " + repr(FOREIGN_ENTRY) + "\n"
            + SUBSTITUTE.format(kind=kind, tmp=str(tmp)))


def object_kept(install, kind) -> bool:
    """What the third party put in place of ``.claude.json`` is still exactly there."""
    path, tmp = install.path("claude-code"), install.tmp
    info = os.lstat(path)
    if kind in MASKED:
        return path.read_text(encoding="utf-8") == MASKED[kind]
    if kind == "foreign-entry":
        return json.loads(path.read_bytes())["mcpServers"][SERVER] == FOREIGN_ENTRY
    if kind == "hardlink":
        return info.st_nlink == 2 and os.path.samefile(path, tmp / "second-name.json")
    if kind == "dangling-symlink":
        return path.is_symlink() and not (tmp / "nowhere").exists()
    if kind == "symlink-to-a-valid-file":
        return path.is_symlink() and SERVER not in (tmp / "valid.json").read_text(encoding="utf-8")
    if kind == "junction":
        return bool(getattr(info, "st_reparse_tag", 0)) and os.listdir(tmp / "junction-target") == []
    return path.is_dir() and not path.is_symlink() and os.listdir(path) == []


def test_windows_f2_claude_code_undo_runs_no_restoring_add_over_what_a_third_party_put_after_the_remove(
        tmp_path, monkeypatch):
    """F2 / F9. POSIX:
    test_setup_clients_410_setup::test_claude_code_undo_is_revalidated_before_it_restores_the_previous_entry,
    ::test_claude_code_undo_runs_no_restoring_add_over_an_object_substituted_after_the_remove (every object but the
    FIFO, every masked form; the junction added).
    Claude Code through a real ``claude.cmd``: E1 (an earlier run of ours) replaced by E2; ``quickstart --undo`` of
    E2 removes it, then a third party writes its entry or swaps the file for another object BEFORE the restoring
    add: no add is run, the undo is refused, what the third party put is intact."""
    for kind in ("foreign-entry", *OBJECTS, *MASKED):
        install = Install(tmp_path / kind, monkeypatch, claude=True)
        install.seed("claude-code", CLAUDE_ORIGINAL)
        _, first = install.install(("claude-code",), python=OLD_PYTHON)            # E1, restorable through the CLI
        assert first["records"][0]["status"] == "applied", kind
        plan, replaced = install.install(("claude-code",))                           # E2, proven replace
        assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("replace", "journal"), kind
        assert replaced["records"][0]["status"] == "applied", kind
        calls = len(install.claude_verbs())
        with install.third_party("remove", substitution(kind, install.tmp)):
            done = install.undo(replaced["stamp"])
        assert install.claude_verbs()[calls:] == ["remove"], (kind, install.claude_verbs()[calls:])
        assert done.rc == 1 and done.out["ok"] is False, said((kind, done.out))
        assert done.out["results"] == [{"client": "claude-code", "undo": "refused-entry-changed-since-apply"}], kind
        assert object_kept(install, kind), kind


# ------------------------------------------------------------------------------------------------------- F3
# Another installation of our own tool (another interpreter, another port, another token): a relay, not ours.
OTHER_PYTHON = "C:\\other venv\\Scripts\\python.exe" if WINDOWS else "/other venv/bin/python"
# Our relay behind a wrapper: relay-looking for ``classify``, never the strict form, never proven.
WRAPPER = ({"command": "C:\\Windows\\System32\\cmd.exe", "args": ["/c", "python", "-m", "memory_os_v4.ops.relay"]}
           if WINDOWS else {"command": "/usr/bin/env", "args": ["python", "-m", "memory_os_v4.ops.relay"]})
USER_SERVER = {"command": "theirs"}
KEPT = "kept-not-proven-ours-alone"
MOVED = "removed-created-by-install"


def _servers(install, key) -> dict:
    """The server table of a JSON client file, as it is on disk."""
    return json.loads(install.path(key).read_bytes()).get(qs._json_key(client(key)), {})


def _add_server(install, key, name, entry) -> None:
    """The user (or the application) adds a server of its own to a client file."""
    data = json.loads(install.path(key).read_bytes())
    data.setdefault(qs._json_key(client(key)), {})[name] = entry
    install.path(key).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _rewrite(path: Path, data: bytes) -> None:
    """Other content in the SAME file (same private DACL, same single link): what a tampered journal is."""
    with open(path, "r+b") as stream:
        stream.truncate(0)
        stream.write(data)


def _tamper(install, stamp, change) -> None:
    """``change(record)`` on every record of a journal, which stays a trusted journal."""
    journal = install.journal_root / stamp / "journal.json"
    document = json.loads(journal.read_bytes())
    for record in document["records"]:
        change(record)
    _rewrite(journal, json.dumps(document).encode("utf-8"))
    assert qs.journal_trusted(journal.parent)


def _records(install, key) -> list:
    """Every record of this client, in every client journal of the installation."""
    found = []
    for directory in sorted(install.journal_root.iterdir()):
        journal = directory / "journal.json"
        if journal.is_file():
            found += [record for record in json.loads(journal.read_bytes())["records"] if record.get("client") == key]
    return found


def _items(document) -> dict:
    return {item["client"]: item for item in document["clients"]}


def _statuses(document) -> dict:
    return {item["client"]: item["status"] for item in document["clients"]}


def _plan(install, keys=None, **options) -> dict:
    """``uninstall.plan`` as ``memory-os-admin uninstall`` calls it (in process: a third party acts before apply)."""
    return uninstall.plan(install.settings, home=install.home, python=install.python, run=subprocess.run,
                          clients=None if keys is None else tuple(keys), **options)


def _apply(install, plan) -> dict:
    return uninstall.apply(plan, install.settings, home=install.home, run=subprocess.run)


def _after_revocation(monkeypatch, action) -> list:
    """``action`` runs once, right after OUR revocation of a proof is durably written in a journal."""
    real, seen = qs._atomic_write, []

    def hooked(path, text, **expectation):
        real(path, text, **expectation)
        if Path(path).name == "journal.json" and '"revoked": true' in text and not seen:
            seen.append(str(path))
            action()
    monkeypatch.setattr(qs, "_atomic_write", hooked)
    return seen


def test_windows_f3_the_claude_code_file_is_never_taken_as_created_by_the_install(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_the_claude_code_file_is_never_taken_as_created_by_the_install.
    ``.claude.json`` is written by the real ``claude.cmd``: the journal attests no creation, and even a journal
    forged to claim both attestations does not make that file removable; ``quickstart --undo`` and
    ``uninstall --apply`` run ``claude mcp remove`` and leave the file in place."""
    for route in ("undo", "uninstall"):
        for forged in (False, True):
            name = f"{route}-{'forged' if forged else 'as-journaled'}"
            install = Install(tmp_path / name, monkeypatch, claude=True)
            path = install.path("claude-code")
            assert not os.path.lexists(path), name
            _, result = install.install(("claude-code",))
            record = install.record(result["stamp"], "claude-code")
            assert record["status"] == "applied" and record["method"] == "claude-cli", name
            assert "file_absent_before" not in record and "file_created_sha256" not in record, name
            claims = {"file_absent_before": True, "file_created_sha256": sha256(path.read_bytes()),
                      "dirs_absent_before": []}
            assert qs.created_file({**record, **claims}, path) is None, name
            if forged:
                _tamper(install, result["stamp"], lambda r: r.update(claims))
            if route == "undo":
                done = install.undo(result["stamp"])
                expected = {"client": "claude-code", "undo": "restored", **({"file": KEPT} if forged else {})}
                assert done.rc == 0 and done.out["results"] == [expected], said((name, done.out["results"]))
            else:
                preview = install.uninstall("--clients", "claude-code")
                item = _items(preview.out)["claude-code"]
                assert (item["action"], item["ownership"]) == ("remove", "journal") and "file_action" not in item, name
                done = install.uninstall("--apply", "--clients", "claude-code")
                assert done.rc == 0 and _statuses(done.out) == {"claude-code": "removed"}, said(
                    (name, _statuses(done.out)))
                assert "file" not in done.out["clients"][0] and "file_moved_to" not in done.out["clients"][0], name
            assert install.claude_verbs() == ["add", "remove"], (name, install.claude_verbs())
            assert path.is_file() and install.entry("claude-code") == ("ok", None), name


def test_windows_f3_a_third_party_write_before_the_read_back_leaves_no_proof_of_creation(tmp_path, monkeypatch):
    """F3. POSIX:
    test_service_411::test_a_third_party_writing_between_our_write_and_the_digest_leaves_no_proof_of_creation
    (each JSON client of Windows). Another application adds its server right after our write, before the read-back:
    the journal attests the prior absence but no created digest, ``uninstall`` plans no file removal, and
    ``quickstart --undo`` removes our entry only: the file and the other server stay."""
    install = Install(tmp_path, monkeypatch)
    real = qs._write_client

    def write_then_someone_else_writes(target, *args, **kwargs):
        method = real(target, *args, **kwargs)
        _add_server(install, target.key, "theirs", USER_SERVER)
        return method
    with monkeypatch.context() as patch:
        patch.setattr(qs, "_write_client", write_then_someone_else_writes)
        _, result = install.install(JSON_CLIENTS)
    for key in JSON_CLIENTS:
        record = install.record(result["stamp"], key)
        assert record["status"] == "applied" and record["file_absent_before"] is True, key
        assert "file_created_sha256" not in record, key        # what is on disk is not what we produced
        assert qs.created_file(record, install.path(key)) is None, key
    preview = install.uninstall("--clients", ",".join(JSON_CLIENTS))
    assert preview.rc == 0, said(preview.out.get("blocker_codes"))
    for key in JSON_CLIENTS:
        item = _items(preview.out)[key]
        assert (item["action"], item["ownership"]) == ("remove", "journal") and "file_action" not in item, key
    done = install.undo(result["stamp"])
    assert done.rc == 0, said(done.out["results"])
    assert sorted(done.out["results"], key=lambda item: item["client"]) == [
        {"client": key, "undo": "restored", "file": KEPT} for key in sorted(JSON_CLIENTS)], said(done.out["results"])
    for key in JSON_CLIENTS:
        assert install.path(key).is_file() and _servers(install, key) == {"theirs": USER_SERVER}, key


def test_windows_f3_the_journaled_digest_is_computed_from_the_produced_text_before_the_write(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_the_journaled_digest_is_computed_from_the_produced_text_before_the_write
    (each JSON client of Windows). The digest journaled as the proof of creation is the one of the text handed to
    the single write of the client file, taken while the file does not exist yet; the bytes on disk are that text."""
    install = Install(tmp_path, monkeypatch)
    paths = {install.path(key): key for key in JSON_CLIENTS}
    real, seen = qs._atomic_write, {key: [] for key in JSON_CLIENTS}

    def atomic(path, text, *, expected):
        if path in paths:
            seen[paths[path]].append((sha256(text.encode("utf-8")), os.path.lexists(path)))
        return real(path, text, expected=expected)
    with monkeypatch.context() as patch:
        patch.setattr(qs, "_atomic_write", atomic)
        _, result = install.install(JSON_CLIENTS)
    for path, key in paths.items():
        record = install.record(result["stamp"], key)
        assert seen[key] == [(record["file_created_sha256"], False)], key
        assert sha256(path.read_bytes()) == record["file_created_sha256"], key


def test_windows_f3_undo_keeps_a_created_file_changed_since_the_install_and_a_file_that_existed(
        tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_a_created_file_changed_since_the_install_is_kept_and_only_our_entry_leaves,
    ::test_a_pre_existing_file_is_never_removed_even_if_only_our_entry_is_in_it (each JSON client of Windows).
    ``quickstart --undo``: a file the install created, to which the user added a server since, stays with that
    server, only our entry leaves; a file that existed before, even one holding nothing but our entry afterwards, is
    never removed nor moved."""
    install = Install(tmp_path / "changed", monkeypatch)
    _, result = install.install(JSON_CLIENTS)
    for key in JSON_CLIENTS:
        assert qs.created_file(install.record(result["stamp"], key), install.path(key)) is not None, key
        _add_server(install, key, "added-by-the-user", USER_SERVER)
    done = install.undo(result["stamp"])
    assert done.rc == 0, said(done.out["results"])
    assert sorted(done.out["results"], key=lambda item: item["client"]) == [
        {"client": key, "undo": "restored", "file": KEPT} for key in sorted(JSON_CLIENTS)], said(done.out["results"])
    for key in JSON_CLIENTS:
        assert _servers(install, key) == {"added-by-the-user": USER_SERVER}, key
    assert [name for name in os.listdir(install.journal_root / result["stamp"]) if "created-by-install" in name] == []

    install = Install(tmp_path / "existed", monkeypatch)
    for key in JSON_CLIENTS:
        install.seed(key, b"{}\n")
    _, result = install.install(JSON_CLIENTS)
    done = install.undo(result["stamp"])
    assert done.rc == 0, said(done.out["results"])
    assert sorted(done.out["results"], key=lambda item: item["client"]) == [
        {"client": key, "undo": "restored"} for key in sorted(JSON_CLIENTS)], said(done.out["results"])
    for key in JSON_CLIENTS:
        assert install.path(key).is_file() and _servers(install, key) == {}, key


TAMPERS = {
    "no-digest": lambda record: record.pop("file_created_sha256"),
    "no-absence": lambda record: record.pop("file_absent_before"),
    "absence-not-true": lambda record: record.update(file_absent_before="yes"),
    "bad-digest": lambda record: record.update(file_created_sha256="0" * 64),
    "other-path": lambda record: record.update(path=str(Path(record["path"]).with_name("elsewhere.json"))),
}
# What ``quickstart --undo`` says of the file for each tampered journal (None: nothing, the plain semantic removal).
TAMPERED_FILE_FACT = {"no-digest": KEPT, "bad-digest": KEPT, "no-absence": None, "absence-not-true": None}


def test_windows_f3_without_both_attestations_of_the_journal_the_file_stays(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_without_both_attestations_of_the_journal_the_file_stays (the five
    tampered journals, each JSON client of Windows, by both commands). A journal that does not attest the prior
    absence AND the created digest for this very path: ``quickstart --undo`` and ``uninstall --apply`` remove our
    entry semantically and the file stays; a journal naming another path is refused whole by the undo."""
    for tamper, change in TAMPERS.items():
        for route in ("undo", "uninstall"):
            install = Install(tmp_path / f"{tamper}-{route}", monkeypatch)
            _, result = install.install(JSON_CLIENTS)
            journal_dir = install.journal_root / result["stamp"]
            for key in JSON_CLIENTS:
                assert qs.created_file(install.record(result["stamp"], key), install.path(key)) is not None, key
            _tamper(install, result["stamp"], change)
            for key in JSON_CLIENTS:
                assert qs.created_file(install.record(result["stamp"], key), install.path(key)) is None, (tamper, key)
            before = {key: install.path(key).read_bytes() for key in JSON_CLIENTS}
            if route == "undo" and tamper == "other-path":
                done = install.undo(result["stamp"])
                assert done.rc == 1 and done.out["ok"] is False and "results" not in done.out, tamper
                assert {key: install.path(key).read_bytes() for key in JSON_CLIENTS} == before, tamper
                continue
            if route == "undo":
                done = install.undo(result["stamp"])
                fact = TAMPERED_FILE_FACT[tamper]
                assert done.rc == 0 and sorted(done.out["results"], key=lambda item: item["client"]) == [
                    {"client": key, "undo": "restored", **({"file": fact} if fact else {})}
                    for key in sorted(JSON_CLIENTS)], said((tamper, done.out["results"]))
            else:
                done = install.uninstall("--apply", "--clients", ",".join(JSON_CLIENTS))
                assert done.rc == 0 and _statuses(done.out) == dict.fromkeys(JSON_CLIENTS, "removed"), said((
                    tamper, _statuses(done.out)))
                assert not [item for item in done.out["clients"] if "file" in item or "file_moved_to" in item], tamper
            for key in JSON_CLIENTS:
                assert install.path(key).is_file() and _servers(install, key) == {}, (tamper, route, key)
            assert [name for name in os.listdir(journal_dir) if "created-by-install" in name] == [], (tamper, route)


def test_windows_f3_a_created_file_that_became_a_link_is_not_removed(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_a_created_file_that_became_a_link_is_not_removed (symbolic link, hard link;
    the junction of NTFS added; each JSON client of Windows). The file the install created is replaced by a link
    to it, gets a second name, or gives way to a junction: ``created_file`` and ``remove_created_file`` (the functions
    the undo calls) refuse it, and ``quickstart --undo`` restores nothing, moves nothing, revokes nothing: the link
    and the bytes stay."""
    for kind in ["symlink", "hardlink"] + (["junction"] if WINDOWS else []):
        for key in JSON_CLIENTS:
            install = Install(tmp_path / f"{kind}-{key}", monkeypatch)
            _, result = install.install((key,))
            path, record = install.path(key), install.record(result["stamp"], key)
            journal_dir = install.journal_root / result["stamp"]
            created = path.read_bytes()
            assert qs.created_file(record, path) == sha256(created), (kind, key)     # it WAS removable
            aside = install.tmp / "aside"
            aside.mkdir()
            real = aside / "real.json"
            if kind == "hardlink":
                os.link(path, real)
            else:
                os.rename(path, real)
                if kind == "symlink":
                    os.symlink(real, path)
                else:
                    import _winapi
                    (aside / "junction-target").mkdir()
                    _winapi.CreateJunction(str(aside / "junction-target"), str(path))
            assert qs.created_file(record, path) is None, (kind, key)
            assert qs.remove_created_file(record, path, install.home, journal_dir, "x") is None, (kind, key)
            done = install.undo(result["stamp"])
            assert done.rc == 1 and done.out["ok"] is False, (kind, key)
            assert not [item for item in done.out.get("results", []) if item["undo"] == "restored"], (kind, key)
            assert os.path.lexists(path) and real.read_bytes() == created, (kind, key)
            if kind == "symlink":
                assert path.is_symlink() and os.path.samefile(path, real), (kind, key)
            elif kind == "hardlink":
                assert os.lstat(path).st_nlink == 2 and os.path.samefile(path, real), (kind, key)
            else:
                assert _winfs.is_link(path) and os.listdir(aside / "junction-target") == [], (kind, key)
            assert not any(item.get("revoked") for item in _records(install, key)), (kind, key)
            assert sorted(os.listdir(journal_dir)) == ["journal.json"], (kind, key)


def test_windows_f3_undo_removes_only_the_empty_directories_of_the_chain_of_the_file(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_a_directory_the_install_created_stays_when_something_else_is_in_it,
    ::test_recorded_directories_outside_the_parents_of_the_file_are_never_removed (each JSON client of Windows).
    ``quickstart --undo`` of files the install created: a directory the install created stays when the user put
    something in it; with a journal that names other directories (an empty directory of the user, the profile, a
    directory outside it) none of them is removed, even after the true parent of the file."""
    install = Install(tmp_path / "not-empty", monkeypatch)
    _, result = install.install(JSON_CLIENTS)
    others = {key: install.path(key).parent / "settings-of-the-user.json" for key in JSON_CLIENTS}
    for other in others.values():
        other.write_bytes(b"{}")
    done = install.undo(result["stamp"])
    assert done.rc == 0 and sorted(_results(done.out)) == sorted(JSON_CLIENTS), said(done.out["results"])
    for item in done.out["results"]:
        key = item["client"]
        assert item["file"] == MOVED and item["dirs_removed"] == [], said(item)
        assert others[key].read_bytes() == b"{}" and not os.path.lexists(install.path(key)), key

    for variant in ("outside-only", "after-the-true-parent"):
        install = Install(tmp_path / variant, monkeypatch)
        _, result = install.install(JSON_CLIENTS)
        victim = install.home / "empty-directory-of-the-user"
        victim.mkdir()
        foreign = [str(victim), str(install.home), str(install.tmp)]
        if variant == "outside-only":
            _tamper(install, result["stamp"], lambda r: r.update(dirs_absent_before=foreign))
        else:
            _tamper(install, result["stamp"],
                    lambda r: r.update(dirs_absent_before=[str(Path(r["path"]).parent), *foreign]))
        done = install.undo(result["stamp"])
        assert done.rc == 0 and sorted(_results(done.out)) == sorted(JSON_CLIENTS), said((variant, done.out["results"]))
        for item in done.out["results"]:
            parent = install.path(item["client"]).parent
            assert item["file"] == MOVED, said((variant, item))
            if variant == "outside-only":
                assert item["dirs_removed"] == [] and parent.is_dir(), said((variant, item))
            else:
                assert item["dirs_removed"] == [str(parent)] and not os.path.lexists(parent), said((variant, item))
        assert victim.is_dir() and install.home.is_dir() and install.tmp.is_dir(), variant


def test_windows_f3_uninstall_refuses_globally_when_a_client_file_changed_since_its_preview(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_uninstall_keeps_a_created_file_changed_since_the_preview,
    test_setup_lifecycle_410_setup::test_uninstall_refuses_globally_when_anything_changed_since_its_preview
    (the four accepted clients; a file the install created, a file that existed). The functions
    ``memory-os-admin uninstall`` then ``uninstall --apply`` call, with one client file changed between the two:
    refused (``uninstall_changed_since_preview``) before any mutation: no object under the profile changed, no
    journal, no ``claude`` command."""
    for existed in (False, True):
        for key in ACCEPTED:
            name = f"{'existed' if existed else 'created'}-{key}"
            install = Install(tmp_path / name, monkeypatch, claude=True)
            if existed:
                for seeded in JSON_CLIENTS:
                    install.seed(seeded)
                install.seed("claude-code", CLAUDE_ORIGINAL)
            install.install(ACCEPTED)
            plan = _plan(install)
            assert plan["ok"] is True, (name, plan["blocker_codes"])
            assert {k: _items(plan)[k]["action"] for k in ACCEPTED} == dict.fromkeys(ACCEPTED, "remove"), name
            path = install.path(key)
            path.write_bytes(path.read_bytes() + b"\n")
            before, calls = install.snapshot(), install.claude_verbs()
            with pytest.raises(uninstall.UninstallError) as refusal:
                _apply(install, plan)
            assert refusal.value.code == "uninstall_changed_since_preview", name
            assert changed(before, install.snapshot()) == {} and path.is_file(), name
            assert install.claude_verbs() == calls == ["add"], name


def test_windows_f3_uninstall_with_consent_never_removes_the_file_of_an_unproven_entry(tmp_path, monkeypatch):
    """F3. POSIX: test_service_411::test_uninstall_with_consent_never_removes_the_file_of_an_unproven_entry (each
    JSON client of Windows). The proof of the entry is revoked in the journal that also attests the created file:
    ``uninstall --remove-existing <client>`` removes the entry by consent and plans no file removal;
    ``--apply`` leaves the file in place, without our entry."""
    install = Install(tmp_path, monkeypatch)
    _, result = install.install(JSON_CLIENTS)
    _tamper(install, result["stamp"], lambda r: r.update(revoked=True, revoked_by="test"))
    names = ",".join(JSON_CLIENTS)
    kept = install.uninstall("--clients", names)
    assert {key: (item["action"], item["ownership"]) for key, item in _items(kept.out).items()} == dict.fromkeys(
        JSON_CLIENTS, ("keep-unproven", "unproven"))
    preview = install.uninstall("--clients", names, "--remove-existing", names)
    assert preview.rc == 0, said(preview.out.get("blocker_codes"))
    for key in JSON_CLIENTS:
        item = _items(preview.out)[key]
        assert (item["action"], item["ownership"]) == ("remove", "consent") and "file_action" not in item, key
    done = install.uninstall("--apply", "--clients", names, "--remove-existing", names)
    assert done.rc == 0 and _statuses(done.out) == dict.fromkeys(JSON_CLIENTS, "removed"), said(_statuses(done.out))
    assert not [item for item in done.out["clients"] if "file" in item or "file_moved_to" in item]
    for key in JSON_CLIENTS:
        assert install.path(key).is_file() and _servers(install, key) == {}, key


def test_windows_f3_uninstall_keeps_entries_that_are_not_this_installation(tmp_path, monkeypatch):
    """F3. POSIX: test_setup_lifecycle_410_setup::test_uninstall_keeps_entries_that_are_not_this_installation (the
    four accepted clients; the launchd half is without object on Windows). After the install, each ``memory-os-ai``
    entry is replaced by a v3 server, or by the relay of ANOTHER installation (another interpreter, port and token):
    ``uninstall`` shows ``keep-foreign`` and ``--apply`` leaves every entry, runs no ``claude`` command."""
    for kind in ("legacy-v3", "other-installation"):
        install = Install(tmp_path / kind, monkeypatch, claude=True)
        install.install(ACCEPTED)
        other_port = 9999 if install.settings.port != 9999 else 9998
        foreign = LEGACY if kind == "legacy-v3" else {
            "command": OTHER_PYTHON, "args": ["-m", "memory_os_v4.ops.relay"],
            "env": {"MEMORY_V4_TOKEN_FILE": str(install.tmp / "other" / "http.token"),
                    "MEMORY_V4_URL": f"http://127.0.0.1:{other_port}/mcp/"}}
        for key in ACCEPTED:
            install.set_entry(key, foreign)
        names = ",".join(ACCEPTED)
        preview = install.uninstall("--clients", names)
        assert preview.rc == 0, said((kind, preview.out.get("blocker_codes")))
        assert {key: item["action"] for key, item in _items(preview.out).items()} == dict.fromkeys(
            ACCEPTED, "keep-foreign"), kind
        before = install.client_snapshot()
        done = install.uninstall("--apply", "--clients", names)
        assert done.rc == 0 and _statuses(done.out) == dict.fromkeys(ACCEPTED, "kept-foreign"), said((
            kind, _statuses(done.out)))
        assert changed(before, install.client_snapshot()) == {}, kind
        assert {key: install.entry(key) for key in ACCEPTED} == dict.fromkeys(ACCEPTED, ("ok", foreign)), kind
        assert install.claude_verbs() == ["add"], kind


def _unproven(install, key, case) -> dict:
    """A relay entry to OUR destination that no journal proves: the exact entry copied by hand, behind a wrapper, or
    with one more argument."""
    entry = install.desired(key)
    if case == "env-wrapper":
        return {**entry, **WRAPPER}
    if case == "extra-argument":
        return {**entry, "args": [*entry["args"], "--debug"]}
    return entry


def test_windows_f3_uninstall_removes_only_what_our_journal_proves(tmp_path, monkeypatch):
    """F3. POSIX: test_setup_lifecycle_410_setup::test_uninstall_removes_only_what_our_journal_proves (the three
    cases; each JSON client proven in turn, the three other accepted clients unproven; the launchd half is without
    object on Windows). Same destination, relay-looking, but not written by us: ``uninstall`` shows
    ``keep-unproven``, ``--apply`` removes the proven entry only, keeps the others byte for byte, runs no ``claude``
    command and reports them as still depending on the service."""
    for case in ("hand-written-copy", "env-wrapper", "extra-argument"):
        for proven in JSON_CLIENTS:
            install = Install(tmp_path / f"{case}-{proven}", monkeypatch, claude=True)
            install.install((proven,))
            others = [key for key in ACCEPTED if key != proven]
            entries = {key: _unproven(install, key, case) for key in others}
            for key, entry in entries.items():
                install.set_entry(key, entry)
            names = ",".join(ACCEPTED)
            preview = install.uninstall("--clients", names)
            assert preview.rc == 0, said((case, proven, preview.out.get("blocker_codes")))
            found = {key: (item["action"], item["ownership"]) for key, item in _items(preview.out).items()}
            assert found == {proven: ("remove", "journal"), **dict.fromkeys(others, ("keep-unproven", "unproven"))}, (
                case, proven, found)
            kept = {key: install.path(key).read_bytes() for key in others}
            done = install.uninstall("--apply", "--clients", names)
            assert done.rc == 0 and _statuses(done.out) == {
                proven: "removed", **dict.fromkeys(others, "kept-unproven")}, said((case, proven, _statuses(done.out)))
            assert {key: install.path(key).read_bytes() for key in others} == kept, (case, proven)
            assert {key: install.entry(key) for key in others} == {key: ("ok", entries[key]) for key in others}
            assert install.entry(proven)[1] is None and install.claude_verbs() == [], (case, proven)
            assert done.out["service"]["remaining_clients"] == sorted(others), (case, proven)


def test_windows_f3_uninstall_removes_an_unproven_entry_only_with_named_consent(tmp_path, monkeypatch):
    """F3. POSIX: test_setup_lifecycle_410_setup::test_uninstall_removes_an_unproven_entry_only_with_named_consent
    (each accepted client unproven in turn). A hand-made copy of our entry: a consent naming a client outside the
    selection is refused (``client_consent_unselected``, nothing changed); ``uninstall --remove-existing <client>
    --apply`` removes that entry (Claude Code: one ``claude mcp remove``), the file written by hand stays."""
    for key in ACCEPTED:
        proven = next(other for other in JSON_CLIENTS if other != key)
        install = Install(tmp_path / key, monkeypatch, claude=True)
        install.install((proven,))
        install.set_entry(key, install.desired(key))
        before = install.snapshot()
        refused = install.uninstall("--apply", "--clients", proven, "--remove-existing", key)
        assert refused.rc == 1 and refused.out["code"] == "client_consent_unselected", said(
            (key, refused.out.get("code")))
        assert changed(before, install.snapshot()) == {}, key
        names = f"{proven},{key}"
        preview = install.uninstall("--clients", names, "--remove-existing", key)
        found = {name: (item["action"], item["ownership"]) for name, item in _items(preview.out).items()}
        assert found == {proven: ("remove", "journal"), key: ("remove", "consent")}, (key, found)
        assert "file_action" not in _items(preview.out)[key], key
        done = install.uninstall("--apply", "--clients", names, "--remove-existing", key)
        assert done.rc == 0 and _statuses(done.out) == {proven: "removed", key: "removed"}, said(
            (key, _statuses(done.out)))
        assert _items(done.out)[key]["ownership"] == "consent" and "file" not in _items(done.out)[key], key
        assert install.entry(key) == ("ok", None) and install.path(key).is_file(), key
        assert install.claude_verbs() == (["remove"] if key == "claude-code" else []), key


def test_windows_f3_uninstall_never_writes_through_a_link_in_place_of_a_client_file(tmp_path, monkeypatch):
    """F3. POSIX:
    test_setup_lifecycle_410_setup::test_a_client_config_behind_a_symbolic_link_is_kept_and_keeps_the_service (each
    JSON client of Windows; the file as a symbolic link, with a second hard link, behind a linked directory and,
    on NTFS, behind a junction; the launchd half is without object). ``uninstall --apply`` over the whole registry:
    that client is ``kept-unsafe-path`` and counted as possibly depending on the service, the other client is
    removed, and not one byte is written through the link."""
    kinds = ["symlink", "hardlink", "parent-symlink"] + (["parent-junction"] if WINDOWS else [])
    for kind in kinds:
        for index, linked in enumerate(JSON_CLIENTS):
            other = JSON_CLIENTS[(index + 1) % len(JSON_CLIENTS)]
            install = Install(tmp_path / f"{kind}-{linked}", monkeypatch)
            install.seed(linked)
            install.install((linked, other))
            path = install.path(linked)
            content = path.read_bytes()
            if kind == "symlink":
                real = path.with_name("config.real.json")
                os.rename(path, real)
                os.symlink(real, path)
            elif kind == "hardlink":
                real = path.with_name("config.alias.json")
                os.link(path, real)
            else:
                real = path.parent.with_name(path.parent.name + ".real") / path.name
                os.rename(path.parent, real.parent)
                if kind == "parent-symlink":
                    os.symlink(real.parent, path.parent, target_is_directory=True)
                else:
                    import _winapi
                    _winapi.CreateJunction(str(real.parent), str(path.parent))
            done = install.uninstall("--apply")
            assert done.rc == 0 and done.out["ok"] is True, said((kind, linked, done.out.get("code")))
            statuses = _statuses(done.out)
            assert (statuses[linked], statuses[other]) == ("kept-unsafe-path", "removed"), (kind, linked, statuses)
            remaining = done.out["service"]["remaining_dependencies"]       # Windows: the accepted clients only
            assert {key: remaining[key] for key in remaining if key in ACCEPTED} == {linked: "indeterminate"}, (
                kind, linked, remaining)
            assert real.read_bytes() == content and b"memory-os-ai" in content, (kind, linked)
            if kind == "symlink":
                assert path.is_symlink() and os.path.samefile(path, real), (kind, linked)
            elif kind == "hardlink":
                assert os.lstat(path).st_nlink == 2 and os.path.samefile(path, real), (kind, linked)
            else:
                assert _winfs.is_link(path.parent) and os.listdir(real.parent) == [path.name], (kind, linked)
            assert not any(record.get("revoked") for record in _records(install, linked)), (kind, linked)


def test_windows_f3_an_entry_changed_during_its_own_revocation_is_never_removed(tmp_path, monkeypatch):
    """F3. POSIX:
    test_setup_lifecycle_410_setup::test_uninstall_never_removes_an_entry_that_changed_during_its_own_revocation,
    ::test_undo_never_removes_an_entry_that_changed_during_its_own_revocation,
    ::test_claude_code_entry_changed_during_its_revocation_is_not_removed_through_the_cli (the four accepted
    clients; a file the install created and a file that existed; the launchd half is without object). The functions
    ``uninstall --apply`` and ``quickstart --undo`` call, with a third party replacing the entry right after OUR
    revocation of its proof is written: the entry is neither removed nor overwritten, the file is not moved, no
    ``claude`` command is run, and the result is partial."""
    for route in ("uninstall", "undo"):
        for existed in (False, True):
            for key in ACCEPTED:
                name = f"{route}-{'existed' if existed else 'created'}-{key}"
                install = Install(tmp_path / name, monkeypatch, claude=True)
                if existed:
                    install.seed(key, CLAUDE_ORIGINAL if key == "claude-code" else None)
                _, result = install.install((key,))
                plan = _plan(install, (key,))
                assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("remove", "journal"), name
                assert ("file_action" in plan["clients"][0]) is (not existed and key != "claude-code"), name
                calls = install.claude_verbs()
                with monkeypatch.context() as patch:
                    seen = _after_revocation(patch, lambda: install.set_entry(key, FOREIGN_ENTRY))
                    if route == "uninstall":
                        out = _apply(install, plan)
                    else:
                        out = qs.undo(result["stamp"], home=install.home)
                assert seen, "the third party must write during the revocation of this very client: " + name
                assert install.entry(key) == ("ok", FOREIGN_ENTRY) and install.path(key).is_file(), name
                assert install.claude_verbs() == calls, name
                if route == "uninstall":
                    item, = out["clients"]
                    assert item["status"] == "conflict-file-changed-since-preview", said((name, item["status"]))
                    assert item["revoked_journals"] == 1 and "file" not in item, name
                    assert out["ok"] is False and out["partial"] is True and out["code"] == "uninstall_partial", name
                else:
                    assert out["results"] == [{"client": key, "undo": "refused-entry-changed-since-apply"}], (
                        name, out["results"])
                    assert out["ok"] is False and out["code"] == "undo_partial", name
                assert all(record.get("revoked") is True for record in _records(install, key)), name


def test_windows_f3_uninstall_never_overwrites_an_entry_written_while_its_removal_is_prepared(tmp_path, monkeypatch):
    """F3 / F9. POSIX: test_setup_lifecycle_410_setup::
    test_uninstall_never_overwrites_an_entry_written_while_the_temporary_file_is_prepared (each JSON client of
    Windows; the launchd half is without object). The function ``uninstall --apply`` calls, with a third party
    rewriting our entry while the private temporary file of the removal is prepared: the last look refuses, the
    third party's entry stays, the result is partial and no temporary file is left."""
    for key in JSON_CLIENTS:
        install = Install(tmp_path / key, monkeypatch)
        install.seed(key)
        install.install((key,))
        plan = _plan(install, (key,))
        assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("remove", "journal"), key
        path = install.path(key)
        with monkeypatch.context() as patch:
            seen = _during_preparation(patch, path, lambda: install.set_entry(key, FOREIGN_ENTRY))
            out = _apply(install, plan)
        assert seen, "the third party must write during the preparation of this very write: " + key
        item, = out["clients"]
        assert item["status"] == "conflict-file-changed-since-preview", said((key, item["status"]))
        assert out["ok"] is False and out["partial"] is True and out["code"] == "uninstall_partial", key
        assert install.entry(key) == ("ok", FOREIGN_ENTRY) and _no_temporary_left(path), key
        assert _servers(install, key)["other"] == {"command": "x", "args": ["--flag"]}, key


# ------------------------------------------------------------------------------------------------------- F4
def _private_journal(root: Path, stamp: str, document: dict) -> Path:
    """Another trusted journal of the installation (private directory, private single-link file), made by hand."""
    directory = root / stamp
    _winfs.mkdir_private(directory)
    journal = directory / "journal.json"
    fd = _winfs.open(journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(json.dumps(document).encode("utf-8"))
    assert qs.journal_trusted(directory)
    return journal


def _twin(install, stamp, new_stamp) -> Path:
    """A second journal proving the same entries: the document of ``stamp`` under another stamp."""
    return _private_journal(install.journal_root, new_stamp, {**install.journal(stamp), "stamp": new_stamp})


def test_windows_f4_a_removal_consumes_the_proof_a_file_or_entry_back_by_hand_is_not_ours(tmp_path, monkeypatch):
    """F4. POSIX: test_service_411::test_a_file_recreated_by_hand_after_the_rollback_is_not_ours,
    test_setup_recovery_410_setup::test_rollback_does_not_remove_an_entry_whose_proof_was_already_consumed,
    test_setup_lifecycle_410_setup::test_undo_revokes_the_proof_too (the four accepted clients).
    ``quickstart --undo`` revokes every record it used. Then the same bytes put back by hand (a file the install had
    created), or the same entry written back by hand (a file that existed; Claude Code): a second
    ``quickstart --undo`` is refused (``refused-proof-revoked``), ``uninstall`` shows ``keep-unproven`` without any
    file removal and ``--apply`` leaves every byte, with no ``claude`` command."""
    for existed in (False, True):
        name = "existed" if existed else "created"
        install = Install(tmp_path / name, monkeypatch, claude=True)
        if existed:
            for key in JSON_CLIENTS:
                install.seed(key)
            install.seed("claude-code", CLAUDE_ORIGINAL)
        _, result = install.install(ACCEPTED)
        written = {key: install.path(key).read_bytes() for key in ACCEPTED}
        entries = {key: install.entry(key) for key in ACCEPTED}
        first = install.undo(result["stamp"])
        assert first.rc == 0 and _results(first.out) == dict.fromkeys(ACCEPTED, "restored"), said((
            name, first.out["results"]))
        for key in ACCEPTED:
            records = _records(install, key)
            assert records and all(record.get("revoked") is True and record.get("revoked_by") == result["stamp"]
                                   for record in records), (name, key)
        for key in ACCEPTED:
            if existed or key == "claude-code":
                install.set_entry(key, entries[key][1])        # the entry our journal once proved, by hand
            else:
                assert not os.path.lexists(install.path(key)), (name, key)
                install.path(key).parent.mkdir(parents=True, exist_ok=True)
                install.path(key).write_bytes(written[key])       # the same bytes, back by hand
        assert {key: install.entry(key) for key in ACCEPTED} == entries, name
        by_hand = {key: install.path(key).read_bytes() for key in ACCEPTED}
        calls = install.claude_verbs()
        again = install.undo(result["stamp"])
        assert again.rc == 1 and again.out["ok"] is False, name
        assert _results(again.out) == dict.fromkeys(ACCEPTED, "refused-proof-revoked"), said(
            (name, again.out["results"]))
        names = ",".join(ACCEPTED)
        preview = install.uninstall("--clients", names)
        assert preview.rc == 0, said((name, preview.out.get("blocker_codes")))
        for key in ACCEPTED:
            item = _items(preview.out)[key]
            assert (item["action"], item["ownership"]) == ("keep-unproven", "unproven"), (name, key)
            assert "file_action" not in item, (name, key)
        done = install.uninstall("--apply", "--clients", names)
        assert done.rc == 0 and _statuses(done.out) == dict.fromkeys(ACCEPTED, "kept-unproven"), said((
            name, _statuses(done.out)))
        assert {key: install.path(key).read_bytes() for key in ACCEPTED} == by_hand, name
        assert install.claude_verbs() == calls, name


def test_windows_f4_uninstall_revokes_the_proof_so_a_hand_made_copy_is_not_removed_later(tmp_path, monkeypatch):
    """F4. POSIX:
    test_setup_lifecycle_410_setup::test_uninstall_revokes_the_proof_so_a_hand_made_copy_is_not_removed_later,
    ::test_revoked_proof_no_longer_lets_quickstart_replace_the_entry (each accepted client in turn, beside another
    one; the launchd half is without object). ``uninstall --apply --clients A`` removes A and revokes, durably and
    under its own stamp, the records of A only. The very entry written back by hand is then ``keep-unproven`` for
    ``uninstall`` (and stays through ``--apply``), and ``refuse-existing-relay-unproven`` for the preview of
    ``quickstart`` from another interpreter, which replaced it without asking while the proof stood."""
    for key in ACCEPTED:
        beside = next(other for other in JSON_CLIENTS if other != key)
        install = Install(tmp_path / key, monkeypatch, claude=True)
        install.install((key, beside), python=OLD_PYTHON)
        entry = install.entry(key)[1]
        proven, = install.preview((key,))["clients"]
        assert (proven["action"], proven["ownership"]) == ("replace", "journal"), key      # while the proof stands
        first = install.uninstall("--apply", "--clients", key)
        assert first.rc == 0 and _statuses(first.out) == {key: "removed"}, said((key, _statuses(first.out)))
        assert first.out["service"]["remaining_clients"] == [beside], key
        records = _records(install, key)
        assert records and all(record.get("revoked") is True and record.get("revoked_by") == first.out["stamp"]
                               for record in records), key
        assert all("revoked" not in record for record in _records(install, beside)), key
        own = Path(first.out["journal"])                       # the uninstall's own journal, and the rewritten ones
        assert own.parent.name == first.out["stamp"] and private(own) and private(own.parent, directory=True), key
        rewritten = [directory for directory in install.journal_root.iterdir()]
        assert rewritten and all(qs.journal_trusted(directory) and private(directory / "journal.json")
                                 and _no_temporary_left(directory / "journal.json") for directory in rewritten), key

        install.set_entry(key, entry)                      # the entry our journal once proved, by hand
        calls = install.claude_verbs()
        preview = install.uninstall("--clients", key)
        item, = preview.out["clients"]
        assert (item["action"], item["ownership"]) == ("keep-unproven", "unproven"), key
        assert preview.out["service"]["remaining_clients"] == sorted([key, beside]), key
        second = install.uninstall("--apply", "--clients", key)
        assert second.rc == 0 and _statuses(second.out) == {key: "kept-unproven"}, said((key, _statuses(second.out)))
        assert install.entry(key) == ("ok", entry) and install.claude_verbs() == calls, key
        item, = install.preview((key,))["clients"]
        assert (item["action"], item["ownership"]) == ("refuse-existing-relay-unproven", "unproven"), key


def test_windows_f4_the_proof_is_revoked_before_the_entry_is_removed(tmp_path, monkeypatch):
    """F4. POSIX: test_setup_lifecycle_410_setup::test_the_proof_is_revoked_before_the_entry_is_removed (the four
    accepted clients). Fail-safe order. Claude Code, by the command and a real ``claude.cmd`` whose ``mcp remove``
    fails: ``uninstall --apply`` is partial (``failed-entry-kept-unproven``), the proof is already revoked, the entry
    is still there and is ``keep-unproven`` from then on. JSON clients, by the function the command calls: the
    revocation is written before the removal (a write of the client file that fails; the move of a file the install
    created)."""
    install = Install(tmp_path / "claude-code", monkeypatch, claude=True)
    install.install(("claude-code",))
    content = install.path("claude-code").read_bytes()
    with install.claude_environment(FAIL="remove"):
        done = install.uninstall("--apply", "--clients", "claude-code")
    assert done.rc == 1 and done.out["ok"] is False and done.out["partial"] is True, said(done.out.get("code"))
    assert _statuses(done.out) == {"claude-code": "failed-entry-kept-unproven"}, said(_statuses(done.out))
    assert done.out["clients"][0]["revoked_journals"] == 1 and install.claude_verbs() == ["add", "remove"]
    assert all(record.get("revoked") is True for record in _records(install, "claude-code"))
    assert install.path("claude-code").read_bytes() == content
    preview = install.uninstall("--clients", "claude-code")
    assert preview.out["clients"][0]["action"] == "keep-unproven"

    for key in JSON_CLIENTS:
        for existed in (True, False):
            name = f"{key}-{'existed' if existed else 'created'}"
            install = Install(tmp_path / name, monkeypatch)
            if existed:
                install.seed(key)
            install.install((key,))
            plan = _plan(install, (key,))
            assert ("file_action" in plan["clients"][0]) is (not existed), name
            target, order = install.path(key), []
            real_write, real_move = qs._atomic_write, qs._move_plist

            def write(path, text, **expectation):
                if Path(path).name == "journal.json" and '"revoked": true' in text:
                    order.append("revoke")
                if Path(path) == target:
                    order.append("remove")
                    raise OSError("disk full")
                return real_write(path, text, **expectation)

            def move(path, *args, **kwargs):
                if Path(path) == target:
                    order.append("move")
                return real_move(path, *args, **kwargs)
            with monkeypatch.context() as patch:
                patch.setattr(qs, "_atomic_write", write)
                patch.setattr(qs, "_move_plist", move)
                out = _apply(install, plan)
            if existed:
                assert order == ["revoke", "remove"], (name, order)
                assert out["ok"] is False and out["partial"] is True, name
                assert _statuses(out) == {key: "failed-entry-kept-unproven"}, (name, _statuses(out))
                assert clients.classify(install.entry(key)[1]) == "relay", name
                assert _plan(install, (key,))["clients"][0]["action"] == "keep-unproven", name
            else:
                assert order == ["revoke", "move"], (name, order)
                assert out["ok"] is True and _statuses(out) == {key: "removed"}, (name, _statuses(out))
                assert not os.path.lexists(target), name
            assert all(record.get("revoked") is True for record in _records(install, key)), name


def test_windows_f4_every_matching_journal_is_revoked_and_nothing_else_is_touched(tmp_path, monkeypatch):
    """F4. POSIX: test_setup_lifecycle_410_setup::test_every_matching_journal_is_revoked_and_nothing_else_is_touched
    (each accepted client in turn, beside another one). Three trusted journals prove the same entry (ours, a twin, a
    4.0.9-format one), a fourth one holds another entry: ``uninstall --apply --clients A`` revokes the records of A
    in the three, under its stamp, and leaves them private single-link files in private directories; the fourth
    journal keeps its bytes, the records of the other client are untouched, and the entry written back by hand is
    ``keep-unproven``."""
    for key in ACCEPTED:
        beside = next(other for other in JSON_CLIENTS if other != key)
        install = Install(tmp_path / key, monkeypatch, claude=True)
        _, result = install.install((key, beside))
        entry = install.entry(key)[1]
        ours = install.journal_root / result["stamp"] / "journal.json"
        twin = _twin(install, result["stamp"], "20261101-101010-" + "b" * 32)

        def legacy(stamp, applied):
            return _private_journal(install.journal_root, stamp, {"version": 1, "stamp": stamp, "records": [{
                "client": key, "path": str(install.path(key)), "action": "create", "status": "applied",
                "previous_entry": None, "applied_entry": applied, "method": "json-merge"}]})
        old_format = legacy("20261001-120000-" + "a" * 32, entry)
        unrelated = legacy("20260901-120000-" + "c" * 32, {**entry, "command": OTHER_PYTHON})
        unrelated_bytes = unrelated.read_bytes()
        beside_before = [record for record in install.journal(result["stamp"])["records"]
                         if record["client"] == beside]

        done = install.uninstall("--apply", "--clients", key)
        assert done.rc == 0 and _statuses(done.out) == {key: "removed"}, said((key, _statuses(done.out)))
        for journal in (ours, twin, old_format):
            records = [r for r in json.loads(journal.read_bytes())["records"] if r["client"] == key]
            assert records and all(r.get("revoked") is True and r.get("revoked_by") == done.out["stamp"]
                                   for r in records), (key, journal.parent.name)
            assert private(journal) and private(journal.parent, directory=True), (key, journal.parent.name)
            assert os.lstat(journal).st_nlink == 1 and qs.journal_trusted(journal.parent), (key, journal.parent.name)
            assert _no_temporary_left(journal), (key, journal.parent.name)
        assert unrelated.read_bytes() == unrelated_bytes, key      # another digest: not a proof of this entry
        assert [record for record in install.journal(result["stamp"])["records"]
                if record["client"] == beside] == beside_before, key
        assert done.out["clients"][0]["revoked_journals"] == 3, key
        install.set_entry(key, entry)
        preview = install.uninstall("--clients", key)
        assert preview.out["clients"][0]["action"] == "keep-unproven", key


def test_windows_f4_a_failed_revocation_leaves_the_client_untouched_and_the_result_partial(tmp_path, monkeypatch):
    """F4. POSIX:
    test_setup_lifecycle_410_setup::test_a_failed_revocation_leaves_the_client_untouched_and_the_result_partial
    (each accepted client in turn, beside another one; the launchd half is without object). The function
    ``uninstall --apply`` calls, with the journal refusing the write of this client's revocation: that client's file
    keeps every byte (no ``claude`` command), the other client is removed, the result is partial, the proof is
    intact and a later ``uninstall`` still plans the removal by the journal."""
    for key in ACCEPTED:
        beside = next(other for other in JSON_CLIENTS if other != key)
        install = Install(tmp_path / key, monkeypatch, claude=True)
        install.seed(beside)
        install.install((key, beside))
        plan = _plan(install, (key, beside))
        config, calls = install.path(key).read_bytes(), install.claude_verbs()
        real = qs._atomic_write

        def failing(path, text, **expectation):
            if Path(path).name == "journal.json" and any(
                    record["client"] == key and record.get("revoked") for record in json.loads(text)["records"]):
                raise OSError("read-only file system")
            return real(path, text, **expectation)
        with monkeypatch.context() as patch:
            patch.setattr(qs, "_atomic_write", failing)
            out = _apply(install, plan)
        assert _statuses(out) == {key: "revocation-failed-entry-untouched", beside: "removed"}, (key, _statuses(out))
        assert install.path(key).read_bytes() == config and install.claude_verbs() == calls, key
        assert out["ok"] is False and out["partial"] is True and out["code"] == "uninstall_partial", key
        assert _items(out)[key]["revoked_journals"] == 0, key
        records = _records(install, key)
        assert records and not any(record.get("revoked") for record in records), key        # the proof is intact
        again = install.uninstall("--clients", key)
        item, = again.out["clients"]
        assert (item["action"], item["ownership"]) == ("remove", "journal"), key


def test_windows_f4_a_revocation_failing_on_the_second_journal_keeps_the_first_and_resumes(tmp_path, monkeypatch):
    """F4. POSIX:
    test_setup_lifecycle_410_setup::test_a_revocation_failing_on_the_second_journal_keeps_the_first_and_resumes
    (each accepted client; the launchd half is without object). Two journals prove the entry and the write of the
    SECOND revocation fails (the function ``uninstall --apply`` calls): the client file is untouched, the first
    revocation is kept, the result is partial. Then the real ``uninstall --apply`` finishes the work from the journal
    that still proves the entry."""
    for key in ACCEPTED:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        _, result = install.install((key,))
        _twin(install, result["stamp"], "20261101-101010-" + "b" * 32)
        plan = _plan(install, (key,))
        assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("remove", "journal"), key
        config, calls = install.path(key).read_bytes(), install.claude_verbs()
        real, revocations = qs._atomic_write, []

        def failing(path, text, **expectation):
            if Path(path).name == "journal.json" and '"revoked": true' in text:
                revocations.append(str(path))
                if len(revocations) == 2:
                    raise OSError("read-only file system")
            return real(path, text, **expectation)
        with monkeypatch.context() as patch:
            patch.setattr(qs, "_atomic_write", failing)
            partial = _apply(install, plan)
        item, = partial["clients"]
        assert item["status"] == "revocation-failed-entry-untouched" and item["revoked_journals"] == 1, said(
            (key, item))
        assert install.path(key).read_bytes() == config and install.claude_verbs() == calls, key
        assert partial["ok"] is False and partial["partial"] is True and partial["code"] == "uninstall_partial", key
        assert sorted(bool(record.get("revoked")) for record in _records(install, key)) == [False, True], key
        assert len(revocations) == 2 and revocations[0] != revocations[1], key

        again = install.uninstall("--clients", key)             # resumption, once the journal can be written again
        assert (again.out["clients"][0]["action"], again.out["clients"][0]["ownership"]) == ("remove", "journal"), key
        done = install.uninstall("--apply", "--clients", key)
        assert done.rc == 0 and done.out["ok"] is True, said((key, done.out.get("code")))
        assert done.out["clients"][0]["status"] == "removed" and done.out["clients"][0]["revoked_journals"] == 1, key
        assert all(record.get("revoked") is True for record in _records(install, key)), key
        assert install.entry(key)[1] is None, key


def test_windows_f4_a_replace_consumes_the_proof_of_the_entry_it_replaces(tmp_path, monkeypatch):
    """F4. POSIX: test_setup_lifecycle_410_setup::test_a_replace_consumes_the_proof_of_the_entry_it_replaces,
    test_setup_clients_410_setup::test_after_a_replace_and_its_undo_a_new_replace_needs_named_consent (the four
    accepted clients). E1 (an earlier run of ours) replaced by E2 with the proof of the journal: the replace revokes
    the proof of E1. After ``uninstall --apply`` of E2, E1 written back by hand is ``keep-unproven`` and
    ``refuse-existing-relay-unproven``; after ``quickstart --undo`` of E2, which puts E1 back from the private
    backup, a new replace needs the client's named consent. Every record ends revoked."""
    for route in ("uninstall", "undo"):
        for key in ACCEPTED:
            name = f"{route}-{key}"
            install = Install(tmp_path / name, monkeypatch, claude=True)
            install.install((key,), python=OLD_PYTHON)
            first = install.entry(key)[1]                                                  # E1
            plan, replaced = install.install((key,))                                         # E2
            assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("replace", "journal"), name
            assert replaced["records"][0]["status"] == "applied", name
            assert replaced["records"][0]["revoked_journals"] == 1, name
            second = install.entry(key)[1]
            assert second != first and clients.classify(second) == "relay", name
            if route == "uninstall":
                done = install.uninstall("--apply", "--clients", key)
                item, = done.out["clients"]
                assert done.rc == 0 and (item["status"], item["ownership"]) == ("removed", "journal"), said(
                    (name, item))
                install.set_entry(key, first)                                                # E1 again, by hand
                preview = install.uninstall("--clients", key)
                item, = preview.out["clients"]
                assert (item["action"], item["ownership"]) == ("keep-unproven", "unproven"), name
            else:
                done = install.undo(replaced["stamp"])
                assert done.rc == 0 and done.out["results"] == [{"client": key, "undo": "restored"}], said((
                    name, done.out["results"]))
                assert install.entry(key) == ("ok", first), name                             # E1 is back
            item, = install.preview((key,))["clients"]
            assert (item["action"], item["ownership"]) == ("refuse-existing-relay-unproven", "unproven"), name
            assert install.preview((key,), replace_existing=(key,))["clients"][0]["action"] == "replace", name
            records = _records(install, key)
            assert len(records) == 2 and all(record.get("revoked") is True for record in records), name


def test_windows_f4_a_replace_never_overwrites_an_entry_written_during_its_own_revocation(tmp_path, monkeypatch):
    """F4. POSIX:
    test_setup_clients_410_setup::test_a_replace_never_overwrites_an_entry_written_during_its_own_revocation (the
    four accepted clients). E1 proven, the preview says ``replace``; the function ``quickstart --apply`` calls
    revokes the proof of E1 first, and a third party writes its entry right after that revocation: its entry stays,
    the client is a conflict, and not one ``claude`` command is run."""
    for key in ACCEPTED:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        install.install((key,), python=OLD_PYTHON)                                         # E1, proven
        plan = install.preview((key,))
        assert (plan["clients"][0]["action"], plan["clients"][0]["ownership"]) == ("replace", "journal"), key
        calls = install.claude_verbs()
        with monkeypatch.context() as patch:
            seen = _after_revocation(patch, lambda: install.set_entry(key, FOREIGN_ENTRY))
            result = qs.apply_clients(plan, home=install.home, python=install.python, env=install.env,
                                      journal_root=install.journal_root)
        assert seen, "the other writer must act during the revocation of this very replace: " + key
        assert install.entry(key) == ("ok", FOREIGN_ENTRY), key                    # neither removed nor overwritten
        record, = result["records"]
        assert record["status"] == "conflict-file-changed-since-preview", said((key, record["status"]))
        assert record["revoked_journals"] == 1 and install.claude_verbs() == calls, key


def test_windows_f4_a_journal_changed_while_its_revocation_is_prepared_is_not_overwritten(tmp_path, monkeypatch):
    """F4 / F9. POSIX:
    test_setup_clients_410_setup::test_a_journal_changed_while_its_revocation_is_prepared_is_not_overwritten (the
    four accepted clients). The function ``quickstart --undo`` calls, with another run of the tool touching the
    journal while the private temporary file of its revocation is prepared: the journal is not overwritten, no
    record is revoked, the entry is left untouched (no ``claude`` command) and no temporary file is left."""
    for key in ACCEPTED:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        _, result = install.install((key,))
        journal = install.journal_root / result["stamp"] / "journal.json"
        original, entry, calls = journal.read_bytes(), install.entry(key), install.claude_verbs()
        content = install.path(key).read_bytes()

        def touch():
            with open(journal, "ab") as stream:         # same file, same private DACL, one more byte
                stream.write(b"\n")
        with monkeypatch.context() as patch:
            seen = _during_preparation(patch, journal, touch)
            out = qs.undo(result["stamp"], home=install.home)
        assert seen and Path(seen[0]).parent == journal.parent, key
        assert out["results"] == [{"client": key, "undo": "revocation-failed-entry-untouched"}], (key, out["results"])
        assert out["ok"] is False and install.entry(key) == entry and install.path(key).read_bytes() == content, key
        assert journal.read_bytes() == original + b"\n" and _no_temporary_left(journal), key
        assert not any(record.get("revoked") for record in _records(install, key)), key
        assert install.claude_verbs() == calls, key


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
