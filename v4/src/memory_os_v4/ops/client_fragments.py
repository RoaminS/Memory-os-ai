"""4.4.0 (Lot 4, chantier 5, arbitrages C1-C6): the fragments to paste for the MCP clients that ``memory-os-admin``
never configures itself: Hermes Agent, Goose, OpenCode, Cline, and any other client that launches stdio servers.

Not in ``clients.CLIENTS`` on purpose (C1). That registry is pinned whole by an AST fingerprint (W5); each of its keys
is a doctor area (``client:<key>``, ``connection:<key>``) that the Windows cell inventories exactly (P5W); the README
tables are tied to it. A client of this module is never read, written, checked by doctor nor removed by uninstall:
the person pastes the fragment by hand and removes it by hand.

Why a fragment only (contract 4.4.0, rule D14 of 4.3.0: a path is written only when its editor documents it):

- Hermes Agent and Goose read YAML: D15, no YAML is read nor written and no dependency is added (PyYAML is not in
  the lexical lock);
- OpenCode: two documented schemas (V1 ``mcp.<name>``, V2 ``mcp.servers.<name>``) and JSONC files: the V2 entry is
  given and V1 is cited (D22);
- Cline: only the path of the Cline CLI is documented, not the one of the VS Code extension (D23);
- ``stdio``: the universal fragment (``mcpServers``) for any other stdio client. Roo Code is not covered (D21).

4.5.0 (Lot 9): the self-hosted and local hosts LibreChat, AnythingLLM, LM Studio, Jan, Cherry Studio and llama.cpp
(``llama-server``), as fragments too. Their formats were read in the official documentation, or in the source of the
application where the documentation is silent; the pages, the dates and what was really run are recorded in
``integrations/frameworks/status.json`` of the repository. LibreChat replaces ``${NAME}`` and ``{{NAME}}`` inside the
values of an entry: a value holding one of these openings is refused for this target only. Jan takes one more key,
``active``.

Antigravity on Windows (D23) stays in ``clients`` (refusal ``client_unsupported_on_os`` with its fragment).

What a fragment holds (C4): the relay, ``<absolute python> -m memory_os_v4.ops.relay`` (``clients.relay_command``, as
for every client), and the environment ``MEMORY_V4_CLIENT_ID`` (the fixed label of the target, ``stdio`` included)
followed by ``ENV_KEYS``; together a subset of ``quickstart.RELAY_ENV``, the one constant of the recognised relay
form. Never the token: only the path of its file, which the relay reads. A fragment is generated on the machine of
the client (its interpreter, its paths).

Values (one rule for every target, refused as a whole, never echoed): a non-empty string of at most
``MAX_VALUE_CHARS`` characters, in the Basic Multilingual Plane, outside ``FORBIDDEN_RANGES`` (controls, invisible and
bidirectional formatting characters, surrogates, BOM, non-characters). The ranges are explicit, not ``unicodedata``,
whose tables change between Python versions; :func:`forbidden_character` is the shared check (export-md). The
interpreter, the token file and the ops folder are absolute paths of the target platform (``ntpath`` with a drive and
a root on ``win32``, ``posixpath`` elsewhere); the interpreter is not ephemeral (uvx, uv cache); the URL is the
loopback one of ``settings.validate_url``.

YAML without a YAML library (C2): every variable value is written as ``json.dumps(value, ensure_ascii=True)``. After
the value rule this is ``"``, printable ASCII and ``"`` on one line, whose only escapes are ``\\"``, ``\\\\`` and
``\\uXXXX`` of a BMP character that is not a surrogate: a double-quoted scalar of YAML 1.1 and of YAML 1.2 with the
same value, inside which ``:`` ``#`` ``&`` ``*`` ``!`` ``|`` ``>`` ``%`` ``@`` ``{}`` ``[]`` and edge spaces mean
nothing. Every scalar is checked again against ``_YAML_SCALAR`` before it is written. Keys are constants
(``[A-Za-z_][A-Za-z0-9_-]*``, never a YAML boolean or null word). The output is ASCII, whatever the console code page.

Defense in depth: the rendered fragment and each of its values go through ``secret_guard.DEFAULT``; a finding refuses
the fragment (``fragment_secret_refused``, rule ids only): a masked fragment would be a broken configuration.

Refusal codes (``FragmentError.code``): ``fragment_target_unknown``, ``fragment_env_invalid``,
``fragment_value_refused``, ``fragment_python_unusable``, ``fragment_secret_refused``. Nothing here reads a file, the
token or the environment, writes anything or runs a program; :func:`render` and :func:`setup_section` read
``sys.executable`` and, when no platform is given, the host platform (``clients.normalize_platform``).

Extension: one more ``mcpServers`` client (Kilo Code, D21) is one more line of ``FRAGMENTS``; promoting a
fragment to an automatic write stays an explicit decision (an entry in ``clients.CLIENTS``, a new W5 pin, P5W, README).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import ntpath
from pathlib import Path
import posixpath
import re
import sys

from .clients import SERVER, WINDOWS_OS, relay_command

KEYS = ("hermes", "goose", "opencode", "cline", "librechat", "anythingllm", "lm-studio", "jan", "cherry-studio",
        "llama-cpp", "stdio")
CLIENT_ID = "MEMORY_V4_CLIENT_ID"
# The non-secret settings of the relay, in the order of quickstart (``prepare``: ``client_env``); with CLIENT_ID they
# must stay within ``quickstart.RELAY_ENV`` (checked at each render and by the tests).
ENV_KEYS = ("MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR")
ABSOLUTE_PATHS = ("MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR")
MAX_VALUE_CHARS = 4096
LAST_BMP = 0xFFFF
# Inclusive code point ranges refused in any value (shared with export-md: one list, explicit on every Python).
FORBIDDEN_RANGES = (
    (0x0000, 0x001F),   # C0 controls: NUL, TAB, LF, CR...
    (0x007F, 0x009F),   # DEL and the C1 controls (NEL U+0085)
    (0x200B, 0x200F),   # zero-width space and joiners, LRM, RLM
    (0x2028, 0x202E),   # line and paragraph separators, bidirectional embeddings and overrides
    (0x2060, 0x206F),   # word joiner, invisible operators, bidirectional isolates, deprecated formatting
    (0xD800, 0xDFFF),   # surrogates (a lone one cannot be encoded)
    (0xFEFF, 0xFEFF),   # byte order mark (zero-width no-break space)
    (0xFFFE, 0xFFFF),   # non-characters
)


def _class(ranges) -> str:
    return "".join(f"\\U{start:08x}-\\U{end:08x}" for start, end in ranges)


_FORBIDDEN = re.compile(f"[{_class(FORBIDDEN_RANGES)}]")
_REFUSED = re.compile(f"[{_class(FORBIDDEN_RANGES + ((LAST_BMP + 1, 0x10FFFF),))}]")
# What ``json.dumps(value, ensure_ascii=True)`` may give for an admitted value, and nothing else: printable ASCII but
# ``"`` and ``\``, the two escapes ``\"`` and ``\\``, and ``\uXXXX`` of a BMP character that is not a surrogate.
_YAML_SCALAR = re.compile(r'"(?:[\x20\x21\x23-\x5b\x5d-\x7e]|\\["\\]|\\u(?!d[89a-f])[0-9a-f]{4})*"')


class FragmentError(ValueError):
    """A refused fragment: ``code`` is stable; the message names a field and a reason, never a value."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Fragment:
    key: str
    name: str
    fmt: str
    reason: str            # why it is a fragment and never an automatic write
    where_posix: str       # documented location on macOS and Linux (and any non-Windows platform)
    where_windows: str     # documented location on Windows, or what to do without one (nothing guessed)
    notes: tuple = ()      # target-specific lines (merge rule, schema V1, extension...)
    where_macos: str = ""  # documented location on macOS when it is not the one of the other POSIX systems

    def where(self, platform: str) -> str:
        if platform == "darwin" and self.where_macos:
            return self.where_macos
        return self.where_windows if platform == WINDOWS_OS else self.where_posix


