"""4.4.0 (chantier 3, D10, arbitrages S2, S3, S4, S5, T1): the TEXTS that ``memory_ingest`` and ``memory_migrate_v3``
read, scanned by the single guard call of ``server._dispatch`` before any write.

- ``memory_ingest`` runs in two passes: the scan pass reads every eligible file once (the reads of 4.3.1: POSIX by
  path, Windows below the confined root by confined reads, PDF through ``fitz``) and hands each text to the guard;
  the write pass (the handler of ``TOOL_HANDLERS``) stores exactly those texts and reads no file. One secret anywhere
  refuses the whole call: nothing is stored, no receipt is created; each finding names the relative file and its
  line, never the value (S3). The relay's preflight scans the same files and gets the same verdict.
- ``memory_migrate_v3``: every string of every record of the v3 log is scanned as decoded text, at its line; a
  finding refuses the whole migration; the write pass migrates the log only if its bytes are the scanned ones (S5).
- S4 (revised in 4.5.0): a file changed between the relay's preflight and the call is refused after sending: nothing is
  stored, the server answers ``not_found`` by ID, which closes the relay entry; without that answer it stays ``blocked``.

Lexical engines (``Config.lexical``): the lexical cells, Windows included, run this module (T1). The Windows natives
(``test_windows_*``: junctions, the release of the confined root) are not collected elsewhere, never skipped: they are
removed at the end of the module, as in ``test_winfs_430``. Every credential-shaped value is built at run time.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sys
import types as pytypes

import anyio
import mcp.types as types
import pytest

from memory_os_v4 import Config, MemoryV4, _winfs, migrate, models, secret_guard, server
from memory_os_v4.idempotency import raw_args_sha256
from memory_os_v4.ops.durable_relay import DurableRelay
from memory_os_v4.ops.request_journal import NOT_EXECUTED
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.qualification import result_text

WINDOWS = os.name == "nt"
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"          # github_token
AWS_ID = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL"                        # aws_access_key_id
GOOGLE = "AI" + "za" + "Synth3ticTestValue0nly" + "AbCdEfGh12345"    # google_api_key (AIza + 35)
GENERIC = "password: " + "Synth3tic!"                                 # credential_assignment
URL = "https://synthetic:" + "Synth3tic" + "@example.invalid/x"       # url_credentials
PEM = ("-----BEGIN PRIV" + "ATE KEY-----\n" + "MIIEvQIBADANBgkqhkiG" + "9w0BAQEFAASCBKcwggSj\n"
       + "-----END PRIVATE KEY-----\n")
LOG_NAME = "_conversation_log.jsonl"
ATTESTATION = {"ok", "contract", "store_instance_id", "replay_permitted", "status", "scope", "operation",
               "raw_args_sha256"}
assert len(GOOGLE) == 39


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(server.Path, "home", classmethod(lambda cls: home))
    return home


@pytest.fixture
def outside(tmp_path, monkeypatch, home):
    """A folder under neither root that ``migrate.resolve_under_home`` admits: the fixture's HOME and
    ``MEMORY_WORKSPACE``. The root conftest sets ``MEMORY_WORKSPACE`` to the checkout, and the CI gates put the
    basetemp (hence ``tmp_path``) inside it (``<repo>/.local-qualification``): there a bare ``tmp_path / "outside"``
    is under the workspace and is admitted (CI J0 4.4.0). The workspace is pinned to a sibling folder, so the
    workspace root stays in force and ``outside`` is outside both roots in every environment."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("MEMORY_WORKSPACE", str(workspace))
    folder = tmp_path / "outside"
    for root in (home, workspace):
        assert not folder.resolve().is_relative_to(root.resolve())
    return folder


@pytest.fixture
def engine(tmp_path, monkeypatch, home):
    e = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store")))
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e
    e.close()


def state(engine):
    connection = engine.store._connection
    tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    counts = {table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in tables}
    return counts, sorted(item.id for item in engine.store.all(include_deleted=True)), dict(engine.requests.records)


def disk(root: Path):
    # Size and modification time (no byte read of an open SQLite file: portable to Windows).
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def refused(findings, truncated=False):
    return {"ok": False, "code": "secret_detected", "outcome": "not_started", "retryable": False,
            "catalog": "secret-guard-v2", "findings": findings, "findings_truncated": truncated,
            "error": secret_guard._MESSAGES["secret_detected"]}


def preflight(operation, arguments):
    return server.local_call("memory_request_status", {"operation": operation, "arguments": arguments})


