"""4.5.0, Lot 9: the self-hosted hosts, the agent frameworks and the recipes say only what was proven.

- every configuration printed for a host passes the format check of that host (``integrations/frameworks/
  host_formats.py``) on the three platforms, and the check refuses broken ones;
- LibreChat placeholders are refused, for LibreChat only;
- "tested" needs a recorded run: ``status.json`` and the record agree (SHA-256 of the record, versions, pinned install
  line, SHA-256 of the script), and a documented entry has an official page and a date. In the docs, no sentence says
  that we ran a program whose status is not "tested";
- the record of the host entries carries the SHA-256 of the code that prints them: it must be the code of this tree;
- the runner refuses an open network, a token out of its file and a wrong answer; no part of the token leaves it in what
  it shows of the server log, of an MCP error, of an exception or of what a library writes on standard error;
- each example turns off the telemetry and the traces of its framework BEFORE importing it, and the page says what each
  program sends; the n8n node holds read tools only;
- the examples and the recipes never hold a token nor a personal path.

Static and in-process: no port, no child, no network, no framework import. ``integrations/`` is not in the sdist: there,
only the documentation and the fragments are checked.
"""
from __future__ import annotations

import ast
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import types
from urllib.parse import urlsplit

import pytest

from memory_os_v4 import secret_guard
from memory_os_v4.ops import client_fragments as cf

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "integrations" / "frameworks"
PAGE = ROOT / "docs" / "LOCAL_STACKS.md"
DOCS = (PAGE, ROOT / "docs" / "CLIENTS.md", ROOT / "README.md", ROOT / "v4/docs/OPERATIONS.md",
        FOLDER / "README.md")
NEW_HOSTS = ("librechat", "anythingllm", "lm-studio", "jan", "cherry-studio", "llama-cpp")
FRAMEWORKS = ("langgraph", "crewai", "pydantic-ai", "google-adk", "openai-agents", "claude-agent-sdk")
OTHERS = ("open-webui", "n8n", "dify", "ollama", "vllm", "sglang", "mlx-lm")
URL = "http://127.0.0.1:47123/mcp/"
VALUES = {"posix": ("/opt/my venv/bin/python", {"MEMORY_V4_URL": URL, "MEMORY_V4_TOKEN_FILE": "/home/jo/t: #x/http.token",
                                                "MEMORY_V4_OPS_DIR": "/home/jo/\u00e9tat"}),
          "win32": ("C:\\Jo Doe\\python.exe", {"MEMORY_V4_URL": URL, "MEMORY_V4_TOKEN_FILE": "C:\\Jo Doe\\http.token",
                                               "MEMORY_V4_OPS_DIR": "C:\\Jo Doe\\state"})}
# The variables each example must set before it imports its framework, and the modules of that framework.
QUIET = {
    "langgraph": ({"LANGSMITH_TRACING": "false", "LANGSMITH_TRACING_V2": "false", "LANGCHAIN_TRACING": "false",
                   "LANGCHAIN_TRACING_V2": "false"}, {"langchain", "langchain_core", "langgraph", "fastmcp"}),
    "crewai": ({"CREWAI_DISABLE_TELEMETRY": "true", "OTEL_SDK_DISABLED": "true", "CREWAI_TRACING_ENABLED": "false"},
               {"crewai"}),
    "pydantic-ai": ({"OTEL_SDK_DISABLED": "true", "LOGFIRE_SEND_TO_LOGFIRE": "false", "PYDANTIC_AI_NO_BANNER": "1"},
                    {"pydantic_ai", "fastmcp"}),
    "google-adk": ({"OTEL_SDK_DISABLED": "true", "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": "false"}, {"google", "mcp"}),
    "openai-agents": ({"OPENAI_AGENTS_DISABLE_TRACING": "1", "OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA": "0"},
                      {"agents"}),
    "claude-agent-sdk": ({"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1",
                          "DISABLE_ERROR_REPORTING": "1", "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
                          "OTEL_SDK_DISABLED": "true"}, {"claude_agent_sdk"}),
}
OFFICIAL = {
    "librechat": {"www.librechat.ai"}, "anythingllm": {"docs.anythingllm.com"},
    "lm-studio": {"lmstudio.ai", "www.lmstudio.ai"}, "jan": {"docs.jan.ai", "github.com/janhq"},
    "cherry-studio": {"cherryai.com.cn", "github.com/CherryHQ"}, "llama-cpp": {"github.com/ggml-org"},
    "open-webui": {"docs.openwebui.com"}, "n8n": {"docs.n8n.io", "github.com/n8n-io"}, "dify": {"docs.dify.ai"},
    "ollama": {"docs.ollama.com", "ollama.com"}, "vllm": {"docs.vllm.ai"},
    "sglang": {"sgl-project.github.io", "docs.sglang.io"},
    "mlx-lm": {"github.com/ml-explore"}, "langgraph": {"docs.langchain.com"}, "crewai": {"docs.crewai.com"},
    "pydantic-ai": {"pydantic.dev"}, "google-adk": {"adk.dev"}, "openai-agents": {"openai.github.io", "github.com/openai"},
    "claude-agent-sdk": {"code.claude.com"}}
NETWORK = "blocked: tcp, udp, name resolution"
CLAIM = re.compile(r"(?<!not )(?<!never )\b(?:tested|verified|validated|proven|we (?:ran|tried|run)|was run|works with)\b",
                   re.I)


