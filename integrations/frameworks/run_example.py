"""4.5.0, Lot 9: run one framework example against a throwaway Memory OS ai server and record what happened.

    <python with memory-os-ai> run_example.py langgraph --framework-python ENV/bin/python \\
        --output evidence/langgraph.json

This is the only way a framework gets the status "tested" in ``status.json``. Everything is disposable: a temporary
HOME, store, token file and port; a lexical profile; one synthetic fact. The entry is the real output of
``memory-os-admin snippet stdio``. No model is called and no API key exists in the environment: the MCP layer of the
framework is exercised, nothing else. Run it inside a sandbox that cuts the network, name resolution included, and
leaves loopback: it refuses to start anything otherwise, because agent frameworks send telemetry. Each example is run a
second time with the server stopped, and must fail. ``hosts`` starts the relay from the entry printed for each desktop
or server host, with the MCP SDK as the client: it proves the entry, never the application. Nothing reaches the screen
unchecked: the token, and any part of it, is taken out of a log, an error of the server or an exception BEFORE it is
cut and shown. The standard error of the relay goes to a file, and what a library writes on ours (the MCP client logs
what it cannot parse) is kept; both are shown only that way, and only when the run fails.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from typing import NoReturn
import urllib.request

HERE = Path(__file__).resolve().parent
PROJECT = "framework-demo"
WITNESS = "The Lyra demonstration uses the amber runbook since 2026-12-01."
QUERY = "Lyra amber runbook"
UNREACHABLE = "upstream_unavailable"                           # the code the relay gives when its server is unreachable
WITHHELD = "[withheld: the token]"                             # what is shown in place of the token
UNSHOWN = "the run failed, and so did the text that says why"  # shown alone: a second Ctrl-C, for instance
PIECE = 8                                                      # characters of the token (of 43) that count as the token
KEEP = 2000                                                    # characters shown of a log or an error, from its end
FRAMEWORKS = {
    "langgraph": ("langgraph", "langchain", "fastmcp", "mcp"),
    "crewai": ("crewai", "crewai-tools", "mcp"),
    "pydantic-ai": ("pydantic-ai-slim", "fastmcp", "fastmcp-slim", "mcp"),
    "google-adk": ("google-adk", "mcp"),
    "openai-agents": ("openai-agents", "mcp"),
    "claude-agent-sdk": ("claude-agent-sdk", "mcp"),
}
VERSIONS = ("import importlib.metadata as m, json, platform, sys\nfound = {'python': platform.python_version()}\n"
            "for name in sys.argv[1:]:\n    try:\n        found[name] = m.version(name)\n"
            "    except m.PackageNotFoundError:\n        pass\nprint(json.dumps(found))")


STAND_IN = {"claude-agent-sdk": "scripted_messages_api.py"}   # this SDK calls a tool only when a model asks for it


def example_files(name: str) -> list[Path]:
    """The example first, then what it imports from this folder."""
    files = [f"{name.replace('-', '_')}_example.py", "memory_os_entry.py"]
    return [HERE / file for file in files + ([STAND_IN[name]] if name in STAND_IN else [])]


def fingerprint(*paths: Path) -> str:
    """SHA-256 of the files, line endings normalised: an edited example loses its evidence."""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def open_channels() -> list[str]:
    """What still leaves this machine: observed, not assumed. Anything here stops the run."""
    def tcp():
        socket.create_connection(("1.1.1.1", 443), timeout=3).close()

    def udp():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.sendto(b"", ("1.1.1.1", 53))

    def names():
        socket.getaddrinfo("example.com", 443)

    found = []
    for name, attempt in (("tcp", tcp), ("udp", udp), ("names", names)):
        try:
            attempt()
        except OSError:
            continue
        found.append(name)
    return found


def keep_token_private(token: str, *texts: str) -> None:
    if any(scrub(token, text) != text for text in texts):
        raise SystemExit("the token left its file")


def scrub(token: str, text: str) -> str:
    """``text`` with every copy of the token, whole or in part, replaced: pydantic shows the two ends of a long value, a
    log can break a line. The longest parts go first, so that what is left of one is shorter than ``PIECE``."""
    for size in range(len(token), min(PIECE, len(token)) - 1, -1):
        for start in range(len(token) - size + 1):
            text = text.replace(token[start:start + size], WITHHELD)
    return text


def refuse(token: str, message: str, detail: str = "", keep: int = KEEP) -> NoReturn:
    """Stop with ``message`` and the end of ``detail`` (a log, what the server said), the token taken out first."""
    raise SystemExit(message + scrub(token, detail)[-keep:])


def diagnostic(token: str, error: BaseException, said: str = "") -> str | int | None:
    """What may be shown of what stopped a run: a number as it is, any text scrubbed, then ``said``, our standard error.
    A traceback is kept (its end): an exception of the MCP client or of a library can quote the server or the relay."""
    if isinstance(error, SystemExit):
        if error.code is None or isinstance(error.code, int):
            return error.code
        shown = scrub(token, str(error.code))
    else:
        shown = scrub(token, "".join(traceback.format_exception(error)))[-3 * KEEP:]
    return shown + ("\nstandard error of this script:\n" + scrub(token, said)[-KEEP:] if said else "")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    if port == 8765:
        raise SystemExit("refused: 8765 is the default port of a real installation")
    return port


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    """Nothing of the caller but PATH and what Windows needs: no API key, no MEMORY_V4_* setting."""
    kept = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT") if name in os.environ}
    return {**kept, "HOME": str(home), "USERPROFILE": str(home), "TMPDIR": str(home), "TEMP": str(home),
            "TMP": str(home), "LC_ALL": "C", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", **extra}


def start_server(root: Path, env: dict[str, str], port: int, token: str) -> subprocess.Popen:
    log = (root / "server.log").open("wb")
    server = subprocess.Popen([sys.executable, "-m", "memory_os_v4.server", "--transport", "http", "--port", str(port),
                               "--warm"], env=env, stdout=log, stderr=subprocess.STDOUT)
    log.close()
    request = urllib.request.Request(f"http://127.0.0.1:{port}/health", headers={"Authorization": f"Bearer {token}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with opener.open(request, timeout=2) as answer:
                if json.loads(answer.read()).get("engine_loaded") is True:
                    return server
        except OSError:
            time.sleep(0.2)
    server.kill()
    refuse(token, "the throwaway server did not start:\n", (root / "server.log").read_text(errors="replace"))


def snippet(target: str, env: dict[str, str]) -> str:
    return subprocess.run([sys.executable, "-m", "memory_os_v4.ops.cli", "snippet", target], env=env, check=True,
                          capture_output=True, text=True, timeout=60).stdout


async def with_relay(entry: dict, env: dict[str, str], errlog, *calls) -> tuple[list[str], list[str], tuple | None]:
    """The tools, the answers and the first failed call (name, text) got through the relay that ``entry`` starts."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    parameters = StdioServerParameters(command=entry["command"], args=entry["args"], env={**env, **entry["env"]})
    failed = None
    async with stdio_client(parameters, errlog=errlog) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = [tool.name for tool in (await session.list_tools()).tools]
        texts = []
        for name, arguments in calls:
            result = await session.call_tool(name, arguments)
            if result.isError:
                failed = (name, "".join(getattr(part, "text", "") for part in result.content))
                break
            texts.append(result.content[0].text)
    return names, texts, failed