_YAML_MERGE = ("merge: if the file already has a top-level {key} key, paste only the memory-os-ai block under it; "
               "a second top-level {key} key would replace the first (your other servers would be dropped)")
_JSON_MERGE = ("merge: if the file already has mcpServers, add only the memory-os-ai entry to it (keep your other "
               "servers)")
_LIBRECHAT_FILE = "librechat.yaml of your LibreChat server"
_LLAMA_FILE = "--mcp-servers-config FILE of llama-server: save the fragment as a file of your own and pass its path"
_CHERRY_MENU = "Settings > MCP > MCP Servers > Add > Import from JSON"
FRAGMENTS = (
    Fragment("hermes", "Hermes Agent", "hermes-yaml", "YAML is never read nor written (D15)",
             "~/.hermes/config.yaml",
             "the configuration file of the Hermes folder %LOCALAPPDATA%\\hermes\\ (the folder is documented, not the "
             "Windows file name: nothing guessed)",
             (_YAML_MERGE.format(key="mcp_servers"),)),
    Fragment("goose", "Goose", "goose-yaml", "YAML is never read nor written (D15)",
             "~/.config/goose/config.yaml", "%APPDATA%\\Block\\goose\\config\\config.yaml",
             (_YAML_MERGE.format(key="extensions"),)),
    Fragment("opencode", "OpenCode", "opencode-json",
             "two documented schemas and JSONC files: the V2 entry is given, never written (D22)",
             "~/.config/opencode/opencode.json (or opencode.jsonc)",
             "no Windows location documented, nothing guessed: the OpenCode configuration file you use",
             ("merge: if the file already has a top-level mcp key, add the memory-os-ai entry under mcp.servers "
              "(keep your other servers)",
              "schema V1: OpenCode schema V1 reads the same entry directly under mcp (mcp.memory-os-ai)")),
    Fragment("cline", "Cline", "mcpservers-json", "only the path of the Cline CLI is documented (D23)",
             "~/.cline/data/settings/cline_mcp_settings.json (Cline CLI)",
             "no Windows location documented, nothing guessed: the Cline CLI documents "
             "~/.cline/data/settings/cline_mcp_settings.json",
             ("merge: if the file already has mcpServers, add only the memory-os-ai entry to it",
              "VS Code extension: open its MCP settings from Cline and paste the entry there (its file location is "
              "not documented: nothing guessed)")),
    Fragment("librechat", "LibreChat", "librechat-yaml", "YAML is never read nor written (D15)",
             _LIBRECHAT_FILE, _LIBRECHAT_FILE,
             (_YAML_MERGE.format(key="mcpServers"),
              "LibreChat launches this command where its server runs, and a restart applies the change: a LibreChat in "
              "a container has neither this Python nor this token file")),
    Fragment("anythingllm", "AnythingLLM", "mcpservers-json",
             "the storage folder can be moved in the application: its file is never written",
             "~/.config/anythingllm-desktop/storage/plugins/anythingllm_mcp_servers.json",
             "%APPDATA%\\anythingllm-desktop\\storage\\plugins\\anythingllm_mcp_servers.json",
             (_JSON_MERGE, "then refresh the MCP servers on the Agent Skills page; a server image in a container has "
              "neither this Python nor this token file"),
             where_macos="~/Library/Application Support/anythingllm-desktop/storage/plugins/"
                         "anythingllm_mcp_servers.json"),
    Fragment("lm-studio", "LM Studio", "mcpservers-json",
             "the application edits this file itself (Install > Edit mcp.json)",
             "~/.lmstudio/mcp.json", "%USERPROFILE%\\.lmstudio\\mcp.json",
             (_JSON_MERGE,
              "LM Studio 0.3.17 or later; safest in the application: Program tab, Install > Edit mcp.json")),
    Fragment("jan", "Jan", "jan-json", "the data folder can be moved in the application: its file is never written",
             "~/.local/share/Jan/data/mcp_config.json", "%APPDATA%\\Jan\\data\\mcp_config.json",
             ("merge: the file also holds mcpSettings and other servers: quit Jan, then add only the memory-os-ai "
              "entry under mcpServers",
              "without editing the file: Settings > MCP Servers > + takes the same command, arguments and variables"),
             where_macos="~/Library/Application Support/Jan/data/mcp_config.json"),
    Fragment("cherry-studio", "Cherry Studio", "mcpservers-json",
             "the servers are kept by the application, not in a documented file",
             _CHERRY_MENU, _CHERRY_MENU,
             ("after the import, check that the server is on, then enable it for the agent that uses it",)),
    Fragment("llama-cpp", "llama.cpp", "mcpservers-json",
             "the file is an argument of llama-server: there is no fixed location",
             _LLAMA_FILE, _LLAMA_FILE,
             ("experimental in llama.cpp, stdio only: keep llama-server on loopback, anyone who reaches it can call "
              "the tools",)),
    Fragment("stdio", "Any stdio MCP client", "mcpservers-json",
             "a client outside the registry: none of its files is known",
             "the MCP configuration of your client, for any client that launches stdio servers",
             "the MCP configuration of your client, for any client that launches stdio servers",
             ("adapt: copy command, args and env into the format of your client; MEMORY_V4_CLIENT_ID may be renamed "
              "within [A-Za-z0-9_-]{1,64}",)),
)
COMMON_NOTES = (
    "no token in this fragment: the relay reads the file named by MEMORY_V4_TOKEN_FILE",
    "doctor and uninstall do not read this file: remove the entry by hand",
    "generated for this machine (its Python and its paths): for another machine, run memory-os-admin snippet {key} "
    "there",
)
SETUP_HEADER = ("# 1b. Clients configured by hand only (fragment to paste, no token in it; memory-os-admin never "
                "reads nor writes their files; doctor and uninstall do not see them: remove an entry by hand):")