def stored_docs(engine):
    return sorted((item.doc_ref, item.text) for item in engine.store.all(include_deleted=True) if item.kind == "doc")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def spy_reads(monkeypatch):
    """The names of the files actually read: POSIX ``Path.read_text`` (the reads of ingest), Windows
    ``_winfs.read_confined`` (its confined reads), plus ``Path.read_bytes`` everywhere."""
    import pathlib

    seen = []
    real_confined = _winfs.read_confined
    monkeypatch.setattr(_winfs, "read_confined", lambda path, root, **kw: seen.append(str(path)) or
                        real_confined(path, root, **kw))
    for name in ("read_text", "read_bytes"):
        real = getattr(pathlib.Path, name)
        monkeypatch.setattr(pathlib.Path, name, lambda self, *a, real=real, **k: seen.append(str(self)) or
                            real(self, *a, **k))
    return seen


# ------------------------------------------------------------------------------------------------ memory_ingest
def test_a_secret_in_one_file_refuses_the_whole_folder_stores_nothing_and_keeps_the_id_usable(engine, home):
    docs = home / "docs"
    write(docs / "a.txt", "Alpha clean document for the ingest scan.\n")
    write(docs / "sub" / "b.md", "# Notes\nDeploy notes.\nUse " + GH + " for the bot.\n")
    args = {"path": str(docs), "project": "p", "request_id": "ingest-1"}
    before, files_before = state(engine), disk(engine.data_dir)
    expected = refused([{"field": "files.1", "pattern": "github_token", "file": "sub/b.md", "line": 3}])
    assert server.local_call("memory_ingest", args) == expected
    assert preflight("memory_ingest", args) == expected                       # the relay's preflight agrees
    assert state(engine) == before and disk(engine.data_dir) == files_before   # the clean a.txt is NOT stored
    assert server.local_call("memory_list_documents", {"project": "p"})["documents"] == []
    attested = preflight("memory_ingest", {**args, "path": str(docs / "a.txt")})
    query = {"request_id": "ingest-1", "scope": attested["scope"], "operation": "memory_ingest",
             "store_instance_id": attested["store_instance_id"], "raw_args_sha256": raw_args_sha256(args)}
    status = server.local_call("memory_request_status", query)
    assert status["status"] == "not_found" and status["replay_permitted"] is False
    write(docs / "sub" / "b.md", "# Notes\nDeploy notes.\nUse <TOKEN> for the bot.\n")
    done = server.local_call("memory_ingest", args)                             # the same ID, corrected files
    assert done["documents"] == 2 and done["skipped"] == [], done
    assert server.local_call("memory_request_status", query)["status"] == "completed"
    assert {ref for ref, _text in stored_docs(engine)} == {str(docs / "a.txt"), str(docs / "sub" / "b.md")}


def test_every_eligible_file_is_scanned_and_each_finding_names_its_file_and_line(engine, home):
    docs = home / "docs"
    write(docs / "a.txt", "Clean first file.\n")
    write(docs / "b.txt", "first line\n" + AWS_ID + "\n")
    (docs / "c.md").write_bytes(b"one\r\ntwo\r\nthree\r\n" + GENERIC.encode() + b"\r\n")
    write(docs / "d.json", json.dumps({"type": "service_account", "private_key": PEM}))  # literal \n: one line
    write(docs / "e.cfg", "token " + GH + "\n")                                         # not eligible: not read
    write(docs / (GH + ".txt"), "Clean content, dirty name.\n")
    before = state(engine)
    result = server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
    assert result == refused([
        {"field": "files.1", "pattern": "aws_access_key_id", "file": "b.txt", "line": 2},
        {"field": "files.2", "pattern": "credential_assignment", "file": "c.md", "line": 4},
        {"field": "files.3", "pattern": "pem_private_key", "file": "d.json", "line": 1},
        {"field": "files.4.name", "pattern": "github_token"},                 # a dirty name is never echoed
    ])
    assert GH not in json.dumps(result) and AWS_ID not in json.dumps(result)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p", "extensions": [".cfg"]}) == refused(
        [{"field": "files.0", "pattern": "github_token", "file": "e.cfg", "line": 1}])
    assert state(engine) == before


def test_a_single_file_is_named_by_its_own_name(engine, home):
    notes = write(home / "work" / "notes.txt", "Line one.\nLine two.\nThe key is " + AWS_ID + ".\n")
    assert server.local_call("memory_ingest", {"path": str(notes), "project": "p"}) == refused(
        [{"field": "files.0", "pattern": "aws_access_key_id", "file": "notes.txt", "line": 3}])


def test_crlf_and_lone_cr_newlines_count_each_line_once(engine, home):
    docs = home / "docs"
    (docs / "crlf.txt").parent.mkdir(parents=True)
    (docs / "crlf.txt").write_bytes(b"one\r\ntwo\r\n" + GH.encode() + b"\r\n")
    (docs / "cr.txt").write_bytes(b"one\rtwo\rthree\r" + AWS_ID.encode() + b"\r")
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"}) == refused([
        {"field": "files.0", "pattern": "aws_access_key_id", "file": "cr.txt", "line": 4},
        {"field": "files.1", "pattern": "github_token", "file": "crlf.txt", "line": 3},
    ])