def present() -> bool:
    """False only in an unpacked sdist, which leaves the whole ``integrations/`` folder out."""
    if FOLDER.is_dir():
        return True
    assert not (ROOT / "integrations").exists() and not (ROOT / ".git").exists()
    return False


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"lot9_{name}", FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def registry() -> dict:
    return json.loads((FOLDER / "status.json").read_text(encoding="utf-8"))["entries"]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def example(key: str) -> Path:
    return FOLDER / f"{key.replace('-', '_')}_example.py"


def pin(key: str) -> str | None:
    """The version of the framework in the install line of its example."""
    package = {"pydantic-ai": "pydantic-ai-slim"}.get(key, key)
    found = re.search(rf'"{package}(?:\[\w+\])?==([0-9.]+)"', example(key).read_text(encoding="utf-8"))
    return found and found[1]


def fragment(target: str, platform: str = "linux") -> str:
    python, env = VALUES["win32" if platform == "win32" else "posix"]
    return cf.fragment(target, python, env, platform=platform)


# ------------------------------------------------------------------------------------------------------- formats
@pytest.mark.parametrize("platform", ("darwin", "linux", "win32"))
@pytest.mark.parametrize("target", NEW_HOSTS)
def test_each_configuration_passes_the_format_check_of_its_host(target, platform):
    if not present():
        return
    formats = load("host_formats")
    assert tuple(formats.HOSTS) == NEW_HOSTS
    python, env = VALUES["win32" if platform == "win32" else "posix"]
    assert formats.read(target, fragment(target, platform)) == {
        "command": python, "args": ["-m", "memory_os_v4.ops.relay"], "env": {"MEMORY_V4_CLIENT_ID": target, **env}}


@pytest.mark.parametrize("old, new", [
    ('"mcpServers"', '"servers"'), ('"args"', '"arguments"'), ('"-m"', '"-c"'), ('"/opt/my venv', '"opt/my venv'),
    ('"MEMORY_V4_OPS_DIR"', '"MEMORY_V4_TOKEN"'), ('"MEMORY_V4_OPS_DIR"', '"MEMORY_V4_URL"'), ("\n}\n", "\n"),
    ("{\n", "{\n // comment\n"), ("\n", "\r\n")])
def test_the_json_format_check_is_not_vacuous(old, new):
    if not present():
        return
    formats = load("host_formats")
    for target in NEW_HOSTS[1:]:
        text = fragment(target)
        assert old in text
        with pytest.raises(formats.FormatError) as caught:
            formats.read(target, text.replace(old, new))
        assert "/home/jo" not in str(caught.value) and "/opt" not in str(caught.value)
    for target, text in (("jan", fragment("lm-studio")), ("lm-studio", fragment("jan")),
                         ("jan", fragment("jan").replace("true", "false")), ("jan", fragment("jan").replace("true", "1")),
                         ("anythingllm", fragment("lm-studio"))):
        with pytest.raises(formats.FormatError):
            formats.read(target, text)


def test_a_repeated_json_key_is_refused_by_name():
    if not present():
        return
    formats = load("host_formats")
    text = fragment("jan").replace('   "command":', '   "command": "/opt/other/python",\n   "command":')
    with pytest.raises(formats.FormatError, match="repeats a key"):
        formats.read("jan", text)


@pytest.mark.parametrize("old, new", [
    ("mcpServers:", "mcp_servers:"), ("type: stdio", "type: sse"), ('command: "', "command: '"), ("    env:", "   env:"),
    ('["-m"', "[-m"), ("MEMORY_V4_OPS_DIR", "MEMORY_V4_URL"), ("/opt/my venv", "/opt/${HOME}"), ("\n    env:", "\n\n    env:"),
    ("/opt/my venv", "/opt/{{LIBRECHAT_USER_ID}}")])
def test_the_yaml_format_check_is_not_vacuous(old, new):
    if not present():
        return
    formats = load("host_formats")
    text = fragment("librechat")
    assert old in text
    with pytest.raises(formats.FormatError):
        formats.read("librechat", text.replace(old, new))


@pytest.mark.parametrize("opening", ("${", "{{"))
def test_a_librechat_placeholder_is_refused_for_librechat_only(opening):
    python, env = VALUES["posix"]
    for changed in ({"python": f"/opt/{opening}x/python"}, {"MEMORY_V4_TOKEN_FILE": f"/srv/{opening}x/t"},
                    {"MEMORY_V4_OPS_DIR": f"/srv/{opening}x"}):
        command = changed.pop("python", python)
        with pytest.raises(cf.FragmentError) as caught:
            cf.fragment("librechat", command, {**env, **changed}, platform="linux")
        assert caught.value.code == "fragment_value_refused" and opening not in str(caught.value)
        assert "refused" not in cf.fragment("jan", command, {**env, **changed}, platform="linux")
    assert cf.fragment("librechat", "/opt/$x{y}/python", env, platform="linux")