def fragment_spec(target: str) -> Fragment:
    for spec in FRAGMENTS:
        if spec.key == target:
            return spec
    raise FragmentError("fragment_target_unknown", "unknown fragment target; known: " + ", ".join(KEYS))


# ------------------------------------------------------------------------------------------------------ values
def forbidden_character(text: str) -> int | None:
    """The code point of the first character of ``text`` in ``FORBIDDEN_RANGES``, else None (shared with export-md)."""
    found = _FORBIDDEN.search(text)
    return ord(found.group()) if found else None


def value_problem(value) -> str | None:
    """Why ``value`` cannot be put in a fragment (never the value itself), or None."""
    if not isinstance(value, str) or not value:
        return "empty or not a string"
    if len(value) > MAX_VALUE_CHARS:
        return f"longer than {MAX_VALUE_CHARS} characters"
    found = _REFUSED.search(value)
    if found:
        return f"holds U+{ord(found.group()):04X}"
    return None


def _absolute(value: str, windows: bool) -> bool:
    """Absolute for the target platform, the same answer on every host and Python version."""
    if windows:
        drive, rest = ntpath.splitdrive(value)
        return bool(drive) and rest[:1] in ("\\", "/")
    return posixpath.isabs(value)


def fragment_env(settings) -> dict[str, str]:
    """The non-secret relay settings of a fragment (the triplet of quickstart): never the token, only its path."""
    return {"MEMORY_V4_URL": settings.url, "MEMORY_V4_TOKEN_FILE": str(settings.token_file),
            "MEMORY_V4_OPS_DIR": str(settings.ops_dir)}