def test_a_utf16_or_utf32_file_is_scanned_without_its_nuls_and_refused(engine, home):
    """PowerShell 5.1 (``>``, ``Out-File``) and Notepad "Unicode" write UTF-16LE; read as UTF-8 with errors ignored,
    every ASCII character is followed by a NUL and no rule fires on the text as read, yet the token is stored and
    found again once the NULs are dropped (review of Lot 2). The NUL-free view of each text is scanned too."""
    docs = home / "docs"
    docs.mkdir()
    (docs / "deploy.log").write_bytes(("﻿Starting deploy\nGITHUB_TOKEN=" + GH + "\n").encode("utf-16-le"))
    (docs / "notes.txt").write_bytes(("first line\nkey " + AWS_ID + "\n").encode("utf-32"))
    before, files_before = state(engine), disk(engine.data_dir)
    expected = refused([
        {"field": "files.0", "pattern": "github_token", "file": "deploy.log", "line": 2},
        {"field": "files.0", "pattern": "credential_assignment", "file": "deploy.log", "line": 2},
        {"field": "files.1", "pattern": "aws_access_key_id", "file": "notes.txt", "line": 2},
    ])
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"}) == expected
    assert preflight("memory_ingest", {"path": str(docs), "project": "p"}) == expected
    assert state(engine) == before and disk(engine.data_dir) == files_before and stored_docs(engine) == []


def test_the_notes_of_unread_files_are_scanned_as_names(engine, home, monkeypatch):
    """A file NOT read (here a PDF while ``pymupdf`` is missing) is named by its path in ``skipped``, which the answer
    and its durable receipt store: each note is scanned as a document reduced to its name (``files.<i>.name``, after
    the files read), never echoed (review of Lot 2)."""
    monkeypatch.setitem(sys.modules, "fitz", None)                      # import fitz: ImportError
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    write(docs / (AWS_ID + ".pdf"), "Unread PDF.")
    args = {"path": str(docs), "project": "p", "request_id": "ingest-notes"}
    before = state(engine)
    result = server.local_call("memory_ingest", args)
    assert result == refused([{"field": "files.1.name", "pattern": "aws_access_key_id"}])
    assert AWS_ID not in json.dumps(result) and state(engine) == before
    assert preflight("memory_ingest", args) == result
    (docs / (AWS_ID + ".pdf")).rename(docs / "report.pdf")
    done = server.local_call("memory_ingest", args)
    assert done["documents"] == 1 and len(done["skipped"]) == 1 and "report.pdf: pdf skipped" in done["skipped"][0]


def test_posix_the_whole_path_of_a_file_is_scanned_as_its_name(engine, home):
    """The stored ``doc_ref`` is the whole path of the file: a link resolved under HOME may bring a credential-shaped
    directory the argument does not show. That path is then scanned as the file's name, never echoed."""
    target = home / ("vault-" + GH) / "docs"
    write(target / "a.txt", "Clean alpha document.\n")
    os.symlink(target, home / "docs")
    result = server.local_call("memory_ingest", {"path": str(home / "docs"), "project": "p"})
    assert result == refused([{"field": "files.0.name", "pattern": "github_token"}])
    assert GH not in json.dumps(result) and stored_docs(engine) == []


def fake_fitz(monkeypatch, opened):
    """A ``fitz`` (pymupdf) double: a "PDF" is UTF-8 text whose pages are separated by form feeds; it is opened by
    path (POSIX, as 4.3.1) or from the bytes of a confined read (Windows)."""
    module = pytypes.ModuleType("fitz")

    class Page:
        def __init__(self, text):
            self.text = text

        def get_text(self):
            return self.text

    class Document(list):
        def close(self):
            opened.append("closed")

    def open_(path=None, *, stream=None, filetype=None):
        opened.append("stream" if stream is not None else "path")
        data = stream if stream is not None else Path(path).read_bytes()
        return Document(Page(text) for text in data.decode("utf-8").split("\f"))

    module.open = open_
    monkeypatch.setitem(sys.modules, "fitz", module)


