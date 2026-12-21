"""4.4.0, Lot 3 (chantier 2, D9, D24; arbitrages A2, A3, A12, A17, A20/B8): a REAL relay process in front of a REAL
shared HTTP server of this tree (lexical profile), over real OS pipes and the loopback.

Both are child processes (``python -m memory_os_v4.server --transport http`` and ``python -m memory_os_v4.ops.relay``)
with a throwaway environment (``ui_client_440.child_env``: an EPHEMERAL port, never 8765, a throwaway token, store,
ops directory, relay journal directory and HOME). The downstream client is raw JSON-RPC on the relay's stdio, with or
without the exact UI announcement.

What is proved: the stateless HTTP upstream lists everything (A3) and the relay applies the gate for its client, so
that a client without the UI capability sees through the relay exactly what a direct stdio server shows it (D24, A2);
the dashboard crosses HTTP, the relay and the pipes byte for byte (the pinned ``mcp_app.UI_FILES``); resource reads
leave the store and the relay journal untouched. A new lexical module (A12), portable (no OS-specific assertion).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import ui_client_440 as ui
from memory_os_v4 import __version__, mcp_app, models
from memory_os_v4.config import LEXICAL_MARKER
from memory_os_v4.idempotency import raw_args_sha256
from memory_os_v4.ops.auth import read_token
from memory_os_v4.ops.serve import writer_lease_state
from memory_os_v4.sqlite_engine import fingerprint
from memory_os_v4.sqlite_store import APPLICATION_ID, SCHEMA_VERSION, schema_checksums

RELAY_COMMAND = (sys.executable, "-B", "-m", "memory_os_v4.ops.relay")
NOT_UI_ANNOUNCEMENTS = {"none": False, "under-experimental": {"experimental": {mcp_app.UI_EXTENSION: {
    "mimeTypes": [mcp_app.UI_MIME]}}}}


@contextlib.contextmanager
def served(base: Path, *, lease_check: bool = True):
    """The shared HTTP server of this tree, a child process in the throwaway environment of ``base``, once ``/health``
    answers. Yields (env, token, stop): ``stop()`` (run again on exit: a stopped process is left alone) ends it as this
    module always has, ``terminate`` (POSIX: SIGTERM, a clean close of the engine; Windows: ``TerminateProcess``), then
    ``kill`` past 60 s; ``stop(clean=False)`` kills it at once (no close of the engine on any system). With
    ``lease_check`` (the lives of P7-bis), ``stop`` returns its exit code once the writer lease of its store is no
    longer held (``serve.writer_lease_state``, read only): under a venv launcher (Windows) the process stopped is the
    launcher, and the server, its child, ends after it (job closed), so the store is read, or opened again, only once
    that server let it go. Without it (``http_server``, the fixture of the Lot 3 tests: tests-porte-3), the stop is that
    of ad06bc9, terminate, kill past 60 s, wait, and nothing is asserted about the lease."""
    env = ui.child_env(base)
    port = int(env["MEMORY_V4_URL"].rsplit(":", 1)[1].split("/", 1)[0])
    assert port != ui.PRODUCTION_PORT
    errors = base / "server.stderr"
    with open(errors, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-m", "memory_os_v4.server", "--transport", "http",
                                    "--host", "127.0.0.1", "--port", str(port)], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stream)
    token = read_token(base / "token")

    def stop(*, clean: bool = True) -> int:
        (process.terminate if clean else process.kill)()
        try:
            code = process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            code = process.wait()
        if not lease_check:
            return code
        deadline = time.monotonic() + 60
        while (lease := writer_lease_state(env["MEMORY_V4_DIR"])) == "held":
            assert time.monotonic() < deadline, "the writer lease outlives the stopped server"
            time.sleep(0.05)
        assert lease in ("free", "absent"), lease
        return code

    try:
        deadline = time.monotonic() + 120
        while True:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/health",
                                             headers={"Authorization": "Bearer " + token})
            try:
                with urllib.request.urlopen(request, timeout=1) as response:
                    if response.status == 200:
                        break
            except Exception:  # noqa: BLE001 - not listening yet
                pass
            assert process.poll() is None, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            assert time.monotonic() < deadline, errors.read_text(encoding="utf-8", errors="replace")[-3000:]
            time.sleep(0.1)
        yield env, token, stop
    finally:
        stop()


@pytest.fixture
def http_server(tmp_path):
    with served(tmp_path, lease_check=False) as (env, token, _):
        yield env, token, tmp_path


def direct(env, token, method, params=None):
    """One request straight to the HTTP server (stateless: no capability is ever known there)."""
    status, answer = ui.http_rpc(env["MEMORY_V4_URL"], token, ui.request(1, method, params))
    assert status == 200, (method, status)
    return answer["result"]


def through_relay(env, token, announcement, requests):
    """A real relay process, one downstream client announcing ``announcement``: (initialize result, answers)."""
    initialized, answers, errors = ui.stdio_session(env, announcement, requests, command=RELAY_COMMAND,
                                                    name="relay-client-440")
    assert token not in errors                                    # the bearer token never leaves the relay
    return initialized, answers


def tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()} \
        if root.exists() else {}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------- the logical content of a stopped store
DRAWN, CLOCK = "<drawn>", "<clock>"      # a value the server draws at random / reads from the clock
STORE_FILES = ["store.sqlite3", "writer.lock"]
SIDE_FILES = frozenset({"store.sqlite3-wal", "store.sqlite3-shm"})   # SQLite's, left by a stop without a clean close
FORMAT_PRAGMAS = ("application_id", "user_version", "journal_mode", "page_size", "auto_vacuum", "encoding")
INTERNAL_TABLES = frozenset({"schema_migrations", "store_metadata", "receipt_counter", "request_receipts"})
# A mutation without any effect: the SQLite engine's own flush, as a close's. 4.5.0 (Lot 3): no read flushes any more
# (it was ``memory_status``).
FLUSH_PROBE = ("memory_ingest", {"project": "flush", "path": "~", "extensions": [".none"]})       # reads no file
FLUSH_PROBE_SCOPE = json.dumps(["project", "flush"])


def _drawn(value, digits: int) -> str:
    assert isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{digits}}}", value), value
    return DRAWN


def _clock(value) -> str:
    assert isinstance(value, float), value
    return CLOCK


def stored(store: Path, copy: Path) -> dict:
    """The LOGICAL content of the store of a STOPPED server, as stored: every table row by row (so every project, every
    receipt, block, task and change event), the schema, the persistent pragmas of the format (the database header),
    the names of the store's files but SQLite's side files and the bytes of ``writer.lock`` (the lease: never
    written). SQLite opens a COPY of the database and of the WAL that a stop without a clean close leaves (portable:
    the lease is released, ``served``), never the store's own files."""
    names = {path.name for path in store.iterdir()}
    copy.mkdir()
    for name in ("store.sqlite3", "store.sqlite3-wal"):
        if name in names:
            shutil.copyfile(store / name, copy / name)
    connection = sqlite3.connect(copy / "store.sqlite3")
    try:
        state = {"files": sorted(names - SIDE_FILES),
                 "lease": (store / "writer.lock").read_bytes() if "writer.lock" in names else None,
                 "pragmas": [connection.execute(f"PRAGMA {name}").fetchone()[0] for name in FORMAT_PRAGMAS],
                 "schema": [list(row) for row in connection.execute(
                     "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")]}
        tables = [name for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        state["tables"] = {name: [list(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')]
                           for name in tables}
    finally:
        connection.close()
    return state


def marked(tables: dict) -> dict:
    """The tables of ``stored``, documents decoded, with each value the server draws at random (an identifier, a key)
    or reads from the clock replaced by a mark once its form is checked: what any run must find there. A receipt that
    attests the store names THIS store (the ``store_instance_id`` of its ``metadata``)."""
    tables, instance = dict(tables), None
    if "schema_migrations" in tables:
        tables["schema_migrations"] = [[version, checksum, _clock(applied_at)]
                                       for version, checksum, applied_at in tables["schema_migrations"]]
    if "store_metadata" in tables:
        documents = {}
        for key, value in tables["store_metadata"]:
            document = documents[key] = json.loads(value)
            if key == "metadata" and "store_instance_id" in document:
                instance = document["store_instance_id"]
                document["store_instance_id"] = _drawn(instance, 32)
            if key == "change_journal":
                document.update(generation=_drawn(document.get("generation"), 32), key=_drawn(document.get("key"), 64),
                                coverage_start=_clock(document.get("coverage_start")))
        tables["store_metadata"] = documents
    if "request_receipts" in tables:
        receipts = []
        for sequence, scope, request_id, record, checksum in tables["request_receipts"]:
            assert hashlib.sha256(record.encode()).hexdigest() == checksum
            value = json.loads(record)
            assert (value["sequence"], value["scope"], value["request_id"]) == (sequence, scope, request_id)
            if value.get("explicit") is False:              # an implicit receipt: memory._sql_mutation draws its id
                request_id = value["request_id"] = _drawn(request_id, 32)
            if "store_instance_id" in value:
                assert value["store_instance_id"] == instance, value
                value["store_instance_id"] = _drawn(instance, 32)
            value["committed_at"] = _clock(value.get("committed_at"))
            receipts.append([sequence, scope, request_id, value])
        tables["request_receipts"] = receipts
    return tables


def close_receipt(sequence: int) -> list:
    """The receipt (``marked``) that a CLEAN close of the engine writes: ``MemoryV4.close`` -> ``flush`` ->
    ``_sql_mutation``, an implicit receipt of the engine itself (``__engine_internal__``, empty payload, no result)."""
    return [sequence, "__engine_internal__", DRAWN, {
        "committed_at": CLOCK, "explicit": False, "fingerprint": fingerprint("flush", {"args": [], "kwargs": {}}),
        "operation": "flush", "request_id": DRAWN, "scope": "__engine_internal__", "sequence": sequence,
        "state": "complete"}]


def probe_receipt(sequence: int) -> list:
    """The receipt (``marked``) of ``FLUSH_PROBE``: ``execute_request`` -> ``_sql_mutation``, the implicit receipt of
    a mutation sent without ``request_id``, attested (``raw_args_sha256`` and ``store_instance_id``), no result."""
    name, arguments = FLUSH_PROBE
    payload = models.IngestIn(**arguments).model_dump(mode="json", exclude={"request_id", "client_provenance"})
    return [sequence, FLUSH_PROBE_SCOPE, DRAWN, {
        "committed_at": CLOCK, "explicit": False, "fingerprint": fingerprint(name, payload), "operation": name,
        "raw_args_sha256": raw_args_sha256(arguments), "request_id": DRAWN, "scope": FLUSH_PROBE_SCOPE,
        "sequence": sequence, "state": "complete", "store_instance_id": DRAWN}]


def flush_receipts(first: int, clean_close: bool) -> list:
    """What a lifetime that ends with ``FLUSH_PROBE`` then ``stop()`` writes: the probe's receipt, then the close's
    receipt only after a clean close."""
    return [probe_receipt(first)] + ([close_receipt(first + 1)] if clean_close else [])


def assert_internal_writes_only(state: dict, clean_close: bool) -> None:
    """THE named inventory of what a server of this tree writes in a fresh lexical ``sqlite_s1`` store that it opens
    (P1: the identity probe ``memory_request_status {}``, ``server._h_request_status``, never a receipt), flushes
    (``FLUSH_PROBE``) and then closes, when nothing else writes there:

    1. ``SQLiteStore.__init__`` (``sqlite_store``): ``store.sqlite3`` with the pragmas ``application_id`` and
       ``user_version`` and the WAL journal mode, the 8 ``MIGRATIONS`` of a fresh store, recorded in
       ``schema_migrations``; their ``SCHEMA_RETENTION`` seeds ``receipt_counter`` at (1, 0); ``writer.lock`` is the
       lease (``WriterLock``: an empty file, never written, only locked);
    2. ``changes.initialize``: the ``change_journal`` document of ``store_metadata`` (empty journal, floor = high = 0);
    3. ``MemoryV4.__init__`` (``memory``): the ``metadata`` document (``store_instance_id``, lexical marker, version);
    4. ``FLUSH_PROBE`` (``execute_request`` -> ``_sql_mutation``): ``_flush_sql_sources`` rewrites ``metadata`` FROM
       MEMORY (``save_meta``) and writes the dirty access counters (``flush_access``: none here), then
       ``receipt_counter`` at 1 and ``probe_receipt(1)``. That flush is the very one a clean close makes, on every
       system and before any stop: whatever the engine holds in memory only is in the store when the process ends;
    5. only after a CLEAN close (POSIX SIGTERM, exit code 0): ``MemoryV4.close`` -> ``flush`` -> ``_sql_mutation``, the
       same rewrite of ``metadata`` from memory, ``receipt_counter`` at 2 and ``close_receipt(2)``; a stop without a
       clean close (``TerminateProcess``) writes nothing.

    A rewrite of ``metadata`` from memory (4, 5) masks a transient SQL change of that document, which the memory does
    not hold: a lifetime that writes no flush at all (no probe, killed) shows it (the test). Every other table (items
    and their versions in any project, blocks, tasks, change events, explicit receipts, embeddings, legacy imports)
    is empty."""
    tables = marked(state["tables"])
    assert state["files"] == STORE_FILES and state["lease"] == b"", (state["files"], state["lease"])
    assert state["pragmas"][:3] == [APPLICATION_ID, SCHEMA_VERSION, "wal"], state["pragmas"]
    assert tables["schema_migrations"] == [[version, checksum, CLOCK] for version, checksum in schema_checksums()]
    assert tables["store_metadata"] == {
        "change_journal": {"coverage_start": CLOCK, "floor": 0, "generation": DRAWN, "high": 0, "key": DRAWN},
        "metadata": {"retrieval_profile": LEXICAL_MARKER, "store_instance_id": DRAWN, "version": __version__}}
    receipts = flush_receipts(1, clean_close)
    assert tables["request_receipts"] == receipts
    assert tables["receipt_counter"] == [[1, len(receipts)]]
    assert {name: rows for name, rows in tables.items() if name not in INTERNAL_TABLES and rows} == {}


def written(after: dict, expected: dict) -> dict:
    """The tables of ``after`` whose rows are not those of ``expected``: what an assertion names when it fails."""
    return {name: rows for name, rows in after.items() if rows != expected.get(name)} | {
        name: None for name in expected if name not in after}


def test_ui_client_through_a_real_relay_gets_the_delegated_catalog_and_the_pinned_dashboard(http_server):
    env, token, _ = http_server
    full = {tool["name"]: tool for tool in direct(env, token, "tools/list")["tools"]}
    assert mcp_app.APP_TOOLS <= set(full) and len(full) == 25                 # A3: the HTTP upstream lists everything
    initialized, answers = through_relay(env, token, True, [
        ui.request(0, "tools/list"), ui.request(0, "resources/list"), ui.request(0, "resources/templates/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.request(0, "resources/read", {"uri": "ui://memory-os/MARKER-unknown.html"}),
        ui.call(0, mcp_app.OPEN_DASHBOARD, {"project": "relay-ui"})])
    listed, resources, templates, read, unknown, opened = answers
    assert initialized["capabilities"]["extensions"] == {mcp_app.UI_EXTENSION: {}}          # as the server declares
    assert initialized["capabilities"]["resources"] == {"subscribe": False, "listChanged": False}
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert set(tools) == set(full)
    for name in set(full) - {"memory_request_status"}:                         # the relay owns its status descriptor
        assert tools[name] == full[name], name
    for name in mcp_app.UI_TOOLS:
        assert tools[name]["_meta"] == mcp_app.TOOL_META[name]
    assert resources["result"] == direct(env, token, "resources/list")
    assert [r["uri"] for r in resources["result"]["resources"]] == [mcp_app.DASHBOARD_URI]
    assert templates["result"] == {"resourceTemplates": []}
    [content] = read["result"]["contents"]
    assert (content["uri"], content["mimeType"]) == (mcp_app.DASHBOARD_URI, "text/html;profile=mcp-app")
    assert sha256_text(content["text"]) == mcp_app.UI_FILES["dashboard.html"] == sha256_text(mcp_app.dashboard_html())
    assert read["result"] == direct(env, token, "resources/read", {"uri": mcp_app.DASHBOARD_URI})
    assert unknown["error"]["code"] == mcp_app.RESOURCE_NOT_FOUND and "MARKER" not in json.dumps(unknown)
    bootstrap = opened["result"]["structuredContent"]
    assert bootstrap["schema"] == mcp_app.DASHBOARD_SCHEMA and bootstrap["project"] == "relay-ui"
    assert opened["result"]["content"] == [{"type": "text", "text": bootstrap["text"]}]
    assert "_meta" not in opened["result"]                                     # A17: result _meta deferred (none made)


@pytest.mark.parametrize("announcement", sorted(NOT_UI_ANNOUNCEMENTS))
def test_non_ui_client_through_a_real_relay_sees_what_a_direct_stdio_server_shows_it(
        http_server, tmp_path, announcement):
    env, token, _ = http_server
    announced = NOT_UI_ANNOUNCEMENTS[announcement]
    stdio = {tool["name"]: tool for tool in ui.plain_catalog(ui.child_env(tmp_path / "stdio"))}
    full = direct(env, token, "tools/list")["tools"]
    initialized, answers = through_relay(env, token, announced, [
        ui.request(0, "tools/list"), ui.request(0, "resources/list"),
        ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
        ui.call(0, mcp_app.LIST_ITEMS, {"project": "relay-plain"})])
    listed, resources, read, items = answers
    tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
    assert set(tools) == set(stdio) and not set(tools) & mcp_app.UI_TOOLS and len(tools) == 23
    shared_gate = {tool["name"]: tool for tool in mcp_app.present_tools(full, False)}
    for name in set(stdio) - {"memory_request_status"}:                      # the relay owns its status descriptor
        assert tools[name] == stdio[name] == shared_gate[name], name
    assert not any(set(tool.get("_meta") or {}) & {"ui", mcp_app.ANTIGRAVITY_UI} for tool in tools.values())
    assert initialized["capabilities"]["extensions"] == {mcp_app.UI_EXTENSION: {}}     # static declaration
    assert [icon["sizes"] for icon in initialized["serverInfo"]["icons"]] == [["128x128"], ["64x64"]]      # 4.5.0: the logo
    assert not any("icons" in tool for tool in tools.values())                         # on the server only
    assert resources["result"] == {"resources": []}                                    # A2
    [content] = read["result"]["contents"]                                             # still served
    assert sha256_text(content["text"]) == mcp_app.UI_FILES["dashboard.html"]
    assert json.loads(items["result"]["content"][0]["text"])["items"] == []            # hidden, still callable


def test_relay_resource_reads_never_write_the_store_nor_the_relay_journal(tmp_path):
    """Lot 5 (P1, arbitrage P7-bis): the store identity probe that precedes ``ready`` and every relayed request makes
    the server open its store, so the store exists before the first read; what the reads must never do is write there,
    nor make the relay write its journal.

    ONE store, three lifetimes of a server of this tree, the store read OFFLINE after each, logically and globally
    (``stored``: every table, so every project, receipt, block, task and change event; the format, the files, the
    lease). First a WITNESS whose relay only connects (initialize and the identity probe, no request), then flushed
    (``FLUSH_PROBE``) and stopped (``stop()``): its store holds the named internal writes of an open, a flush and a
    close, nothing else (``assert_internal_writes_only``). Then twice a relay that serves the resource reads:

    - KILLED right after them (``stop(clean=False)``, on every system): no flush, no close, so nothing rewrites the
      ``metadata`` document from memory; every SQL write of the reads stands as they wrote it, and the store must be
      the witness's, value for value (identifiers, keys and clocks included);
    - then FLUSHED by the probe and stopped as the witness: whatever the reads left in the engine's memory only is now
      in the store, on every system (a stop on Windows is ``TerminateProcess``, never a clean close); the store must be
      the witness's but for the named writes of this lifetime, the receipts of its probe and of its clean close."""
    reads = [ui.request(0, "resources/list"), ui.request(0, "resources/templates/list"),
             ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
             ui.request(0, "resources/read", {"uri": mcp_app.DASHBOARD_URI}),
             ui.request(0, "resources/read", {"uri": "ui://memory-os/unknown.html"})]
    base = tmp_path / "server"

    def lifetime(requests: list, flushed: bool, number: int) -> tuple[dict, int]:
        """One lifetime on the store of ``base``: the relay serves ``requests``, the probe flushes the engine if
        ``flushed`` and the server is stopped (``flushed``) or killed; (the store as ``stored``, its exit code)."""
        with served(base) as (env, token, stop):
            _, answers = through_relay(env, token, True, requests)
            if flushed:
                result = direct(env, token, "tools/call", {"name": FLUSH_PROBE[0], "arguments": FLUSH_PROBE[1]})
                assert result.get("isError") is not True, result
                assert json.loads(result["content"][0]["text"]) == {"documents": 0, "chunks": 0, "skipped": []}
            code = stop(clean=flushed)
        assert [("error" in answer) for answer in answers] == [False, False, False, False, True][:len(requests)]
        assert tree(base / "relay") == {}                                           # reads are never journaled
        return stored(base / "store", base / f"copy-{number}"), code

    witness, code = lifetime([], True, 0)
    clean_close = code == 0
    assert_internal_writes_only(witness, clean_close)    # the witness: what an open, a flush, a close write, no more
    killed, killed_code = lifetime(reads, False, 1)       # each lifetime is judged before the store opens again
    assert killed_code != 0
    assert written(killed["tables"], witness["tables"]) == {}         # the reads wrote nothing, before any flush
    assert killed == witness                               # nor in the format, the files or the lease
    after_reads, code_again = lifetime(reads, True, 2)
    assert (code_again == 0) == clean_close
    kept = len(witness["tables"]["request_receipts"])
    flushing = after_reads["tables"]["request_receipts"][kept:]
    expected = {**witness["tables"], "request_receipts": witness["tables"]["request_receipts"] + flushing,
                "receipt_counter": [[1, kept + len(flushing)]]}
    assert written(after_reads["tables"], expected) == {}    # nor after the flush, in any table or any project
    assert marked({"store_metadata": after_reads["tables"]["store_metadata"], "request_receipts": flushing})[
        "request_receipts"] == flush_receipts(kept + 1, clean_close)
    assert after_reads == {**witness, "tables": expected}            # nor in the format, the files or the lease