def _checked_env(key: str, python, env, platform: str) -> dict[str, str]:
    from .quickstart import RELAY_ENV
    from .settings import validate_url
    from .sqlite_runtime import is_ephemeral
    if not isinstance(env, Mapping) or set(env) != set(ENV_KEYS):
        raise FragmentError("fragment_env_invalid", "the environment of a fragment is exactly "
                            + ", ".join(ENV_KEYS) + " (never the token)")
    values = {CLIENT_ID: key, **{name: env[name] for name in ENV_KEYS}}
    if not set(values) <= RELAY_ENV:
        raise FragmentError("fragment_env_invalid", "the environment of a fragment leaves the relay form")
    for field, value in (("python", python), *values.items()):
        problem = value_problem(value)
        if problem is not None:
            raise FragmentError("fragment_value_refused", f"{field}: {problem}")
    windows = platform == WINDOWS_OS
    system = "Windows" if windows else "this platform"
    if not _absolute(python, windows):
        raise FragmentError("fragment_python_unusable", f"python: not an absolute path for {system}")
    if is_ephemeral(python):
        raise FragmentError("fragment_python_unusable", "python: an ephemeral interpreter (uvx, uv cache, build "
                            "environment); use a durable one")
    for field in ABSOLUTE_PATHS:
        if not _absolute(values[field], windows):
            raise FragmentError("fragment_value_refused", f"{field}: not an absolute path for {system}")
    try:
        validate_url(values["MEMORY_V4_URL"])
    except ValueError:
        raise FragmentError("fragment_value_refused", "MEMORY_V4_URL: not http://<loopback>:<port>/mcp/ "
                            "(no userinfo, query or fragment)") from None
    return values