def test_the_text_of_a_pdf_is_scanned_through_fitz(engine, home, monkeypatch):
    opened = []
    fake_fitz(monkeypatch, opened)
    docs = home / "docs"
    write(docs / "clean.pdf", "Page one is clean.\fPage two is clean too.")
    write(docs / "report.pdf", "Page one is clean.\fPage two\nkey " + AWS_ID)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"}) == refused(
        [{"field": "files.1", "pattern": "aws_access_key_id", "file": "report.pdf", "line": 3}])
    assert opened == ["stream" if WINDOWS else "path", "closed"] * 2                # each PDF opened once
    (docs / "report.pdf").unlink()
    opened.clear()
    done = server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
    assert done["documents"] == 1 and opened == ["stream" if WINDOWS else "path", "closed"]
    assert any("Page two is clean too." in text for _ref, text in stored_docs(engine))


def test_nothing_is_written_before_every_file_is_scanned_and_each_file_is_read_once(engine, home, monkeypatch):
    docs = home / "docs"
    for name in ("a.txt", "b.txt", "c.txt"):
        write(docs / name, f"Clean document {name} for the two passes.\n")
    events = []
    real_reads = server._ingest_reads

    def reads(*args, **kwargs):
        for item in real_reads(*args, **kwargs):
            events.append(("read", item[1]))
            yield item
    monkeypatch.setattr(server, "_ingest_reads", reads)
    real_add = engine.add_document
    monkeypatch.setattr(engine, "add_document",
                        lambda name, text, **kw: events.append(("write", name)) or real_add(name, text, **kw))
    seen = spy_reads(monkeypatch)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"})["documents"] == 3
    assert events == [("read", "a.txt"), ("read", "b.txt"), ("read", "c.txt"),
                      ("write", "a.txt"), ("write", "b.txt"), ("write", "c.txt")]
    assert sorted(Path(p).name for p in seen if Path(p).parent.name == "docs") == ["a.txt", "b.txt", "c.txt"]
    events.clear()
    write(docs / "c.txt", "The last file holds " + GH + ".\n")
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"})["code"] == "secret_detected"
    assert events == [("read", "a.txt"), ("read", "b.txt"), ("read", "c.txt")]   # every file scanned, no write


def test_what_is_stored_is_what_was_scanned_never_a_second_read(engine, home, monkeypatch):
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    write(docs / "b.txt", "Clean beta document, scanned before the write.\n")
    real_add = engine.add_document
    changed = []

    def add(name, text, **kwargs):
        if not changed:                     # after the scan, before the first write: b.txt now holds a secret
            write(docs / "b.txt", "Changed after the scan: " + GH + "\n")
            changed.append(name)
        return real_add(name, text, **kwargs)
    monkeypatch.setattr(engine, "add_document", add)
    seen = spy_reads(monkeypatch)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"})["documents"] == 2
    assert changed and [Path(p).name for p in seen if Path(p).name == "b.txt"] == ["b.txt"]   # read once
    texts = [text for _ref, text in stored_docs(engine)]
    assert any("scanned before the write" in text for text in texts) and not any(GH in text for text in texts)


def test_the_preflight_scans_the_same_files_and_otherwise_attests_as_before(engine, home):
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    clean = preflight("memory_ingest", {"path": str(docs), "project": "p"})
    assert clean["ok"] is True and set(clean) == ATTESTATION and clean["operation"] == "memory_ingest"
    missing = preflight("memory_ingest", {"path": str(home / "nope"), "project": "p"})
    assert missing["ok"] is True and set(missing) == ATTESTATION          # as in 4.3.1: paths are the call's
    assert server.local_call("memory_list_documents", {"project": "p"})["documents"] == []
    write(docs / "b.txt", URL + "\n")
    assert preflight("memory_ingest", {"path": str(docs), "project": "p"}) == refused(
        [{"field": "files.1", "pattern": "url_credentials", "file": "b.txt", "line": 1}])
    by_id = server.local_call("memory_request_status", {"request_id": "x", "operation": "memory_ingest",
                                                      "arguments": {"path": str(docs)}})
    assert by_id.get("code") != "secret_detected"                       # a status read by ID scans nothing


def test_path_errors_are_those_of_4_3_1(engine, home, outside):
    missing = str(home / "nope.txt")
    assert server.local_call("memory_ingest", {"path": missing}) == {"ok": False, "error": f"path not found: {missing}"}
    outside = write(outside / "a.txt", "Outside document " + GH + "\n")
    with pytest.raises(ValueError) as caught:
        migrate.resolve_under_home(str(outside))
    assert server.local_call("memory_ingest", {"path": str(outside)}) == {"ok": False, "error": str(caught.value)}
    assert "traversal" in str(caught.value)                             # refused, never read nor scanned


