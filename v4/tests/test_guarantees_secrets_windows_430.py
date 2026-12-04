"""4.3.0, W7-P1b: native Windows proofs of the secrecy and data-keeping guarantees that need no server (P1 audit,
families F1 and F6, client level).

Every ``test_windows_*`` runs on a real Windows host only: the P1 gate of ``windows-cell.yml`` (from the sources,
with the whole suite: exact inventory, listed skips only; no step of ``windows-dev.yml`` runs this module): the
accepted Windows clients (D14) under a test ``%USERPROFILE%``, the product reached by its command
(``memory-os-admin quickstart --undo STAMP``, ``memory-os-admin uninstall [--apply]``, a child process) and by the client part of ``quickstart --apply``
(``quickstart.preview`` then ``apply_clients``, the functions the command calls). The whole ``quickstart`` command
(``prepare``, the temporary server) needs the wheel of the commit: those proofs are in ``test_service_windows_430.py``
(step "W4 service and stop"). Each docstring names the POSIX test functions whose guarantee it proves on Windows
(``revues/W7P1b_mesures.md`` holds the whole table).

- F1: no secret (a foreign secret of a client file, the output of a subprocess, the content of the token and key
  files) in what the product returns, prints or journals; a previous entry survives in the private backup only.
- F6: only the selected client file is written; a file that cannot be rewritten without a loss is refused.

Planted values are test strings built here; they are compared by presence only (``leaks`` gives names of places),
never printed. The tests of the other system are not collected at all (removed at the end of this module).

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
import sys

import pytest

from memory_os_v4.ops import clients, quickstart as qs
from windows_guarantees_430 import (
    said,
    plant,
    JSON_CLIENTS, SERVER, WINDOWS, Install, changed, client, files_below, leaks, private, sha256,
)

ALL = ("claude-code", *JSON_CLIENTS)
# Planted values standing for secrets; compared by presence only, never printed.
BEARER = "w7-bearer-" + sha256(b"w7p1b-f1-bearer")[:24]          # in a foreign memory-os-ai entry
NEIGHBOUR = "w7-neighbour-" + sha256(b"w7p1b-f1-neighbour")[:24]  # in the entry of ANOTHER server of the file
SAID = "w7-said-" + sha256(b"w7p1b-f1-said")[:24]                 # printed by the claude command
TOKEN_STAND_IN = "w7-token-" + sha256(b"w7p1b-f1-token")[:40]     # the content of the token file
KEY_STAND_IN = "w7-key-" + sha256(b"w7p1b-f1-key")[:40]           # the content of the backup key file
DIRECT_HTTP = {"type": "http", "url": "http://127.0.0.1:1/mcp/", "headers": {"Authorization": "Bearer " + BEARER}}


def _foreign(key, *, entry=None) -> bytes:
    """A client file of someone else: CRLF for the JSON clients, another top-level key, another server whose
    environment holds a secret, and (``entry``) an existing ``memory-os-ai`` entry."""
    servers = {"other": {"command": "x", "args": ["--flag"], "env": {"API_KEY": NEIGHBOUR}}}
    if entry is not None:
        servers[SERVER] = entry
    if key == "claude-code":
        return json.dumps({"numStartups": 3, "mcpServers": servers}, indent=2).encode("ascii")
    document = {"theme": "dark", qs._json_key(client(key)): servers}
    return (json.dumps(document, indent=2) + "\n").replace("\n", "\r\n").encode("ascii")


def _seed_all(install, *, entry=None) -> dict:
    return {key: install.seed(key, _foreign(key, entry=entry)).read_bytes() for key in ALL}


def _secret_files(install) -> None:
    """The token and the backup key of the installation, as files whose content must never be shown."""
    for path, value in ((install.settings.token_file, TOKEN_STAND_IN), (install.settings.backup_key, KEY_STAND_IN)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="ascii")


def _produced(install) -> list:
    """Every file WE wrote below the state directory, without the verbatim private backups (``*.bak``)."""
    return [name for name in files_below(install.settings.ops_dir) if not name.endswith(".bak")]


def _statuses(result) -> dict:
    return {record["client"]: record["status"] for record in result["records"]}


SECRETS = [BEARER, NEIGHBOUR, SAID, TOKEN_STAND_IN, KEY_STAND_IN]
plant(*SECRETS)


# ------------------------------------------------------------------------------------------------------- F1
def test_windows_f1_a_refusal_with_foreign_secrets_in_every_client_shows_none_and_writes_no_client_file(
        tmp_path, monkeypatch):
    """F1 (client level; the refusal of the whole command is proven in ``test_service_windows_430``). POSIX:
    test_setup_lifecycle_410_setup::test_refusal_messages_hold_no_secret,
    test_setup_secrets_410_setup::test_refusal_with_every_client_holding_foreign_secrets_shows_none.
    Each accepted client holds a foreign direct-HTTP ``memory-os-ai`` entry with a bearer secret, beside another
    server with a secret of its own: the plan refuses each client and shows neither secret, the apply of that plan
    writes no client file and journals neither, and ``uninstall`` (preview and apply) keeps the foreign entries and
    prints neither."""
    install = Install(tmp_path, monkeypatch, claude=True)
    _secret_files(install)
    originals = _seed_all(install, entry=DIRECT_HTTP)
    before = install.client_snapshot()
    plan, result = install.install(ALL)
    assert len(install.streamed) == 1                     # r5: the in-process run was captured (both levels)
    assert {item["client"]: item["action"] for item in plan["clients"]} == dict.fromkeys(
        ALL, "refuse-existing-direct-http")
    assert _statuses(result) == dict.fromkeys(ALL, "refuse-existing-direct-http")
    # r5 (Codex r2 point 2): what the product wrote on this process's own streams (both levels) is swept too
    assert leaks(SECRETS, json.dumps(plan, default=str), json.dumps(result, default=str), *install.streamed,
                 files=_produced(install)) == []
    assert changed(before, install.client_snapshot()) == {} and install.claude_calls() == []
    for options in ((), ("--apply",)):
        done = install.uninstall(*options)
        assert done.rc == 0 and done.out["ok"] is True, (options, leaks(SECRETS, done.stdout, done.stderr))
        assert {item["client"]: item.get("action", item.get("status")) for item in done.out["clients"]
                if item["client"] in ALL} == dict.fromkeys(ALL, "keep-foreign" if not options else "kept-foreign")
        assert leaks(SECRETS, done.stdout, done.stderr, files=_produced(install)) == [], options
    assert {key: install.path(key).read_bytes() for key in ALL} == originals and install.claude_calls() == []


def test_windows_f1_a_replaced_entry_survives_in_the_private_backup_only(tmp_path, monkeypatch):
    """F1. POSIX: test_setup_clients_410_setup::test_journal_never_holds_the_previous_entry_in_clear,
    test_setup_lifecycle_410_setup::test_a_pre_existing_secret_survives_only_in_the_private_backup (client level;
    the whole install with the real token is in ``test_service_windows_430``).
    A foreign direct-HTTP entry replaced with the named consent of its client, for each accepted client: the record
    holds its class and its digest, never the entry; the secret is in the verbatim private backup and nowhere else
    we wrote; ``quickstart --undo`` then prints nothing of it either."""
    for key in ALL:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        _secret_files(install)
        original = install.seed(key, _foreign(key, entry=DIRECT_HTTP)).read_bytes()
        plan, result = install.install((key,), replace_existing=(key,))
        assert _statuses(result) == {key: "applied"}, key
        assert clients.classify(install.entry(key)[1]) == "relay", key
        record = install.record(result["stamp"], key)
        assert "previous_entry" not in record and len(record["previous_entry_sha256"]) == 64, key
        assert record["previous_class"] == "direct-http" and record["backup_may_hold_secrets"] is True, key
        backup = Path(record["backup"])
        assert backup.read_bytes() == original and private(backup), key
        assert leaks([BEARER, NEIGHBOUR], files=[backup]) == [backup.name], key
        assert private(backup.parent, directory=True) and private(backup.parent / "journal.json"), key
        assert leaks(SECRETS, json.dumps(plan, default=str), json.dumps(result, default=str), *install.streamed,
                     files=_produced(install)) == [], key
        done = install.undo(result["stamp"])
        assert leaks(SECRETS, done.stdout, done.stderr, files=_produced(install)) == [], key
        if key != "claude-code":            # claude-code: see the next test (never through the command line)
            assert done.rc == 0 and done.out["results"] == [{"client": key, "undo": "restored"}], said((key, done.out))
            assert install.entry(key) == ("ok", DIRECT_HTTP), key


def test_windows_f1_undo_never_pushes_a_foreign_previous_entry_through_the_claude_command(tmp_path, monkeypatch):
    """F1. POSIX:
    test_setup_recovery_410_setup::test_rollback_never_pushes_a_foreign_previous_entry_through_the_claude_cli.
    Claude Code through a real ``claude.cmd``: the previous entry was a foreign one with a bearer secret (replaced
    with consent). ``quickstart --undo`` refuses that client before any change (the command line cannot express
    the entry, and would show its secret): no ``claude`` call at all, our entry intact and still proven, the other
    client restored, the secret in the private backup only and in no argument ever given to ``claude``."""
    install = Install(tmp_path, monkeypatch, claude=True)
    install.seed("claude-code", _foreign("claude-code", entry=DIRECT_HTTP))
    install.seed("vscode", _foreign("vscode"))
    _, result = install.install(("claude-code", "vscode"), replace_existing=("claude-code",))
    assert _statuses(result) == {"claude-code": "applied", "vscode": "applied"}
    ours = install.entry("claude-code")
    assert clients.classify(ours[1]) == "relay"
    calls = len(install.claude_calls())
    done = install.undo(result["stamp"])
    assert done.rc == 1 and done.out["ok"] is False and done.out["code"] == "undo_partial", said(done.out)
    assert {item["client"]: item["undo"] for item in done.out["results"]} == {
        "claude-code": "refused-removal-manual", "vscode": "restored"}
    assert install.claude_calls()[calls:] == [] and install.entry("claude-code") == ours
    assert install.record(result["stamp"], "claude-code").get("revoked") is None       # still proven
    assert leaks(SECRETS, done.stdout, done.stderr, json.dumps(install.claude_calls()), *install.streamed,
                 files=_produced(install)) == []
    backup = Path(install.record(result["stamp"], "claude-code")["backup"])
    assert leaks([BEARER], files=[backup]) == [backup.name] and private(backup)


def test_windows_f1_the_output_of_the_claude_command_is_never_copied_and_a_failure_gives_its_code_only(
        tmp_path, monkeypatch):
    """F1. POSIX: test_setup_secrets_410_setup::test_client_level_cli_failure_reports_the_return_code_only,
    ::test_subprocess_output_is_never_copied (the subprocess of the client level on Windows is ``claude.cmd``:
    variants "none" and "claude"; the launchctl variants "bootstrap", "rollback-stop" and "uninstall-stop" have no
    object without a manager (D11): they are transposed to the ``claude`` command that fails during the undo and
    during the uninstall; the temporary server is in ``test_service_windows_430``).
    A real ``claude.cmd`` prints a planted value on stdout and stderr at every call. Whether it succeeds or fails
    (add, remove), nothing of its output reaches the result, the refusal, the journals or what the commands print:
    a failure is a status and a code."""
    variants = ("none", "add-fails", "undo-remove-fails", "uninstall-remove-fails")
    for variant in variants:
        install = Install(tmp_path / variant, monkeypatch, claude=True)
        _secret_files(install)
        install.seed("claude-code", _foreign("claude-code"))
        install.seed("vscode", _foreign("vscode"))
        shown = []
        if variant == "add-fails":
            with install.claude_environment(SAY=SAID, FAIL="add"), pytest.raises(qs.QuickstartError) as refusal:
                install.install(("claude-code", "vscode"))
            assert refusal.value.code == "client_write_failed", variant
            shown.append(str(refusal.value))
            stamp = sorted(path.name for path in install.journal_root.iterdir())[-1]
            assert stamp in str(refusal.value), variant
            assert install.record(stamp, "claude-code")["status"] == "failed-or-partial", variant
            assert install.entry("claude-code")[1] is None, variant
        else:
            with install.claude_environment(SAY=SAID):
                plan, result = install.install(("claude-code", "vscode"))
            assert _statuses(result) == {"claude-code": "applied", "vscode": "applied"}, variant
            shown += [json.dumps(plan, default=str), json.dumps(result, default=str)]
            fail = {"FAIL": "remove"} if variant.endswith("remove-fails") else {}
            with install.claude_environment(SAY=SAID, **fail):
                if variant == "uninstall-remove-fails":
                    runs = [install.uninstall("--clients", "claude-code,vscode"),
                            install.uninstall("--clients", "claude-code,vscode", "--apply")]
                else:
                    runs = [install.undo(result["stamp"])]
            last = runs[-1]
            shown += [text for run in runs for text in (run.stdout, run.stderr)]
            assert all(run.out is not None for run in runs), variant
            if variant == "none":
                assert last.rc == 0 and {item["client"]: item["undo"] for item in last.out["results"]} == {
                    "claude-code": "restored", "vscode": "restored"}, variant
            elif variant == "undo-remove-fails":
                assert last.rc == 1 and last.out["code"] == "undo_partial", variant
                assert {item["client"]: item["undo"] for item in last.out["results"]} == {
                    "claude-code": "failed-entry-kept-unproven", "vscode": "restored"}, variant
            else:
                assert runs[0].rc == 0 and last.rc == 1 and last.out["code"] == "uninstall_partial", variant
                assert {item["client"]: item["status"] for item in last.out["clients"]} == {
                    "claude-code": "failed-entry-kept-unproven", "vscode": "removed"}, variant
            if fail:
                assert clients.classify(install.entry("claude-code")[1]) == "relay", variant     # entry retained
        assert install.claude_calls(), variant                # the command really ran, and really spoke
        # r3: what reached this process's own streams while the product ran in process counts too (never shown)
        assert leaks(SECRETS, *shown, *install.streamed, files=_produced(install)) == [], variant


def test_windows_f1_uninstall_backs_up_each_file_it_touches_and_its_journal_holds_no_secret(tmp_path, monkeypatch):
    """F1 (and F2: the backup is the bytes of before). POSIX:
    test_setup_lifecycle_410_setup::test_uninstall_backs_up_each_config_it_touches_and_logs_no_secret (client level
    with stand-ins for the token and the key; the uninstall of a real install, with the token the product created,
    is in ``test_service_windows_430``).
    ``uninstall --apply`` on the four accepted clients, whose files hold a neighbour's secret, with a ``claude.cmd``
    that prints a planted value: each file is copied verbatim into the private journal of the uninstall before its
    entry is removed; the journal and what the command prints hold no secret (the neighbour's secret is in the
    backups, and still in the client files, nowhere else)."""
    install = Install(tmp_path, monkeypatch, claude=True)
    _secret_files(install)
    _seed_all(install)
    _, result = install.install(ALL)
    assert _statuses(result) == dict.fromkeys(ALL, "applied")
    before = {key: install.path(key).read_bytes() for key in ALL}
    with install.claude_environment(SAY=SAID):
        preview = install.uninstall()
        done = install.uninstall("--apply")
    assert preview.rc == 0 and done.rc == 0 and done.out["ok"] is True, leaks(SECRETS, done.stdout, done.stderr)
    journal = Path(done.out["journal"])
    assert journal.name == "uninstall.json" and private(journal) and private(journal.parent, directory=True)
    removed = {item["client"]: item for item in done.out["clients"] if item["client"] in ALL}
    assert {key: item["status"] for key, item in removed.items()} == dict.fromkeys(ALL, "removed")
    for key, item in removed.items():
        backup = Path(item["backup"])
        assert backup.parent == journal.parent and backup.read_bytes() == before[key] and private(backup), key
        assert item["backup_sha256"] == sha256(before[key]) and item["backup_may_hold_secrets"] is True, key
        assert leaks([NEIGHBOUR], files=[backup]) == [backup.name], key
        assert leaks([NEIGHBOUR], files=[install.path(key)]) == [install.path(key).name], key   # theirs, kept
    assert leaks(SECRETS, preview.stdout, preview.stderr, done.stdout, done.stderr, *install.streamed,
                 files=_produced(install)) == []
    assert json.loads(journal.read_text(encoding="utf-8"))["stamp"] == journal.parent.name


def test_windows_f1_backup_key_create_prints_the_path_and_id_never_the_key(tmp_path, monkeypatch, capsys):
    """F1 (W7-P1b r2: the Windows counterpart the marking asked for). POSIX:
    test_backup_key_420::test_the_cli_prints_the_path_and_id_never_the_key (marked ``posix-modes``: its last line
    widens the key by ``chmod 0o644``, which changes no DACL on Windows). ``memory-os-admin backup-key create`` (the
    product's ``cli.main``): the first run creates the key, private by its DACL, and prints ``created:``, the path and
    the key id, never the key in any form; the second run says it exists and is valid, same id, the key unchanged;
    once the TEST widens the key's DACL (``icacls /grant``: Authenticated Users may read it) the command refuses
    (code 1, ``refused`` on the error stream), still without printing the key, and the key is left as it was."""
    import base64
    import subprocess

    from memory_os_v4.ops import backup, cli
    key_path = tmp_path / "k" / "backup.key"
    monkeypatch.setenv("MEMORY_V4_BACKUP_KEY", str(key_path))
    runs = []
    for _ in range(2):
        rc = cli.main(["backup-key", "create"])
        runs.append((rc, capsys.readouterr()))
    # r3 (Codex r1, point 4): the key and the raw outputs never reach an assertion: the leak check (names of forms)
    # and every fact (booleans, return codes, digests) are computed first; the key itself is then dropped.
    key = key_path.read_bytes()
    forms = {"raw": key.decode("latin-1"), "hex": key.hex(), "hex-prefix": key.hex()[:8],
             "base64": base64.b64encode(key).decode("ascii"),
             "base64url": base64.urlsafe_b64encode(key).decode("ascii")}
    shown = [run.out + run.err for _, run in runs]
    first, second = runs[0][1].out, runs[1][1].out
    key_id, key_digest = backup.backup_key_id(key), sha256(key)
    facts = {"first_rc": runs[0][0], "created": "created:" in first, "path": str(key_path) in first,
             "id": "key id " + key_id in first, "advice": "Copy this key off" in first, "size": len(key),
             "private": private(key_path), "second_rc": runs[1][0], "valid": "exists and is valid" in second,
             "same_id": key_id in second}
    del key, first, second
    leaked = [name for name, form in forms.items() if any(form in text for text in shown)]
    assert leaked == [], leaked
    assert facts == {"first_rc": 0, "created": True, "path": True, "id": True, "advice": True, "size": 32,
                     "private": True, "second_rc": 0, "valid": True, "same_id": True}, facts
    granted = subprocess.run(["icacls", str(key_path), "/grant", "*S-1-5-11:(R)"], capture_output=True, text=True,
                             timeout=60)                  # the test widens ITS key; the product never does
    assert granted.returncode == 0, granted.stdout + granted.stderr      # icacls's own words: a path, no secret
    assert not private(key_path)
    rc = cli.main(["backup-key", "create"])
    refused = capsys.readouterr()
    shown.append(refused.out + refused.err)
    leaked = [name for name, form in forms.items() if any(form in text for text in shown)]
    del forms, shown
    assert leaked == [], leaked
    facts = {"rc": rc, "refused": "refused" in refused.err, "kept": sha256(key_path.read_bytes()) == key_digest}
    del refused
    assert facts == {"rc": 1, "refused": True, "kept": True}, facts


# ------------------------------------------------------------------------------------------------- witnesses (r5)
def test_guard_process_streams_hold_a_print_and_a_descriptor_write_of_the_product(tmp_path, monkeypatch, capfd):
    """W7-P1b r5 (Codex r2 point 2), portable witness of ``Install.process_streams``: while the product runs in
    process, a ``print`` (through the ``sys.stdout`` pytest substituted), a write on ``sys.stderr`` and direct writes
    on the descriptors 1 and 2 (what a child that inherits them does) all land in ``streamed``, where the F1 sweeps
    (``leaks``) find them, and none reaches pytest's capture. The values are NOT registered with the report guard (it
    would fail this witness); a registered value written there is the guard's own witness
    (``test_secret_guard_430``). r6: the values come from the guard's ``witness_value`` (never registered, by name)."""
    from secret_guard_430 import witness_value
    install = Install(tmp_path, monkeypatch)
    values = {name: witness_value("text", f"w7-witness-{name}-") for name in ("print", "stderr", "fd1", "fd2")}
    with install.process_streams():
        print(values["print"])
        sys.stderr.write(values["stderr"] + "\n")
        os.write(1, (values["fd1"] + "\n").encode("ascii"))
        os.write(2, (values["fd2"] + "\n").encode("ascii"))
    reached = capfd.readouterr()
    facts = {name: (leaks([value], *install.streamed) != [], value in reached.out + reached.err)
             for name, value in values.items()}
    assert facts == dict.fromkeys(values, (True, False)), facts      # (found in streamed, reached pytest's capture)


