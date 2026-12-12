"""4.4.0, Lot 4 (arbitrages N1, C5, E2; the single pass on ``ops/cli.py``): the commands the Lot 4 adds to
``memory-os-admin``, wired to the modules of the chantiers (``ops/agents_md.py``, ``ops/client_fragments.py``,
``ops/export_md.py``), which are tested in their own modules.

What is proven here:

- ``snippet TARGET`` (N1): ONE parser whose targets are ``("agents-md", *client_fragments.KEYS)``, routed BEFORE the
  settings. ``agents-md`` prints exactly ``agents_md.AGENTS_MD`` and nothing else with ``OpsSettings.from_env`` raising
  and an invalid ``MEMORY_V4_URL``; a client target reads the settings in ``cmd_snippet`` (an invalid one:
  ``refused: settings_invalid``, exit 2, stdout empty) and prints exactly the fragment of ``client_fragments`` (stdout)
  and where to paste it (stderr), for the host and for each simulated platform with its interpreter; a refusal is exit
  2, nothing on stdout and never the value; nothing is written, the token is never printed, no connection is opened;
  the same from the real entry point in a child process (``ui_client_440.child_env``: an ephemeral URL, 8765 refused);
- ``setup`` section ``# 1b`` (C5): after the registry and before the hooks, exactly
  ``client_fragments.setup_section`` with the absolute running Python (fixed per simulated platform); never
  ``agents-md`` nor a hook command in setup; a refused fragment is shown in its block and setup still succeeds;
- ``export-md`` (E2): the parser refuses a bad usage with exit 2 before any setting is read (exclusive and required
  ``--project``/``--all-projects``, required ``--output``, ``--replace`` only with ``--apply``, ``--project '*'``,
  no abbreviation); every option reaches ``export_md.export`` and its report is printed with ``exit_status``; end to
  end on a throwaway lexical store: preview, ``--apply``, ``target_exists``, ``--apply --replace``, ``~`` expanded,
  ``~/.claude`` refused, the store unchanged, no network, and a child process (``test_posix_*``); refused on Windows
  in 4.4.0 (``test_windows_*``);
- the module docstring (the ``--help`` text) lists every subcommand of the parser; ``v4/docs/OPERATIONS.md`` documents
  the commands (the sentences pinned by ``test_readme_claims_440.py`` unchanged) and holds no finding of the guard.

Lot 4 correction (review cli-porte-docs): ``settings_invalid`` is ONE fixed message (``settings.URL_RULE``), never a
part of the URL that ``urlsplit`` quotes (a non-numeric port); ``export-md`` with an invalid URL answers a JSON
report ``settings_invalid`` (exit 2), never a traceback; ``docs/CLIENTS.md`` names ``memory-os-admin snippet
agents-md`` and every fragment target with its documented location.

LEXICAL module: SQLite engines of the lexical profile only (``Config.lexical``), no server over HTTP, no marker, no
skip. The tests of the OTHER system are not collected (removed at the end of the module, as in
``test_logfile_440.py``), never skipped. Every test runs with HOME, the store, ops and backup directories, the token
file and an EPHEMERAL ``MEMORY_V4_URL`` below its ``tmp_path`` (autouse ``isolated``); the platform of a fragment and
of ``setup`` is simulated with pure paths, so the Windows forms are checked on any host. Credential-shaped values are
built by concatenation at run time; times are fixed UTC instants (the TZ gate).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import socket
import stat
import subprocess
import sys

import pytest

import ui_client_440 as ui_client
from memory_os_v4 import Config, MemoryV4, readiness, secret_guard, server
from memory_os_v4.ops import agents_md, auth, cli, clients, export_md
from memory_os_v4.ops import client_fragments as cf
from memory_os_v4.ops.settings import URL_RULE, OpsSettings, validate_url

WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ("darwin", "linux", "win32")
TARGETS = ("agents-md", *cf.KEYS)                     # N1, in this order
URL = "http://127.0.0.1:47123/mcp/"                  # simulated settings only: never contacted (no network)
PYTHONS = {"darwin": "/opt/homebrew/opt/python@3.11/bin/python3.11", "linux": "/home/jo/venv/bin/python",
           "win32": "C:\\Users\\Jo Doe\\venv\\Scripts\\python.exe"}
HOMES = {"darwin": PurePosixPath("/Users/jo"), "linux": PurePosixPath("/home/jo"),
         "win32": PureWindowsPath("C:\\Users\\Jo Doe")}
AT = "2026-12-12T00:00:00Z"
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"   # synthetic, built by concatenation (never a real one)
MARK = "CLI440-" + "witness-" + "beef"                         # planted in values that must never be echoed
# The patterns of test_readme_claims_440.py and test_agents_md_snippet_440.py (copied: each module stands alone).
HOOK_WIRING = re.compile(r"""SessionStart|session-start|stop-nudge|["']hooks["']|\.claude[/\\]{1,2}settings""")
NAMES_THE_SNIPPET = re.compile(r"AGENTS\.md|agents[-_]md", re.I)
SETUP_REGISTRY = "# 1. Connect each AI client through the relay"
SETUP_HOOKS = "\n# 2. Claude Code hooks"
ABSOLUTE_PYTHON = cli._absolute_python                 # the real helper, before any test replaces it


# ------------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Throwaway HOME, store, ops and backup directories, token file and an ephemeral URL (never 8765)."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith("MEMORY_V4_")]:
        monkeypatch.delenv(name)
    values = {"HOME": home, "USERPROFILE": home, "MEMORY_V4_DIR": tmp_path / "store",
              "MEMORY_V4_OPS_DIR": tmp_path / "ops", "MEMORY_V4_BACKUP_DIR": tmp_path / "backups",
              "MEMORY_V4_BACKUP_KEY": tmp_path / "cfg" / "backup.key",
              "MEMORY_V4_TOKEN_FILE": tmp_path / "cfg" / "http.token",
              "MEMORY_V4_URL": f"http://127.0.0.1:{ui_client.free_port()}/mcp/"}
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    ui_client.assert_not_production(dict(os.environ))
    settings = OpsSettings.from_env()
    for directory in (settings.store_dir, settings.ops_dir, settings.backup_dir, settings.token_file, Path.home()):
        assert Path(directory).is_relative_to(tmp_path), directory
    return settings


@pytest.fixture
def no_network(monkeypatch):
    """Any outgoing connection fails the test (the commands of this module open none)."""
    def refuse(*args, **kwargs):
        raise AssertionError("a connection was attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def refuse_settings(monkeypatch, message="the settings were read"):
    def refuse(cls):
        raise AssertionError(message)

    monkeypatch.setattr(OpsSettings, "from_env", classmethod(refuse))


def tree(root: Path) -> dict:
    """Every entry below ``root``: a directory as None, a file as its bytes (nothing created, nothing changed)."""
    return {path.relative_to(root).as_posix(): (None if path.is_dir() else path.read_bytes())
            for path in sorted(root.rglob("*"))}


def pure_settings(platform: str, **changes) -> OpsSettings:
    """Settings of a machine of ``platform``, with pure paths: the same values on every host, nothing on disk."""
    home = HOMES[platform]
    values = dict(url=URL, token_file=home / ".config" / "memory-os" / "http.token", store_dir=home / ".memory-os-v4",
                  backup_dir=home / "memory-os-backups", backup_key=home / ".config" / "memory-os" / "backup.key",
                  ops_dir=home / ".local" / "state" / "memory-os", service_label=None)
    return OpsSettings(**{**values, **changes})


def simulate(monkeypatch, platform: str, settings: OpsSettings, python: str | None = None) -> list:
    """``platform`` as the host, ``settings`` from the environment (each read recorded), the interpreter fixed."""
    reads = []

    def from_env(cls):
        reads.append(platform)
        return settings

    monkeypatch.setattr(OpsSettings, "from_env", classmethod(from_env))
    monkeypatch.setattr(clients, "host_platform", lambda: platform)
    monkeypatch.setattr(cli, "_absolute_python", lambda: PYTHONS[platform] if python is None else python)
    return reads


def usage_error(argv, capsys) -> str:
    """``argv`` is refused by the parser: exit 2, nothing on stdout; the usage error (stderr) is returned."""
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    assert caught.value.code == 2, argv
    out, err = capsys.readouterr()
    assert out == "", argv
    assert "usage: memory-os-admin" in err and "error:" in err, argv
    return err


def child(arguments, env, cwd) -> subprocess.CompletedProcess:
    ui_client.assert_not_production(env)
    return subprocess.run([sys.executable, "-B", "-m", "memory_os_v4.ops.cli", *arguments], env=env, cwd=cwd,
                          capture_output=True, timeout=120)


def lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


# --------------------------------------------------------------------------------------------- snippet (N1)
def test_snippet_agents_md_reads_no_setting_and_prints_only_the_block(tmp_path, monkeypatch, capsys, no_network):
    monkeypatch.setenv("MEMORY_V4_URL", "not-a-url")
    refuse_settings(monkeypatch, "snippet agents-md read the settings")
    monkeypatch.setattr(clients, "host_platform", lambda: pytest.fail("snippet agents-md looked at the platform"))
    before = tree(tmp_path)
    assert cli.main(["snippet", "agents-md"]) == 0
    assert capsys.readouterr() == (agents_md.AGENTS_MD, "")
    assert tree(tmp_path) == before                                          # no file, no token, no directory
    assert not (tmp_path / "cfg").exists()


def test_snippet_has_one_parser_for_the_rules_block_and_the_client_fragments(monkeypatch, capsys, no_network):
    assert not set(agents_md.SNIPPETS) & set(cf.KEYS) and tuple(agents_md.SNIPPETS) == ("agents-md",)
    with pytest.raises(SystemExit) as caught:
        cli.main(["snippet", "--help"])
    assert caught.value.code == 0
    usage = " ".join(capsys.readouterr().out.split())
    assert "{" + ",".join(TARGETS) + "}" in usage                            # exactly the targets of N1, in order
    settings = pure_settings("linux")
    reads = simulate(monkeypatch, "linux", settings)
    for target in TARGETS:
        assert cli.main(["snippet", target]) == 0, target
        out, err = capsys.readouterr()
        if target in agents_md.SNIPPETS:
            assert (out, err) == (agents_md.SNIPPETS[target], "")
        else:
            assert out == cf.fragment(target, PYTHONS["linux"], cf.fragment_env(settings), platform="linux")
    assert reads == ["linux"] * len(cf.KEYS)                                 # only a client target reads them
    for wrong in ("claude-md", "Hermes", "AGENTS.md", "agents_md", "roo", "cursor", "", "agents-md2"):
        usage_error(["snippet", wrong], capsys)
    usage_error(["snippet"], capsys)
    usage_error(["snippet", "agents-md", "extra"], capsys)
    usage_error(["snippet", "agents-md", "--output", "AGENTS.md"], capsys)    # stdout only (N2)
    usage_error(["snippet", "agents-md", "--project", "p"], capsys)
    assert reads == ["linux"] * len(cf.KEYS)


def test_snippet_client_target_prints_the_fragment_for_this_machine(isolated, tmp_path, capsys, no_network):
    auth.create_token(isolated.token_file)
    witness = auth.read_token(isolated.token_file)
    assert witness
    platform = clients.normalize_platform()
    python = str(Path(sys.executable).absolute())
    assert cli._absolute_python() == python
    before = tree(tmp_path)
    for target in cf.KEYS:
        assert cli.main(["snippet", target]) == 0, target
        out, err = capsys.readouterr()
        assert out == cf.render(target, isolated, python=python, platform=platform)
        assert err == cf.help_text(target, platform)
        assert out.isascii() and err.isascii()
        assert json.dumps(str(isolated.token_file)) in out and json.dumps(python) in out
        assert f'"MEMORY_V4_CLIENT_ID": "{target}"' in out or f'MEMORY_V4_CLIENT_ID: "{target}"' in out
        assert witness not in out and witness not in err
        assert not HOOK_WIRING.search(out + err) and not NAMES_THE_SNIPPET.search(out + err)
    assert tree(tmp_path) == before                                          # nothing read was changed or created


@pytest.mark.parametrize("platform", PLATFORMS)
def test_snippet_client_target_on_each_platform(platform, monkeypatch, capsys, no_network):
    settings = pure_settings(platform)
    reads = simulate(monkeypatch, platform, settings)
    printed = []
    for target in cf.KEYS:
        assert cli.main(["snippet", target]) == 0, target
        out, err = capsys.readouterr()
        assert out == cf.fragment(target, PYTHONS[platform], cf.fragment_env(settings), platform=platform)
        assert err == cf.help_text(target, platform) and cf.where_text(target, platform) in err
        assert json.dumps(str(settings.token_file)) in out
        printed += [out, err]
    assert reads == [platform] * len(cf.KEYS)
    if platform == "linux":
        assert not any("Library/Application Support" in text for text in printed)


# A non-numeric or out-of-range port makes urlsplit quote the value in its own message (review cli-porte-docs).
BAD_URLS = ("http://h.example:1/mcp/?" + MARK, "http://127.0.0.1:" + MARK + "/mcp/", "http://127.0.0.1:-5/mcp/",
            "http://127.0.0.1:99999/mcp/", "http://[::1" + MARK + "/mcp/", "not-a-url-" + MARK)


@pytest.mark.parametrize("bad", BAD_URLS)
def test_snippet_settings_invalid_is_refused_before_anything(bad, isolated, tmp_path, monkeypatch, capsys,
                                                            no_network):
    monkeypatch.setenv("MEMORY_V4_URL", bad)
    with pytest.raises(ValueError):
        validate_url(bad)
    before = tree(tmp_path)
    for target in cf.KEYS:
        assert cli.main(["snippet", target]) == 2, target
        assert capsys.readouterr() == ("", f"refused: settings_invalid: {URL_RULE}; nothing printed\n")
    assert MARK not in URL_RULE and "-5" not in URL_RULE and "99999" not in URL_RULE
    assert cli.main(["snippet", "agents-md"]) == 0 and capsys.readouterr() == (agents_md.AGENTS_MD, "")
    assert tree(tmp_path) == before


@pytest.mark.parametrize("bad", BAD_URLS)
def test_export_md_with_an_invalid_url_is_a_json_refusal_with_exit_2(bad, isolated, tmp_path, monkeypatch, capsys,
                                                                    no_network):
    """export-md never uses the URL, but ``main`` checks it for every command but snippet: a JSON report on stdout,
    exit 2, a fixed message, never a traceback nor the value; nothing created. Another command keeps its behaviour."""
    monkeypatch.setenv("MEMORY_V4_URL", bad)
    before = tree(tmp_path)
    assert cli.main(["export-md", "--all-projects", "--output", str(tmp_path / "MEMORY.md")]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out) == {"ok": False, "code": "settings_invalid",
                               "error": export_md.MESSAGES["settings_invalid"]} and err == ""
    assert export_md.MESSAGES["settings_invalid"].startswith(URL_RULE) and MARK not in out
    assert export_md.exit_status(json.loads(out)) == 2 and tree(tmp_path) == before
    with pytest.raises(ValueError):
        cli.main(["doctor"])                                     # unchanged: raised before the command runs


@pytest.mark.parametrize("case", ["relative", "control", "unknown", "ephemeral", "secret"])
def test_snippet_refusals_print_nothing_and_never_the_value(case, monkeypatch, capsys, no_network):
    home = HOMES["linux"]
    settings, python, expected = pure_settings("linux"), None, None
    if case == "relative":
        settings = pure_settings("linux", token_file=PurePosixPath(MARK + "/http.token"))
        expected = "fragment_value_refused: MEMORY_V4_TOKEN_FILE: not an absolute path for this platform"
    elif case == "control":
        python = "/opt/" + MARK + "\x07/python"
        expected = "fragment_value_refused: python: holds U+0007"
    elif case == "unknown":
        expected = "fragment_python_unusable: python: the running interpreter is unknown"
    elif case == "ephemeral":
        python = str(home / ".cache" / "uv" / "archive-v0" / MARK / "bin" / "python")
        expected = ("fragment_python_unusable: python: an ephemeral interpreter (uvx, uv cache, build environment); "
                    "use a durable one")
    else:
        settings = pure_settings("linux", ops_dir=home / GH / "state")
    simulate(monkeypatch, "linux", settings, python)
    if case == "unknown":                     # Python does not know its interpreter: the real helper gives None
        monkeypatch.setattr(cli, "_absolute_python", ABSOLUTE_PYTHON)
        monkeypatch.setattr(sys, "executable", "")
    for target in cf.KEYS:
        assert cli.main(["snippet", target]) == 2, (case, target)
        out, err = capsys.readouterr()
        assert out == "", (case, target)
        assert err.startswith("refused: fragment_") and err.endswith("; nothing printed\n") and err.count("\n") == 1
        assert MARK not in err and GH not in err
        if expected is not None:
            assert err == f"refused: {expected}; nothing printed\n", (case, err)
        else:
            assert err.startswith("refused: fragment_secret_refused: the fragment matches the secret guard (")
            assert "github_token" in err


def test_snippet_from_the_real_entry_point_in_a_child_process(tmp_path):
    base = tmp_path / "child"
    absent = base / "absent.token"
    env = ui_client.child_env(base, MEMORY_V4_TOKEN_FILE=str(absent))
    home = Path(env["HOME"])
    rules = child(["snippet", "agents-md"], {**env, "MEMORY_V4_URL": "not-a-url"}, tmp_path)
    assert (rules.returncode, rules.stderr) == (0, b""), rules.stderr[-2000:]
    assert lf(rules.stdout) == agents_md.AGENTS_MD.encode("ascii")
    entry = child(["snippet", "stdio"], env, tmp_path)
    assert entry.returncode == 0, entry.stderr[-2000:]
    platform = clients.normalize_platform()
    expected = cf.fragment("stdio", str(Path(sys.executable).absolute()),
                           {name: env[name] for name in cf.ENV_KEYS}, platform=platform)
    assert lf(entry.stdout) == expected.encode("ascii")
    assert lf(entry.stderr) == cf.help_text("stdio", platform).encode("ascii")
    assert not absent.exists() and not (base / "ops").exists() and list(home.iterdir()) == []
    unknown = child(["snippet", "claude-md"], env, tmp_path)
    assert unknown.returncode == 2 and unknown.stdout == b""


# ------------------------------------------------------------------------------------------- setup section 1b (C5)
def run_setup(monkeypatch, capsys, platform: str, settings: OpsSettings, python: str | None = None) -> str:
    simulate(monkeypatch, platform, settings, python)
    monkeypatch.setattr(auth, "create_token", lambda path: False)            # portable: no token written here
    monkeypatch.setattr(readiness, "build_identity", lambda: {"commit": None, "source_dirty": None})
    assert cli.main(["setup"]) == 0
    out, err = capsys.readouterr()
    assert err == ""
    return out


@pytest.mark.parametrize("platform", PLATFORMS)
def test_setup_prints_section_1b_after_the_registry_and_before_the_hooks(platform, monkeypatch, capsys, no_network):
    settings = pure_settings(platform)
    out = run_setup(monkeypatch, capsys, platform, settings)
    section = cf.setup_section(settings, python=PYTHONS[platform], platform=platform)
    assert out.count(section) == 1 and out.count(cf.SETUP_HEADER) == 1
    start = out.index(section)
    assert out.index(SETUP_REGISTRY) < start and out.index(SETUP_HOOKS) == start + len(section)
    for client in clients.CLIENTS:                                           # the 11 clients of the registry, first
        assert out.index(f"## {client.name}") < start, client.key
    blocks = [section.index(f"\n## {spec.name} ({spec.key}) - fragment only; where: {spec.where(platform)}\n")
              for spec in cf.FRAGMENTS]
    assert blocks == sorted(blocks) and "fragment refused" not in section
    for spec in cf.FRAGMENTS:
        assert cf.fragment(spec.key, PYTHONS[platform], cf.fragment_env(settings), platform=platform) in section
    assert json.dumps(PYTHONS[platform]) in section                          # the absolute Python of this machine
    assert not HOOK_WIRING.search(section) and "hook session-start" not in section and "hook stop-nudge" not in section
    assert not NAMES_THE_SNIPPET.search(out)                                 # agents-md is never in setup
    if platform == "linux":
        assert "Library/Application Support" not in out


def test_setup_section_1b_uses_the_absolute_running_python_on_this_host(isolated, monkeypatch, capsys, no_network):
    monkeypatch.setattr(readiness, "build_identity", lambda: {"commit": None, "source_dirty": None})
    assert cli.main(["setup"]) == 0
    out = capsys.readouterr().out
    witness = auth.read_token(isolated.token_file)                          # created by setup, never printed
    assert witness and witness not in out and "token: created" in out
    python = str(Path(sys.executable).absolute())
    section = cf.setup_section(isolated, python=python, platform=clients.normalize_platform())
    assert out.count(section) == 1 and "fragment refused" not in section and json.dumps(python) in section
    monkeypatch.setattr(sys, "executable", "")
    assert cli._absolute_python() is None


@pytest.mark.parametrize("case, code", [("control", "fragment_value_refused: python: holds U+0007"),
                                        ("unknown", "fragment_python_unusable: python: the running interpreter is "
                                                    "unknown")])
def test_setup_shows_a_refused_fragment_in_line_and_still_succeeds(case, code, monkeypatch, capsys, no_network):
    settings = pure_settings("linux")
    simulate(monkeypatch, "linux", settings, "/opt/py" + "\x07" + "thon")
    if case == "unknown":                     # Python does not know its interpreter: the real helper gives None
        monkeypatch.setattr(cli, "_absolute_python", ABSOLUTE_PYTHON)
        monkeypatch.setattr(sys, "executable", "")
    monkeypatch.setattr(auth, "create_token", lambda path: False)
    monkeypatch.setattr(readiness, "build_identity", lambda: {"commit": None, "source_dirty": None})
    assert cli.main(["setup"]) == 0
    out = capsys.readouterr().out
    for spec in cf.FRAGMENTS:
        assert f"## {spec.name} ({spec.key}) - fragment refused: {code}; nothing printed\n" in out
    assert "\x07" not in out and 'MEMORY_V4_CLIENT_ID: "hermes"' not in out
    assert out.index(SETUP_REGISTRY) < out.index(cf.SETUP_HEADER) < out.index(SETUP_HOOKS)
    assert "# 4. Then check everything" in out


# --------------------------------------------------------------------------------------------- export-md (E2)
def test_export_md_usage_errors_exit_2_before_any_setting(tmp_path, monkeypatch, capsys, no_network):
    refuse_settings(monkeypatch, "export-md read the settings for a usage error")
    output = str(tmp_path / "MEMORY.md")
    before = tree(tmp_path)
    for argv in (
        ["--output", output],                                                # neither --project nor --all-projects
        ["--project", "p", "--all-projects", "--output", output],            # both
        ["--project", "p"],                                                  # no --output
        ["--all-projects"],
        ["--project", "p", "--output", output, "--replace"],                 # --replace without --apply
        ["--project", "*", "--output", output],                              # every project is --all-projects
        ["--project", "", "--output", output],
        ["--project", "a\x01b", "--output", output],
        ["--project", "x" * 513, "--output", output],
        ["--all", "--output", output],                                       # no abbreviation
        ["--all-projects", "--output", output, "--app"],
        ["--all-projects", "--output", output, "--rep", "--apply"],
        ["--all-projects", "--output", output, "extra"],
    ):
        usage_error(["export-md", *argv], capsys)
    err = usage_error(["export-md", "--project", "p", "--output", output, "--replace"], capsys)
    assert "usage: memory-os-admin export-md" in err and "--replace requires --apply" in err
    err = usage_error(["export-md", "--project", "*", "--output", output], capsys)
    assert "argument --project: a project label of 1 to 512 characters" in err
    assert tree(tmp_path) == before


def test_export_md_passes_every_option_to_the_api_and_prints_its_report(isolated, monkeypatch, capsys, no_network):
    seen = []
    answers = iter([{"ok": True, "mode": "preview"}, {"ok": False, "code": "invalid_arguments", "error": "e"},
                    {"ok": False, "code": "target_exists", "error": "e"}])

    def fake_export(settings, **arguments):
        seen.append((settings, arguments))
        return next(answers)

    monkeypatch.setattr(export_md, "export", fake_export)
    assert cli.main(["export-md", "--project", "x" * 512, "--output", "~/MEMORY.md"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "mode": "preview"}
    assert cli.main(["export-md", "--all-projects", "--output", "o.md", "--at", AT, "--apply", "--replace"]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "invalid_arguments"
    assert cli.main(["export-md", "--project", "billing", "--output", "o.md", "--apply"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "target_exists"
    assert seen == [
        (isolated, {"output": "~/MEMORY.md", "project": "x" * 512, "all_projects": False, "at": None, "apply": False,
                    "replace": False}),
        (isolated, {"output": "o.md", "project": None, "all_projects": True, "at": AT, "apply": True,
                    "replace": True}),
        (isolated, {"output": "o.md", "project": "billing", "all_projects": False, "at": None, "apply": True,
                    "replace": False}),
    ]


def test_export_md_refusals_without_a_store_are_reports_with_exit_1(isolated, tmp_path, capsys, no_network):
    output = tmp_path / "MEMORY.md"

    def report(*argv):
        code = cli.main(["export-md", *argv])
        printed = json.loads(capsys.readouterr().out)
        assert code == export_md.exit_status(printed)
        return code, printed

    code, printed = report("--all-projects", "--output", str(output))
    assert (code, printed) == (1, export_md.export(isolated, output=str(output), all_projects=True))
    assert printed == {"ok": False, "code": "store_missing", "error": export_md.MESSAGES["store_missing"]}
    assert report("--project", "p", "--output", str(output), "--at", "not-a-date")[1]["code"] == "invalid_time"
    assert report("--project", "p", "--output", str(tmp_path / "absent" / "M.md"))[1]["code"] == (
        "target_parent_missing")
    isolated.store_dir.mkdir()
    assert report("--project", "p", "--output", str(isolated.store_dir / "M.md"))[1]["code"] == (
        "target_forbidden_location")
    (isolated.store_dir / "items.jsonl").write_text("", encoding="utf-8")
    assert report("--project", "p", "--output", str(output), "--apply")[1]["code"] == "backend_unsupported"
    assert not output.exists()


def call(tool, /, **arguments):
    result = server.dispatch(tool, arguments)
    assert result.get("ok") is not False, result
    return result


def seed(store_dir: Path, monkeypatch) -> None:
    """A lexical store: a decision with an anchor, a fact, a fact holding a token written as before 4.4.0 (no guard),
    a project block and an open task; the engine is closed at the end (the service is stopped)."""
    engine = MemoryV4(config=Config.lexical(data_dir=str(store_dir), work_state=True))
    try:
        monkeypatch.setattr(server, "_engine", engine)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
        call("memory_add_facts", project="P", request_id="facts", facts=[
            {"text": "Billing uses the blue cluster.", "item_id": "p-decision", "tags": ["decision"],
             "event_time": "2026-03-01T09:00:00Z",
             "code_anchors": [{"path": "src/billing/service.py", "symbol": "Billing.run", "line": 42,
                               "commit": "0123abcd"}]},
            {"text": "The deploy runs on Fridays.", "item_id": "p-fact", "event_time": "2026-02-01T09:00:00Z"}])
        with monkeypatch.context() as patch:
            patch.setattr(secret_guard, "check", lambda *args, **kwargs: None)
            call("memory_add_facts", project="P", request_id="legacy", facts=[
                {"text": "Legacy token " + GH, "item_id": "p-legacy", "event_time": "2026-02-02T09:00:00Z"}])
        call("memory_block_set", project="P", name="project_state", text="State of P.", request_id="b1")
        call("memory_task_create", project="P", request_id="t1", title="Open task", next_action="Review")
    finally:
        engine.close()


def store_files(store: Path) -> dict:
    return {path.name: (path.stat().st_size, path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
            for path in sorted(store.iterdir())}


def export_cli(capsys, *argv) -> tuple[int, dict]:
    code = cli.main(["export-md", *argv])
    out, err = capsys.readouterr()
    assert err == ""
    return code, json.loads(out)


def test_posix_export_md_end_to_end_on_a_throwaway_store(isolated, tmp_path, monkeypatch, capsys):
    seed(isolated.store_dir, monkeypatch)
    before = store_files(isolated.store_dir)
    assert sorted(before) == ["store.sqlite3", "writer.lock"]
    output = tmp_path / "repo" / "MEMORY.md"
    output.parent.mkdir()
    with monkeypatch.context() as patch:
        for name in ("connect", "connect_ex"):
            patch.setattr(socket.socket, name, lambda *a, **k: pytest.fail("a connection was attempted"))
        code, preview = export_cli(capsys, "--project", "P", "--output", str(output), "--at", AT)
        assert code == 0 and preview["ok"] and preview["mode"] == "preview" and preview["target"] == "absent"
        assert preview == export_md.export(isolated, output=str(output), project="P", at=AT)
        assert not output.exists() and list(output.parent.iterdir()) == []
        code, written = export_cli(capsys, "--project", "P", "--output", str(output), "--at", AT, "--apply")
        assert code == 0 and written["mode"] == "written" and written["replaced"] is False
        data = output.read_bytes()
        assert hashlib.sha256(data).hexdigest() == written["sha256"] == preview["sha256"]
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
        text = data.decode("utf-8")
        assert text.splitlines()[0] == export_md.MARKER and "Billing uses the blue cluster." in text
        assert "  (anchor path src/billing/service.py; symbol Billing.run; line 42; commit 0123abcd)" in text
        assert "Legacy token \\[secret:github_token\\]" in text and GH not in text and "Open: Open task" in text
        assert written["counts"] == {"blocks": 1, "decisions": 1, "facts": 2, "tasks": 1, "anchors": 1}
        code, refused = export_cli(capsys, "--project", "P", "--output", str(output), "--at", AT, "--apply")
        assert (code, refused["code"]) == (1, "target_exists") and output.read_bytes() == data
        code, replaced = export_cli(capsys, "--project", "P", "--output", str(output), "--at", AT, "--apply",
                                    "--replace")
        assert code == 0 and replaced["replaced"] is True and replaced["sha256"] == preview["sha256"]
        code, home = export_cli(capsys, "--project", "P", "--output", "~/MEMORY.md", "--at", AT, "--apply")
        assert code == 0 and (Path.home() / "MEMORY.md").read_bytes() == data
        (Path.home() / ".claude").mkdir()
        code, forbidden = export_cli(capsys, "--project", "P", "--output", "~/.claude/MEMORY.md", "--apply")
        assert (code, forbidden["code"]) == (1, "target_forbidden_location")
        assert list((Path.home() / ".claude").iterdir()) == []
        code, everything = export_cli(capsys, "--all-projects", "--output", str(tmp_path / "ALL.md"), "--at", AT)
        assert code == 0 and everything["projects"] == 1 and not (tmp_path / "ALL.md").exists()
        code, unknown = export_cli(capsys, "--project", "Q", "--output", str(tmp_path / "Q.md"), "--apply")
        assert (code, unknown["code"]) == (1, "project_not_found")
    assert store_files(isolated.store_dir) == before                        # nothing written, no -wal/-shm created
    env = ui_client.child_env(tmp_path / "child", MEMORY_V4_DIR=str(isolated.store_dir),
                              MEMORY_V4_OPS_DIR=str(isolated.ops_dir), MEMORY_V4_BACKUP_DIR=str(isolated.backup_dir))
    target = tmp_path / "repo" / "CHILD.md"
    done = child(["export-md", "--project", "P", "--output", str(target), "--at", AT, "--apply"], env, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout)
    assert report["ok"] and report["sha256"] == preview["sha256"] and target.read_bytes() == data
    assert store_files(isolated.store_dir) == before


def test_windows_export_md_is_refused_on_windows_in_4_4_0(isolated, tmp_path, monkeypatch, capsys):
    seed(isolated.store_dir, monkeypatch)
    output = tmp_path / "MEMORY.md"
    with monkeypatch.context() as patch:
        for name in ("connect", "connect_ex"):
            patch.setattr(socket.socket, name, lambda *a, **k: pytest.fail("a connection was attempted"))
        code, report = export_cli(capsys, "--project", "P", "--output", str(output), "--at", AT, "--apply")
    assert (code, report["code"]) == (1, "readonly_open_unqualified_platform") and not report["ok"]
    assert not output.exists()


# ------------------------------------------------------------------------------------------------- help, docstring
def test_the_module_docstring_lists_every_subcommand(capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["--help"])
    assert caught.value.code == 0
    out = capsys.readouterr().out
    commands = re.search(r"\{([a-z,-]+)\}", out).group(1).split(",")
    assert {"ui", "snippet", "export-md", "setup", "hook"} <= set(commands) and len(commands) == len(set(commands))
    listed = [line.split()[0] for line in cli.__doc__.splitlines()[2:] if line.strip() and not line.startswith(" ")]
    assert sorted(listed) == sorted(commands)
    doc = " ".join(cli.__doc__.split())
    assert "agents-md" in doc and "|".join(cf.KEYS) in doc and "--apply [--replace]" in doc
    assert " ".join(out.split()).startswith("usage: memory-os-admin [-h]")



def test_clients_md_names_the_snippet_command_and_every_fragment():
    """Review cli-porte-docs (spec [3], modification 5): ``docs/CLIENTS.md`` names the command that prints the rules
    block (it does not copy the block), and its table of the clients configured by hand names every target of
    ``client_fragments.FRAGMENTS`` with its documented location (macOS and Linux)."""
    raw = (ROOT / "docs" / "CLIENTS.md").read_text(encoding="utf-8")
    text = " ".join(raw.split())
    assert ("`memory-os-admin snippet agents-md` prints these rules as one ready-to-paste block (stdout only; nothing "
            "is written, no hook is installed).") in text
    assert agents_md.AGENTS_MD.strip().splitlines()[1] not in raw                  # the block itself is not copied
    rows = {line.split("|")[2].strip(): line for line in raw.splitlines() if line.startswith("| ") and "`" in line}
    for fragment in cf.FRAGMENTS:
        row = rows.get(f"`{fragment.key}`")
        assert row is not None, fragment.key
        path = fragment.where_posix.split(" ")[0]
        assert fragment.key == "stdio" or f"`{path}`" in row, (fragment.key, path)
    for code in ("fragment_value_refused", "fragment_python_unusable", "fragment_secret_refused",
                 "fragment_env_invalid", "settings_invalid"):
        assert f"`{code}`" in text, code
    assert secret_guard.DEFAULT.scan_text(raw) == []


def test_the_docs_say_what_setup_the_relay_and_export_md_really_do(monkeypatch, capsys, no_network):
    """Review cli-porte-docs: the registry section of ``setup`` prints CLIENT_ID, URL and TOKEN_FILE (section 1b and
    quickstart add OPS_DIR), checked on the real output; the relay is ``<python> -m memory_os_v4.ops.relay`` (C6);
    ``invalid_arguments`` is an API code (the command refuses a bad usage itself); a replacement is not previewed."""
    out = run_setup(monkeypatch, capsys, "linux", pure_settings("linux"), PYTHONS["linux"])
    registry, section_1b = out.split(SETUP_REGISTRY, 1)[1].split("# 1b", 1)
    assert "MEMORY_V4_TOKEN_FILE" in registry and "MEMORY_V4_OPS_DIR" not in registry
    assert "MEMORY_V4_OPS_DIR" in section_1b
    clients_md = " ".join((ROOT / "docs" / "CLIENTS.md").read_text(encoding="utf-8").split())
    operations = " ".join((ROOT / "v4" / "docs" / "OPERATIONS.md").read_text(encoding="utf-8").split())
    export_doc = (ROOT / "v4" / "docs" / "EXPORT_MD_v1.md").read_text(encoding="utf-8")
    agents = " ".join((ROOT / "AGENTS.md").read_text(encoding="utf-8").split())
    assert ("the registry section of `setup` prints the same command with `MEMORY_V4_CLIENT_ID`, `MEMORY_V4_URL` and "
            "`MEMORY_V4_TOKEN_FILE`") in clients_md
    assert "token file path, ops folder" not in clients_md and "form that `setup` and `snippet` print" not in clients_md
    for text in (operations, agents):
        assert "`<python> -m memory_os_v4.ops.relay`" in text or "`<python> -m memory_os_v4.ops.relay`)" in text
        assert "go through `memory-os-relay`" not in text and "reached through `memory-os-relay`" not in text
    assert "names the field or the rule, never the value" in operations
    row = [line for line in export_doc.splitlines() if line.startswith("| `invalid_arguments` |")]
    assert len(row) == 1 and "API (`export(...)`) and `--output ''` only" in row[0]
    assert "A replacement is not previewed" in operations and "A replacement is not previewed" in export_doc


def test_operations_md_documents_the_lot_4_commands():
    raw = (ROOT / "v4" / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    text = " ".join(raw.split())
    for phrase in ("memory-os-admin snippet agents-md", "memory-os-admin snippet hermes|goose|opencode|cline|stdio",
                   "section `1b` of `setup`", "### Text to paste (4.4.0): `memory-os-admin snippet TARGET`",
                   "refused: settings_invalid", "Add-Content -Encoding ascii -Path AGENTS.md", "`fragment-clients`",
                   "### Markdown export (4.4.0): `memory-os-admin export-md`",
                   "memory-os-admin export-md (--project P | --all-projects) --output PATH [--at ISO] "
                   "[--apply [--replace]]", export_md.MARKER, "`readonly_open_unqualified_platform`",
                   "`EXPORT_MD_v1.md`", "`MEMORY_V4_PROJECT_REGISTRY`"):
        assert phrase in text, phrase
    for target in TARGETS:
        assert f"`{target}`" in text, target
    # The sentences pinned by test_readme_claims_440.py stay; the former pointer to AGENTS.md is replaced.
    assert ("**Claude Code hooks, optional** (printed by `setup`; merge them by hand into `~/.claude/settings.json`, "
            "no installer writes them)") in text
    assert "`memory-os-admin hook session-start` injects the compact project brief" in text
    assert "Shared agent rules: `AGENTS.md` / `CLAUDE.md` at the repository root." not in text
    assert secret_guard.DEFAULT.scan_text(raw) == []

# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