def test_the_write_pass_comes_from_tool_handlers_and_needs_the_scan_pass(engine, home, monkeypatch):
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    with pytest.raises(RuntimeError, match="secret scan"):
        server._h_ingest(engine, models.IngestIn(path=str(docs)))
    with pytest.raises(RuntimeError, match="secret scan"):
        server._h_migrate_v3(engine, models.MigrateV3In(log_path=str(home / LOG_NAME)))
    assert stored_docs(engine) == []
    received = []

    def handler(engine_, args, *, scanned):
        received.append((type(scanned).__name__, [(f.name, text) for f, text in scanned.texts]))
        return {"documents": 0, "chunks": 0, "skipped": []}
    monkeypatch.setitem(server.TOOL_HANDLERS, "memory_ingest", handler)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"})["documents"] == 0
    assert received == [("_ScanPass", [("a.txt", "Clean alpha document.\n")])]


def test_the_log_names_the_field_and_the_rule_never_the_file_the_line_or_the_value(engine, home, caplog):
    caplog.set_level(logging.DEBUG)
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    write(docs / "sub" / "b.md", "x\n" + GH + "\n")
    server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
    preflight("memory_ingest", {"path": str(docs), "project": "p"})
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("secret_guard")]
    assert lines == ["secret_guard refused tool memory_ingest: secret_detected [files.1:github_token]",
                     "secret_guard refused tool memory_request_status (preflight of memory_ingest): secret_detected "
                     "[files.1:github_token]"]
    assert "b.md" not in caplog.text
    for i in range(len(GH) - 7):
        assert GH[i:i + 8] not in caplog.text


def test_findings_stop_at_the_limit_and_the_remaining_files_are_never_read(engine, home, monkeypatch):
    docs = home / "docs"
    for i in range(40):
        write(docs / f"f{i:02d}.txt", "Token " + GH + "\n")
    read = []
    real_reads = server._ingest_reads

    def reads(*args, **kwargs):
        for item in real_reads(*args, **kwargs):
            read.append(item[1])
            yield item
    monkeypatch.setattr(server, "_ingest_reads", reads)
    result = server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
    assert result["findings_truncated"] is True and len(result["findings"]) == 32
    assert result["findings"][31] == {"field": "files.31", "pattern": "github_token", "file": "f31.txt", "line": 1}
    assert read == [f"f{i:02d}.txt" for i in range(33)]                 # the 33rd stops the scan


# -------------------------------------------------------------------------------------------- memory_migrate_v3
def record(*, summary=None, content="Hello.", project="p", **extra):
    rec = {"timestamp": "2026-01-01T00:00:00+00:00", "project": project, "message_count": 1,
           "messages": [{"role": "user", "content": content}], **extra}
    if summary is not None:
        rec["summary"] = summary
    return json.dumps(rec)                       # ensure_ascii, as the v3 writer: non-ASCII as \\uXXXX escapes


def test_a_document_read_in_parts_reports_the_line_of_each_part_and_is_closed():
    closed = []

    def parts(count):
        try:
            for line in range(1, count + 1):
                yield line * 10, "first\nsecond " + GH          # a part's own newlines do not move its line
        finally:
            closed.append(count)

    model = models.MigrateV3In(log_path="old.jsonl")
    found, truncated = secret_guard.DEFAULT.findings(model, [(LOG_NAME, parts(3)), ("b.txt", "x\n" + AWS_ID)])
    assert [f.wire() for f in found] == [
        {"field": "files.0", "pattern": "github_token", "file": LOG_NAME, "line": 10},
        {"field": "files.1", "pattern": "aws_access_key_id", "file": "b.txt", "line": 2},
    ] and truncated is False and closed == [3]
    guard = secret_guard.Guard(max_findings=1)
    found, truncated = guard.findings(model, [("a.txt", AWS_ID), (LOG_NAME, parts(5))])
    assert truncated is True and len(found) == 1 and closed == [3, 5]      # stopped early, closed all the same


def test_a_secret_in_the_v3_log_refuses_the_whole_migration(engine, home):
    log = write(home / "old" / LOG_NAME, "\n".join([
        record(summary="First session.", content="Hello."),
        record(content="Deploy with " + GH),
        record(content="Bye."),
    ]) + "\n")
    args = {"log_path": str(log)}
    before, files_before = state(engine), disk(engine.data_dir)
    expected = refused([{"field": "files.0", "pattern": "github_token", "file": LOG_NAME, "line": 2}])
    assert server.local_call("memory_migrate_v3", args) == expected
    assert preflight("memory_migrate_v3", args) == expected
    assert state(engine) == before and disk(engine.data_dir) == files_before   # not even the clean records
    write(log, "\n".join([record(summary="First session.", content="Hello."), record(content="Deploy with <TOKEN>"),
                          record(content="Bye.")]) + "\n")
    done = server.local_call("memory_migrate_v3", args)
    assert {key: done[key] for key in ("episodes", "summaries", "skipped")} == {"episodes": 3, "summaries": 1,
                                                                                 "skipped": 0}, done


