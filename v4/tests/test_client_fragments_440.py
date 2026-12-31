"""4.4.0, Lot 4 (chantier 5, arbitrages C1-C6): ``ops/client_fragments.py``, the fragments to paste for Hermes Agent,
Goose, OpenCode (schema V2), Cline (CLI) and any stdio client; the hint of ``quickstart`` and the ``fragment-clients``
entry of ``uninstall``.

What is proven here, on every system (a lexical module: no engine, no network, no child, no port; nothing is written
outside ``tmp_path``; the platform of a fragment is a PARAMETER, so the Windows forms are rendered and checked on any
host and no native test is needed):

- the targets are the contract ones and stay OUT of ``clients.CLIENTS`` (W5 pin, doctor areas, P5W): no module that
  checks, writes or removes a client imports the registry of fragments (C1);
- each fragment is exact, byte for byte, for 5 targets x {darwin, linux, win32}, with its documented location;
- the command is the relay of every client and the environment is exactly the relay triplet plus the label, inside
  ``quickstart.RELAY_ENV`` (C4); the token is never in a fragment, nothing is read nor run while rendering;
- YAML without a YAML library (C2): every scalar is ``json.dumps(value, ensure_ascii=True)``, matched against the
  closed grammar of the double-quoted scalars it may produce, decoded by an independent decoder written from the YAML
  escapes, and the two YAML fragments are rebuilt by an independent reader of the subset they use;
- the value rule refuses the whole fragment for any character of the explicit ranges (the shared constant), outside
  the BMP, an empty or too long value, a relative path, an ephemeral interpreter, a foreign URL, a secret; the message
  names the field and the code point, never the value;
- the texts of ``snippet`` (standard error) and of section 1b of ``setup`` (refusal in line, never raised).
The PyYAML proof is run OUTSIDE pytest (no test may import ``yaml``: D15, no new skip).
"""
from __future__ import annotations

import ast
import builtins
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import subprocess

import pytest

from memory_os_v4 import _winfs, secret_guard
from memory_os_v4.ops import client_fragments as cf
from memory_os_v4.ops import clients, quickstart, uninstall
from memory_os_v4.ops.settings import OpsSettings

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "v4/src/memory_os_v4"
SOURCE = PACKAGE / "ops/client_fragments.py"
PLATFORMS = ("darwin", "linux", "win32")
REGISTRY = ("claude-code", "claude-desktop", "codex", "vscode", "cursor", "antigravity", "gemini-cli", "grok", "zed",
            "devin", "windsurf")
URL = "http://127.0.0.1:47123/mcp/"
POSIX = {"python": "/opt/venv/bin/python", "MEMORY_V4_URL": URL,
         "MEMORY_V4_TOKEN_FILE": "/home/jo/.config/memory-os/http.token",
         "MEMORY_V4_OPS_DIR": "/home/jo/.local/state/memory-os"}
WINDOWS = {"python": "C:\\Users\\Jo Doe\\venv\\Scripts\\python.exe", "MEMORY_V4_URL": URL,
           "MEMORY_V4_TOKEN_FILE": "C:\\Users\\Jo Doe\\.config\\memory-os\\http.token",
           "MEMORY_V4_OPS_DIR": "C:\\Users\\Jo Doe\\.local\\state\\memory-os"}
# The escaped forms, written out (a JSON/YAML double-quoted string doubles each backslash).
WINDOWS_ESCAPED = {"python": "C:\\\\Users\\\\Jo Doe\\\\venv\\\\Scripts\\\\python.exe",
                   "MEMORY_V4_TOKEN_FILE": "C:\\\\Users\\\\Jo Doe\\\\.config\\\\memory-os\\\\http.token",
                   "MEMORY_V4_OPS_DIR": "C:\\\\Users\\\\Jo Doe\\\\.local\\\\state\\\\memory-os"}
HOST_OS = "win32" if _winfs.WINDOWS else "linux"
HOST = WINDOWS if _winfs.WINDOWS else POSIX
RELAY = ["-m", "memory_os_v4.ops.relay"]
# The patterns of test_readme_claims_440.py (copied: each test module stands alone).
HOOK_WIRING = re.compile(r"""SessionStart|session-start|stop-nudge|["']hooks["']|\.claude[/\\]{1,2}settings""")
NAMES_THE_SNIPPET = re.compile(r"AGENTS\.md|agents[-_]md", re.I)
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"   # synthetic, built by concatenation (never a real one)
WITNESS = "W1tness" + "TokenValue" + "0nly4Tests"


def env_of(values: dict) -> dict:
    return {name: values[name] for name in cf.ENV_KEYS}


def render(target: str, values: dict = POSIX, platform: str = "linux", **changes) -> str:
    values = {**values, **changes}
    return cf.fragment(target, values["python"], env_of(values), platform=platform)


def refusal(target: str, values: dict = POSIX, platform: str = "linux", **changes) -> cf.FragmentError:
    with pytest.raises(cf.FragmentError) as caught:
        render(target, values, platform, **changes)
    return caught.value


def settings_in(root) -> OpsSettings:
    """Settings below ``root`` (``tmp_path``, or a ``PurePosixPath`` for the POSIX form on any host)."""
    return OpsSettings(url=URL, token_file=root / "cfg" / "http.token", store_dir=root / "store",
                       backup_dir=root / "backups", backup_key=root / "cfg" / "backup.key",
                       ops_dir=root / "ops", service_label=None)