# -------------------------------------------------------------------------------------------- "tested" needs a run
def status_problems(entries: dict, folder: Path) -> list[str]:
    """Why the registry says more than what was recorded (an empty list: it does not)."""
    problems = []
    for key, entry in entries.items():
        pages = [urlsplit(url) for url in entry["sources"]]
        if not pages or any(page.scheme != "https" or not {page.netloc, "/".join((page.netloc, page.path.split("/")[1]))}
                            & OFFICIAL[key] for page in pages):
            problems.append(f"{key}: no official page")
        if datetime.date.fromisoformat(entry["checked_on"]) > datetime.date.today():
            problems.append(f"{key}: a date in the future")
        if entry["status"] == "documented":
            if entry["evidence"] is not None or "version" in entry or "evidence_sha256" in entry:
                problems.append(f"{key}: documented, with a run")
            continue
        if entry["status"] != "tested":
            problems.append(f"{key}: unknown status")
            continue
        path = folder / str(entry["evidence"])
        if not entry["evidence"] or not path.is_file():
            problems.append(f"{key}: tested without a record")
            continue
        if sha256(path) != entry.get("evidence_sha256"):
            problems.append(f"{key}: the record is not the registered one")
        record = json.loads(path.read_text(encoding="utf-8"))
        files = [example(key).name, "memory_os_entry.py"]
        model = "none"
        if key == "claude-agent-sdk":
            files.append("scripted_messages_api.py")
            model = "scripted stand-in on loopback"
        digest = hashlib.sha256(b"".join((folder / name).read_bytes().replace(b"\r\n", b"\n") for name in files))
        if not (record["subject"] == key and record["fact_found"] is True and record["tools_listed"] > 0
                and record["calls"] == ["memory_status", "memory_search"] and record["outbound_network"] == NETWORK
                and record["fails_without_server"] is True and record["model"] == model):
            problems.append(f"{key}: the record is not a successful, isolated run")
        if record["example_sha256"] != digest.hexdigest():
            problems.append(f"{key}: the script changed after its run")
        package = {"pydantic-ai": "pydantic-ai-slim"}.get(key, key)
        if not entry.get("version") == record["versions"].get(package) == pin(key):
            problems.append(f"{key}: the versions differ")
        if entry["checked_on"] < record["date"]:
            problems.append(f"{key}: checked before its run")
    return problems


def units(text: str) -> list[str]:
    """The table rows, the list items and the paragraphs of a page, each on one line: a sentence may be cut by a wrap."""
    found, current = [], []
    for line in [*text.splitlines(), ""]:
        if not line.strip() or re.match(r"\s*(?:[-*#|]|\d+\.)", line):
            found.append(" ".join(current))
            current = []
        if line.lstrip().startswith(("|", "#")):                                          # a row stands alone
            found.append(line.strip())
        elif line.strip():
            current.append(line.strip())
    return [unit for unit in [*found, " ".join(current)] if unit]


def claim_problems(text: str, entries: dict) -> list[str]:
    """The sentences that say we ran a program whose status is not ``tested``."""
    return [f"{key}: {sentence}" for unit in units(text) for sentence in re.split(r"(?<=[.!?;:])\s+", unit)
            if CLAIM.search(sentence) for key, entry in entries.items() if entry["status"] != "tested"
            and re.search(rf"(?<![\w.]){re.escape(entry['name'])}(?!\w)", sentence, re.I)]


def test_the_registry_says_tested_only_with_a_recorded_run():
    if not present():
        return
    entries = registry()
    assert set(entries) == {*NEW_HOSTS, *FRAMEWORKS, *OTHERS}
    assert status_problems(entries, FOLDER) == []
    assert {key for key, entry in entries.items() if entry["status"] == "tested"} <= set(FRAMEWORKS)
    runner = load("run_example")
    assert set(runner.FRAMEWORKS) == set(FRAMEWORKS)
    assert {p.stem for p in (FOLDER / "evidence").iterdir()} == {
        "hosts", *(key for key in FRAMEWORKS if entries[key]["status"] == "tested")}


def host_problems(record: dict, code: dict) -> list[str]:
    """Why the record of the host entries does not prove the fragments that this code prints."""
    found = []
    if record["code_sha256"] != code:
        found.append("the code changed after the run")
    if (record["subject"], record["model"], record["outbound_network"]) != ("hosts", "none", NETWORK):
        found.append("not an isolated run")
    if set(record["entries"]) != set(NEW_HOSTS) or any(
            run != {"tools_listed": run["tools_listed"], "calls": ["memory_status", "memory_search"], "fact_found": True}
            or not run["tools_listed"] > 0 for run in record["entries"].values()):
        found.append("an entry did not answer")
    return found


def test_the_record_of_the_host_entries_is_the_one_of_this_code():
    """Edit ``client_fragments.py``, ``host_formats.py`` or ``run_example.py``: run ``run_example.py hosts`` again."""
    if not present():
        return
    path = FOLDER / "evidence/hosts.json"
    code = {file.name: sha256(file) for file in (Path(cf.__file__), FOLDER / "host_formats.py", FOLDER / "run_example.py")}
    record = json.loads(path.read_text(encoding="utf-8"))
    assert host_problems(record, code) == []
    assert json.loads((FOLDER / "status.json").read_text(encoding="utf-8"))["hosts_evidence_sha256"] == sha256(path)
    assert host_problems(record, {**code, "client_fragments.py": "0" * 64}) == ["the code changed after the run"]
    assert host_problems({**record, "outbound_network": "open"}, code) == ["not an isolated run"]
    for run in ({"tools_listed": 0}, {"fact_found": False}, {"calls": []}):
        entries = {**record["entries"], "jan": {**record["entries"]["jan"], **run}}
        assert host_problems({**record, "entries": entries}, code) == ["an entry did not answer"]


def test_the_page_names_the_version_the_records_carry():
    if not present():
        return
    versions = {json.loads(path.read_text(encoding="utf-8"))["memory_os_ai"] for path in (FOLDER / "evidence").iterdir()}
    for path in (PAGE, FOLDER / "README.md"):
        found = re.search(r"The records carry the version of Memory OS ai written in them: ([0-9.]+),",
                          " ".join(path.read_text(encoding="utf-8").split()))
        assert found and {found[1]} == versions, path.name