def test_the_v3_log_is_scanned_as_the_decoded_texts_it_stores(engine, home):
    lines = [
        record(content="Token on the next line:\n" + GH),                      # raw JSON: \nghp_ (a literal n before)
        record(content="Hello.", summary="La clé API = Synth3tic!"),        # raw JSON: clé
        record(content="Hello.", project=AWS_ID),                              # the project label is stored too
        '{"messages": [{"content": "' + GOOGLE + '"',                          # malformed: skipped, never stored
        record(content="Hello.", metadata={URL: "a key, scanned too"}),
    ]
    log = write(home / LOG_NAME, "\n".join(lines) + "\n")
    assert "\\u00e9" in log.read_text(encoding="utf-8") and "\\n" + GH in log.read_text(encoding="utf-8")
    assert server.local_call("memory_migrate_v3", {"log_path": str(log)}) == refused([
        {"field": "files.0", "pattern": "github_token", "file": LOG_NAME, "line": 1},
        {"field": "files.0", "pattern": "credential_assignment", "file": LOG_NAME, "line": 2},
        {"field": "files.0", "pattern": "aws_access_key_id", "file": LOG_NAME, "line": 3},
        {"field": "files.0", "pattern": "url_credentials", "file": LOG_NAME, "line": 5},
    ])


def test_only_the_scanned_log_is_migrated(engine, home, monkeypatch):
    log = home / LOG_NAME
    real = engine.migrate_v3

    def racing(path, **kwargs):          # between the scan pass and the write pass
        write(log, record(content="Changed after the scan: " + GH) + "\n")
        return real(path, **kwargs)
    monkeypatch.setattr(engine, "migrate_v3", racing)
    before = state(engine)
    write(log, record(content="Clean when scanned.") + "\n")
    assert server.local_call("memory_migrate_v3", {"log_path": str(log)}) == {"ok": False, "error": migrate.SCAN_STALE}
    log.unlink()                         # absent at the scan, present at the write
    assert server.local_call("memory_migrate_v3", {"log_path": str(log)}) == {"ok": False, "error": migrate.SCAN_STALE}
    assert state(engine) == before


def test_migrate_errors_are_those_of_4_3_1(engine, home, outside):
    missing = str(home / "nope.jsonl")
    assert server.local_call("memory_migrate_v3", {"log_path": missing}) == {"episodes": 0, "summaries": 0, "skipped": 0}
    outside = write(outside / LOG_NAME, record(content=GH) + "\n")
    with pytest.raises(ValueError) as caught:
        migrate.resolve_under_home(str(outside))
    assert server.local_call("memory_migrate_v3", {"log_path": str(outside)}) == {"ok": False, "error": str(caught.value)}
    bad = home / "bad.jsonl"
    bad.write_bytes(record(content="Clean.").encode() + b"\n\xff\xfe\n")
    with pytest.raises(UnicodeDecodeError) as decoding:
        migrate.read_v3_log(str(bad), {})                                  # the read of 4.3.1
    assert server.local_call("memory_migrate_v3", {"log_path": str(bad)}) == {"ok": False, "error": str(decoding.value)}
    folder = home / "folder.jsonl"
    folder.mkdir()
    with pytest.raises(OSError) as opening:
        migrate.read_v3_log(str(folder), {})
    assert server.local_call("memory_migrate_v3", {"log_path": str(folder)}) == {"ok": False, "error": str(opening.value)}
    assert stored_docs(engine) == [] and engine.store.all(include_deleted=True) == []


def test_read_v3_log_parses_only_the_expected_bytes(home):
    log = write(home / LOG_NAME, record(summary="Summary.", content="Hello.") + "\n")
    expected = migrate.read_v3_log(str(log), {})
    assert migrate.read_v3_log(str(log), {}, expected_sha256=migrate.log_digest(log.read_bytes())) == expected
    for stale in ("0" * 64, ""):
        with pytest.raises(ValueError, match="secret_scan_stale"):
            migrate.read_v3_log(str(log), {}, expected_sha256=stale)
    assert migrate.read_v3_log(str(home / "absent.jsonl"), {}, expected_sha256="") == ([], [], 0)


