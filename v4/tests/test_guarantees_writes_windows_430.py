"""4.3.0, W7-P1b: native Windows proofs of the write guarantees (P1 audit, families F8, F9, F10, F11).

Every ``test_windows_*`` runs on a real Windows host only: the P1 gate of ``windows-cell.yml`` (from the sources,
with the whole suite: exact inventory, listed skips only; no step of ``windows-dev.yml`` runs this module): the
accepted Windows clients (D14) under a
test ``%USERPROFILE%``, the product reached by its command (``memory-os-admin quickstart [--undo STAMP]``,
``memory-os-admin uninstall [--apply]``, a child process) and, where a third party must write at an exact moment, by
the function that command calls (the client part of ``quickstart --apply``: ``quickstart.preview`` then
``apply_clients``). Each docstring names the POSIX test functions whose guarantee it proves on Windows
(``revues/W7P1b_mesures.md`` holds the whole table).

- F8: an existing entry is replaced only with the named consent of ITS client, or when a trusted journal proves that
  this installation wrote exactly that entry for that client.
- F9: a write never overwrites what a third party put meanwhile (an entry, a link, a junction, a second name, a
  directory, a masked JSON): no temporary file is left, no ``claude`` command is run over it.
- F10: an ambiguous file (null entry, duplicated keys) is refused without a write, on the way in and on the way out,
  and the proof stays.
- F11: only a private journal on a safe path is trusted (Windows: the private DACL of ``_winfs``, a single name, no
  symbolic link nor junction on the path).

The tests of the other system are not collected at all (removed at the end of this module), never skipped.

PYTEST_DONT_REWRITE (W7-P1b r3, Codex r1 point 4): pytest does not rewrite the assertions of this module, so a
failing assertion shows its explicit message only (names, codes, digests, booleans), never the values of its
expression (a raw output, a planted value). Planted values (none here) would be registered (``plant``); the
documents of the command come back cleaned (``Install.cli``: ``out``) and a message shows them through ``said`` only; the raw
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
    ACCEPTED, FOREIGN_ENTRY, JSON_CLIENTS, OLD_PYTHON, SERVER, WINDOWS, Install, changed, client, private, sha256,
)

LEGACY = {"command": "C:\\old\\python.exe", "args": ["-m", "memory_os_ai.server"]}
CLAUDE_ORIGINAL = json.dumps({"numStartups": 3, "mcpServers": {"other": {"command": "x"}}}, indent=2).encode("ascii")
# Another absolute interpreter of the strict relay form (an entry edited by hand after our write).
ANOTHER_PYTHON = "C:\\another venv\\Scripts\\python3.exe" if WINDOWS else "/another venv/bin/python3"
CONFLICT = "conflict-file-changed-since-preview"
UNPROVEN = ("refuse-existing-relay-unproven", "unproven")
JOURNALS = ".local/state/memory-os/quickstart"


def _item(plan, key) -> dict:
    return next(item for item in plan["clients"] if item["client"] == key)


def _fate(plan, keys=None) -> dict:
    return {item["client"]: (item["action"], item["ownership"]) for item in plan["clients"]
            if keys is None or item["client"] in keys}


def _shown(install, keys, *options) -> dict:
    """What ``memory-os-admin quickstart --profile lexical --clients ...`` (the preview, a child process, no write)
    shows for each client: (action, ownership)."""
    done = install.cli("quickstart", "--profile", "lexical", "--clients", ",".join(keys), *options)
    assert done.out is not None and "clients" in done.out, "the preview printed no plan"
    return {item["client"]: (item["action"], item["ownership"]) for item in done.out["clients"]}


def _status(result) -> dict:
    return {record["client"]: record["status"] for record in result["records"]}


def _no_temporary_left(path: Path) -> bool:
    return not [name for name in os.listdir(path.parent) if name.startswith("." + path.name + ".")]


def _revoked(install) -> list:
    """The clients of the records marked revoked, over every journal of the installation (each real file once)."""
    journals = {os.path.realpath(os.path.join(base, "journal.json"))
                for top in (install.home / ".local", install.home / ".local.real")
                for base, _, names in os.walk(top) if "journal.json" in names}
    return sorted(record["client"] for journal in journals
                  for record in json.loads(Path(journal).read_text(encoding="utf-8"))["records"]
                  if record.get("revoked"))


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


# The code of a third party that puts ``kind`` in place of a client file (``CLAUDE_JSON``: the name the fake
# ``claude`` of the harness gives to the path; the same code is run in process for the other clients).
SUBSTITUTE = r'''
import json, os
kind, tmp, table = {kind!r}, {tmp!r}, {table!r}
content = open(CLAUDE_JSON, "rb").read() if os.path.lexists(CLAUDE_JSON) else None
if kind in MASKED:
    open(CLAUDE_JSON, "w", encoding="utf-8").write(MASKED[kind].replace("mcpServers", table))
elif kind == "foreign-entry":
    document = json.loads(content) if content else {{}}
    document.setdefault(table, {{}})["memory-os-ai"] = FOREIGN
    open(CLAUDE_JSON, "w", encoding="utf-8").write(json.dumps(document, indent=2))
elif kind == "hardlink":
    os.link(CLAUDE_JSON, os.path.join(tmp, "second-name.json"))
else:
    if content is not None:
        os.unlink(CLAUDE_JSON)
    if kind == "dangling-symlink":
        os.symlink(os.path.join(tmp, "nowhere"), CLAUDE_JSON)
    elif kind == "symlink-to-a-valid-file":
        open(os.path.join(tmp, "valid.json"), "wb").write(b"{{}}\n" if content is None else content)
        os.symlink(os.path.join(tmp, "valid.json"), CLAUDE_JSON)
    elif kind == "junction":
        import _winapi
        os.mkdir(os.path.join(tmp, "junction-target"))
        _winapi.CreateJunction(os.path.join(tmp, "junction-target"), CLAUDE_JSON)
    else:
        os.mkdir(CLAUDE_JSON)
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


def _table(key) -> str:
    return qs._json_key(client(key))


def substitution(kind, tmp, key="claude-code") -> str:
    """The code of a third party that puts ``kind`` in place of the file of ``key`` (``foreign-entry``: its entry)."""
    return ("MASKED = " + repr(MASKED) + "\nFOREIGN = " + repr(FOREIGN_ENTRY) + "\n"
            + SUBSTITUTE.format(kind=kind, tmp=str(tmp), table=_table(key)))


def _third_party_now(install, key, kind) -> None:
    """The same third party, acting in this process at the moment a hook chose."""
    exec(compile(substitution(kind, install.tmp, key), "third-party", "exec"), {"CLAUDE_JSON": str(install.path(key))})


def object_kept(install, key, kind, *, twin=None) -> bool:
    """What the third party put in place of the file of ``key`` is still exactly there (``twin``: the bytes the
    file behind a link, or under the second name, must still hold; None: our name must not be in them)."""
    path, tmp = install.path(key), install.tmp
    info = os.lstat(path)

    def same(other: Path) -> bool:
        return SERVER not in other.read_text(encoding="utf-8") if twin is None else other.read_bytes() == twin
    if kind in MASKED:
        return path.read_text(encoding="utf-8") == MASKED[kind].replace("mcpServers", _table(key))
    if kind == "foreign-entry":
        return json.loads(path.read_bytes())[_table(key)][SERVER] == FOREIGN_ENTRY
    if kind == "hardlink":
        return info.st_nlink == 2 and os.path.samefile(path, tmp / "second-name.json") and same(path)
    if kind == "dangling-symlink":
        return path.is_symlink() and not os.path.lexists(tmp / "nowhere")
    if kind == "symlink-to-a-valid-file":
        return path.is_symlink() and same(tmp / "valid.json")
    if kind == "junction":
        return bool(getattr(info, "st_reparse_tag", 0)) and os.listdir(tmp / "junction-target") == []
    return path.is_dir() and not path.is_symlink() and os.listdir(path) == []


# ------------------------------------------------------------------------------------------------------- F8
def test_windows_f8_consent_for_one_client_does_not_extend_to_another(tmp_path, monkeypatch):
    """F8. POSIX: test_setup_clients_410_setup::test_consent_for_one_client_does_not_extend_to_another (each accepted
    client named in turn, the three others not).
    The four accepted clients hold an entry that is not ours (a v3 entry, or a foreign program); the client part of
    ``quickstart --replace-existing <one> --apply`` replaces the entry of the named client only: every other client
    is refused (the preview of the command, ``memory-os-admin quickstart --replace-existing <one>``, says so too),
    its file keeps every byte and no ``claude`` command is run for an unnamed Claude Code."""
    for named in ACCEPTED:
        install = Install(tmp_path / named, monkeypatch, claude=True)
        existing = {key: (LEGACY, FOREIGN_ENTRY)[index % 2] for index, key in enumerate(ACCEPTED)}
        for key in JSON_CLIENTS:
            install.seed(key)
        for key, entry in existing.items():
            install.set_entry(key, entry)
        before = {key: install.path(key).read_bytes() for key in ACCEPTED}
        refused = {key: "refuse-existing-" + clients.classify(existing[key]) for key in ACCEPTED if key != named}
        assert set(refused.values()) == {"refuse-existing-legacy-v3", "refuse-existing-other"}, named
        fate = {named: ("replace", "unproven"), **{key: (action, "unproven") for key, action in refused.items()}}
        assert _shown(install, ACCEPTED, "--replace-existing", named) == fate, named       # the command's preview
        plan, result = install.install(ACCEPTED, replace_existing=(named,))
        assert _fate(plan) == fate, named
        assert _status(result) == {named: "applied", **refused}, named
        assert install.entry(named) == ("ok", install.desired(named)), named
        for key in refused:
            assert install.path(key).read_bytes() == before[key] and install.entry(key) == ("ok", existing[key]), key
        assert install.claude_verbs() == (["remove", "add"] if named == "claude-code" else []), named


def test_windows_f8_the_same_entry_written_by_hand_has_no_proof_and_is_not_replaced(tmp_path, monkeypatch):
    """F8. POSIX: test_setup_clients_410_setup::test_the_same_entry_written_by_hand_has_no_proof_and_is_not_replaced
    (each accepted client; the strict Windows form, an absolute ``...\\Scripts\\python.exe``).
    Exactly the entry our tool would have written with another interpreter, put by hand, no journal: the preview
    calls it unproven and writes nothing; the client part of ``quickstart --apply`` refuses it, the files keep every
    byte, no ``claude`` command is run."""
    install = Install(tmp_path, monkeypatch, claude=True)
    by_hand = {key: qs.desired_entry(client(key), OLD_PYTHON, install.env) for key in ACCEPTED}
    for key, entry in by_hand.items():
        assert qs.relay_form(entry) is True and qs.entry_identity(entry) == qs.installation_identity(install.env)
        install.set_entry(key, entry)
    before = install.snapshot()
    plan = install.preview(ACCEPTED)
    assert _fate(plan) == dict.fromkeys(ACCEPTED, UNPROVEN)
    assert all(item["current_identity"] == item["installation_identity"] for item in plan["clients"])
    assert _shown(install, ACCEPTED) == dict.fromkeys(ACCEPTED, UNPROVEN)   # memory-os-admin quickstart (preview)
    assert changed(before, install.snapshot()) == {}                    # a preview writes nothing at all
    _, result = install.install(ACCEPTED)
    assert _status(result) == dict.fromkeys(ACCEPTED, UNPROVEN[0])
    assert changed(before, install.client_snapshot()) == {} and install.claude_verbs() == []
    assert {key: install.entry(key) for key in ACCEPTED} == {key: ("ok", entry) for key, entry in by_hand.items()}


def test_windows_f8_a_journal_proof_does_not_transfer_to_another_client(tmp_path, monkeypatch):
    """F8. POSIX: test_setup_clients_410_setup::test_a_journal_proof_does_not_transfer_to_another_client (each
    accepted client as the proven one, its entry copied into the three others).
    The entry a trusted journal proves for one client, copied as it is into the other clients: it is proven for its
    own client only. The client part of ``quickstart --apply`` replaces the proven one and refuses the copies, whose
    files keep every byte; ``memory-os-admin uninstall`` (preview) would remove the proven one only."""
    for source in ACCEPTED:
        install = Install(tmp_path / source, monkeypatch, claude=True)
        _, first = install.install((source,), python=OLD_PYTHON)
        assert _status(first) == {source: "applied"}, source
        entry = install.entry(source)[1]
        copies = [key for key in ACCEPTED if key != source]
        for key in copies:
            install.set_entry(key, dict(entry))
        before = {key: install.path(key).read_bytes() for key in copies}
        verbs = len(install.claude_verbs())
        plan, result = install.install(ACCEPTED)
        assert _fate(plan) == {source: ("replace", "journal"), **dict.fromkeys(copies, UNPROVEN)}, source
        assert _status(result) == {source: "applied", **dict.fromkeys(copies, UNPROVEN[0])}, source
        assert {key: install.path(key).read_bytes() for key in copies} == before, source
        assert install.claude_verbs()[verbs:] == (["remove", "add"] if source == "claude-code" else []), source
        preview = install.uninstall()
        assert preview.out is not None, source
        removal = {item["client"]: (item["action"], item["ownership"]) for item in preview.out["clients"]
                   if item["client"] in ACCEPTED}
        kept = dict.fromkeys(copies, ("keep-unproven", "unproven"))
        assert removal == {source: ("remove", "journal"), **kept}, source
        assert {key: install.path(key).read_bytes() for key in copies} == before, source


def test_windows_f8_an_entry_edited_after_our_write_is_no_longer_proven(tmp_path, monkeypatch):
    """F8. POSIX: test_setup_clients_410_setup::test_an_entry_edited_after_our_write_is_no_longer_proven (each
    accepted client).
    Our proven entry, then ONE edit by hand. Only the absolute interpreter changes (still the strict form, another
    ``...\\Scripts\\python3.exe``, same destination): the digest decides, the entry is unproven and is not replaced.
    The loose forms built around a Windows interpreter (a leading argument, one more variable, a relative
    interpreter) are not replaced either."""
    install = Install(tmp_path / "strict", monkeypatch, claude=True)
    _, first = install.install(ACCEPTED, python=OLD_PYTHON)
    assert _status(first) == dict.fromkeys(ACCEPTED, "applied")
    assert _fate(install.preview(ACCEPTED)) == dict.fromkeys(ACCEPTED, ("replace", "journal"))    # proven, as written
    edited = {}
    for key in ACCEPTED:
        edited[key] = {**install.entry(key)[1], "command": ANOTHER_PYTHON}
        assert qs.relay_form(edited[key]) is True, key
        assert qs.entry_identity(edited[key]) == qs.installation_identity(install.env), key
        install.set_entry(key, edited[key])
    before, verbs = install.client_snapshot(), len(install.claude_verbs())
    assert _shown(install, ACCEPTED) == dict.fromkeys(ACCEPTED, UNPROVEN)   # memory-os-admin quickstart (preview)
    plan, result = install.install(ACCEPTED)
    assert _fate(plan) == dict.fromkeys(ACCEPTED, UNPROVEN)
    assert _status(result) == dict.fromkeys(ACCEPTED, UNPROVEN[0])
    assert changed(before, install.client_snapshot()) == {} and install.claude_verbs()[verbs:] == []
    relative = "Scripts\\python.exe" if WINDOWS else "bin/python"
    loose = {"leading-argument": lambda e: {**e, "args": ["-u", *e["args"]]},
             "one-more-variable": lambda e: {**e, "env": {**e["env"], "EXTRA": "1"}},
             "relative-interpreter": lambda e: {**e, "command": relative}}
    for name, edit in loose.items():
        install = Install(tmp_path / name, monkeypatch, claude=True)
        _, first = install.install(ACCEPTED)
        assert _status(first) == dict.fromkeys(ACCEPTED, "applied"), name
        for key in ACCEPTED:
            entry = edit(install.entry(key)[1])
            assert qs.relay_form(entry) is False, (name, key)
            install.set_entry(key, entry)
        before, verbs = install.client_snapshot(), len(install.claude_verbs())
        plan, result = install.install(ACCEPTED)
        for item in plan["clients"]:
            assert item["action"].startswith("refuse-existing-") and item["ownership"] == "unproven", said((name, item))
        assert _status(result) == {item["client"]: item["action"] for item in plan["clients"]}, name
        assert changed(before, install.client_snapshot()) == {} and install.claude_verbs()[verbs:] == [], name


def _widen(path: Path, *, directory=False) -> None:
    """The TEST makes an object readable by other users (Windows: one more ACE, BUILTIN\\Users may read, added by
    ``icacls`` of System32; POSIX: the mode). The product never does."""
    if WINDOWS:
        from memory_os_v4.ops import winproc
        icacls = os.path.join(winproc.system_directory(), "icacls.exe")
        done = subprocess.run([icacls, str(path), "/grant", "*S-1-5-32-545:(R)"], capture_output=True, timeout=60)
        assert done.returncode == 0, "icacls could not widen the DACL of the test object"
    else:
        os.chmod(path, 0o755 if directory else 0o644)
    assert not private(path, directory=directory)


def _redirect(path: Path, how: str, real: Path | None = None) -> None:
    """``path`` (a directory) is renamed (``real``; default: beside it) and a symbolic link, or a junction, takes
    its name."""
    real = real or path.with_name(path.name + ".real")
    path.rename(real)
    if how == "junction":
        import _winapi
        _winapi.CreateJunction(str(real), str(path))
    else:
        os.symlink(real, path, target_is_directory=True)
    assert _winfs.is_link(path) and os.path.isdir(path)


def _rewrite(path: Path, document) -> None:
    """Other content in the SAME file (same name, same private DACL or mode)."""
    with open(path, "r+b") as stream:
        stream.truncate(0)
        stream.write(json.dumps(document).encode("utf-8"))
    assert private(path)


def _plant_private(path: Path, data: bytes) -> None:
    """A new private file of this user (Windows: the private DACL of ``_winfs.open``)."""
    fd = _winfs.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    assert private(path)


# What makes a journal untrusted. Windows: the POSIX modes become a widened DACL; the junction is added.
UNTRUSTED = (["journal-dacl", "directory-dacl", "hardlink-journal", "directory-symlink"]
             + (["directory-junction"] if WINDOWS else []))


def _damage(install, stamp, damage) -> None:
    directory = install.journal_root / stamp
    if damage == "journal-dacl":
        _widen(directory / "journal.json")
    elif damage == "install-dacl":
        _widen(directory / "install.json")
    elif damage == "directory-dacl":
        _widen(directory, directory=True)
    elif damage == "hardlink-journal":
        os.link(directory / "journal.json", directory / "second-name.json")
    elif damage == "hardlink-install":
        os.link(directory / "install.json", install.tmp / "second-name-of-install.json")
    else:
        where, _, how = damage.partition("-")
        target = {"directory": directory, "root": install.journal_root, "state": install.journal_root.parent,
                  "local": install.home / ".local"}[where]
        # The journal itself moves OUT of the root of the journals (left there under another name it would still be
        # a private journal on a safe path, found by the scan of the root: that is not the case under test).
        _redirect(target, how, install.journal_root.parent / (stamp + ".real") if where == "directory" else None)


def test_windows_f8_only_a_trusted_matching_journal_counts_as_proof(tmp_path, monkeypatch):
    """F8. POSIX: test_setup_clients_410_setup::test_only_a_trusted_matching_journal_counts_as_proof (the seven
    variants; the two modes become a DACL widened by the test; a journal directory behind a symbolic link or a
    junction added; the four accepted clients in one journal).
    A journal proves our entries (control: replaced without asking). Then ONE thing changes: the journal or its
    directory is no longer private, the journal has a second name or stands behind a link, the journal says the
    entry was undone (``quickstart --undo``) and the same entry is back by hand, or one field of each record
    (identity, digest, status) no longer matches. Entry, destination and form untouched: the entry is unproven for
    ``memory-os-admin quickstart`` (its preview), and the client part of ``quickstart --apply`` replaces nothing and
    runs no ``claude`` command."""
    for damage in (*UNTRUSTED, "undone", "journal-identity", "journal-digest", "journal-status"):
        install = Install(tmp_path / damage, monkeypatch, claude=True)
        _, first = install.install(ACCEPTED, python=OLD_PYTHON)
        assert _status(first) == dict.fromkeys(ACCEPTED, "applied"), damage
        assert _fate(install.preview(ACCEPTED)) == dict.fromkeys(ACCEPTED, ("replace", "journal")), damage
        entries = {key: install.entry(key)[1] for key in ACCEPTED}
        journal = Path(first["journal"])
        if damage in UNTRUSTED:
            _damage(install, first["stamp"], damage)
        elif damage == "undone":                 # the journal says we removed it; the same entry reappeared by hand
            done = install.undo(first["stamp"])
            assert done.rc == 0 and done.out["ok"] is True, damage
            assert {key: install.entry(key)[1] for key in ACCEPTED} == dict.fromkeys(ACCEPTED), damage
            for key, entry in entries.items():
                install.set_entry(key, entry)
        else:                                    # ONE field of each record; the journal stays private
            document = json.loads(journal.read_text(encoding="utf-8"))
            assert sorted(record["client"] for record in document["records"]) == sorted(ACCEPTED), damage
            for record in document["records"]:
                if damage == "journal-identity":
                    assert record["installation_identity"] == qs.installation_identity(install.env)
                    record["installation_identity"] = "0" * 64
                elif damage == "journal-digest":
                    record["applied_entry_sha256"] = "0" * 64
                    record.pop("applied_entry", None)
                else:
                    record["status"] = "pending"
            _rewrite(journal, document)
        assert {key: install.entry(key) for key in ACCEPTED} == {key: ("ok", e) for key, e in entries.items()}, damage
        before, verbs = install.client_snapshot(), len(install.claude_verbs())
        assert _shown(install, ACCEPTED) == dict.fromkeys(ACCEPTED, UNPROVEN), damage    # the command's preview
        plan, result = install.install(ACCEPTED)
        assert _fate(plan) == dict.fromkeys(ACCEPTED, UNPROVEN), damage
        for item in plan["clients"]:             # the destination was never the issue
            assert item["current_identity"] == item["installation_identity"], said((damage, item["client"]))
        assert _status(result) == dict.fromkeys(ACCEPTED, UNPROVEN[0]), damage
        assert changed(before, install.client_snapshot()) == {} and install.claude_verbs()[verbs:] == [], damage


# ------------------------------------------------------------------------------------------------------- F9
def test_windows_f9_a_json_write_never_overwrites_an_entry_written_while_it_is_prepared(tmp_path, monkeypatch):
    """F9. POSIX:
    test_setup_clients_410_setup::test_a_create_never_overwrites_an_entry_written_while_the_temporary_file_is_prepared,
    ::test_a_replace_never_overwrites_an_entry_written_while_the_temporary_file_is_prepared (each JSON client of
    Windows; a create with and without a file, a proven replace, a consented replace).
    The client part of ``quickstart --apply``, with a third party writing ITS entry while the temporary file of our
    write is prepared (``_winfs.mkstemp``): prepare first, verify last. The client is a conflict, the third party's
    entry stays, no temporary file is left."""
    for key in JSON_CLIENTS:
        for case in ("create-no-file", "create-in-a-file", "replace-proven", "replace-consented"):
            install = Install(tmp_path / f"{key}-{case}", monkeypatch)
            options, expected = {}, ("create", "unproven")
            if case != "create-no-file":
                install.seed(key)
            if case == "replace-proven":
                _, first = install.install((key,), python=OLD_PYTHON)
                assert _status(first) == {key: "applied"}, (key, case)
                expected = ("replace", "journal")
            elif case == "replace-consented":
                install.set_entry(key, LEGACY)
                options, expected = {"replace_existing": (key,)}, ("replace", "unproven")
            path = install.path(key)
            with monkeypatch.context() as patch:
                seen = _during_preparation(patch, path, lambda: install.set_entry(key, FOREIGN_ENTRY))
                plan, result = install.install((key,), **options)
            assert seen, "the third party must write during the preparation of this very write"
            assert _fate(plan) == {key: expected} and _status(result) == {key: CONFLICT}, (key, case)
            assert install.entry(key) == ("ok", FOREIGN_ENTRY) and _no_temporary_left(path), (key, case)


def test_windows_f9_a_json_client_is_never_written_through_an_object_put_while_the_write_is_prepared(
        tmp_path, monkeypatch):
    """F9. POSIX:
    test_setup_clients_410_setup::test_a_dangling_symbolic_link_created_during_the_preparation_is_not_absence,
    ::test_a_symbolic_link_to_identical_content_created_during_the_preparation_is_not_the_target,
    ::test_a_hard_link_created_during_the_preparation_is_a_conflict,
    ::test_a_directory_or_a_fifo_appearing_during_the_preparation_is_a_conflict (directory; no FIFO on Windows),
    ::test_a_client_file_swapped_for_a_link_during_the_preparation_is_never_written_through,
    ::test_a_client_file_that_did_not_exist_is_not_created_over_a_dangling_link (each JSON client of Windows, the
    junction added, and the masked JSON forms as content).
    The client part of ``quickstart --apply`` through the real JSON mutation path (``_write_client``, then
    ``_atomic_write``): while the temporary file is prepared the target, absent or known by its digest, becomes a
    dangling link, a link to a valid file (the very bytes expected), a second name of the same file, a directory, a
    junction, or a masked JSON. The last look never follows a link: the client is a conflict, the object is exactly
    what the third party put, nothing was written through it, no temporary file is left."""
    links = ["dangling-symlink", "symlink-to-a-valid-file", "directory"] + (["junction"] if WINDOWS else [])
    for key in JSON_CLIENTS:
        for expectation, kinds in (("absent", links), ("digest", [*OBJECTS, *MASKED])):
            for kind in kinds:
                install = Install(tmp_path / f"{key}-{expectation}-{kind}", monkeypatch)
                original = install.seed(key).read_bytes() if expectation == "digest" else None
                path = install.path(key)
                with monkeypatch.context() as patch:
                    seen = _during_preparation(patch, path, lambda: _third_party_now(install, key, kind))
                    plan, result = install.install((key,))
                case = (key, expectation, kind)
                assert seen, "the third party must act during the preparation of this very write"
                assert _fate(plan) == {key: ("create", "unproven")}, case
                assert _item(plan, key)["file_sha256"] == (None if original is None else sha256(original)), case
                assert _status(result) == {key: CONFLICT}, case
                assert object_kept(install, key, kind, twin=b"{}\n" if original is None else original), case
                assert _no_temporary_left(path), case


def test_windows_f9_a_json_write_refuses_a_null_or_masked_entry_found_at_write_time(tmp_path, monkeypatch):
    """F9. POSIX:
    test_setup_clients_410_setup::test_a_json_client_write_refuses_a_null_or_masked_entry_found_at_write_time (each
    JSON client of Windows, the four forms and the nested duplicate).
    The function every JSON write of ``quickstart --apply`` goes through (``_write_client``), on a file whose bytes
    hold our name as null, behind a duplicated key, or in a table that is not an object, alone and with the digest
    of those very bytes as the expectation of the preview: the strict reading of the bytes the write is built from
    refuses, the file keeps every byte, no temporary file is left. (Such a file put WHILE a write is prepared is the
    masked content of the test above; found by the preview, it is F10.)"""
    for key in JSON_CLIENTS:
        for variant, text in MASKED.items():
            install = Install(tmp_path / f"{key}-{variant}", monkeypatch)
            data = text.replace("mcpServers", _table(key)).encode("ascii")
            path = install.seed(key, data)
            before = install.snapshot()
            for expectation in ({}, {"expected_file_sha256": sha256(data)}):
                with pytest.raises(qs.QuickstartError) as refusal:
                    qs._write_client(client(key), install.home, install.desired(key), **expectation)
                assert not isinstance(refusal.value, qs.EntryChanged), (key, variant)   # as read, not as changed
            assert path.read_bytes() == data and _no_temporary_left(path), (key, variant)
            assert changed(before, install.snapshot()) == {}, (key, variant)


def _proven_replace(install):
    """E1, an earlier run of ours (restorable through the CLI), about to be replaced by E2: the entry E1."""
    install.seed("claude-code", CLAUDE_ORIGINAL)
    _, first = install.install(("claude-code",), python=OLD_PYTHON)
    assert _status(first) == {"claude-code": "applied"}
    return install.entry("claude-code")[1]


def test_windows_f9_claude_code_replace_runs_no_add_over_what_a_third_party_put_after_the_remove(
        tmp_path, monkeypatch):
    """F9. POSIX: test_setup_clients_410_setup::test_claude_code_replace_is_revalidated_between_remove_and_add,
    ::test_claude_code_replace_runs_no_add_over_an_object_substituted_after_the_remove (every object but the FIFO,
    every masked form; the junction added).
    Claude Code through a real ``claude.cmd``, a proven replace (E1 by E2) by the client part of
    ``quickstart --apply``: our ``remove`` works, then a third party writes its entry or swaps the file for another
    object BEFORE our ``add``. The add never runs (one command, the remove), the client is a conflict, what the
    third party put is intact."""
    for kind in ("foreign-entry", *OBJECTS, *MASKED):
        install = Install(tmp_path / kind, monkeypatch, claude=True)
        _proven_replace(install)
        calls = len(install.claude_verbs())
        with install.third_party("remove", substitution(kind, install.tmp)):
            plan, result = install.install(("claude-code",))
        assert _fate(plan) == {"claude-code": ("replace", "journal")}, kind
        assert install.claude_verbs()[calls:] == ["remove"], (kind, install.claude_verbs()[calls:])
        assert _status(result) == {"claude-code": CONFLICT}, kind
        assert object_kept(install, "claude-code", kind), kind


def _first_add_fails(monkeypatch, install, then=None):
    """The FIRST ``claude mcp add`` of the product fails (the fake ``claude.cmd`` is told so by its environment for
    that one command, which is really run and changes nothing); ``then`` runs right after that failure (a third
    party). The following commands are the ordinary ones."""
    real, failed = qs._claude, []

    def claude(argv, home, *, run):
        if argv[:2] == ["mcp", "add"] and not failed:
            failed.append(1)
            with install.claude_environment(FAIL="add"):
                code = real(argv, home, run=run)
            if then is not None:
                then()
            return code
        return real(argv, home, run=run)
    monkeypatch.setattr(qs, "_claude", claude)
    return failed


def test_windows_f9_claude_code_return_after_a_failed_add_is_revalidated(tmp_path, monkeypatch):
    """F9. POSIX:
    test_setup_clients_410_setup::test_claude_code_best_effort_return_after_a_failed_add_is_revalidated (both cases),
    ::test_claude_code_best_effort_return_runs_no_add_over_an_object_substituted_after_the_failure (every object but
    the FIFO, every masked form; the junction added).
    Claude Code through a real ``claude.cmd``, a proven replace (E1 by E2): ``remove`` works, ``add`` fails. With
    nothing else happening, E1 is put back through the CLI (remove, add, add). With an entry written, or an object
    put, by someone else right after the failure, no second add is run and theirs is intact. Either way the apply
    fails and names its private journal, which is kept (``failed-or-partial``)."""
    for kind in (None, "foreign-entry", *OBJECTS, *MASKED):
        install = Install(tmp_path / str(kind), monkeypatch, claude=True)
        first = _proven_replace(install)
        calls = len(install.claude_verbs())
        then = None if kind is None else (lambda: _third_party_now(install, "claude-code", kind))
        with monkeypatch.context() as patch:
            failed = _first_add_fails(patch, install, then)
            with pytest.raises(qs.QuickstartError, match="private journal retained") as refusal:
                install.install(("claude-code",))
        assert failed and refusal.value.code == "client_write_failed", kind
        verbs = install.claude_verbs()[calls:]
        if kind is None:
            assert verbs == ["remove", "add", "add"] and install.entry("claude-code") == ("ok", first), verbs
        else:
            assert verbs == ["remove", "add"], (kind, verbs)        # the failed add, and no second one
            assert object_kept(install, "claude-code", kind), kind
        stamp = str(refusal.value).rsplit(": ", 1)[1]
        assert install.record(stamp, "claude-code")["status"] == "failed-or-partial", kind
        assert private(install.journal_root / stamp / "journal.json"), kind


def test_windows_f9_claude_code_runs_no_command_over_an_object_substituted_before_the_first_one(
        tmp_path, monkeypatch):
    """F9. POSIX: test_setup_clients_410_setup::
    test_claude_code_runs_no_command_at_all_over_an_object_substituted_before_the_first_one (the ``replace``
    operation, which a POSIX interpreter path never reached on Windows, and ``create``; the directory and the
    junction added).
    Claude Code through a real ``claude.cmd``: right before the first guard of the write, the file becomes a link to
    a byte-identical file (our entry included: every digest that follows a link still matches), a second name of
    the same file, a dangling link, a directory or a junction. Only the guard sees it: no ``claude`` command at all
    is run, the client is a conflict, the object is intact."""
    kinds = ["symlink-to-a-valid-file", "hardlink", "dangling-symlink", "directory"] + (["junction"] if WINDOWS else [])
    for operation in ("replace", "create"):
        for kind in kinds:
            install = Install(tmp_path / f"{operation}-{kind}", monkeypatch, claude=True)
            if operation == "replace":
                _proven_replace(install)
            else:
                install.seed("claude-code", CLAUDE_ORIGINAL)
            original, calls = install.path("claude-code").read_bytes(), len(install.claude_verbs())
            real, seen = qs._claude_guard, []

            def guard(*args, **expectation):
                if not seen:
                    seen.append(1)
                    _third_party_now(install, "claude-code", kind)
                return real(*args, **expectation)
            with monkeypatch.context() as patch:
                patch.setattr(qs, "_claude_guard", guard)
                plan, result = install.install(("claude-code",))
            case = (operation, kind)
            expected = ("replace", "journal") if operation == "replace" else ("create", "unproven")
            assert seen and _fate(plan) == {"claude-code": expected}, case
            assert _status(result) == {"claude-code": CONFLICT}, case
            assert install.claude_verbs()[calls:] == [], (case, install.claude_verbs()[calls:])
            assert object_kept(install, "claude-code", kind, twin=original), case


def test_windows_f9_uninstall_late_conflict_skips_that_client_and_gives_a_partial_result(tmp_path, monkeypatch):
    """F9. POSIX:
    test_setup_recovery_410_setup::test_uninstall_late_conflict_gives_a_partial_result_and_keeps_the_service (each
    JSON client of Windows as the one rewritten; "the service stays up" has no object on Windows, D11: no service
    manager, the final observation is reported instead).
    ``memory-os-admin uninstall --apply`` on the four accepted clients; a third party rewrites the file of one JSON
    client while the uninstall runs (right after the ``claude mcp remove`` of Claude Code, which goes first): that
    client is skipped (conflict), its file is what the third party left, our entry and its proof stay; the others
    are removed; the result is partial. Then the function the command calls (``uninstall.plan`` / ``apply``), the
    third party writing its entry while the temporary file of the removal is prepared: a conflict too, its entry
    stays, no temporary file is left."""
    for key in JSON_CLIENTS:
        install = Install(tmp_path / f"late-{key}", monkeypatch, claude=True)
        for other in JSON_CLIENTS:
            install.seed(other)
        install.seed("claude-code", CLAUDE_ORIGINAL)
        _, result = install.install(ACCEPTED)
        assert _status(result) == dict.fromkeys(ACCEPTED, "applied"), key
        path = install.path(key)
        rewritten = path.read_bytes() + b"\n"
        code = f"with open({str(path)!r}, 'ab') as stream:\n    stream.write(b'\\n')\n"
        with install.third_party("remove", code):
            done = install.uninstall("--apply")
        assert done.out is not None and done.rc == 1, key
        statuses = {item["client"]: item["status"] for item in done.out["clients"] if item["client"] in ACCEPTED}
        assert statuses == {**dict.fromkeys(ACCEPTED, "removed"), key: CONFLICT}, (key, statuses)
        assert (done.out["ok"], done.out["partial"], done.out["code"]) == (False, True, "uninstall_partial"), key
        assert done.out["service"]["outcome"] == ("foreground-not-running" if WINDOWS else "absent"), key
        assert path.read_bytes() == rewritten and clients.classify(install.entry(key)[1]) == "relay", key
        assert _revoked(install) == sorted(set(ACCEPTED) - {key}), key
        assert install.claude_verbs()[-1] == "remove", key
    for key in JSON_CLIENTS:
        install = Install(tmp_path / f"prepared-{key}", monkeypatch)
        install.seed(key)
        _, result = install.install((key,))
        assert _status(result) == {key: "applied"}, key
        plan = uninstall.plan(install.settings, home=install.home, python=install.python, run=subprocess.run,
                              clients=(key,))
        assert plan["ok"] is True and [(i["client"], i["action"], i["ownership"]) for i in plan["clients"]] == [
            (key, "remove", "journal")], key
        path = install.path(key)
        with monkeypatch.context() as patch:
            seen = _during_preparation(patch, path, lambda: install.set_entry(key, FOREIGN_ENTRY))
            out = uninstall.apply(plan, install.settings, home=install.home, run=subprocess.run)
        assert seen, "the third party must write during the preparation of this very write"
        assert [(item["client"], item["status"]) for item in out["clients"]] == [(key, CONFLICT)], key
        assert (out["ok"], out["partial"], out["code"]) == (False, True, "uninstall_partial"), key
        assert install.entry(key) == ("ok", FOREIGN_ENTRY) and _no_temporary_left(path), key


# ------------------------------------------------------------------------------------------------------ F10
AMBIGUOUS = {
    "null": ('{"%s": {"memory-os-ai": null}}', "refuse-unreadable"),
    "duplicate-name": ('{"%s": {"memory-os-ai": {"command": "/x"}, "memory-os-ai": null}}',
                       "refuse-json-duplicate-keys"),
    "duplicate-table": ('{"%s": {"memory-os-ai": {"command": "/x"}}, "%s": {}}', "refuse-json-duplicate-keys"),
    "nested-duplicate": ('{"%s": {"other": {"env": {"A": "1", "A": "2"}}}}', "refuse-json-duplicate-keys"),
}


def test_windows_f10_quickstart_never_creates_over_a_null_or_masked_entry(tmp_path, monkeypatch):
    """F10. POSIX: test_setup_lifecycle_410_setup::test_quickstart_never_creates_over_a_null_or_masked_entry (the
    four variants, on Claude Code and on each JSON client of Windows).
    Our name is in the file with a null value, or a duplicated key could mask it. ``memory-os-admin quickstart
    --profile lexical --clients ...`` (the preview, a child process) refuses each client by name, blocks the plan
    (``client_config_manual``) and writes nothing at all; the client part of ``quickstart --apply`` refuses them
    too: no file of a client changes, no ``claude`` command is run, only its own journal is written."""
    for variant, (text, action) in AMBIGUOUS.items():
        install = Install(tmp_path / variant, monkeypatch, claude=True)
        for key in ACCEPTED:
            install.seed(key, (text.replace("%s", _table(key)) + "\n").encode("ascii"))
        before = install.snapshot()
        preview = install.cli("quickstart", "--profile", "lexical", "--clients", ",".join(ACCEPTED))
        assert preview.out is not None and preview.rc == 1 and preview.out["ok"] is False, variant
        shown = {item["client"]: item["action"] for item in preview.out["clients"]}
        assert shown == dict.fromkeys(ACCEPTED, action), (variant, shown)
        assert "client_config_manual" in preview.out["blocker_codes"], said((variant, preview.out["blocker_codes"]))
        assert changed(before, install.snapshot()) == {}, variant            # the preview wrote nothing at all
        plan, result = install.install(ACCEPTED)
        assert {item["client"]: item["action"] for item in plan["clients"]} == dict.fromkeys(ACCEPTED, action), variant
        assert _status(result) == dict.fromkeys(ACCEPTED, action), variant
        written = changed(before, install.snapshot())
        assert written and all(name == ".local" or name.startswith(".local/") for name in written), (variant, written)
        assert changed(before, install.client_snapshot()) == {} and install.claude_verbs() == [], variant


def test_windows_f10_removal_refuses_a_json_file_with_duplicate_keys_and_keeps_the_proof(tmp_path, monkeypatch):
    """F10. POSIX:
    test_setup_lifecycle_410_setup::test_removal_refuses_a_json_file_with_duplicate_keys_and_keeps_the_proof (each
    accepted client; "the service is kept" has no object on Windows, D11: the dependency is reported instead).
    After the install, the file of one client gets a duplicated key (rewriting it would silently drop one of the two
    values). ``memory-os-admin uninstall --clients <it>`` shows it kept (unreadable, dependency indeterminate) and
    ``uninstall --clients <it> --apply`` writes nothing at all; the whole ``uninstall --apply`` removes the other
    clients and still never rewrites that file: its bytes stay, and its proof is not revoked. The removal itself
    refuses the file (duplicate keys)."""
    for key in ACCEPTED:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        for other in JSON_CLIENTS:
            install.seed(other)
        install.seed("claude-code", CLAUDE_ORIGINAL)
        _, result = install.install(ACCEPTED)
        assert _status(result) == dict.fromkeys(ACCEPTED, "applied"), key
        path = install.path(key)
        eol = "\r\n" if key in JSON_CLIENTS else "\n"
        text = path.read_bytes().decode("ascii").rstrip()[:-1].rstrip() + f',{eol}  "theme": "dark",{eol}' \
            f'  "theme": "light"{eol}}}{eol}'
        path.write_bytes(text.encode("ascii"))
        assert install.entry(key) == ("unreadable", None) and "memory_os_v4.ops.relay" in text, key
        before, verbs = install.snapshot(), len(install.claude_verbs())
        preview = install.uninstall("--clients", key)
        assert preview.out is not None, key
        item, = preview.out["clients"]
        assert (item["client"], item["action"], item["dependency"]) == (key, "keep-unreadable", "indeterminate"), key
        assert preview.out["service"]["remaining_dependencies"][key] == "indeterminate", key
        done = install.uninstall("--clients", key, "--apply")
        assert done.rc == 0 and done.out is not None, key
        assert [(i["client"], i["status"]) for i in done.out["clients"]] == [(key, "kept-unreadable")], key
        assert changed(before, install.snapshot()) == {} and _revoked(install) == [], key
        with pytest.raises(qs.QuickstartError, match="duplicate keys|no longer readable"):
            qs.removal_text(client(key), install.home)                    # the removal itself refuses it too
        done = install.uninstall("--apply")
        assert done.rc == 0 and done.out is not None, key
        statuses = {i["client"]: i["status"] for i in done.out["clients"] if i["client"] in ACCEPTED}
        assert statuses == {**dict.fromkeys(ACCEPTED, "removed"), key: "kept-unreadable"}, (key, statuses)
        assert path.read_bytes() == text.encode("ascii"), key
        assert _revoked(install) == sorted(set(ACCEPTED) - {key}), key
        assert install.claude_verbs()[verbs:] == ([] if key == "claude-code" else ["remove"]), key


# ------------------------------------------------------------------------------------------------------ F11
# The POSIX variants, transposed: a mode becomes a DACL widened by the test; a link is a symbolic link or a junction,
# at the journal, at the root of the journals, and higher on the path.
UNSAFE = (["install-dacl", "journal-dacl", "directory-dacl", "hardlink-install", "hardlink-journal",
           "directory-symlink", "root-symlink", "state-symlink", "local-symlink"]
          + (["directory-junction", "root-junction", "state-junction", "local-junction"] if WINDOWS else []))


def _journaled(install) -> str:
    """The four accepted clients installed over files that existed; the journal also holds a private ``install.json``
    (as a whole install writes one). Returns the stamp."""
    for key in JSON_CLIENTS:
        install.seed(key)
    install.seed("claude-code", CLAUDE_ORIGINAL)
    _, result = install.install(ACCEPTED)
    assert _status(result) == dict.fromkeys(ACCEPTED, "applied")
    _plant_private(install.journal_root / result["stamp"] / "install.json", b'{"version": 1, "steps": {}}')
    assert qs.journal_trusted(install.journal_root / result["stamp"])
    return result["stamp"]


def test_windows_f11_undo_trusts_only_a_private_journal_on_safe_paths(tmp_path, monkeypatch):
    """F11. POSIX: test_setup_recovery_410_setup::test_rollback_trusts_only_a_private_journal_on_safe_paths (the
    eight variants: the three modes become a DACL widened by the test, the two links also exist as junctions, the
    owner is another SID), ::test_a_journal_below_a_symbolic_link_higher_on_the_path_is_not_trusted (a symbolic link
    or a junction at the state directory, and one level higher).
    ``memory-os-admin quickstart --undo STAMP`` on a journal that is no longer private (journal, ``install.json`` or
    directory), has a second name, or stands on or below a link: refused (``journal_unsafe``) before anything is
    done. Not one byte below the profile changes (the entries stay, the proof is not revoked), no ``claude`` command
    is run. Control: the same journal, untouched, is undone."""
    install = Install(tmp_path / "control", monkeypatch, claude=True)
    done = install.undo(_journaled(install))
    assert done.rc == 0 and done.out["ok"] is True
    assert {item["client"]: item["undo"] for item in done.out["results"]} == dict.fromkeys(ACCEPTED, "restored")
    for damage in UNSAFE:
        install = Install(tmp_path / damage, monkeypatch, claude=True)
        stamp = _journaled(install)
        _damage(install, stamp, damage)
        assert not qs.journal_trusted(install.journal_root / stamp), damage
        before, verbs = install.snapshot(), len(install.claude_verbs())
        done = install.undo(stamp)
        assert done.rc == 1 and done.out is not None, damage
        assert (done.out["ok"], done.out["code"]) == (False, "journal_unsafe"), damage
        assert changed(before, install.snapshot()) == {} and install.claude_verbs()[verbs:] == [], damage
        assert {key: clients.classify(install.entry(key)[1]) for key in ACCEPTED} == dict.fromkeys(ACCEPTED, "relay")
    # The owner: every object now belongs to "someone else" (the function the command calls, in process).
    install = Install(tmp_path / "owner", monkeypatch, claude=True)
    stamp = _journaled(install)
    before = install.snapshot()
    with monkeypatch.context() as patch:
        if WINDOWS:
            patch.setattr(_winfs, "current_sid", lambda: "S-1-5-21-1-2-3-1001")
            patch.setattr(_winfs, "owner_sids", lambda: frozenset({"S-1-5-21-1-2-3-1001"}))
        else:
            uid = os.getuid()
            patch.setattr(os, "getuid", lambda: uid + 1)
        with pytest.raises(qs.QuickstartError) as refusal:
            qs.undo(stamp, home=install.home)
    assert refusal.value.code == "journal_unsafe"
    assert changed(before, install.snapshot()) == {} and len(install.claude_verbs()) == 1      # the add of the install


def test_windows_f11_uninstall_removes_nothing_on_the_word_of_an_untrusted_journal(tmp_path, monkeypatch):
    """F11. POSIX: test_setup_recovery_410_setup::test_rollback_trusts_only_a_private_journal_on_safe_paths,
    ::test_a_journal_below_a_symbolic_link_higher_on_the_path_is_not_trusted (the same variants, on the other
    command that removes on the word of a journal).
    ``memory-os-admin uninstall --apply`` with the only journal no longer trusted: every entry is kept as unproven,
    no file of a client changes, the journal is not rewritten (no proof revoked), no ``claude`` command is run."""
    for damage in UNSAFE:
        install = Install(tmp_path / damage, monkeypatch, claude=True)
        stamp = _journaled(install)
        _damage(install, stamp, damage)
        before, verbs = install.client_snapshot(), len(install.claude_verbs())
        journals = {name: digest for name, digest in install.snapshot().items() if name.endswith("journal.json")}
        assert len(journals) == 1, damage
        done = install.uninstall("--apply")
        assert done.rc == 0 and done.out is not None, damage
        statuses = {item["client"]: item["status"] for item in done.out["clients"] if item["client"] in ACCEPTED}
        assert statuses == dict.fromkeys(ACCEPTED, "kept-unproven"), (damage, statuses)
        assert changed(before, install.client_snapshot()) == {} and install.claude_verbs()[verbs:] == [], damage
        after = {name: digest for name, digest in install.snapshot().items() if name.endswith("journal.json")}
        assert after == journals and _revoked(install) == [], damage


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