def _guard(text: str, values) -> None:
    from ..secret_guard import DEFAULT
    found = {rule for candidate in (text, *values) for rule, _ in DEFAULT.scan_text(candidate)}
    if found:
        rules = [rule.id for rule in DEFAULT.rules if rule.id in found]
        raise FragmentError("fragment_secret_refused", "the fragment matches the secret guard ("
                            + ", ".join(rules) + "); a masked fragment would be a broken configuration")


# ----------------------------------------------------------------------------------------------------- formats
def _scalar(value: str) -> str:
    """A YAML double-quoted scalar of ``value`` (proof in the module docstring), checked before it is written."""
    text = json.dumps(value, ensure_ascii=True)
    if _YAML_SCALAR.fullmatch(text) is None:   # unreachable after value_problem; refused rather than written
        raise FragmentError("fragment_value_refused", "a value has no plain double-quoted YAML form")
    return text


def _flow(items) -> str:
    return "[" + ", ".join(_scalar(item) for item in items) + "]"


def _yaml_env(env: dict[str, str]) -> list[str]:
    return [f"      {name}: {_scalar(value)}" for name, value in env.items()]


def _hermes(command: str, args: list, env: dict) -> str:
    lines = ["mcp_servers:", f"  {SERVER}:", f"    command: {_scalar(command)}", f"    args: {_flow(args)}",
             "    env:", *_yaml_env(env)]
    return "\n".join(lines) + "\n"


def _goose(command: str, args: list, env: dict) -> str:
    lines = ["extensions:", f"  {SERVER}:", f"    name: {_scalar(SERVER)}", "    type: stdio",
             f"    cmd: {_scalar(command)}", f"    args: {_flow(args)}", "    envs:", *_yaml_env(env),
             "    enabled: true", "    timeout: 300"]
    return "\n".join(lines) + "\n"


def _json(document: dict) -> str:
    return json.dumps(document, indent=1, ensure_ascii=True) + "\n"


def _librechat(command: str, args: list, env: dict) -> str:
    for field, value in (("python", command), *env.items()):
        if "${" in value or "{{" in value:
            raise FragmentError("fragment_value_refused", f"{field}: holds a LibreChat placeholder opening")
    lines = ["mcpServers:", f"  {SERVER}:", "    type: stdio", f"    command: {_scalar(command)}",
             f"    args: {_flow(args)}", "    env:", *_yaml_env(env)]
    return "\n".join(lines) + "\n"


def _opencode(command: str, args: list, env: dict) -> str:
    return _json({"mcp": {"servers": {SERVER: {"type": "local", "command": [command, *args], "environment": env}}}})


def _mcp_servers(command: str, args: list, env: dict) -> str:
    return _json({"mcpServers": {SERVER: {"command": command, "args": args, "env": env}}})


def _jan(command: str, args: list, env: dict) -> str:
    return _json({"mcpServers": {SERVER: {"command": command, "args": args, "env": env, "active": True}}})


_RENDERERS = {"hermes-yaml": _hermes, "goose-yaml": _goose, "opencode-json": _opencode,
              "mcpservers-json": _mcp_servers, "librechat-yaml": _librechat, "jan-json": _jan}