def test_read_v3_log_parses_the_checked_bytes_never_a_second_read(home, monkeypatch):
    """The bytes whose digest is checked are the bytes parsed: the log is never opened again after the check (a
    change in between would be migrated unscanned). Review of Lot 2: a second read by path survived the tests."""
    import pathlib

    log = write(home / LOG_NAME, record(content="Checked before the parse.") + "\n")
    digest = migrate.log_digest(log.read_bytes())
    real = pathlib.Path.read_bytes

    def read_then_change(self):
        data = real(self)
        if self.name == LOG_NAME:            # right after the read, before the parse: the file changes
            self.write_bytes((record(content="Changed after the check: " + GH) + "\n").encode("utf-8"))
        return data
    monkeypatch.setattr(pathlib.Path, "read_bytes", read_then_change)
    episodes, summaries, skipped = migrate.read_v3_log(str(log), {}, expected_sha256=digest)
    parsed = json.dumps([episodes, summaries], default=str)
    assert "Checked before the parse." in parsed and "Changed after the check" not in parsed and GH not in parsed
    assert len(episodes) == 1 and skipped == 0


# -------------------------------------------------------------------------------------- the relay (S2, S4)
@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / "ops" / "relay"))
    return OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "http.token", store_dir=tmp_path / "store",
                       backup_dir=tmp_path / "backup", backup_key=tmp_path / "key", ops_dir=tmp_path / "ops",
                       service_label=None)


class Transport:
    def __init__(self, session):
        self.session = session

    async def submit(self, op, *, replay):
        return await op(self.session)


class Direct:
    """The real ``server.dispatch`` behind the relay (text content, as the MCP server); ``after_preflight`` runs once,
    right after the first preflight answer (a file changed between the preflight and the send)."""

    def __init__(self, after_preflight=None):
        self.calls, self.after_preflight = [], after_preflight

    async def call_tool(self, name, args):
        self.calls.append(name)
        result = server.local_call(name, args)
        if name == "memory_request_status" and "arguments" in args and self.after_preflight is not None:
            self.after_preflight, run = None, self.after_preflight
            run()
        return types.CallToolResult(content=[types.TextContent(type="text", text=result_text(result))])


def relay_call(relay, name, args):
    return anyio.run(relay.call, name, args)


def test_the_relay_refuses_an_ingest_at_its_preflight_and_never_sends_it(engine, home, settings):
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    write(docs / "b.txt", "Line one.\n" + GH + "\n")
    session = Direct()
    relay = DurableRelay(Transport(session), settings)
    try:
        result = relay_call(relay, "memory_ingest", {"path": str(docs), "project": "p"})
        data = result.structuredContent
        assert not result.isError and data["code"] == "secret_detected" and data["attempt_outcome"] == "not_sent"
        assert data["findings"] == [{"field": "files.1", "pattern": "github_token", "file": "b.txt", "line": 2}]
        assert session.calls == ["memory_request_status"]                       # the mutation was never sent
        assert relay.journal.path.read_bytes() == b"" and relay.journal.status()["unresolved_count"] == 0
        assert stored_docs(engine) == []
    finally:
        relay.close()


@pytest.mark.parametrize("again", ["race-1", "race-2"], ids=["same-id", "new-id"])
def test_a_file_changed_after_the_preflight_is_refused_once_stored_nowhere_and_closed(engine, home, settings, again):
    """Arbitrage S4, revised in 4.5.0 (Lot 2), and its operator procedure (``v4/docs/SECRET_GUARD_v1.md``), on the real
    dispatch: the call is refused after sending, its answer given back as it is, nothing is stored; the server, read by
    ID, has no receipt, which closes the attempt; once the file is cleaned, the call completes with the same ID or a new
    one."""
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")
    write(docs / "b.txt", "Clean beta document.\n")
    session = Direct(after_preflight=lambda: write(docs / "b.txt", "Pasted later: " + GH + "\n"))
    relay = DurableRelay(Transport(session), settings)
    args = {"path": str(docs), "project": "p", "request_id": "race-1"}
    try:
        result = relay_call(relay, "memory_ingest", args)
        answer = json.loads(result.content[0].text)
        assert answer == refused([{"field": "files.1", "pattern": "github_token", "file": "b.txt", "line": 1}])
        # One mutation; the second status call is the reading of its receipt.
        assert session.calls == ["memory_request_status", "memory_ingest", "memory_request_status"]
        # v5: ``blocked`` with the mark "not executed" (a relay of 4.4.x keeps it uncertain).
        assert [(r["state"], r.get("result_sha256")) for r in relay.journal.records.values()] == [("blocked", NOT_EXECUTED)]
        assert relay.journal.status()["unresolved_count"] == 0 and stored_docs(engine) == []
        [row] = relay_call(relay, "memory_request_status", {}).structuredContent["recent_completed"]
        assert (row["request_id"], row["outcome"]) == ("race-1", "not_started")
        status = relay_call(relay, "memory_request_status", {"request_id": "race-1"}).structuredContent
        assert status["status"] == "not_found" and status["reason"] == "absence_is_not_nonexecution"
        write(docs / "b.txt", "Pasted later: <TOKEN>\n")
        done = relay_call(relay, "memory_ingest", {**args, "request_id": again})
        assert json.loads(done.content[0].text)["documents"] == 2 and len(stored_docs(engine)) == 2
        assert session.calls.count("memory_ingest") == 2                        # the refused one, then the caller's own
        assert relay.journal.status()["unresolved_count"] == 0
        status = relay_call(relay, "memory_request_status", {"request_id": again}).structuredContent
        assert status["status"] == "completed"
    finally:
        relay.close()