# ------------------------------------------------------------------------------------------- targets, boundary (C1)
def test_the_targets_are_the_contract_ones_and_stay_out_of_the_registry():
    assert cf.KEYS == ("hermes", "goose", "opencode", "cline", "librechat", "anythingllm", "lm-studio", "jan",
                       "cherry-studio", "llama-cpp", "stdio")                     # six hosts added by 4.5.0 (Lot 9)
    assert tuple(spec.key for spec in cf.FRAGMENTS) == cf.KEYS
    assert tuple(c.key for c in clients.CLIENTS) == REGISTRY                      # the 11 clients, unchanged
    assert not set(cf.KEYS) & set(REGISTRY)
    assert not {"roo", "roo-code", "roocode", "kilo", "agents-md"} & set(cf.KEYS)   # D21; the snippet is not a client
    for key in cf.KEYS:
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key)                          # a relay journal label (client id)
    assert len({spec.name for spec in cf.FRAGMENTS}) == len(cf.KEYS)
    assert {spec.fmt for spec in cf.FRAGMENTS} == set(cf._RENDERERS)


def _imports(path: Path, *, modules_only: bool = False) -> set[str]:
    """The modules a file imports (``.clients``, ``json``...) and, unless ``modules_only``, each imported name joined
    to its module (``.client_fragments`` for ``from . import client_fragments``)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            found.add(base)
            if not modules_only:
                found.update((f"{base}.{alias.name}" if node.module else base + alias.name) for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_no_doctor_area_and_no_module_that_checks_writes_or_removes_a_client_sees_the_fragments():
    """The guard of rule T3 and of P5W: doctor's ``client:<key>`` and ``connection:<key>`` areas come from
    ``clients.CLIENTS`` only, which stays the 11 clients; the registry of fragments is imported only by quickstart
    (the hint of ``client_unknown``), the CLI (``snippet``, ``setup`` section 1b) and export-md (the shared ranges)."""
    importers = {path.relative_to(PACKAGE).as_posix() for path in PACKAGE.rglob("*.py") if path != SOURCE
                 and any(name.endswith("client_fragments") for name in _imports(path))}
    assert importers <= {"ops/quickstart.py", "ops/cli.py", "ops/export_md.py"}, importers
    assert "ops/quickstart.py" in importers
    for name in ("ops/doctor.py", "ops/connection_proof.py", "ops/clients.py", "ops/uninstall.py"):
        assert "client_fragments" not in {n.rsplit(".", 1)[-1] for n in _imports(PACKAGE / name)}, name
    doctor = (PACKAGE / "ops/doctor.py").read_text(encoding="utf-8")
    assert "for client in platform_clients():" in doctor and 'f"client:{client.key}"' in doctor


def test_the_module_is_pure_standard_library_and_package_only():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    allowed = {"__future__", "collections.abc", "dataclasses", "json", "ntpath", "pathlib", "posixpath", "re", "sys",
               ".clients", ".quickstart", ".settings", ".sqlite_runtime", "..secret_guard"}
    assert _imports(SOURCE, modules_only=True) - allowed == set()
    assert {name for name in _imports(SOURCE) if name.startswith(".clients.")} == {
        ".clients.SERVER", ".clients.WINDOWS_OS", ".clients.relay_command", ".clients.normalize_platform"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not {"open", "os", "subprocess", "yaml", "environ", "getenv"} & (names | attributes)
    assert not {"read_text", "read_bytes", "write_text", "write_bytes", "mkdir", "stat"} & attributes
    text = SOURCE.read_text(encoding="utf-8")
    assert not HOOK_WIRING.search(text) and not NAMES_THE_SNIPPET.search(text)
    assert "Not in ``clients.CLIENTS`` on purpose (C1)" in " ".join(cf.__doc__.split())


# ------------------------------------------------------------------------------------------------- exact fragments
HERMES = """mcp_servers:
  memory-os-ai:
    command: "<PY>"
    args: ["-m", "memory_os_v4.ops.relay"]
    env:
      MEMORY_V4_CLIENT_ID: "hermes"
      MEMORY_V4_URL: "<URL>"
      MEMORY_V4_TOKEN_FILE: "<TF>"
      MEMORY_V4_OPS_DIR: "<OPS>"
"""
GOOSE = """extensions:
  memory-os-ai:
    name: "memory-os-ai"
    type: stdio
    cmd: "<PY>"
    args: ["-m", "memory_os_v4.ops.relay"]
    envs:
      MEMORY_V4_CLIENT_ID: "goose"
      MEMORY_V4_URL: "<URL>"
      MEMORY_V4_TOKEN_FILE: "<TF>"
      MEMORY_V4_OPS_DIR: "<OPS>"
    enabled: true
    timeout: 300