# ---------------------------------------------------------------------------------------------------------- API
def fragment(target: str, python: str, env: Mapping[str, str], *, platform: str) -> str:
    """The fragment of ``target`` alone: ASCII, deterministic, ending with a newline; or :class:`FragmentError`.

    ``python`` is the interpreter of the relay; ``env`` is exactly ``ENV_KEYS`` (:func:`fragment_env`)."""
    spec = fragment_spec(target)
    values = _checked_env(spec.key, python, env, platform)
    command, args = relay_command(python)
    text = _RENDERERS[spec.fmt](command, args, values)
    _guard(text, (python, *values.values()))
    return text


def _host(python: str | None, platform: str | None) -> tuple[str, str]:
    if python is None:
        if not sys.executable:
            raise FragmentError("fragment_python_unusable", "python: the running interpreter is unknown")
        python = str(Path(sys.executable).absolute())
    if platform is None:
        from .clients import normalize_platform
        platform = normalize_platform()
    return python, platform


def render(target: str, settings, *, python: str | None = None, platform: str | None = None) -> str:
    """``memory-os-admin snippet <target>``: the fragment for THIS machine (stdout). By default the running
    interpreter (absolute) and the host platform; the settings give the URL, the token FILE and the ops folder."""
    python, platform = _host(python, platform)
    return fragment(target, python, fragment_env(settings), platform=platform)


def where_text(target: str, platform: str) -> str:
    """Where to paste the fragment of ``target`` on ``platform`` (ASCII; a documented location or what to do)."""
    return fragment_spec(target).where(platform)


def _title(spec: Fragment) -> str:
    return f"{spec.name} ({spec.key})"


def _about(spec: Fragment, platform: str) -> list[str]:
    return [f"{_title(spec)} - fragment only; where: {spec.where(platform)}", f"why by hand: {spec.reason}",
            *spec.notes]


def _refused(spec: Fragment, error: FragmentError) -> str:
    return f"## {_title(spec)} - fragment refused: {error.code}: {error}; nothing printed\n"


def help_text(target: str, platform: str) -> str:
    """The lines ``snippet`` writes on standard error: where, why by hand, the notes of the target and the common
    notes, each as a ``# `` line (ASCII, final newline)."""
    spec = fragment_spec(target)
    lines = [*_about(spec, platform), *(note.format(key=spec.key) for note in COMMON_NOTES)]
    return "".join(f"# {line}\n" for line in lines)


def setup_text(target: str, python: str, env: Mapping[str, str], *, platform: str) -> str:
    """The block of ``setup`` section 1b for ``target``: a ``## `` title, ``# `` lines (where, why, notes), then the
    fragment; or the ``## `` line of the named refusal. Never raises a :class:`FragmentError`."""
    spec = fragment_spec(target)
    try:
        text = fragment(spec.key, python, env, platform=platform)
    except FragmentError as exc:
        return _refused(spec, exc)
    head, *rest = _about(spec, platform)
    return f"## {head}\n" + "".join(f"# {line}\n" for line in rest) + text


def setup_section(settings, *, python: str | None = None, platform: str | None = None) -> str:
    """Section 1b of ``setup``, to write as is (``print(text, end="")``): a blank line, ``SETUP_HEADER``, then each
    target as a blank line and its :func:`setup_text`. A refusal is shown in its block; the others are printed."""
    try:
        python, platform = _host(python, platform)
    except FragmentError as exc:
        return "\n" + SETUP_HEADER + "\n" + "".join("\n" + _refused(spec, exc) for spec in FRAGMENTS)
    env = fragment_env(settings)
    return "\n" + SETUP_HEADER + "\n" + "".join(
        "\n" + setup_text(spec.key, python, env, platform=platform) for spec in FRAGMENTS)


def refusal_text(error: FragmentError) -> str:
    """The one line ``snippet`` writes on standard error for a refusal (stdout stays empty, exit code 2)."""
    return f"refused: {error.code}: {error}; nothing printed"


def unknown_hint(names) -> str:
    """Suffix of the ``client_unknown`` message of quickstart: the fragment targets among ``names`` (constants only,
    never the raw input), or an empty string."""
    asked = set(names)
    named = [key for key in KEYS if key in asked]
    if not named:
        return ""
    return ("; " + ", ".join(named) + ": configured by hand only, nothing written (print the fragment with "
            "memory-os-admin snippet <client>)")