def through_relay(token: str, root: Path, entry: dict, env: dict[str, str], *calls) -> tuple[list[str], list[str]]:
    """:func:`with_relay`, its standard error in a file: what the relay or the server says is shown scrubbed only."""
    log = root / "relay.log"
    with log.open("w", encoding="utf-8", errors="replace") as errlog:
        try:
            names, texts, failed = asyncio.run(with_relay(entry, env, errlog, *calls))
        except Exception as error:                    # an ExceptionGroup of the MCP client too; SystemExit is not one
            errlog.flush()
            refuse(token, "the relay did not answer:\n", "".join(traceback.format_exception(error))
                   + "standard error of the relay:\n" + log.read_text(errors="replace"), keep=3 * KEEP)
    if failed:
        refuse(token, f"{failed[0]} failed: ", failed[1])
    return names, texts


def check_refusal(name: str, returncode: int, output: str) -> str:
    """With the server stopped, an example must fail, and say why: any other crash proves nothing."""
    if returncode == 0:
        raise SystemExit(f"{name} gave an answer with the server stopped:\n" + output[-2000:])
    if UNREACHABLE not in output:
        raise SystemExit(f"{name} failed for another reason than the stopped server:\n" + output[-2000:])
    return UNREACHABLE


def check(tools, status: str, search: str, expected: list[str]) -> dict:
    if sorted(tools) != sorted(expected):
        raise SystemExit("the tools listed are not those of the server: " + ", ".join(sorted(tools)))
    json.loads(status)
    if WITNESS not in json.dumps(json.loads(search), ensure_ascii=False):
        raise SystemExit("memory_search did not return the synthetic fact")
    return {"tools_listed": len(tools), "calls": ["memory_status", "memory_search"], "fact_found": True}


def run(name: str, framework_python: str | None) -> dict:
    """:func:`attempt` with a new token: whatever stops it is shown through :func:`diagnostic`, and so is the record."""
    channels = open_channels()
    if channels:
        raise SystemExit("refused: the network is open (" + ", ".join(channels) + "); run this inside a sandbox")
    token, said, stopped = secrets.token_urlsafe(32), io.StringIO(), UNSHOWN
    with contextlib.redirect_stderr(said):
        try:
            record = attempt(name, framework_python, token)
            keep_token_private(token, json.dumps(record))
            return record
        except BaseException as error:                # a refusal, the MCP client, a library, an interruption
            with contextlib.suppress(BaseException):
                stopped = diagnostic(token, error, said.getvalue())
    raise SystemExit(stopped)                         # out of the handler: no context, nothing raw behind it