"""
OPENCODE = """{
 "mcp": {
  "servers": {
   "memory-os-ai": {
    "type": "local",
    "command": [
     "<PY>",
     "-m",
     "memory_os_v4.ops.relay"
    ],
    "environment": {
     "MEMORY_V4_CLIENT_ID": "opencode",
     "MEMORY_V4_URL": "<URL>",
     "MEMORY_V4_TOKEN_FILE": "<TF>",
     "MEMORY_V4_OPS_DIR": "<OPS>"
    }
   }
  }
 }
}
"""
MCP_SERVERS = """{
 "mcpServers": {
  "memory-os-ai": {
   "command": "<PY>",
   "args": [
    "-m",
    "memory_os_v4.ops.relay"
   ],
   "env": {
    "MEMORY_V4_CLIENT_ID": "<ID>",
    "MEMORY_V4_URL": "<URL>",
    "MEMORY_V4_TOKEN_FILE": "<TF>",
    "MEMORY_V4_OPS_DIR": "<OPS>"
   }
  }
 }
}
"""
LIBRECHAT = HERMES.replace("mcp_servers:", "mcpServers:").replace('"hermes"', '"librechat"').replace(
    "    command:", "    type: stdio\n    command:")
JAN = MCP_SERVERS.replace("<ID>", "jan").replace("   }\n  }", '   },\n   "active": true\n  }')
TEMPLATES = {"hermes": HERMES, "goose": GOOSE, "opencode": OPENCODE, "librechat": LIBRECHAT, "jan": JAN,
             **{key: MCP_SERVERS.replace("<ID>", key)
                for key in ("cline", "anythingllm", "lm-studio", "cherry-studio", "llama-cpp", "stdio")}}
LIBRECHAT_FILE = "librechat.yaml of your LibreChat server"
CHERRY_MENU = "Settings > MCP > MCP Servers > Add > Import from JSON"
LLAMA_FILE = "--mcp-servers-config FILE of llama-server: save the fragment as a file of your own and pass its path"
WHERE = {
    "posix": {"hermes": "~/.hermes/config.yaml", "goose": "~/.config/goose/config.yaml",
              "opencode": "~/.config/opencode/opencode.json (or opencode.jsonc)",
              "cline": "~/.cline/data/settings/cline_mcp_settings.json (Cline CLI)",
              "librechat": LIBRECHAT_FILE, "cherry-studio": CHERRY_MENU, "llama-cpp": LLAMA_FILE,
              "anythingllm": "~/.config/anythingllm-desktop/storage/plugins/anythingllm_mcp_servers.json",
              "lm-studio": "~/.lmstudio/mcp.json", "jan": "~/.local/share/Jan/data/mcp_config.json",
              "stdio": "the MCP configuration of your client, for any client that launches stdio servers"},
    "win32": {"hermes": "the configuration file of the Hermes folder %LOCALAPPDATA%\\hermes\\ (the folder is documented, "
                        "not the Windows file name: nothing guessed)",
              "goose": "%APPDATA%\\Block\\goose\\config\\config.yaml",
              "opencode": "no Windows location documented, nothing guessed: the OpenCode configuration file you use",
              "cline": "no Windows location documented, nothing guessed: the Cline CLI documents "
                       "~/.cline/data/settings/cline_mcp_settings.json",
              "librechat": LIBRECHAT_FILE, "cherry-studio": CHERRY_MENU, "llama-cpp": LLAMA_FILE,
              "anythingllm": "%APPDATA%\\anythingllm-desktop\\storage\\plugins\\anythingllm_mcp_servers.json",
              "lm-studio": "%USERPROFILE%\\.lmstudio\\mcp.json", "jan": "%APPDATA%\\Jan\\data\\mcp_config.json",
              "stdio": "the MCP configuration of your client, for any client that launches stdio servers"},
}
# The two hosts whose documented macOS folder is not the one of Linux.
WHERE_MACOS = {
    "anythingllm": "~/Library/Application Support/anythingllm-desktop/storage/plugins/anythingllm_mcp_servers.json",
    "jan": "~/Library/Application Support/Jan/data/mcp_config.json"}


def expected(target: str, platform: str) -> str:
    if platform == "win32":
        assert {k: WINDOWS[k].replace("\\", "\\\\") for k in WINDOWS_ESCAPED} == WINDOWS_ESCAPED
        py, tf, ops = (WINDOWS_ESCAPED[k] for k in ("python", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR"))
    else:
        py, tf, ops = (POSIX[k] for k in ("python", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR"))
    return (TEMPLATES[target].replace("<PY>", py).replace("<URL>", URL).replace("<TF>", tf)
            .replace("<OPS>", ops))


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("target", tuple(TEMPLATES))
def test_the_fragment_is_exact_with_its_documented_location(target, platform):
    values = WINDOWS if platform == "win32" else POSIX
    text = render(target, values, platform)
    assert text == expected(target, platform)
    assert text.isascii() and text.endswith("\n" if target in ("hermes", "goose", "librechat") else "}\n")
    assert "\t" not in text and "\r" not in text and all(line == line.rstrip() for line in text.splitlines())
    assert render(target, values, platform) == text                                       # deterministic
    where = cf.where_text(target, platform)
    expected_where = WHERE["win32" if platform == "win32" else "posix"][target]
    if platform == "darwin":
        expected_where = WHERE_MACOS.get(target, expected_where)
    assert where == expected_where and where.isascii()
    assert "Library/Application Support" not in text + (where if platform != "darwin" else "")
    help_text = cf.help_text(target, platform)
    assert help_text.isascii() and help_text.endswith("\n")
    assert all(line.startswith("# ") for line in help_text.splitlines())
    assert where in help_text and cf.fragment_spec(target).reason in help_text
    assert "no token in this fragment: the relay reads the file named by MEMORY_V4_TOKEN_FILE" in help_text
    assert "doctor and uninstall do not read this file: remove the entry by hand" in help_text
    assert f"run memory-os-admin snippet {target} there" in help_text


def test_opencode_is_schema_v2_and_cites_v1():
    document = json.loads(render("opencode"))
    assert document == {"mcp": {"servers": {"memory-os-ai": {
        "type": "local", "command": [POSIX["python"], *RELAY],
        "environment": {"MEMORY_V4_CLIENT_ID": "opencode", **env_of(POSIX)}}}}}
    for platform in PLATFORMS:
        assert ("schema V1: OpenCode schema V1 reads the same entry directly under mcp (mcp.memory-os-ai)"
                in cf.help_text("opencode", platform))
    assert "no Windows location documented" in cf.where_text("opencode", "win32")


def test_cline_cites_the_cli_path_only():
    for platform in PLATFORMS:
        text = cf.help_text("cline", platform)
        assert "~/.cline/data/settings/cline_mcp_settings.json" in text
        assert "VS Code extension: open its MCP settings from Cline" in text and "not documented" in text
        assert "globalStorage" not in text and "saoudrizwan" not in text and "Code/User" not in text
    assert json.loads(render("cline"))["mcpServers"]["memory-os-ai"]["env"]["MEMORY_V4_CLIENT_ID"] == "cline"


def test_the_yaml_merge_rule_is_said_for_the_top_level_key_of_each_yaml_client():
    for target, key in (("hermes", "mcp_servers"), ("goose", "extensions"), ("librechat", "mcpServers")):
        text = cf.help_text(target, "linux")
        assert (f"if the file already has a top-level {key} key, paste only the memory-os-ai block under it; a "
                f"second top-level {key} key would replace the first (your other servers would be dropped)") in text
        assert render(target).startswith(f"{key}:\n")


# --------------------------------------------------------------------------------------- relay and environment (C4)
@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_fragment_launches_the_relay_like_every_client(platform):
    values = WINDOWS if platform == "win32" else POSIX
    command, args = clients.relay_command(values["python"])
    assert (command, args) == (values["python"], RELAY)
    opencode = json.loads(render("opencode", values, platform))["mcp"]["servers"]["memory-os-ai"]
    assert opencode["command"] == [command, *args]
    environments = [opencode["environment"]]
    others = ("cline", "anythingllm", "lm-studio", "jan", "cherry-studio", "llama-cpp", "stdio")
    for target in others:
        entry = json.loads(render(target, values, platform))["mcpServers"]["memory-os-ai"]
        assert (entry["command"], entry["args"]) == (command, args)
        environments.append(entry["env"])
    for environment, target in zip(environments, ("opencode", *others), strict=True):
        assert list(environment) == ["MEMORY_V4_CLIENT_ID", *cf.ENV_KEYS]
        assert environment == {"MEMORY_V4_CLIENT_ID": target, **env_of(values)}
        assert set(environment) <= quickstart.RELAY_ENV


def test_the_mcp_servers_entries_are_the_strict_relay_form_of_quickstart():
    for target in ("cline", "anythingllm", "lm-studio", "cherry-studio", "llama-cpp", "stdio"):
        entry = json.loads(render(target, HOST, HOST_OS))["mcpServers"]["memory-os-ai"]
        assert quickstart.relay_form(entry), target
        assert quickstart.entry_identity(entry) == quickstart.installation_identity(env_of(HOST))


def test_the_environment_is_the_relay_triplet_plus_the_label():
    assert {cf.CLIENT_ID, *cf.ENV_KEYS} == quickstart.RELAY_ENV          # today: exactly the constant of quickstart
    assert cf.ENV_KEYS == ("MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR")
    assert quickstart.RELAY_ARGS == RELAY


@pytest.mark.parametrize("env", [
    {"MEMORY_V4_URL": URL, "MEMORY_V4_TOKEN_FILE": "/t"},                                          # one missing
    {**env_of(POSIX), "MEMORY_V4_DIR": "/home/jo/.memory-os-v4"},                                  # one more
    {**env_of(POSIX), "MEMORY_V4_CLIENT_ID": "other"},                                             # the label is fixed
    {**env_of(POSIX), "MEMORY_V4_TOKEN": WITNESS},                                                 # never the token
    {**env_of(POSIX), "HF_HUB_OFFLINE": "1"},
    [("MEMORY_V4_URL", URL)],
    None,
])
def test_any_other_environment_is_refused(env):
    for target in cf.KEYS:
        with pytest.raises(cf.FragmentError) as caught:
            cf.fragment(target, POSIX["python"], env, platform="linux")
        assert caught.value.code == "fragment_env_invalid"
        assert WITNESS not in str(caught.value) and "MEMORY_V4_DIR" not in str(caught.value)


def test_an_environment_outside_the_relay_form_is_refused(monkeypatch):
    monkeypatch.setattr(quickstart, "RELAY_ENV", frozenset({"MEMORY_V4_CLIENT_ID", "MEMORY_V4_URL",
                                                            "MEMORY_V4_TOKEN_FILE"}))
    assert refusal("cline").code == "fragment_env_invalid"


def test_an_unknown_target_is_refused():
    for target in ("roo-code", "claude-code", "agents-md", "", "HERMES"):
        with pytest.raises(cf.FragmentError) as caught:
            render(target)
        assert caught.value.code == "fragment_target_unknown"
        with pytest.raises(cf.FragmentError):
            cf.where_text(target, "linux")


# -------------------------------------------------------------------------------------------- the token and no I/O
class Forbidden(Exception):
    pass


def forbidden(*args, **kwargs):
    raise Forbidden("no I/O while rendering a fragment")


class NoEnvironment(dict):
    def __getitem__(self, key):
        raise Forbidden("the environment is never read")

    get = __contains__ = __iter__ = __getitem__


def test_never_the_token_and_no_io(tmp_path, monkeypatch):
    settings = settings_in(tmp_path)
    settings.token_file.parent.mkdir()
    settings.token_file.write_text(WITNESS + "\n", encoding="utf-8")
    texts = [cf.render(key, settings, python=HOST["python"], platform=HOST_OS) for key in cf.KEYS]  # imports done
    texts += [cf.setup_section(settings, python=HOST["python"], platform=HOST_OS)]
    for name, target in (("open", builtins), ("open", io), ("open", os), ("stat", os), ("lstat", os),
                         ("listdir", os), ("scandir", os), ("system", os), ("run", subprocess),
                         ("Popen", subprocess), ("check_output", subprocess), ("socket", socket),
                         ("read_text", Path), ("read_bytes", Path), ("open", Path), ("stat", Path),
                         ("exists", Path), ("is_file", Path), ("getenv", os)):
        monkeypatch.setattr(target, name, forbidden)
    monkeypatch.setattr(os, "environ", NoEnvironment())
    try:
        rendered = [cf.render(key, settings, python=HOST["python"], platform=HOST_OS) for key in cf.KEYS]
        section = cf.setup_section(settings, python=HOST["python"], platform=HOST_OS)
        helps = [cf.help_text(key, platform) for key in cf.KEYS for platform in PLATFORMS]
    finally:
        monkeypatch.undo()
    assert rendered + [section] == texts
    for platform in PLATFORMS:
        values = WINDOWS if platform == "win32" else POSIX
        rendered += [render(key, values, platform) for key in cf.KEYS]
    for text in rendered + [section] + helps:
        assert WITNESS not in text and not HOOK_WIRING.search(text) and not NAMES_THE_SNIPPET.search(text)
        assert "hook session-start" not in text and "hook stop-nudge" not in text
        for line in text.splitlines():
            if "TOKEN" in line and "MEMORY_V4_TOKEN_FILE" not in line:
                pytest.fail(f"a line names a token without being the token FILE: {line}")
    assert settings.token_file.read_text(encoding="utf-8") == WITNESS + "\n"


# --------------------------------------------------------------------------------------------- YAML scalars (C2)
HOSTILE = ['"', "\\", ": ", " #", "&a", "*a", "!t", "|", ">", "%", "@", "`", "{}", "[]", "---", "...", " lead",
           "trail ", "~", "null", "yes", "No", "on", "off", "0x1F", "1e3", "C:\\Users\\x", "\\\\srv\\share\\py.exe",
           "J\u00e9r\u00f4me", "\u7528\u6237", "'", "\u00a0", "# comment", "a: b", "- item", "? key",
           "&anchor *alias", "!!python/object/apply:os.system", "%TAG ! tag:", '{"a": 1}', "e\u0301", "\ufffd",
           "\ud7ff", "\ue000", "\uffef", "\u0100\u0400\u0600", "<<: *x", "=", "\\u0041", '\\"']
SCALAR = re.compile(r'"(?:[\x20\x21\x23-\x5B\x5D-\x7E]|\\["\\]|\\u[0-9a-f]{4})*"')
YAML_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "0": "\x00", "a": "\x07", "b": "\x08", "t": "\t", "\t": "\t",
                "n": "\n", "v": "\x0b", "f": "\x0c", "r": "\r", "e": "\x1b", " ": " ", "N": "\x85", "_": "\xa0",
                "L": "\u2028", "P": "\u2029"}
YAML_HEX = {"x": 2, "u": 4, "U": 8}
RESERVED = {"y", "n", "yes", "no", "on", "off", "true", "false", "null", "~"}
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def yaml_double_quoted(text: str, start: int = 0) -> tuple[str, int]:
    """An independent decoder of one YAML double-quoted scalar (YAML 1.2 section 5.7, a superset of 1.1 section 4.1.6):
    the value and the index after the closing quote. Single-line only: a raw line break is not admitted."""
    assert text[start] == '"'
    out, i = [], start + 1
    while True:
        char = text[i]
        if char == '"':
            return "".join(out), i + 1
        if char == "\\":
            code = text[i + 1]
            if code in YAML_ESCAPES:
                out.append(YAML_ESCAPES[code])
                i += 2
            elif code in YAML_HEX:
                digits = text[i + 2:i + 2 + YAML_HEX[code]]
                assert re.fullmatch(f"[0-9A-Fa-f]{{{YAML_HEX[code]}}}", digits), text
                point = int(digits, 16)
                assert not 0xD800 <= point <= 0xDFFF, "a surrogate is not a code point"
                out.append(chr(point))
                i += 2 + YAML_HEX[code]
            else:
                raise AssertionError(f"not a YAML escape: {code!r}")
        else:
            assert char not in "\r\n", "a raw line break would fold the scalar"
            out.append(char)
            i += 1


def yaml_value(text: str):
    if text == "true":
        return True
    if re.fullmatch(r"[1-9][0-9]*", text):
        return int(text)
    if text == "stdio":
        return text
    if text.startswith('"'):
        value, end = yaml_double_quoted(text)
        assert end == len(text), text
        return value
    assert text.startswith("[") and text.endswith("]"), text
    items, i = [], 1
    while True:
        value, i = yaml_double_quoted(text, i)
        items.append(value)
        if text[i] == "]":
            assert i == len(text) - 1, text
            return items
        assert text[i:i + 2] == ", ", text
        i += 2


def yaml_subset(text: str) -> dict:
    """An independent reader of the YAML subset of the fragments: block mappings indented by 2, constant keys, values
    that are a double-quoted scalar, a flow sequence of them, ``true``, a positive integer or ``stdio``."""
    root: dict = {}
    stack = [(-2, root)]
    for line in text.splitlines():
        assert line and line == line.rstrip() and "\t" not in line and line.isascii(), line
        indent = len(line) - len(line.lstrip(" "))
        while stack[-1][0] >= indent:
            stack.pop()
        assert indent == stack[-1][0] + 2, line
        key, colon, rest = line[indent:].partition(":")
        assert colon and KEY.fullmatch(key) and key.lower() not in RESERVED, line
        parent = stack[-1][1]
        assert key not in parent, line
        if rest:
            assert rest.startswith(" ") and not rest.startswith("  "), line
            parent[key] = yaml_value(rest[1:])
        else:
            parent[key] = {}
            stack.append((indent, parent[key]))
    return root


def yaml_expected(target: str, values: dict) -> dict:
    env = {"MEMORY_V4_CLIENT_ID": target, **env_of(values)}
    if target == "hermes":
        return {"mcp_servers": {"memory-os-ai": {"command": values["python"], "args": RELAY, "env": env}}}
    if target == "librechat":
        return {"mcpServers": {"memory-os-ai": {"type": "stdio", "command": values["python"], "args": RELAY,
                                                "env": env}}}
    return {"extensions": {"memory-os-ai": {"name": "memory-os-ai", "type": "stdio", "cmd": values["python"],
                                            "args": RELAY, "envs": env, "enabled": True, "timeout": 300}}}


def hostile_values(word: str) -> dict:
    return {**POSIX, "python": f"/opt/{word}/python", "MEMORY_V4_TOKEN_FILE": f"/home/{word}/http.token",
            "MEMORY_V4_OPS_DIR": f"/srv/{word}"}


def scalars(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        rest = line.partition(": ")[2]
        if rest.startswith('"'):
            found.append(rest)
        elif rest.startswith("["):
            found += re.findall(r'"(?:[^"\\]|\\.)*"', rest)
    return found


@pytest.mark.parametrize("word", HOSTILE)
def test_yaml_scalars_are_proven(word):
    # (a)-(b) the scalar of a bare value: closed grammar and independent decoding (keys are never values).
    for value in (word, f"/srv/{word}", f" {word} "):
        scalar = cf._scalar(value)
        assert SCALAR.fullmatch(scalar) and scalar.isascii(), (value, scalar)
        assert yaml_double_quoted(scalar) == (value, len(scalar))
        assert json.loads(scalar) == value
    # (c)-(d) the YAML fragments: ASCII, no tab, no trailing space, rebuilt by the independent reader.
    values = hostile_values(word)
    for target in ("hermes", "goose", "librechat"):
        text = render(target, values)
        assert all(SCALAR.fullmatch(s) for s in scalars(text))
        assert yaml_subset(text) == yaml_expected(target, values)
        assert list(yaml_subset(text)[{"hermes": "mcp_servers", "goose": "extensions",
                                      "librechat": "mcpServers"}[target]]["memory-os-ai"]
                    ["envs" if target == "goose" else "env"]) == ["MEMORY_V4_CLIENT_ID", *cf.ENV_KEYS]


def test_the_yaml_reader_is_not_vacuous():
    for broken in ('a:\n  b: "x"\n c: "y"\n', 'a: "x\\q"\n', 'yes: "x"\n', 'a: plain\n', 'a: "x"\na: "y"\n',
                   'a:  "x"\n', 'a: "x" \n', 'a: ["x" "y"]\n', 'a: "\\ud800"\n', 'a: "x\n'):
        with pytest.raises((AssertionError, IndexError)):
            yaml_subset(broken)
    assert yaml_subset('a:\n  b: "\\u00e9\\"\\\\"\n  c: ["-m", "x"]\n  d: true\n  e: 300\n') == {
        "a": {"b": 'é"\\', "c": ["-m", "x"], "d": True, "e": 300}}


def test_yaml_keys_are_constants_and_never_a_yaml_word():
    for target in ("hermes", "goose", "librechat"):
        for word in ("x", "yes", "null"):
            for line in render(target, hostile_values(word)).splitlines():
                key = line.strip().partition(":")[0]
                assert KEY.fullmatch(key) and key.lower() not in RESERVED, line


@pytest.mark.parametrize("word", HOSTILE)
def test_json_fragments_round_trip(word):
    values = hostile_values(word)
    for target in [key for key in cf.KEYS if key not in ("hermes", "goose", "librechat")]:
        text = render(target, values)
        assert text.isascii()
        document = json.loads(text)
        entry = document["mcp"]["servers"]["memory-os-ai"] if target == "opencode" else \
            document["mcpServers"]["memory-os-ai"]
        environment = entry.get("environment", entry.get("env"))
        assert environment == {"MEMORY_V4_CLIENT_ID": target, **env_of(values)}
        assert (entry["command"][0] if target == "opencode" else entry["command"]) == values["python"]


# --------------------------------------------------------------------------------------------- the value rule
FIELDS = ("python", "MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR")
REPRESENTATIVES = ("\n", "\r", "\t", "\x00", "\x1f", "\x7f", "\x85", "\x9f", "\u200b", "\u200f", "\u2028", "\u2029",
                   "\u202e", "\u2060", "\u2066", "\u206f", "\ud800", "\udcff", "\ufeff", "\ufffe", "\uffff",
                   "\U0001f600", "\U000e0041", "\U0010ffff")


@pytest.mark.parametrize("char", REPRESENTATIVES)
@pytest.mark.parametrize("field", FIELDS)
def test_forbidden_characters_refuse_the_whole_fragment(field, char):
    base = POSIX[field]
    value = base[:12] + "Wit" + char + "ness" + base[12:]
    for target in cf.KEYS:
        error = refusal(target, **{field: value})
        assert error.code == "fragment_value_refused"
        assert str(error) == f"{field}: holds U+{ord(char):04X}"
        assert "Wit" not in str(error) and "ness" not in str(error)
        assert cf.setup_text(target, **_setup_arguments(field, value)) == (
            f"## {cf.fragment_spec(target).name} ({target}) - fragment refused: fragment_value_refused: "
            f"{field}: holds U+{ord(char):04X}; nothing printed\n")


def _setup_arguments(field: str, value: str) -> dict:
    values = {**POSIX, field: value}
    return {"python": values["python"], "env": env_of(values), "platform": "linux"}


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("value, reason", [("", "empty or not a string"),
                                           ("/" + "a" * 4096, "longer than 4096 characters"),
                                           (None, "empty or not a string"), (b"/x", "empty or not a string")])
def test_empty_too_long_or_not_text_is_refused(field, value, reason):
    error = refusal("goose", **{field: value})
    assert (error.code, str(error)) == ("fragment_value_refused", f"{field}: {reason}")


def test_the_longest_admitted_value():
    value = "/" + "a" * 4095
    assert yaml_subset(render("hermes", MEMORY_V4_OPS_DIR=value))["mcp_servers"]["memory-os-ai"]["env"][
        "MEMORY_V4_OPS_DIR"] == value


def test_the_forbidden_ranges_are_the_explicit_shared_list():
    assert cf.FORBIDDEN_RANGES == ((0x0000, 0x001F), (0x007F, 0x009F), (0x200B, 0x200F), (0x2028, 0x202E),
                                   (0x2060, 0x206F), (0xD800, 0xDFFF), (0xFEFF, 0xFEFF), (0xFFFE, 0xFFFF))
    flat = [bound for pair in cf.FORBIDDEN_RANGES for bound in pair]
    assert flat == sorted(flat) and all(start <= end <= cf.LAST_BMP for start, end in cf.FORBIDDEN_RANGES)
    for start, end in cf.FORBIDDEN_RANGES:
        for point in {start, (start + end) // 2, end}:
            assert cf.forbidden_character("ab" + chr(point) + "c") == point
            assert cf.value_problem("/x" + chr(point)) == f"holds U+{point:04X}"
    for point in (0x20, 0x7E, 0xA0, 0xAD, 0x200A, 0x2010, 0x2027, 0x202F, 0x205F, 0x2070, 0xD7FF, 0xE000, 0xFEFE,
                  0xFF00, 0xFFFD):
        assert cf.forbidden_character(chr(point)) is None and cf.value_problem("/x" + chr(point)) is None
    assert cf.forbidden_character("\U0001f600") is None                # outside the BMP: refused by value_problem
    assert cf.value_problem("/x\U0001f600") == "holds U+1F600"
    assert cf.forbidden_character("x\u200by\x00") == 0x200B            # the first one, in text order


# ------------------------------------------------------------------------------------- paths, interpreter, URL
@pytest.mark.parametrize("python, platform", [
    ("python3", "linux"), ("./venv/bin/python", "darwin"), ("~/venv/bin/python", "linux"),
    ("C:python.exe", "win32"), ("C:\\Users\\Jo\\venv\\Scripts\\python.exe", "linux"),
    ("/opt/venv/bin/python", "win32"), ("\\Users\\Jo\\python.exe", "win32"), ("venv\\python.exe", "win32"),
    ("/home/jo/.cache/uv/archive-v0/x/bin/python", "linux"), ("/Users/jo/Library/Caches/uv/x/bin/python", "darwin"),
    ("/tmp/uvx-1234/bin/python", "linux"), ("/tmp/pip-build-env-x/bin/python", "linux"),
    ("C:\\Users\\Jo\\uvx\\python.exe", "win32"),
])
def test_python_must_be_absolute_and_durable(python, platform):
    values = {**(WINDOWS if platform == "win32" else POSIX), "python": python}
    for target in cf.KEYS:
        error = refusal(target, values, platform)
        assert error.code == "fragment_python_unusable" and python not in str(error)


@pytest.mark.parametrize("python", ["\\\\srv\\share\\venv\\Scripts\\python.exe", "D:/venv/Scripts/python.exe"])
def test_a_windows_interpreter_with_a_drive_and_a_root_is_admitted(python):
    assert json.loads(render("stdio", WINDOWS, "win32", python=python))["mcpServers"]["memory-os-ai"][
        "command"] == python


@pytest.mark.parametrize("field", ("MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR"))
@pytest.mark.parametrize("value, platform", [("http.token", "linux"), ("~/.config/memory-os/http.token", "darwin"),
                                             ("C:\\x\\http.token", "linux"), ("/home/jo/http.token", "win32"),
                                             ("C:http.token", "win32")])
def test_the_token_file_and_the_ops_folder_must_be_absolute(field, value, platform):
    values = {**(WINDOWS if platform == "win32" else POSIX), field: value}
    error = refusal("hermes", values, platform)
    assert error.code == "fragment_value_refused" and str(error).startswith(f"{field}: not an absolute path")
    assert value not in str(error)


@pytest.mark.parametrize("url", ["https://127.0.0.1:47123/mcp/", "http://example.com:47123/mcp/",
                                 "http://127.0.0.1/mcp/", "http://127.0.0.1:47123/", "http://127.0.0.1:47123/mcp/?a=1",
                                 "http://u:" + "Passw0rd1" + "@127.0.0.1:47123/mcp/",
                                 "http://127.0.0.1:47123/mcp/?token=" + "Abcdef123456"])
def test_only_the_loopback_url_of_the_settings_is_admitted(url):
    error = refusal("goose", MEMORY_V4_URL=url)
    assert error.code == "fragment_value_refused" and str(error).startswith("MEMORY_V4_URL: not http://<loopback>")
    assert "Passw0rd1" not in str(error) and "Abcdef123456" not in str(error)


# -------------------------------------------------------------------------------------------- the secret guard
@pytest.mark.parametrize("field, value, rule", [
    ("MEMORY_V4_TOKEN_FILE", "/home/jo/" + GH + "/http.token", "github_token"),
    ("MEMORY_V4_OPS_DIR", "/srv/api_key=" + "Abcdef123456" + "/ops", "credential_assignment"),
    ("python", "/opt/" + GH + "/bin/python", "github_token"),
])
def test_the_secret_guard_refuses_the_fragment_with_the_rule_ids_only(field, value, rule):
    for target in cf.KEYS:
        error = refusal(target, **{field: value})
        assert error.code == "fragment_secret_refused" and rule in str(error)
        assert GH not in str(error) and "Abcdef123456" not in str(error)
        assert GH not in cf.setup_text(target, **_setup_arguments(field, value))


@pytest.mark.parametrize("platform", PLATFORMS)
def test_realistic_paths_never_trigger_the_secret_guard(platform):
    homes = (["C:\\Users\\Jo Doe", "C:\\Users\\token-admin", "D:\\secret_projects\\x"] if platform == "win32" else
             ["/home/jo", "/Users/Jo Doe", "/home/secret-santa", "/srv/password_manager/data", "/home/token=x"])
    for home in homes:
        sep = "\\" if platform == "win32" else "/"
        values = {**(WINDOWS if platform == "win32" else POSIX),
                  "python": sep.join([home, "venv", "Scripts\\python.exe" if platform == "win32" else "bin/python"]),
                  "MEMORY_V4_TOKEN_FILE": sep.join([home, ".config", "memory-os", "http.token"]),
                  "MEMORY_V4_OPS_DIR": sep.join([home, ".local", "state", "memory-os"])}
        for target in cf.KEYS:
            text = render(target, values, platform)
            assert secret_guard.DEFAULT.scan_text(text) == []
            assert cf.setup_text(target, values["python"], env_of(values), platform=platform).endswith(text)


# ------------------------------------------------------------------------------- render, setup section, texts
def test_render_takes_the_settings_and_by_default_this_interpreter_and_this_host(tmp_path, monkeypatch):
    settings = settings_in(tmp_path)
    env = cf.fragment_env(settings)
    assert env == {"MEMORY_V4_URL": URL, "MEMORY_V4_TOKEN_FILE": str(settings.token_file),
                   "MEMORY_V4_OPS_DIR": str(settings.ops_dir)}
    for key in cf.KEYS:
        assert cf.render(key, settings, python=HOST["python"], platform=HOST_OS) == cf.fragment(
            key, HOST["python"], env, platform=HOST_OS)
    monkeypatch.setattr(cf.sys, "executable", HOST["python"])
    monkeypatch.setattr(clients, "normalize_platform", lambda platform=None: HOST_OS)
    assert cf.render("stdio", settings) == cf.fragment("stdio", HOST["python"], env, platform=HOST_OS)
    assert not settings.token_file.exists() and not settings.ops_dir.exists()       # nothing created
    monkeypatch.setattr(cf.sys, "executable", "")
    with pytest.raises(cf.FragmentError) as caught:
        cf.render("stdio", settings)
    assert caught.value.code == "fragment_python_unusable"
    section = cf.setup_section(settings)
    assert section.count("fragment refused: fragment_python_unusable") == len(cf.KEYS)


def test_the_setup_section_lists_every_target_in_order_and_refuses_in_line(tmp_path):
    settings = settings_in(tmp_path)
    section = cf.setup_section(settings, python=HOST["python"], platform=HOST_OS)
    assert section.startswith("\n" + cf.SETUP_HEADER + "\n\n## ") and section.endswith("\n") and section.isascii()
    assert cf.SETUP_HEADER.startswith("# 1b. Clients configured by hand only")
    positions = [section.index(f"\n## {spec.name} ({spec.key}) - fragment only; where: ") for spec in cf.FRAGMENTS]
    assert positions == sorted(positions)
    for spec in cf.FRAGMENTS:
        block = cf.setup_text(spec.key, HOST["python"], cf.fragment_env(settings), platform=HOST_OS)
        assert "\n" + block in section
        assert block.endswith(cf.render(spec.key, settings, python=HOST["python"], platform=HOST_OS))
        assert f'"MEMORY_V4_CLIENT_ID": "{spec.key}"' in block or f'MEMORY_V4_CLIENT_ID: "{spec.key}"' in block
        assert f"# why by hand: {spec.reason}\n" in block
        assert all(f"# {note}\n" in block for note in spec.notes)
    assert not HOOK_WIRING.search(section) and not NAMES_THE_SNIPPET.search(section)
    linux = cf.setup_section(settings_in(PurePosixPath("/home/jo")), python=POSIX["python"], platform="linux")
    assert "Library/Application Support" not in linux and linux.count("fragment only; where: ") == len(cf.KEYS)
    refused = cf.setup_section(settings_in(PurePosixPath("/home/jo")), python="python3", platform="linux")
    assert refused.count("fragment refused: fragment_python_unusable: python: not an absolute path") == len(cf.KEYS)
    assert "mcpServers" not in refused and "mcp_servers" not in refused


def test_the_refusal_line_of_snippet():
    error = refusal("hermes", python="python3")
    assert cf.refusal_text(error) == (
        "refused: fragment_python_unusable: python: not an absolute path for this platform; nothing printed")
    assert isinstance(error, ValueError)


# ---------------------------------------------------------------------------------------- quickstart, uninstall
def test_the_unknown_hint_names_the_fragment_targets_only():
    assert cf.unknown_hint(["nope", "codex,"]) == ""
    assert cf.unknown_hint([]) == ""
    hint = cf.unknown_hint(["zzz-" + WITNESS, "stdio", "hermes", "hermes"])
    assert hint == ("; hermes, stdio: configured by hand only, nothing written (print the fragment with "
                    "memory-os-admin snippet <client>)")
    assert WITNESS not in hint and not NAMES_THE_SNIPPET.search(hint) and not HOOK_WIRING.search(hint)
    assert cf.unknown_hint(cf.KEYS).startswith("; " + ", ".join(cf.KEYS) + ":")


def test_uninstall_names_the_fragment_clients_as_not_inspected_on_every_system(monkeypatch):
    entries = dict(uninstall.MANUAL_REMOVAL)
    procedure = entries["fragment-clients"]
    assert "memory-os-admin snippet" in procedure and "may still depend on this service" in procedure
    for name in ("Hermes Agent", "Goose", "OpenCode", "Cline", "LibreChat", "AnythingLLM", "LM Studio", "Jan",
                 "Cherry Studio", "llama.cpp", "any stdio client"):
        assert name in procedure
    assert "fragment-clients" not in uninstall.MACOS_ONLY_MANUAL_REMOVAL
    for macos in (True, False):
        monkeypatch.setattr(uninstall, "is_macos", lambda platform=None, macos=macos: macos)
        assert "fragment-clients" in {item["kind"] for item in uninstall._manual_removal()}
        manual = {item["kind"]: item for item in uninstall._manual_removal()}["fragment-clients"]
        assert (manual["inspected"], manual["present"]) == (False, None)
        assert "fragment-clients" in uninstall._scope([], {"label": "test.memory-os"})["not_inspected"]