# ------------------------------------------------------------------------------------------------------ the runner
def test_the_runner_refuses_an_open_network(monkeypatch):
    if not present():
        return
    runner = load("run_example")

    def refuse(*args, **kwargs):
        raise PermissionError(1, "blocked")

    class Datagram:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def sendto(self, *args):
            return Datagram.send()

        send = staticmethod(refuse)

    fake = types.SimpleNamespace(create_connection=refuse, getaddrinfo=refuse, socket=Datagram, AF_INET=0, SOCK_DGRAM=0)
    monkeypatch.setattr(runner, "socket", fake)
    assert runner.open_channels() == []
    monkeypatch.setattr(runner, "start_server", lambda *args: pytest.fail("a server was started"))
    for name, where, attribute in (("tcp", fake, "create_connection"), ("names", fake, "getaddrinfo"),
                                   ("udp", Datagram, "send")):
        with monkeypatch.context() as patch:
            answer = (lambda *args, **kwargs: types.SimpleNamespace(close=lambda: None))
            patch.setattr(where, attribute, staticmethod(answer) if where is Datagram else answer)
            assert runner.open_channels() == [name]
            with pytest.raises(SystemExit, match="the network is open"):
                runner.run("hosts", None)


def test_the_runner_refuses_a_token_out_of_its_file_and_a_wrong_answer():
    if not present():
        return
    runner = load("run_example")
    runner.keep_token_private("t0ken", "a path", "")
    with pytest.raises(SystemExit, match="left its file"):
        runner.keep_token_private("t0ken", "a path", "printed t0ken here")
    source = (FOLDER / "run_example.py").read_text(encoding="utf-8")
    for call in ("keep_token_private(token, printed)", "keep_token_private(token, text)",
                 "keep_token_private(token, done.stdout, done.stderr)",
                 "keep_token_private(token, stopped.stdout, stopped.stderr)",
                 "keep_token_private(token, json.dumps(record))",
                 "check_refusal(name, stopped.returncode, stopped.stdout + stopped.stderr)"):
        assert source.count(call) == 1, call
    assert runner.check_refusal("x", 1, "memory_status failed: upstream_unavailable: ...") == "upstream_unavailable"
    with pytest.raises(SystemExit, match="gave an answer"):
        runner.check_refusal("x", 0, "upstream_unavailable")
    with pytest.raises(SystemExit, match="another reason"):
        runner.check_refusal("x", 1, "ImportError: no module")
    found = json.dumps({"results": [{"text": runner.WITNESS}]})
    assert runner.check(["a", "b"], "{}", found, ["b", "a"])["fact_found"] is True
    for tools, status, search in ((["a"], "{}", found), (["a", "b"], "{}", '{"results": []}')):
        with pytest.raises(SystemExit):
            runner.check(tools, status, search, ["a", "b"])
    with pytest.raises(ValueError):
        runner.check(["a"], "not JSON", found, ["a"])


FAKE = "fAKE-t0ken-" + "Q7" * 16                  # an obvious fake, as long as a real one: never a real token


def hidden(token: str, shown) -> bool:
    """No piece of 8 characters of the token is in ``shown``: a cut, by us or by a library, leaves a part of it."""
    return isinstance(shown, str) and not any(token[start:start + 8] in shown for start in range(len(token) - 7))


def test_a_part_of_the_token_is_taken_out_too():
    """Cut by a library, broken over two lines, quoted: no piece is shown, and a piece is enough to refuse a record."""
    if not present():
        return
    runner = load("run_example")
    for text in (FAKE[:20] + "..." + FAKE[-20:], FAKE[:21] + "\n" + FAKE[21:], FAKE[:21] + " |\n| " + FAKE[21:], FAKE[5:],
                 FAKE[:-5], FAKE * 2, FAKE[3:11], repr(FAKE.encode()), json.dumps({"a": [f"Bearer {FAKE}"]})):
        assert not hidden(FAKE, text) and hidden(FAKE, runner.scrub(FAKE, f"<{text}>")), text
        with pytest.raises(SystemExit, match="left its file"):
            runner.keep_token_private(FAKE, "a path", text)
    assert runner.scrub(FAKE, f"a {FAKE} b {FAKE[:7]}") == f"a {runner.WITHHELD} b {FAKE[:7]}"
    with pytest.raises(SystemExit) as stopped:                    # taken out BEFORE the cut: not even 7 characters stay
        runner.refuse(FAKE, "", FAKE + "x" * (runner.KEEP - 7))
    assert FAKE[-7:] not in stopped.value.code