def test_guard_said_shows_only_the_closed_list_of_codes():
    """W7-P1b r5 (Codex r2 point 1), portable witness of ``said``: a 64-character hexadecimal key, a URL-safe token
    and any text outside the closed list ``SAID_CODES`` are shown as their length and digest only (never as they are,
    even when they look like a code); the codes of the list, numbers, booleans and the structure are shown as they
    are. The values are random test values, not registered (``said`` cleans registered ones first): r6, the guard's
    ``witness_value`` (never registered, by name)."""
    from secret_guard_430 import witness_value
    key, token = witness_value("key").hex(), witness_value("token")
    shown = json.dumps(said({"client": "vscode", "status": "restored", "code": "undo_partial", "rc": 1, "ok": False,
                             "key": key, "token": token, "other": "not-a-listed-code"}))
    facts = {"key": key in shown, "token": token in shown, "other": "not-a-listed-code" in shown,
             "codes": all(code in shown for code in ('"vscode"', '"restored"', '"undo_partial"', '"client"')),
             "digests": shown.count("<text ")}
    del key, token
    assert facts == {"key": False, "token": False, "other": False, "codes": True, "digests": 6}, facts


# ------------------------------------------------------------------------------------------------------- F6
def test_windows_f6_only_the_selected_client_file_is_touched(tmp_path, monkeypatch):
    """F6. POSIX: test_setup_clients_410_setup::test_only_the_selected_client_file_is_touched (each accepted client
    selected in turn). The four clients have a file; the client part of ``quickstart --apply`` for ONE of them
    changes that file and nothing else that belongs to the user or to the clients (whole profile compared, our state
    directory apart)."""
    for key in ALL:
        install = Install(tmp_path / key, monkeypatch, claude=True)
        _seed_all(install)
        before = install.client_snapshot()
        _, result = install.install((key,))
        assert _statuses(result) == {key: "applied"}, key
        touched = changed(before, install.client_snapshot())
        assert list(touched) == [install.path(key).relative_to(install.home).as_posix()], (key, list(touched))