def attempt(name: str, framework_python: str | None, token: str) -> dict:
    from memory_os_v4 import __version__

    with tempfile.TemporaryDirectory(prefix="memory-os-frameworks-") as folder:
        root = Path(folder).resolve()
        home = root / "home"
        home.mkdir()
        token_file, port = root / "http.token", free_port()
        token_file.touch(mode=0o600)
        token_file.write_text(token + "\n", encoding="ascii")
        env = clean_env(home, MEMORY_V4_DIR=str(root / "store"), MEMORY_V4_OPS_DIR=str(root / "ops"),
                        MEMORY_V4_TOKEN_FILE=str(token_file), MEMORY_V4_URL=f"http://127.0.0.1:{port}/mcp/",
                        MEMORY_V4_RETRIEVAL_PROFILE="lexical", MEMORY_V4_STORE_BACKEND="sqlite_s1",
                        MEMORY_V4_WORK_STATE="true", MEMORY_V4_MAINTENANCE_MODE="disabled",
                        MEMORY_V4_BM25_PROFILE="scoped_literal", MEMORY_V4_LEXICAL_GUARD_K="3", MEMORY_V4_LOG_FILE="-")
        server = start_server(root, env, port, token)
        try:
            text = snippet("stdio", env)
            keep_token_private(token, text)
            entry_file = root / "memory-os.json"
            entry_file.write_text(text, encoding="utf-8")
            entry = json.loads(text)["mcpServers"]["memory-os-ai"]
            save = {"project": PROJECT, "facts": [{"text": WITNESS, "entities": ["Lyra"]}]}
            expected, _ = through_relay(token, root, entry, clean_env(home), ("memory_add_facts", save))
            record = {"date": datetime.now(timezone.utc).date().isoformat(), "memory_os_ai": __version__,
                      "system": f"{platform.system()} {platform.machine()}", "transport": "stdio, through the relay",
                      "model": "scripted stand-in on loopback" if name in STAND_IN else "none",
                      "outbound_network": "blocked: tcp, udp, name resolution"}
            if name == "hosts":
                from memory_os_v4.ops import client_fragments
                from host_formats import HOSTS, read
                record["code_sha256"] = {path.name: fingerprint(path) for path in (
                    Path(client_fragments.__file__), HERE / "host_formats.py", Path(__file__).resolve())}
                record["entries"] = {}
                for target in (key for key in client_fragments.KEYS if key in HOSTS):
                    printed = snippet(target, env)
                    keep_token_private(token, printed)
                    tools, texts = through_relay(token, root, read(target, printed), clean_env(home),
                                                 ("memory_status", {}),
                                                 ("memory_search", {"query": QUERY, "project": PROJECT}))
                    record["entries"][target] = check(tools, *texts, expected)
                return record
            versions = json.loads(subprocess.run([framework_python, "-c", VERSIONS, *FRAMEWORKS[name]], check=True,
                                                 env=clean_env(home), capture_output=True, text=True).stdout)
            command = [framework_python, str(example_files(name)[0]), str(entry_file), "--query", QUERY,
                       "--project", PROJECT]
            settings = {"env": clean_env(home), "cwd": home, "capture_output": True, "text": True, "timeout": 300}
            done = subprocess.run(command, **settings)
            keep_token_private(token, done.stdout, done.stderr)
            if done.returncode:
                raise SystemExit(f"{name} failed ({done.returncode}):\n" + (done.stdout + done.stderr)[-6000:])
            answer = json.loads(done.stdout.strip().splitlines()[-1])
            server.terminate()
            server.wait(timeout=30)
            stopped = subprocess.run(command, **settings)
            keep_token_private(token, stopped.stdout, stopped.stderr)
            refusal = check_refusal(name, stopped.returncode, stopped.stdout + stopped.stderr)
            return {**record, "versions": versions,
                    "example_sha256": fingerprint(*example_files(name)),
                    **check(answer["tools"], answer["memory_status"], answer["memory_search"], expected),
                    "fails_without_server": True, "error_without_server": refusal}
        finally:
            server.terminate()
            server.wait(timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("name", choices=[*FRAMEWORKS, "hosts"])
    parser.add_argument("--framework-python", help="the Python of the environment where the framework is installed")
    parser.add_argument("--output", type=Path, help="evidence file to create (never overwritten)")
    args = parser.parse_args()
    if args.name != "hosts" and not args.framework_python:
        parser.error("--framework-python is required for a framework")
    text = json.dumps({"subject": args.name, **run(args.name, args.framework_python)}, indent=1) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    print(text, end="")


if __name__ == "__main__":
    main()