def test_the_runner_never_shows_the_token_of_the_server_log(tmp_path, monkeypatch):
    """The server stops at once and its log holds the token, cut in two by the end shown: none of it is shown."""
    if not present():
        return
    runner = load("run_example")

    class Stopped:
        def __init__(self, command, stdout, **kwargs):
            stdout.write(b"boot\nAuthorization: Bearer " + FAKE.encode() + b"\n" + b"x" * (runner.KEEP - 30))

        def poll(self):
            return 1

        def kill(self):
            pass

    monkeypatch.setattr(runner.subprocess, "Popen", Stopped)
    with pytest.raises(SystemExit) as stopped:
        runner.start_server(tmp_path, {}, 1, FAKE)
    shown = stopped.value.code
    assert "did not start" in shown and runner.WITHHELD[-12:] in shown and hidden(FAKE, shown)
    assert FAKE[len(FAKE) // 2:] in (tmp_path / "server.log").read_text()[-runner.KEEP:]     # the cut does fall in it


def fake_mcp(monkeypatch, outcome):
    """The MCP client of the runner, replaced: the relay writes the token on its standard error, then ``outcome``."""
    import contextlib

    import mcp
    import mcp.client.stdio

    @contextlib.asynccontextmanager
    async def stdio_client(parameters, errlog):
        errlog.write(f"relay: sent Bearer {FAKE}\n")
        if isinstance(outcome, BaseException):
            raise outcome
        yield None, None

    class Session:
        def __init__(self, *streams):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            pass

        async def list_tools(self):
            return types.SimpleNamespace(tools=[types.SimpleNamespace(name="memory_status")])

        async def call_tool(self, name, arguments):
            return outcome

    monkeypatch.setattr(mcp.client.stdio, "stdio_client", stdio_client)
    monkeypatch.setattr(mcp, "ClientSession", Session)


def test_the_runner_never_shows_the_token_of_an_mcp_error(tmp_path, monkeypatch):
    if not present():
        return
    runner = load("run_example")
    entry = {"command": "python", "args": [], "env": {}}
    error = types.SimpleNamespace(isError=True, content=[types.SimpleNamespace(text=f"refused: Bearer {FAKE}")])
    fake_mcp(monkeypatch, error)
    with pytest.raises(SystemExit) as stopped:
        runner.through_relay(FAKE, tmp_path, entry, {}, ("memory_status", {}))
    assert stopped.value.code == f"memory_status failed: refused: Bearer {runner.WITHHELD}"
    fine = types.SimpleNamespace(isError=False, content=[types.SimpleNamespace(text="{}")])
    fake_mcp(monkeypatch, fine)
    assert runner.through_relay(FAKE, tmp_path, entry, {}, ("memory_status", {})) == (["memory_status"], ["{}"])


@pytest.mark.parametrize("error", (RuntimeError(f"upstream said {FAKE}"),
                                   ExceptionGroup("tasks", [ValueError(f"header Bearer {FAKE}")])))
def test_the_runner_never_shows_the_token_of_an_exception(tmp_path, monkeypatch, error):
    """An exception of the MCP client, a group of them too, and the standard error of the relay are scrubbed."""
    if not present():
        return
    runner = load("run_example")
    fake_mcp(monkeypatch, error)
    with pytest.raises(SystemExit) as stopped:
        runner.through_relay(FAKE, tmp_path, {"command": "python", "args": [], "env": {}}, {}, ("memory_status", {}))
    shown = stopped.value.code
    assert shown.startswith("the relay did not answer") and "relay: sent Bearer [withheld" in shown
    assert type(error.exceptions[0] if isinstance(error, ExceptionGroup) else error).__name__ in shown
    assert hidden(FAKE, shown)


def test_whatever_stops_a_run_is_shown_without_the_token(monkeypatch):
    """The last guard: an exception anywhere in a run, or a refusal that quotes the token, goes out scrubbed."""
    if not present():
        return
    runner = load("run_example")
    seen = []

    def explode(root, env, port, token):
        seen.append(token)
        raise ExceptionGroup("tasks", [OSError(f"cannot send {token}")])

    monkeypatch.setattr(runner, "open_channels", lambda: [])
    monkeypatch.setattr(runner, "free_port", lambda: 1)
    monkeypatch.setattr(runner, "start_server", explode)
    with pytest.raises(SystemExit) as stopped:
        runner.run("hosts", None)
    token, = seen
    assert hidden(token, stopped.value.code) and f"OSError: cannot send {runner.WITHHELD}" in stopped.value.code
    monkeypatch.setattr(runner, "start_server", lambda root, env, port, token: runner.refuse(token, "said ", token))
    with pytest.raises(SystemExit) as stopped:
        runner.run("hosts", None)
    assert stopped.value.code == "said " + runner.WITHHELD
    assert runner.diagnostic(FAKE, SystemExit(2)) == 2 and runner.diagnostic(FAKE, SystemExit(f"x {FAKE}")) == (
        "x " + runner.WITHHELD)
    assert hidden(FAKE, runner.diagnostic(FAKE, KeyboardInterrupt(FAKE)))
    for code in (FAKE.encode(), ("said", FAKE)):                  # the interpreter prints any code that is not a number
        assert hidden(FAKE, runner.diagnostic(FAKE, SystemExit(code)))
    source = (FOLDER / "run_example.py").read_text(encoding="utf-8")
    prints = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)
              and isinstance(node.func, ast.Name) and node.func.id == "print"]
    assert len(prints) == 1 and "sys.stderr" not in source and "errlog=errlog" in source    # the record, checked
    assert "read_text()[-" not in source and "content[0].text}" not in source       # the two raw emissions of v3