def test_a_file_changed_after_the_preflight_stays_blocked_when_the_receipt_cannot_be_read(engine, home, settings):
    """The rule of 4.4.0 where the confirmation is missing: nothing stored either, but nothing proves it here; the same
    ID is never sent again, a new one completes, and the blocked entry stays."""
    docs = home / "docs"
    write(docs / "a.txt", "Clean alpha document.\n")

    class Unread(Direct):
        async def call_tool(self, name, args):
            if name == "memory_request_status" and "arguments" not in args:
                self.calls.append("receipt")
                raise ConnectionError("cut while the receipt was being read")
            return await super().call_tool(name, args)
    session = Unread(after_preflight=lambda: write(docs / "a.txt", "Pasted later: " + GH + "\n"))
    relay = DurableRelay(Transport(session), settings)
    args = {"path": str(docs), "project": "p", "request_id": "race-1"}
    try:
        assert json.loads(relay_call(relay, "memory_ingest", args).content[0].text)["code"] == "secret_detected"
        assert [r["state"] for r in relay.journal.records.values()] == ["blocked"] and stored_docs(engine) == []
        write(docs / "a.txt", "Pasted later: <TOKEN>\n")
        with pytest.raises(RuntimeError):
            relay_call(relay, "memory_ingest", args)
        assert session.calls.count("memory_ingest") == 1 and stored_docs(engine) == []
        done = relay_call(relay, "memory_ingest", {**args, "request_id": "race-2"})
        assert json.loads(done.content[0].text)["documents"] == 1
        assert sorted(r["state"] for r in relay.journal.records.values()) == ["blocked", "completed"]
        assert relay.journal.status()["unresolved_count"] == 1                  # the blocked entry stays
    finally:
        relay.close()


# ------------------------------------------------------------------------------------------- Windows natives
def test_windows_a_junction_to_an_outside_secret_is_neither_read_nor_refused(engine, home, tmp_path, monkeypatch):
    """Both passes are one: the scan pass walks below THE confined root, never through a junction; a secret outside
    is neither read nor refused, a secret inside is refused and named by its POSIX relative name."""
    import _winapi

    docs = home / "docs"
    write(docs / "a.txt", "Inside clean document for the scan.\r\n")
    outside = tmp_path / "outside"
    write(outside / "secret.txt", "Outside " + GH + "\n")
    _winapi.CreateJunction(str(outside), str(docs / "j"))
    try:
        real_outside = _winfs.directory_final_path(outside)
        seen = spy_reads(monkeypatch)
        result = server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
        assert result.get("ok") is not False and result["documents"] == 1, result
        assert not [p for p in seen if p.startswith(real_outside) or p.startswith(str(outside))], seen
        write(docs / "sub" / "b.txt", "Line one.\r\nInside " + GH + "\r\n")
        assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"}) == refused(
            [{"field": "files.1", "pattern": "github_token", "file": "sub/b.txt", "line": 2}])
        assert not [p for p in seen if p.startswith(real_outside) or p.startswith(str(outside))], seen
    finally:
        os.rmdir(docs / "j")


def test_windows_the_confined_root_is_released_after_a_refusal_and_after_the_findings_limit(engine, home):
    """The scan pass holds the confined root (no FILE_SHARE_DELETE: no rename while held) and releases it when the
    guard stops reading it: after a refusal and after an early stop at the findings limit, the root is renamed at
    once."""
    docs = home / "docs"
    write(docs / "a.txt", "Token " + GH + "\n")
    renamed = docs.with_name("docs-renamed")
    with _winfs.confined_root(docs) as held:                 # the control: a held root cannot be renamed
        assert held.final
        with pytest.raises(OSError):
            os.rename(docs, renamed)
    assert server.local_call("memory_ingest", {"path": str(docs), "project": "p"})["code"] == "secret_detected"
    os.rename(docs, renamed)
    os.rename(renamed, docs)
    for i in range(40):
        write(docs / f"f{i:02d}.txt", "Token " + GH + "\n")
    result = server.local_call("memory_ingest", {"path": str(docs), "project": "p"})
    assert result["findings_truncated"] is True and len(result["findings"]) == 32
    os.rename(docs, renamed)
    os.rename(renamed, docs)


# The tests of the other system are not collected (a skip would block P1 on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