def test_windows_f6_json_with_duplicate_keys_is_refused_never_deduplicated(tmp_path, monkeypatch):
    """F6. POSIX: test_setup_clients_410_setup::test_json_with_duplicate_keys_is_refused_not_silently_deduplicated
    (each JSON client of Windows). A client file whose server table appears twice (a rewrite would lose one):
    refused in the plan and by the apply, not one byte of the profile changed; ``uninstall --apply`` leaves it
    alone too."""
    for key in JSON_CLIENTS:
        install = Install(tmp_path / key, monkeypatch)
        table = qs._json_key(client(key))
        doubled = ('{"%s": {"a": {"command": "x"}}, "%s": {"b": {"command": "y"}}}\r\n' % (table, table)).encode()
        install.seed(key, doubled)
        before = install.client_snapshot()
        plan, result = install.install((key,))
        assert plan["clients"][0]["action"] == "refuse-json-duplicate-keys", key
        assert _statuses(result) == {key: "refuse-json-duplicate-keys"}, key
        assert changed(before, install.client_snapshot()) == {} and install.path(key).read_bytes() == doubled, key
        done = install.uninstall("--clients", key, "--apply")
        assert done.rc == 0 and done.out["nothing_to_do"] is True, said((key, done.out))
        assert [item["status"] for item in done.out["clients"]] == ["kept-unreadable"], said((key, done.out["clients"]))
        assert changed(before, install.client_snapshot()) == {}, key


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