def test_what_a_library_writes_on_standard_error_is_shown_scrubbed_only(monkeypatch, capsys):
    """The MCP client logs what it cannot parse: with no logging set up, Python writes that on OUR standard error."""
    if not present():
        return
    import logging

    runner = load("run_example")
    seen = []

    def log_then(outcome):
        def start_server(root, env, port, token):
            seen.append(token)
            logging.lastResort.handle(logging.LogRecord("mcp", logging.ERROR, "", 0, f"cannot parse {token}", (), None))
            raise outcome
        return start_server

    monkeypatch.setattr(runner, "open_channels", lambda: [])
    monkeypatch.setattr(runner, "free_port", lambda: 1)
    for outcome, first in ((OSError("closed"), "Traceback"), (SystemExit("closed"), "closed")):
        monkeypatch.setattr(runner, "start_server", log_then(outcome))
        with pytest.raises(SystemExit) as stopped:
            runner.run("hosts", None)
        shown = stopped.value.code
        assert capsys.readouterr() == ("", "")
        assert shown.startswith(first) and f"cannot parse {runner.WITHHELD}" in shown and hidden(seen[-1], shown)


def test_a_failure_while_the_diagnostic_is_made_shows_nothing_else(monkeypatch):
    """A second Ctrl-C there would otherwise leave with the first exception as its context, printed raw."""
    if not present():
        return
    runner = load("run_example")

    def fail(name, framework_python, token):
        raise OSError(f"cannot send {token}")

    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "open_channels", lambda: [])
    monkeypatch.setattr(runner, "attempt", fail)
    monkeypatch.setattr(runner, "diagnostic", interrupted)
    with pytest.raises(BaseException) as stopped:
        runner.run("hosts", None)
    assert isinstance(stopped.value, SystemExit) and stopped.value.__context__ is None
    assert stopped.value.code == runner.UNSHOWN


def test_a_record_that_holds_a_part_of_the_token_is_not_returned(monkeypatch):
    if not present():
        return
    runner = load("run_example")
    monkeypatch.setattr(runner, "open_channels", lambda: [])
    monkeypatch.setattr(runner, "attempt", lambda name, framework_python, token: {"versions": {"mcp": token[:20]}})
    with pytest.raises(SystemExit) as stopped:
        runner.run("hosts", None)
    assert stopped.value.code == "the token left its file"


# ------------------------------------------------------------------------------------------ telemetry and traces
def quiet_before_import(source: str, modules: set[str]) -> dict:
    """The constant variables a script sets in ``os.environ`` before its first import of ``modules``."""
    found, constants = {}, {}
    for node in ast.parse(source).body:
        names = ({alias.name for alias in node.names} if isinstance(node, ast.Import) else
                 {node.module} if isinstance(node, ast.ImportFrom) else set())
        if {name.split(".")[0] for name in names} & (modules | {"memory_os_entry"}):
            return found
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            constants[node.targets[0].id] = ast.literal_eval(node.value)
        elif isinstance(node, ast.Assign):
            found.update((target.slice.value, node.value.value) for target in node.targets
                         if ast.unparse(target).startswith("os.environ["))
        elif isinstance(node, ast.Expr) and ast.unparse(node).startswith("os.environ.update("):
            found.update(constants[node.value.args[0].id])
    return found


@pytest.mark.parametrize("key", FRAMEWORKS)
def test_each_example_turns_off_telemetry_and_traces_before_the_import(key):
    if not present():
        return
    variables, modules = QUIET[key]
    source = example(key).read_text(encoding="utf-8")
    assert quiet_before_import(source, modules) == variables
    comment = " ".join(line[2:] for line in source.splitlines() if line.startswith("# "))
    assert "BEFORE the import" in comment and "off" in comment
    first = source.index("os.environ")
    assert quiet_before_import("import crewai\n" + source[first:], {"crewai"}) == {}      # the order is checked


def test_the_advice_never_turns_the_telemetry_back_on():
    if not present():
        return
    claude = " ".join(example("claude-agent-sdk").read_text(encoding="utf-8").split())
    assert "remove ``env``" not in claude and "**QUIET})" in claude
    assert "the two ``ANTHROPIC_`` values only: keep the rest of ``env``" in claude
    assert "KEEP the two tracing lines below" in " ".join(example("openai-agents").read_text(encoding="utf-8").split())


# What each row of the telemetry table must say: the default, then every phrase a reader relies on.
TABLE = {
    "OpenAI Agents SDK": ("**yes**", "as soon as the SDK knows any key, **whatever the engine, a local one included**",
                          "`OPENAI_API_KEY`, `set_default_openai_key()`, `set_default_openai_client()` or a tracing key",
                          "**results of the tools, so the content of your memory**",
                          "always `OPENAI_AGENTS_DISABLE_TRACING=1`", "/v0.27.0/src/agents/tracing/processors.py"),
    "CrewAI": ("**yes**", "so the content of your memory", "`CREWAI_DISABLE_TELEMETRY=true` **and**",
               "`CREWAI_TRACING_ENABLED=false`", "never write `tracing=True`"),
    "Claude Agent SDK": ("**yes**", "`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`"),
    "LangGraph": ("no", "so the content of your memory", "`LANGSMITH_TRACING=false` and `LANGCHAIN_TRACING_V2=false`"),
    "PydanticAI": ("no", "tool arguments and results", "do not instrument it; `PYDANTIC_AI_NO_BANNER=1`"),
    "Google ADK": ("no", "`ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`; `adk telemetry disable`"),
    "n8n": ("**yes**", "`N8N_DIAGNOSTICS_ENABLED=false`", "`N8N_VERSION_NOTIFICATIONS_ENABLED=false`",
            "`N8N_TEMPLATES_ENABLED=false`"),
    "AnythingLLM": ("**yes**", "`DISABLE_TELEMETRY=true`"),
    "vLLM": ("**yes**", "`VLLM_NO_USAGE_STATS=1` or `DO_NOT_TRACK=1`"),
    "LM Studio": ("update check", "its policy says no telemetry"),
    "Open WebUI": ("version check", "`ENABLE_VERSION_UPDATE_CHECK=False`"),
    "Dify": ("**yes**", "`CHECK_UPDATE_URL` empty", "`NEXT_TELEMETRY_DISABLED=1`"),
    "Jan": ("no, asked at first launch", "PostHog EU"),
    "LibreChat": ("no", "Langfuse receives conversations once its keys are set", "`LANGFUSE_TRACING_ENABLED=false`"),
    "Ollama": ("**yes**", "never the prompts of a local model", "`OLLAMA_NO_CLOUD=1`"),
    "Cherry Studio": ("**yes**", "its policy says not the conversations", "Settings > Data Settings > Privacy Settings",
                      "https://github.com/CherryHQ/cherry-studio/blob/v2.2.8/PRIVACY.md"),
    "llama.cpp, SGLang, MLX-LM": ("not verified", "and do not say that there is none"),
}


