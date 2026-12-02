"""4.3.0, W7: the P7 case of the Windows cell (``windows_cell.py``), adapted from ``scripts/installed_relay_case.py``.

Run by the INSTALLED artifact (the P4 venv) under ``-I -S`` through the product's own isolated launcher
(``memory_os_v4.ops.isolated.windows_argv``: site-packages and the pywin32 paths injected, DLL directory added, D12),
in a console of its own (``CREATE_NEW_CONSOLE``, set by ``windows_cell.py``): the MCP SDK client (``stdio_client``,
which uses pywin32 job objects on Windows) and the relay (started by the same launcher, ``-m
memory_os_v4.ops.relay``) both run under ``-I -S``. The scenario is the 4.1.0 one: connection, round trip, compact
brief, outage (refusal reported, local status), reconnection, no replay. Differences with the POSIX case, all
Windows-specific and declared:

* the server is ``Scripts\\memory-os-v4.exe``, started in a process group of its own; BOTH stops (the outage and the
  final one) are ``CTRL_BREAK_EVENT`` (never ``terminate()``), their exit codes are recorded (documented 0, Q3);
* the facts are read back after the final stop by the installed engine in WRITER mode (server stopped): the read-only
  open stays refused on Windows until P6-W is green (D10, ``readonly_open_unqualified_platform``).

The token is created by the product in a private temporary directory and only ever put in the ``Authorization``
header (never printed, never an argument). Output: one JSON report (``--output``), ``ok`` true only if every step held.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ML_MODULES = ("torch", "sentence_transformers", "transformers", "faiss")
FORBIDDEN_PORTS = (8765, 8799)


def main() -> int:
    if not __debug__:
        raise RuntimeError("Qualification requires assertions enabled; do not use Python -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = {"kind": "wheel", "profile": "lexical", "artifact_sha256": args.sha256,
              "source_commit": args.source_commit, "ok": False,
              "flags": {"isolated": sys.flags.isolated, "no_site": sys.flags.no_site,
                        "dont_write_bytecode": sys.flags.dont_write_bytecode},
              "console_window": None}
    try:
        import ctypes
        report["console_window"] = bool(ctypes.WinDLL("kernel32").GetConsoleWindow())
        assert sys.flags.isolated and sys.flags.no_site, "the case must run under -I -S (D12)"
        report["find_spec"] = {name: (None if importlib.util.find_spec(name) is None else "present")
                               for name in ML_MODULES}
        assert not any(report["find_spec"].values()), "ML package present in the lexical environment"
        import anyio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        import memory_os_v4
        from memory_os_v4.ops import isolated
        from memory_os_v4.ops.auth import create_token, read_token

        prefix = Path(sys.executable).parent.parent.resolve()
        package = Path(memory_os_v4.__file__).resolve()
        assert prefix in package.parents and "site-packages" in package.parts
        dist = importlib.metadata.distribution("memory-os-ai")
        assert dist.version == memory_os_v4.__version__ == args.version
        direct = json.loads(dist.read_text("direct_url.json"))
        assert direct.get("archive_info", {}).get("hashes", {}).get("sha256") == args.sha256
        assert not direct.get("dir_info", {}).get("editable")
        report.update(installed=True, package_path=str(package), version=dist.version)
        relay_argv = isolated.windows_argv(prefix, module="memory_os_v4.ops.relay")
        report["relay_argv_flags"] = relay_argv[1:4]
        with tempfile.TemporaryDirectory(prefix="windows-relay-case-") as directory:
            root = Path(directory)
            token_file = root / "token"
            create_token(token_file)
            token = read_token(token_file)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            assert port not in FORBIDDEN_PORTS
            env = {**os.environ, "MEMORY_V4_DIR": str(root / "store"), "MEMORY_V4_PROJECT": "*",
                   "MEMORY_V4_TOKEN_FILE": str(token_file), "MEMORY_V4_URL": f"http://127.0.0.1:{port}/mcp/",
                   "MEMORY_V4_BUILD_COMMIT": args.source_commit, "MEMORY_V4_OPS_DIR": str(root / "ops"),
                   "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONNOUSERSITE": "1", "PYTHONPATH": "", "PYTHONOPTIMIZE": "0",
                   "MEMORY_V4_RETRIEVAL_PROFILE": "lexical", "MEMORY_V4_STORE_BACKEND": "sqlite_s1"}
            env.pop("MEMORY_V4_EMBED_MODEL", None)    # incompatible with the lexical profile: removed, never 'hash'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def get(path, authenticated=True):
                headers = {"Authorization": f"Bearer {token}"} if authenticated else {}
                request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
                try:
                    with opener.open(request, timeout=1) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as exc:
                    return exc.code, {}

            server_log = (root / "server.log").open("w+")
            relay_log = (root / "relay.log").open("w+")
            stops = report.setdefault("stops", [])

            def stop(process):
                """CTRL_BREAK_EVENT to the server's own group, never terminate(); its code and time recorded."""
                if process.poll() is not None:
                    stops.append({"already_exited": process.returncode})
                    return
                began = time.monotonic()
                os.kill(process.pid, signal.CTRL_BREAK_EVENT)
                try:
                    code = process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()                 # recorded: a stop that did not happen is a failure below
                    code = None
                    process.wait(timeout=10)
                stops.append({"exit_code": code, "seconds": round(time.monotonic() - began, 3)})

            def start():
                process = subprocess.Popen([str(prefix / "Scripts" / "memory-os-v4.exe"), "--transport", "http",
                                            "--host", "127.0.0.1", "--port", str(port), "--warm"],
                                           cwd=root, env=env, stdout=server_log, stderr=server_log,
                                           stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        status, body = get("/ready")
                        if status == 200:
                            assert body["version"] == args.version and body["commit"] == args.source_commit
                            assert get("/health", authenticated=False)[0] == 401
                            marker = body["capabilities"]["retrieval_profile"]
                            assert marker["name"] == "lexical", "server attests another profile"
                            report["profile_attested"] = marker
                            report["store_backend"] = body["capabilities"]["store"]["backend"]
                            assert report["store_backend"] == "sqlite_s1"
                            report["ready"] = True
                            return process
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.2)
                stop(process)
                raise RuntimeError("synthetic installed server did not become ready")

            holder = {"server": start()}
            first_text = "Synthetic packaged relay alpha fact before restart."
            down_text = "Synthetic rejected packaged relay fact while server down."
            after_text = "Synthetic packaged relay beta fact after restart."

            async def scenario():
                params = StdioServerParameters(command=relay_argv[0], args=relay_argv[1:], env=env, cwd=str(root))
                with anyio.fail_after(180):
                    async with stdio_client(params, errlog=relay_log) as (read, write):
                        async with ClientSession(read, write) as session:
                            initialized = await session.initialize()
                            assert initialized.serverInfo.version == args.version
                            report["handshake_version"] = initialized.serverInfo.version
                            names = {tool.name for tool in (await session.list_tools()).tools}
                            assert {"memory_add_facts", "memory_search", "memory_status"} <= names

                            async def add(text):
                                return await session.call_tool("memory_add_facts",
                                                               {"project": "package-probe", "facts": [{"text": text}]})

                            first = await add(first_text)
                            assert not first.isError
                            first_id = json.loads(first.content[0].text)["added"][0]
                            found = await session.call_tool("memory_search", {"project": "package-probe",
                                                                              "query": first_text, "top_k": 5})
                            assert not found.isError and first_id in {
                                h["id"] for h in json.loads(found.content[0].text)["hits"]}
                            report["roundtrip"] = True
                            brief = await session.call_tool("memory_session_brief", {"project": "package-probe"})
                            from memory_os_v4.brief_tokens import counter
                            wire = json.dumps(brief.model_dump(mode="json", by_alias=True, exclude_none=True),
                                              ensure_ascii=False, separators=(",", ":"))
                            data = json.loads(brief.content[0].text)
                            assert not brief.isError and data["mode"] == "compact"
                            assert first_id in {r["id"] for r in data["references"]}
                            report["brief"] = {"ok": True, "bytes": len(wire.encode("utf-8")),
                                               "tokens": counter()(wire)}
                            assert report["brief"]["bytes"] <= 6000 and report["brief"]["tokens"] <= 1500
                            await anyio.to_thread.run_sync(lambda: stop(holder["server"]))
                            with anyio.fail_after(30):
                                down = await add(down_text)
                            assert down.isError and any(word in down.content[0].text.lower()
                                                        for word in ("uncertain", "unreachable", "unavailable"))
                            report["failure_reported"] = True
                            local = await session.call_tool("memory_request_status", {})
                            assert not local.isError and "connection" in json.loads(local.content[0].text)
                            report["local_status_during_outage"] = True
                            holder["server"] = await anyio.to_thread.run_sync(start)
                            with anyio.fail_after(30):
                                after = await add(after_text)
                                status = await session.call_tool("memory_status", {})
                            assert not after.isError and not status.isError
                            after_id = json.loads(after.content[0].text)["added"][0]
                            assert json.loads(status.content[0].text)["counts"]["fact"] == 2
                            report["reconnected"] = True
                            return {first_id, after_id}

            try:
                expected_ids = anyio.run(scenario)
            finally:
                stop(holder["server"])
                server_log.close()
                relay_log.close()
            report["pywin32_loaded"] = sorted(name for name in ("pywintypes", "win32api", "win32job", "win32con")
                                              if name in sys.modules)
            assert len(stops) == 2 and all(s.get("exit_code") == 0 for s in stops), stops
            from memory_os_v4 import Config, MemoryV4
            with MemoryV4(config=Config.lexical(data_dir=str(root / "store"))) as engine:
                rows = [{"id": item.id, "text": item.text, "deleted": bool(item.deleted)}
                        for item in engine.store.items.values() if item.kind == "fact"]
            latest = {row["id"]: row for row in rows}
            live = {key: value for key, value in latest.items() if not value.get("deleted")}
            assert set(live) == expected_ids and {row["text"] for row in live.values()} == {first_text, after_text}
            assert down_text not in {row["text"] for row in rows}
            relay_errors = (root / "relay.log").read_text(encoding="utf-8", errors="replace")
            assert "Attempted to exit cancel scope" not in relay_errors
            assert "an error occurred during closing of asynchronous generator" not in relay_errors
            report.update(no_replay=True, facts=2, clean_shutdown=True, ok=True)
    except Exception as exc:
        report["error"] = type(exc).__name__ + ": " + str(exc)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