def test_the_page_says_what_each_program_sends():
    text = PAGE.read_text(encoding="utf-8")
    section = text.split("## What these tools send by default", 1)[1].split("\n## ", 1)[0]
    rows = {line.split("|")[1].strip(): line for line in section.splitlines()
            if line.startswith("| ") and not line.startswith("| Program ")}
    assert list(rows) == list(TABLE)
    for name, (default, *phrases) in TABLE.items():
        assert rows[name].split("|")[2].strip().startswith(default), name
        for phrase in phrases:
            assert phrase in rows[name], (name, phrase)
        assert "](https://" in rows[name], name
    flat = " ".join(section.split())
    for phrase in ("**whatever a memory tool returns is then in the hands of that program**",
                   "If it uses a remote model, the model provider receives that content too; none of the settings below "
                   "changes this", "gives the key of that client, even a made-up one, to the trace exporter, which posts "
                   "to OpenAI and not to your engine", "Always set `OPENAI_AGENTS_DISABLE_TRACING=1`",
                   "copy those lines too", "Pages read on 2026-12-17"):
        assert phrase in flat, phrase


def test_the_recipes_give_read_tools_only():
    flat = " ".join(PAGE.read_text(encoding="utf-8").split())
    for phrase in ('Under "Tools to Include", choose **Selected** and keep `memory_search` and `memory_status`',
                   "Never give `memory_forget`, `memory_consolidate` or `memory_compact` to a workflow",
                   "In the application, enable only `memory_search` and `memory_status`",
                   "fill **Function Name Filter List** with `memory_search, memory_status`",
                   "limit **Access** to the right people"):
        assert phrase in flat, phrase


def test_every_example_stops_on_a_failed_call():
    """Read in the source (no framework here): each answer goes through the common check, or the library raises."""
    if not present():
        return
    entry = load("memory_os_entry")
    entry.need_success("memory_status", False, "fine")
    with pytest.raises(SystemExit, match="memory_status failed: upstream_unavailable"):
        entry.need_success("memory_status", True, "upstream_unavailable")
    for key, checks in {
            "langgraph": ('need_success(f"memory_{key}", message.status != "success", message.text)',),
            "crewai": ('need_success(name, isinstance(body, dict) and body.get("ok") is False, text)',
                       'body = {"ok": False}', 'answer(tools, "memory_status")', 'answer(tools, "memory_search",'),
            "google-adk": ('need_success(name, "error" in answer or bool(answer.get("isError")), answer)',),
            "openai-agents": ('need_success(name, answer.model_dump(by_alias=True).get("isError", False), ',),
            "claude-agent-sdk": ('need_success("the connection", server["status"] != "connected", server["status"])',
                                 'need_success("a tool call", bool(block.is_error), block.content)')}.items():
        source = example(key).read_text(encoding="utf-8")
        for check in checks:
            assert source.count(check) == 1, (key, check)
    assert "toolset.direct_call_tool(" in example("pydantic-ai").read_text(encoding="utf-8")


def test_a_tested_status_without_its_proof_is_refused(tmp_path):
    if not present():
        return
    entries = registry()
    assert status_problems({"jan": {**entries["jan"], "status": "tested"}}, FOLDER) == ["jan: tested without a record"]
    assert status_problems({"jan": {**entries["jan"], "status": "works"}}, FOLDER) == ["jan: unknown status"]
    for sources in ([], ["https://example.com/jan"], ["http://docs.jan.ai/"], ["https://github.com/other/jan"]):
        assert status_problems({"jan": {**entries["jan"], "sources": sources}}, FOLDER) == ["jan: no official page"]
    assert status_problems({"jan": {**entries["jan"], "checked_on": "2999-01-01"}}, FOLDER) == [
        "jan: a date in the future"]
    entry = entries["langgraph"]
    assert status_problems({"langgraph": {**entry, "status": "documented"}}, FOLDER)
    assert status_problems({"langgraph": {**entry, "version": "9.9.9"}}, FOLDER) == ["langgraph: the versions differ"]
    (tmp_path / "evidence").mkdir()
    names = ("langgraph_example.py", "memory_os_entry.py", "evidence/langgraph.json")
    for name in names:
        (tmp_path / name).write_bytes((FOLDER / name).read_bytes())
    assert status_problems({"langgraph": entry}, tmp_path) == []
    record = json.loads((FOLDER / names[2]).read_text(encoding="utf-8"))
    for change in ({"memory_os_ai": "9.9.9"}, {"versions": {**record["versions"], "mcp": "9"}}, {"system": "Linux"}):
        (tmp_path / names[2]).write_text(json.dumps({**record, **change}), encoding="utf-8")
        assert status_problems({"langgraph": entry}, tmp_path) == ["langgraph: the record is not the registered one"]
    for change in ({"model": "claude-opus"}, {"outbound_network": "open"}, {"fact_found": False},
                   {"fails_without_server": False}, {"tools_listed": 0}):
        (tmp_path / names[2]).write_text(json.dumps({**record, **change}), encoding="utf-8")
        assert "langgraph: the record is not a successful, isolated run" in status_problems({"langgraph": entry}, tmp_path)
    (tmp_path / names[2]).write_bytes((FOLDER / names[2]).read_bytes())
    with (tmp_path / names[0]).open("ab") as handle:
        handle.write(b"# edited\n")
    assert status_problems({"langgraph": entry}, tmp_path) == ["langgraph: the script changed after its run"]


def test_no_doc_calls_tested_what_was_not_run():
    if not present():
        return
    entries = registry()
    for path in DOCS:
        assert claim_problems(path.read_text(encoding="utf-8"), entries) == [], path.name
    for line in ("| Jan | tested |", "LM Studio was tested on macOS", "Tested with Ollama and LangGraph",
                 "We ran the last\nversion of Jan", "jan is tested", "Verified with\nCherry Studio"):
        assert claim_problems(line, entries), line
    assert claim_problems("| LangGraph | tested |\nJan was not tested", entries) == []


def test_the_status_tables_are_the_registry():
    if not present():
        return
    entries = registry()
    for path, keys in ((PAGE, (*NEW_HOSTS, *FRAMEWORKS)), (FOLDER / "README.md", FRAMEWORKS)):
        rows = [[cell.strip() for cell in line.strip("|").split("|")]
                for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("| ")]
        for key in keys:
            row, = [cells for cells in rows if cells[0].partition(" (")[0] == entries[key]["name"]
                    and cells[-1] != "What to do" and entries[key]["status"] in cells]
            assert (pin(key) if key in FRAMEWORKS else "documented") in row, key


# ------------------------------------------------------------------------------------------------- pages and scripts
def test_the_page_names_every_target_and_the_limits():
    text = PAGE.read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for target in NEW_HOSTS:
        assert f"`{target}`" in text and target in cf.KEYS
    for phrase in ("the token is never in a configuration nor on a command line",
                   "is refused with 421", "We do not offer a switch that relaxes the `Host` check",
                   "These programs run the **model**. They are not the place where you connect your memory",
                   "Streamable HTTP only", "only the MCP layer of each framework was exercised",
                   "you should not put a proxy that rewrites `Host` in front of the server",
                   "on macOS with Python 3.11", "never uses a model: a scripted stand-in on loopback",
                   "every user of that LibreChat reads and writes the same one", "keep it on loopback",
                   "quit Jan before you edit the file", "Start the Memory OS ai server first",
                   "An example that you start by hand is not filtered",
                   "Never give `memory_forget`, `memory_consolidate` or `memory_compact` to a workflow"):
        assert phrase in flat, phrase
    assert "Memory OS AI" not in text and secret_guard.DEFAULT.scan_text(text) == []
    node, = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])["nodes"]
    assert node["type"] == "@n8n/n8n-nodes-langchain.mcpClientTool"
    assert node["typeVersion"] == 1.4 and "credentials" not in node
    assert node["parameters"] == {
        "endpointUrl": "http://127.0.0.1:8765/mcp/", "serverTransport": "httpStreamable", "authentication": "bearerAuth",
        "include": "selected", "includeTools": ["memory_search", "memory_status"]}


@pytest.mark.parametrize("platform", ("darwin", "linux", "win32"))
def test_the_safety_notes_of_the_new_targets(platform):
    notes = {target: cf.help_text(target, platform) for target in NEW_HOSTS}
    for target, phrase in (("librechat", "a second top-level mcpServers key would replace the first"),
                           ("librechat", "a container has neither this Python nor this token file"),
                           ("anythingllm", "a container has neither this Python nor this token file"),
                           ("anythingllm", "add only the memory-os-ai entry to it (keep your other servers)"),
                           ("lm-studio", "add only the memory-os-ai entry to it (keep your other servers)"),
                           ("jan", "quit Jan, then add only the memory-os-ai entry under mcpServers"),
                           ("cherry-studio", "check that the server is on"),
                           ("llama-cpp", "keep llama-server on loopback, anyone who reaches it can call the tools")):
        assert phrase in notes[target], (target, phrase)
    assert not any("0.0.0.0" in text for text in notes.values())


def test_the_scripts_hold_no_token_and_no_personal_path():
    if not present():
        return
    for path in sorted(p for p in FOLDER.rglob("*") if p.suffix in (".py", ".json", ".md")):
        text = path.read_text(encoding="utf-8")
        assert secret_guard.DEFAULT.scan_text(text) == [], path.name
        for personal in ("/Users/", "/home/", "memory-os-local", "dev450", "/private/tmp"):
            assert personal not in text, (path.name, personal)
        if path.suffix == ".py":
            ast.parse(text, feature_version=(3, 11))
    for key in FRAMEWORKS:
        text = (FOLDER / f"{key.replace('-', '_')}_example.py").read_text(encoding="utf-8")
        assert "load_entry(args.entry)" in text and "memory-os-admin snippet stdio > memory-os.json" in text
        assert "No model, no API key." in text and "http.token" not in text and "TOKEN" not in text
