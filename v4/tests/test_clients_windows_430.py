"""4.3.0, W5: the clients on Windows (contract 4.3.0 §3 W5, D14, Q5; 4.2.0 Lot 2 W5, D17, D18, Q8).

Three groups, as in ``test_service_windows_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml`` (step "W5 clients"): each
  accepted client written for real under a test ``%USERPROFILE%`` / ``%APPDATA%`` (Claude Desktop classic, VS Code by
  the Copilot rule, Gemini CLI; Claude Code through a fake ``claude.exe`` and a fake ``claude.cmd``), read back, its
  DACL read, the preview repeated (``unchanged``), then removed by ``uninstall``; Claude Desktop in a simulated MSIX
  install (``%LOCALAPPDATA%\\Packages\\Claude_*``) refused with nothing written; every refused client refused by name
  with what to paste and nothing written; ``tasklist`` read completely (this process in it), absent, failing,
  unreadable, in a non-UTF-8 code page, never "no process"; a Python writer and a ``claude.exe`` seen running;
  ``claude.exe`` / ``claude.cmd`` / ``claude.ps1`` alone / absent; a ``.cmd`` command line that ``cmd.exe`` would
  interpret refused (and the control: the same line run without the guard does execute the injected command); the
  ``claude`` command run in a Job Object cut at its deadline. The fake ``claude.exe`` is a real executable: the
  distlib launcher of pip (``MEMORY_OS_W5_LAUNCHER``) with a shebang and a zipped ``__main__.py``, as pip builds
  console scripts. Every measure is printed on a line starting ``W5-MEASURE``. None may be skipped;
  ``tools/w1/winfs_report.py --tests v4/tests/test_clients_windows_430.py`` checks the exact inventory.
- ``test_posix_*``: none (POSIX keeps ``pgrep`` and ``which``; its tests are unchanged).
- ``test_decision_*`` and ``test_guard_*``: the pure parts and the static guards, on every system.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import zipfile

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import clients, quickstart as qs, winproc
from memory_os_v4.ops.clients import ClientPathError, WINDOWS_OS

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
ROOT = HERE.parents[1]
ACCEPTED = ("claude-code", "claude-desktop", "vscode", "gemini-cli")
REFUSED = ("codex", "cursor", "zed", "antigravity", "grok", "devin", "windsurf")


def measure(name, **values):
    print("W5-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


def _bootstrap():
    spec = importlib.util.spec_from_file_location("w5_bootstrap", ROOT / "scripts/memory_os_bootstrap.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _env(home: Path) -> dict:
    return {"APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local")}


def _client(key, platform=WINDOWS_OS):
    return next(c for c in clients.platform_clients(platform) if c.key == key)


# --------------------------------------------------------------------------------------------- decisions (pure)
def test_decision_d14_the_windows_column_and_the_named_refusals():
    """D14: the accepted clients and their documented folders; every other known client refused by name."""
    assert set(clients.WINDOWS_PATHS) == set(ACCEPTED)
    assert set(clients.WINDOWS_UNSUPPORTED_REASONS) == set(REFUSED)
    assert set(ACCEPTED) | set(REFUSED) == {c.key for c in clients.CLIENTS}
    assert clients.WINDOWS_PATHS["claude-desktop"] == ("APPDATA", "Claude\\claude_desktop_config.json")
    assert clients.WINDOWS_PATHS["vscode"] == ("USERPROFILE", ".copilot\\mcp-config.json")
    assert clients.windows_display("claude-desktop") == "%APPDATA%\\Claude\\claude_desktop_config.json"
    assert clients.windows_display("codex") is None
    assert str(clients.GEMINI_SYSTEM_SETTINGS_WINDOWS) == "C:\\ProgramData\\gemini-cli\\settings.json"
    assert [c.key for c in clients.clients_for_platform(WINDOWS_OS)] == [c.key for c in clients.CLIENTS
                                                                         if c.key in ACCEPTED]
    assert _client("vscode").fmt == "copilot-json" and _client("vscode").override_env == ("COPILOT_HOME",)
    assert _client("vscode", "darwin").fmt == "vscode"            # macOS and Linux unchanged
    for key in ("codex", "cursor", "zed"):
        assert "no Windows location" in clients.WINDOWS_UNSUPPORTED_REASONS[key]
    for key in ("antigravity", "grok", "devin", "windsurf"):
        assert "no Windows documentation" in clients.WINDOWS_UNSUPPORTED_REASONS[key]


def test_decision_windows_paths_resolved_under_home(tmp_path):
    home = tmp_path / "Jo Doe"
    (home / "AppData" / "Local").mkdir(parents=True)
    env = _env(home)
    assert _client("claude-code").config_path(home, platform=WINDOWS_OS, environ=env) == home / ".claude.json"
    assert _client("claude-desktop").config_path(home, platform=WINDOWS_OS, environ=env) == \
        home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    assert _client("vscode").config_path(home, platform=WINDOWS_OS, environ=env) == home / ".copilot" / "mcp-config.json"
    assert _client("gemini-cli").config_path(home, platform=WINDOWS_OS, environ=env) == home / ".gemini" / "settings.json"
    for key in REFUSED:
        with pytest.raises(ClientPathError) as caught:
            _client(key).config_path(home, platform=WINDOWS_OS, environ=env)
        assert caught.value.code == "client_unsupported_on_os" and "nothing written" in str(caught.value)
    for key, var in (("vscode", "COPILOT_HOME"), ("claude-code", "CLAUDE_CONFIG_DIR"), ("gemini-cli", "GEMINI_CLI_HOME")):
        with pytest.raises(ClientPathError) as caught:
            _client(key).config_path(home, platform=WINDOWS_OS, environ={**env, var: ""})
        assert caught.value.code == "client_env_override"
    # COPILOT_HOME is read even for a client object that was not specialised by on():
    raw = next(c for c in clients.CLIENTS if c.key == "vscode")
    with pytest.raises(ClientPathError):
        raw.config_path(home, platform=WINDOWS_OS, environ={**env, "COPILOT_HOME": "x"})


def test_decision_appdata_must_be_under_home_without_link(tmp_path):
    home = tmp_path / "home"
    (home / "AppData" / "Local").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (home / "link").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    desktop = _client("claude-desktop")
    cases = {"unset": ({}, "client_folder_invalid"), "empty": ({"APPDATA": ""}, "client_folder_invalid"),
             "relative": ({"APPDATA": "AppData/Roaming"}, "client_folder_invalid"),
             "control": ({"APPDATA": str(home) + "/A\x01"}, "client_folder_invalid"),
             "dotdot": ({"APPDATA": str(home / "x" / ".." / "y")}, "client_folder_outside_home"),
             "outside": ({"APPDATA": str(tmp_path / "elsewhere")}, "client_folder_outside_home"),
             "link": ({"APPDATA": str(home / "link" / "Roaming")}, "client_folder_outside_home")}
    for name, (extra, code) in cases.items():
        env = {"LOCALAPPDATA": str(home / "AppData" / "Local"), **extra}
        with pytest.raises(ClientPathError) as caught:
            desktop.config_path(home, platform=WINDOWS_OS, environ=env)
        assert caught.value.code == code, name


def test_decision_q8_msix_desktop_refused_classic_written(tmp_path):
    """Q8 (decision of Claude): a ``Claude_*`` entry in %LOCALAPPDATA%\\Packages -> refusal, with the Edit Config
    hint; no Packages folder -> the documented path; an unlistable one or no LOCALAPPDATA -> refusal, never "classic"."""
    home = tmp_path / "home"
    local = home / "AppData" / "Local"
    local.mkdir(parents=True)
    desktop = _client("claude-desktop")
    env = _env(home)
    assert desktop.config_path(home, platform=WINDOWS_OS, environ=env).name == "claude_desktop_config.json"
    (local / "Packages" / "Microsoft.WindowsCalculator_8wekyb3d8bbwe").mkdir(parents=True)
    assert desktop.config_path(home, platform=WINDOWS_OS, environ=env).name == "claude_desktop_config.json"
    (local / "Packages" / "Claude_pzs8sxrjxfjjc").mkdir()
    with pytest.raises(ClientPathError) as caught:
        desktop.config_path(home, platform=WINDOWS_OS, environ=env)
    assert caught.value.code == "client_desktop_msix"
    assert "Settings > Developer > Edit Config" in str(caught.value) and "Claude_pzs8sxrjxfjjc" in str(caught.value)
    assert clients.read_entry(desktop, home, platform=WINDOWS_OS, environ=env) == ("unsafe-path", None)
    other = tmp_path / "other"
    (other / "AppData" / "Local").mkdir(parents=True)
    (other / "AppData" / "Local" / "Packages").write_text("not a directory")
    with pytest.raises(ClientPathError) as caught:
        desktop.config_path(other, platform=WINDOWS_OS, environ=_env(other))
    assert caught.value.code == "client_desktop_install_unknown"
    with pytest.raises(ClientPathError) as caught:
        desktop.config_path(other, platform=WINDOWS_OS, environ={"APPDATA": _env(other)["APPDATA"]})
    assert caught.value.code == "client_desktop_install_unknown"
    # W5 r2 (Codex r1, blocking 2): Packages itself a link (dangling or not) is never "no MSIX package".
    for name, target in (("dangling", tmp_path / "gone"), ("live", tmp_path / "real-packages")):
        where = tmp_path / f"link-{name}"
        (where / "AppData" / "Local").mkdir(parents=True)
        if name == "live":
            target.mkdir()
        (where / "AppData" / "Local" / "Packages").symlink_to(target, target_is_directory=True)
        with pytest.raises(ClientPathError) as caught:
            desktop.config_path(where, platform=WINDOWS_OS, environ=_env(where))
        assert caught.value.code == "client_desktop_install_unknown" and "link or a junction" in str(caught.value), name


def test_decision_the_bootstrap_table_and_paths_are_the_product_ones(tmp_path):
    bs = _bootstrap()
    assert bs.WINDOWS_CLIENT_TABLE == clients.WINDOWS_PATHS
    assert bs.WINDOWS_UNSUPPORTED_REASONS == clients.WINDOWS_UNSUPPORTED_REASONS
    assert bs.CLAUDE_DESKTOP_EDIT_HINT == clients.CLAUDE_DESKTOP_EDIT_HINT
    assert bs.CLAUDE_DESKTOP_PACKAGE_PREFIX == clients.CLAUDE_DESKTOP_PACKAGE_PREFIX
    table = bs.client_override_env(WINDOWS_OS)
    for client in clients.platform_clients(WINDOWS_OS):
        assert table.get(client.key, ()) == client.override_env, client.key
    home = tmp_path / "home"
    (home / "AppData" / "Local").mkdir(parents=True)
    (tmp_path / "out").mkdir()
    (home / "lnk").symlink_to(tmp_path / "out", target_is_directory=True)
    msix = tmp_path / "msix"
    (msix / "AppData" / "Local" / "Packages" / "Claude_x").mkdir(parents=True)
    dangling = tmp_path / "dangling"
    (dangling / "AppData" / "Local").mkdir(parents=True)
    (dangling / "AppData" / "Local" / "Packages").symlink_to(tmp_path / "nowhere", target_is_directory=True)
    plain = tmp_path / "plain"
    (plain / "AppData" / "Local").mkdir(parents=True)
    (plain / "AppData" / "Local" / "Packages").write_text("x")
    cases = [(home, {}), (home, _env(home)), (home, {**_env(home), "APPDATA": "rel"}),
             (home, {**_env(home), "APPDATA": str(tmp_path / "out")}),
             (home, {**_env(home), "APPDATA": str(home / "lnk")}),
             (home, {**_env(home), "APPDATA": str(home / "a" / ".." / "b")}),
             (home, {**_env(home), "LOCALAPPDATA": ""}), (home, {**_env(home), "COPILOT_HOME": ""}),
             (msix, _env(msix)), (dangling, _env(dangling)), (plain, _env(plain))]
    for where, environ in cases:
        for key in bs.CLIENT_TABLE:
            client = _client(key)
            try:
                theirs = str(client.config_path(where, platform=WINDOWS_OS, environ=environ)), None, None
            except ClientPathError as exc:
                theirs = None, exc.code, str(exc)
            assert bs.client_path(key, str(where), os_kind=WINDOWS_OS, environ=environ) == theirs, (key, environ)


SHARED_WINDOWS = ("install_observation_kind", "windows_folder_decision", "desktop_observations",
                  "desktop_install_kind", "desktop_decision")
# W5 r4 (Codex W5 r3, blocking 1): the observation primitives, by QUALIFIED name.
OS_OBSERVING = {"stat", "lstat", "fstat", "scandir", "listdir", "access", "walk", "readlink", "open", "statvfs",
                "fspath"}
OS_PATH_PURE = {"isabs", "normpath", "abspath", "normcase", "join", "splitdrive", "basename", "dirname", "split",
                "splitext"}
OBSERVING_METHODS = {"exists", "lexists", "is_dir", "is_file", "is_symlink", "is_junction", "is_mount", "stat",
                     "lstat", "iterdir", "resolve", "read_text", "read_bytes", "open", "glob", "rglob", "samefile",
                     "owner", "group", "readlink", "walk", "touch", "mkdir", "unlink", "rename",
                     "write_text", "write_bytes", "chmod", "listdir", "scandir", "access", "isdir", "isfile", "islink",
                     "getsize", "realpath", "ismount", "absolute", "expanduser", "cwd", "home"}
ALLOWED_NAMES = {"any", "ord", "sorted", "list", "len", "enumerate", "isinstance", "str", "getattr", "tuple", "set",
                 "dict", "all", "bool", "int", "next", "iter", "range", "min", "max", "sum", "zip", "repr",
                 "Path", "PureWindowsPath", "ClientPathError", "_WindowsRefusal"}
EXPECTED_OBSERVATIONS = {("install_observation_kind", "lstat"): 1, ("desktop_observations", "scandir"): 1}
ENTRIES = {"product": {"functions": ("desktop_decision", "windows_folder_decision", "desktop_package", "windows_folder",
                                     "Client._windows_config_path"),
                       "dispatch": ("Client.config_path", ("os_kind == WINDOWS_OS",))},
           "bootstrap": {"functions": ("desktop_decision", "windows_folder_decision", "windows_desktop_package",
                                       "windows_folder", "windows_client_path"),
                         "dispatch": ("client_path", ("os_kind == 'win32'",))}}


def _definitions(tree):
    """{name: node} of the module functions and of the methods (``Class.method``)."""
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            found.setdefault(node.name, []).append(node)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef):
                    found.setdefault(f"{node.name}.{member.name}", []).append(member)
    return found


def _dispatch(definitions, name, tests):
    """The statements of the Windows branch (``if``/``elif`` on one of ``tests``) of function ``name``."""
    for function in definitions.get(name, []):
        for node in ast.walk(function):
            if isinstance(node, ast.If) and ast.unparse(node.test) in tests:
                return ast.Module(body=node.body, type_ignores=[])
    return None


def observation_problems(source: str, side: str) -> list:
    """W5 r4: every function REACHABLE (call graph computed on the module's AST) from the Windows entry points of
    ``side`` — the shared decisions, the wrappers and the Windows branch of the client-path dispatch — observes the
    file system ONLY through exactly one ``os.lstat`` (in ``install_observation_kind``) and exactly one
    ``os.scandir`` (in ``desktop_observations``). Refused: any other ``os.*`` call (``stat``, ``listdir``,
    ``access``…), any ``os.path`` call outside the pure ones, any method of the observing kinds (``Path.exists``,
    ``.stat()``, ``.iterdir()``…), any ``_winfs`` call, ``open``, a call that cannot be resolved (a name neither a
    module function, nor a method of the class, nor an allowed builtin or constructor), ``os`` used bare (alias,
    ``getattr(os, …)``), and anywhere in the module ``from os… import`` or ``x = os``/``x = os.<attr>``."""
    tree = ast.parse(source)
    definitions = _definitions(tree)
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in ("os", "nt", "posix", "posixpath",
                                                                                       "ntpath"):
            problems.append(f"{side}: from {node.module} import …")
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] in ("os", "nt", "posix") and a.asname not in
                                                (None, "os") for a in node.names):
            problems.append(f"{side}: os imported under another name")
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            value = node.value
            if (isinstance(value, ast.Name) and value.id == "os") or (
                    isinstance(value, ast.Attribute) and ast.unparse(value).startswith("os.")
                    and ast.unparse(value) != "os.environ"):
                problems.append(f"{side}: alias of os ({ast.unparse(node)[:60]})")
    entries = ENTRIES[side]
    pending = []
    for name in entries["functions"]:
        if len(definitions.get(name, [])) != 1:
            problems.append(f"{side}: entry {name} defined {len(definitions.get(name, []))} times")
        pending += [(name, node, name.split(".")[0] if "." in name else None)
                    for node in definitions.get(name, [])[:1]]
    dispatch = _dispatch(definitions, *entries["dispatch"])
    if dispatch is None:
        problems.append(f"{side}: the Windows dispatch of {entries['dispatch'][0]} is not found")
    else:
        dispatch_name = entries["dispatch"][0]
        pending.append((f"{dispatch_name} (Windows branch)", dispatch,
                        dispatch_name.split(".")[0] if "." in dispatch_name else None))
    seen, counts = set(), {}
    while pending:
        name, node, owner = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        parents = {child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and inner.id == "os":
                parent = parents.get(inner)
                if not (isinstance(parent, ast.Attribute) and parent.value is inner):
                    problems.append(f"{side} {name}: os used bare")
            if not isinstance(inner, ast.Call):
                continue
            func = inner.func
            if isinstance(func, ast.Name):
                if func.id in definitions:
                    pending.append((func.id, definitions[func.id][0], None))
                elif func.id == "open" or func.id not in ALLOWED_NAMES:
                    problems.append(f"{side} {name}: unresolved or observing call {func.id}()")
                continue
            if not isinstance(func, ast.Attribute):
                problems.append(f"{side} {name}: indirect call {ast.unparse(func)[:40]}")
                continue
            receiver = ast.unparse(func.value)
            if receiver == "os":
                if func.attr in ("lstat", "scandir"):
                    counts[(name, func.attr)] = counts.get((name, func.attr), 0) + 1
                else:
                    problems.append(f"{side} {name}: os.{func.attr}()")
            elif receiver == "os.path":
                if func.attr not in OS_PATH_PURE:
                    problems.append(f"{side} {name}: os.path.{func.attr}()")
            elif receiver == "self" and owner:
                target = f"{owner}.{func.attr}"
                if target in definitions:
                    pending.append((target, definitions[target][0], owner))
                else:
                    problems.append(f"{side} {name}: self.{func.attr}() unresolved")
            elif receiver in ("_winfs", "subprocess", "shutil", "pathlib", "glob", "io", "builtins"):
                problems.append(f"{side} {name}: {receiver}.{func.attr}()")
            elif receiver == "stat":
                if func.attr not in ("S_ISLNK", "S_ISDIR", "S_ISREG"):
                    problems.append(f"{side} {name}: stat.{func.attr}()")
            elif func.attr in OBSERVING_METHODS:
                problems.append(f"{side} {name}: .{func.attr}() on {receiver[:40]}")
    if counts != EXPECTED_OBSERVATIONS:
        problems.append(f"{side}: observations {sorted(counts.items())} != {sorted(EXPECTED_OBSERVATIONS.items())}")
    return problems


def shared_guard_problems(product_source: str, bootstrap_source: str) -> list:
    """W5 r3 + r4: the five shared functions defined once each and with the SAME AST (docstrings included) in the
    product and the bootstrap; then ``observation_problems`` on each side (qualified calls, exact multiplicities,
    call graph from the Windows entry points); ``desktop_install_kind`` pure (no ``os``, ``stat`` nor ``Path``)."""
    problems = []
    trees = {"product": ast.parse(product_source), "bootstrap": ast.parse(bootstrap_source)}
    defs = {side: _definitions(tree) for side, tree in trees.items()}
    for name in SHARED_WINDOWS:
        nodes = {side: defs[side].get(name, []) for side in trees}
        if any(len(found) != 1 for found in nodes.values()):
            problems.append(f"{name}: defined {[len(found) for found in nodes.values()]} times (product, bootstrap)")
        elif ast.dump(nodes["product"][0]) != ast.dump(nodes["bootstrap"][0]):
            problems.append(f"{name}: product and bootstrap differ")
    pure = (defs["product"].get("desktop_install_kind") or [None])[0]
    if pure is not None and any(isinstance(n, ast.Name) and n.id in ("os", "stat", "Path") for n in ast.walk(pure)):
        problems.append("desktop_install_kind: not pure (os, stat or Path named)")
    problems += observation_problems(product_source, "product")
    problems += observation_problems(bootstrap_source, "bootstrap")
    return problems


def _sources():
    return ((SRC / "memory_os_v4/ops/clients.py").read_text(encoding="utf-8"),
            (ROOT / "scripts/memory_os_bootstrap.py").read_text(encoding="utf-8"))


def test_guard_w5r3_msix_and_folder_decisions_are_shared_word_for_word():
    product, bootstrap = _sources()
    assert shared_guard_problems(product, bootstrap) == []


def _both(product, bootstrap, old, new):
    assert product.count(old) == 1 and bootstrap.count(old) == 1, old
    return product.replace(old, new, 1), bootstrap.replace(old, new, 1)


def test_guard_w5r3_detects_divergent_copies():
    """Synthetic counterexamples, each refused (W5 r3 and, W5 r4, the symmetric, auxiliary, dispatch and alias ones
    of Codex W5 r3)."""
    product, bootstrap = _sources()
    lstat_line = '        info = os.lstat(path)\n    except FileNotFoundError:\n        return "absent"\n'
    listing_line = "        with os.scandir(cursor) as entries:\n"
    peek = "def _peek(path):\n    return os.path.exists(path)\n\n\ndef desktop_observations(base, parts) -> tuple:"
    mutations = {
        "the r2 defect: the bootstrap re-observes": (product, bootstrap.replace(
            '    if stat.S_ISLNK(info.st_mode) or attributes & 0x400:',
            '    if stat.S_ISLNK(os.lstat(path).st_mode) or attributes & 0x400:', 1)),
        "an error taken for an absence": (product, bootstrap.replace(
            '    except (OSError, ValueError):\n        return "error"', '    except (OSError, ValueError):\n'
            '        return "absent"', 1)),
        "a listing failure taken for classic": (product.replace('        return steps, "error"',
                                                                '        return steps, []', 1), bootstrap),
        "the pure decision observes": (product.replace(
            '    for index, (name, kind) in enumerate(steps):',
            '    os.lstat(".")\n    for index, (name, kind) in enumerate(steps):', 1), bootstrap),
        "a wrapper observes": (product, bootstrap.replace(
            '    refusal = desktop_decision(home, environ, who=who)\n    if refusal is not None:\n'
            '        raise _WindowsRefusal(',
            '    os.lstat(str(home))\n    refusal = desktop_decision(home, environ, who=who)\n'
            '    if refusal is not None:\n        raise _WindowsRefusal(', 1)),
        "a shared function missing": (product, bootstrap.replace("def desktop_install_kind(", "def _desktop_kind(", 1)),
        # W5 r4 (Codex W5 r3):
        "a second lstat added to BOTH copies": _both(product, bootstrap, lstat_line,
                                                     "        os.lstat(path)\n" + lstat_line),
        "a second listing added to BOTH copies": _both(product, bootstrap, listing_line,
                                                       "        os.scandir(cursor).close()\n" + listing_line),
        "an observation through an auxiliary, in both": _both(*_both(
            product, bootstrap, "def desktop_observations(base, parts) -> tuple:", peek),
            "        kind = install_observation_kind(cursor)\n        steps.append((part, kind))",
            "        kind = install_observation_kind(cursor)\n        _peek(cursor)\n        steps.append((part, kind))"),
        "os.stat(APPDATA) in the Windows dispatch of config_path": (product.replace(
            "        elif os_kind == WINDOWS_OS:\n            return self._windows_config_path(home, environ)",
            "        elif os_kind == WINDOWS_OS:\n            os.stat((environ or os.environ).get('APPDATA', '.'))\n"
            "            return self._windows_config_path(home, environ)", 1), bootstrap),
        "os.stat in the Windows dispatch of client_path": (product, bootstrap.replace(
            '    elif os_kind == "win32":\n        return windows_client_path(key, home, environ=environ)',
            '    elif os_kind == "win32":\n        os.stat(environ.get("APPDATA", "."))\n'
            '        return windows_client_path(key, home, environ=environ)', 1)),
        "alias: from os import lstat": _both(
            product.replace("from __future__ import annotations\n",
                            "from __future__ import annotations\nfrom os import lstat as _l\n", 1),
            bootstrap.replace("from __future__ import annotations\n",
                              "from __future__ import annotations\nfrom os import lstat as _l\n", 1),
            lstat_line, lstat_line.replace("os.lstat(path)", "_l(path)")),
        "alias: o = os": _both(product, bootstrap, listing_line,
                               "        o = os\n        o.listdir(cursor)\n" + listing_line),
        "pathlib observation in both": _both(product, bootstrap, "    parts = list(Path(folder).parts[len(base_key):])\n",
                                             "    parts = list(Path(folder).parts[len(base_key):])\n"
                                             "    Path(folder).exists()\n"),
        "a _winfs call in the Windows path of the product": (product.replace(
            "        folder, relative = WINDOWS_PATHS[self.key]\n",
            "        folder, relative = WINDOWS_PATHS[self.key]\n        _winfs.is_link(home)\n", 1), bootstrap),
    }
    for name, (mutated_product, mutated_bootstrap) in mutations.items():
        assert (mutated_product, mutated_bootstrap) != (product, bootstrap), name
        assert shared_guard_problems(mutated_product, mutated_bootstrap), name


def test_decision_w5r3_desktop_install_kind_table():
    kind = clients.desktop_install_kind
    d, a, r, o, e = "directory", "absent", "reparse", "other", "error"
    table = [
        ([("AppData", d), ("Local", d), ("Packages", d)], [], "classic"),
        ([("AppData", d), ("Local", d), ("Packages", d)], ["Microsoft.X_1"], "classic"),
        ([("AppData", d), ("Local", d), ("Packages", d)], ["Claude_pzs8sxrjxfjjc"], "msix"),
        ([("AppData", d), ("Local", d), ("Packages", d)], ["claude_X"], "msix"),
        ([("AppData", d), ("Local", d), ("Packages", d)], "error", "unknown"),
        ([("AppData", d), ("Local", d), ("Packages", d)], None, "unknown"),
        ([("AppData", d), ("Local", d), ("Packages", a)], None, "classic"),
        ([("AppData", a)], None, "classic"),
        ([("AppData", d), ("Local", d), ("Packages", a)], [], "unknown"),          # listed after an absence
        ([("AppData", a), ("Local", d), ("Packages", d)], [], "unknown"),          # present after absent
        ([("AppData", d), ("Local", d), ("Packages", r)], None, "unknown"),
        ([("AppData", d), ("Local", r)], None, "unknown"),
        ([("AppData", d), ("Local", d), ("Packages", o)], None, "unknown"),
        ([("AppData", d), ("Local", d), ("Packages", e)], None, "unknown"),
        ([("AppData", e)], None, "unknown"),
        ([("AppData", d), ("Local", d), ("Packages", "?")], None, "unknown"),
        ([("AppData", d), ("Local", d)], [], "unknown"),                           # Packages never observed
        ([], [], "unknown"),
    ]
    for steps, listing, expected in table:
        assert kind(steps, listing)[0] == expected, (steps, listing)


class StrictFS:
    """W5 r4 (Codex W5 r3, blocking 2): a STRICT fake file system for the parity runs. ``os.lstat`` and
    ``os.scandir`` answer from a script (one answer consumed per call, per path); EVERY other observation primitive
    (``os.stat``, ``os.listdir``, ``os.access``, ``os.readlink``, the observing ``os.path`` functions, the observing
    ``pathlib.Path`` methods, ``open``), and any ``lstat``/``scandir`` outside the script, is recorded as UNEXPECTED
    and fails the call. ``trace`` is the exact sequence ``(primitive, normalized path)``."""
    OS = ("stat", "listdir", "access", "readlink")
    OS_PATH = ("exists", "lexists", "isdir", "isfile", "islink", "ismount", "getsize", "getmtime", "realpath",
               "samefile")
    PATHLIB = ("exists", "is_dir", "is_file", "is_symlink", "is_mount", "stat", "lstat", "iterdir", "resolve",
               "owner", "group", "glob", "rglob", "samefile", "readlink", "read_text", "read_bytes", "open")

    def __init__(self, script):
        self.script = {key: list(answers) for key, answers in script.items()}
        self.trace = []

    def _unexpected(self, what, path):
        self.trace.append((f"UNEXPECTED {what}", os.path.normpath(str(path))))
        raise AssertionError(f"unexpected observation {what} {path}")

    def _answer(self, what, path):
        key = (what, os.path.normpath(str(path)))
        self.trace.append(key)
        if not self.script.get(key):
            self.trace[-1] = (f"UNEXPECTED {what}", key[1])
            raise AssertionError(f"unscripted {what} {path}")
        return self.script[key].pop(0)

    def lstat(self, path, *args, **kwargs):
        answer = self._answer("lstat", path)
        if answer == "absent":
            raise FileNotFoundError(2, "absent", str(path))
        if answer == "error":
            raise PermissionError(13, "denied", str(path))
        mode = {"directory": 0o040755, "reparse": 0o120777, "other": 0o100644}[answer]
        attributes = {"directory": 0x10, "reparse": 0x400, "other": 0x80}[answer]
        return os.stat_result((mode, 1, 1, 1, 0, 0, 0, 0, 0, 0), {"st_file_attributes": attributes})

    def scandir(self, path=".", *args, **kwargs):
        answer = self._answer("scandir", path)
        if isinstance(answer, BaseException):
            raise answer
        entries = [type("Entry", (), {"name": name})() for name in answer]

        class Listing:
            def __enter__(self):
                return iter(entries)

            def __exit__(self, *exc):
                return False
        return Listing()

    def install(self, patch):
        import builtins
        import pathlib
        patch.setattr(os, "lstat", self.lstat)
        patch.setattr(os, "scandir", self.scandir)
        for name in self.OS:
            patch.setattr(os, name, lambda path=".", *a, _n=name, **k: self._unexpected(f"os.{_n}", path))
        for name in self.OS_PATH:
            patch.setattr(os.path, name, lambda path=".", *a, _n=name, **k: self._unexpected(f"os.path.{_n}", path))
        for name in self.PATHLIB:
            patch.setattr(pathlib.Path, name, lambda self_, *a, _n=name, **k: self._unexpected(f"Path.{_n}", self_))
        patch.setattr(builtins, "open", lambda path, *a, **k: self._unexpected("open", path))


def strict_run(monkeypatch, script, call):
    """``(result, trace)`` of ``call()`` under ``StrictFS(script)``; an unexpected observation is the result
    ``("UNEXPECTED", message)``."""
    fs = StrictFS(script)
    with monkeypatch.context() as patch:
        fs.install(patch)
        try:
            result = call()
        except AssertionError as exc:
            result = ("UNEXPECTED", str(exc))
    return result, fs.trace


def parity_cases(home):
    """The 12 sequences: (script, expected trace, expected code). Paths: A = AppData, R = Roaming, L = Local,
    P = Packages. Each folder walk observes its own components (APPDATA: A, R; MSIX: A, L, P), each ONCE."""
    A = os.path.normpath(str(home / "AppData"))
    R, L = os.path.join(A, "Roaming"), os.path.join(A, "Local")
    P = os.path.join(L, "Packages")
    gone = FileNotFoundError(2, "gone")
    walk = [("lstat", A), ("lstat", R), ("lstat", A), ("lstat", L)]
    full = walk + [("lstat", P), ("scandir", P)]

    def base(extra):
        script = {("lstat", A): ["directory", "directory"], ("lstat", R): ["directory"], ("lstat", L): ["directory"]}
        script.update(extra)
        return script
    return {
        "junction then directory": (base({("lstat", P): ["reparse", "directory"]}), walk + [("lstat", P)],
                                    "client_desktop_install_unknown"),
        "junction then error": (base({("lstat", P): ["reparse", "error"]}), walk + [("lstat", P)],
                                "client_desktop_install_unknown"),
        "absent then present": (base({("lstat", P): ["absent", "directory"], ("scandir", P): [["Claude_x"]]}),
                                walk + [("lstat", P)], None),
        "directory then listing gone": (base({("lstat", P): ["directory", "absent"], ("scandir", P): [gone]}), full,
                                        "client_desktop_install_unknown"),
        "directory, empty listing": (base({("lstat", P): ["directory"], ("scandir", P): [[]]}), full, None),
        "directory, Claude_*": (base({("lstat", P): ["directory"], ("scandir", P): [["Claude_pzs8sxrjxfjjc"]]}),
                                full, "client_desktop_msix"),
        "Packages unobservable": (base({("lstat", P): ["error"]}), walk + [("lstat", P)],
                                  "client_desktop_install_unknown"),
        "Packages a file": (base({("lstat", P): ["other"]}), walk + [("lstat", P)],
                            "client_desktop_install_unknown"),
        "AppData junction at the MSIX walk": (base({("lstat", A): ["directory", "reparse", "directory"]}),
                                              walk[:3], "client_desktop_install_unknown"),
        "AppData error at the MSIX walk": (base({("lstat", A): ["directory", "error"]}), walk[:3],
                                           "client_desktop_install_unknown"),
        "AppData junction at the APPDATA walk": (base({("lstat", A): ["reparse", "directory"]}), walk[:1],
                                                 "client_folder_outside_home"),
        "AppData unobservable at the APPDATA walk": (base({("lstat", A): ["error"]}), walk[:1],
                                                     "client_folder_invalid"),
    }


def parity_problems(monkeypatch, home, env, product_call, bootstrap_call) -> list:
    """For each sequence: the product and the bootstrap make EXACTLY the expected observations (order and paths),
    none unexpected, and reach the same decision, the expected one."""
    problems = []
    for name, (script, expected_trace, expected_code) in parity_cases(home).items():
        runs = {side: strict_run(monkeypatch, script, call)
                for side, call in (("product", product_call), ("bootstrap", bootstrap_call))}
        for side, (result, trace) in runs.items():
            if trace != expected_trace:
                problems.append(f"{name} {side}: trace {trace} != {expected_trace}")
            if result[0] == "UNEXPECTED" or result[1] != expected_code:
                problems.append(f"{name} {side}: result {result[:2]} != code {expected_code}")
        if runs["product"] != runs["bootstrap"]:
            problems.append(f"{name}: product and bootstrap differ")
    return problems


def _parity_calls(home, env):
    bs = _bootstrap()
    desktop = _client("claude-desktop")

    def product():
        try:
            return str(desktop.config_path(home, platform=WINDOWS_OS, environ=env)), None, None
        except ClientPathError as exc:
            return None, exc.code, str(exc)

    def bootstrap():
        return bs.client_path("claude-desktop", str(home), os_kind=WINDOWS_OS, environ=env)
    return product, bootstrap


def test_decision_w5r3_divergent_successive_observations_same_decisions(tmp_path, monkeypatch):
    """W5 r3 + r4: the SAME scripted sequences (junction then directory, junction then error, absent then present,
    directory then a listing that is gone, AppData junction or error at either walk…) go through the product
    (``Client.config_path``) and the bootstrap (``client_path``) under a STRICT fake file system: exact and identical
    traces (never a second look at an object, never another primitive), identical and expected decisions."""
    home = tmp_path / "home"
    env = _env(home)
    assert parity_problems(monkeypatch, home, env, *_parity_calls(home, env)) == []


def test_decision_w5r4_an_added_stat_is_caught_by_parity_and_guard(tmp_path, monkeypatch):
    """Control mutation (Codex W5 r3): an ``os.stat(APPDATA)`` added to the Windows dispatch of ``config_path`` is
    caught by the parity (strict file system: unexpected ``os.stat``) AND by the structural guard."""
    home = tmp_path / "home"
    env = _env(home)
    product, bootstrap = _parity_calls(home, env)
    original = clients.Client._windows_config_path

    def mutated(self, home_, environ):
        os.stat((environ or os.environ).get("APPDATA", "."))
        return original(self, home_, environ)
    monkeypatch.setattr(clients.Client, "_windows_config_path", mutated)
    problems = parity_problems(monkeypatch, home, env, product, bootstrap)
    monkeypatch.setattr(clients.Client, "_windows_config_path", original)
    assert problems and any("UNEXPECTED os.stat" in p for p in problems)
    source, bootstrap_source = _sources()
    dispatched = source.replace(
        "        elif os_kind == WINDOWS_OS:\n            return self._windows_config_path(home, environ)",
        "        elif os_kind == WINDOWS_OS:\n            os.stat((environ or os.environ).get('APPDATA', '.'))\n"
        "            return self._windows_config_path(home, environ)", 1)
    assert dispatched != source
    assert any("os.stat()" in p for p in shared_guard_problems(dispatched, bootstrap_source))


def test_decision_what_to_paste_on_windows():
    py = "C:\\Users\\Jo Doe\\venv\\Scripts\\python.exe"
    env = {"MEMORY_V4_URL": "http://127.0.0.1:9/mcp/", "MEMORY_V4_TOKEN_FILE": "C:\\Users\\Jo Doe\\t.token"}
    code = clients.windows_snippet(_client("claude-code"), py, env)
    assert code.startswith("# PowerShell\n& 'claude' 'mcp' 'add' '--scope' 'user' '--transport' 'stdio' '--env' "
                           "'MEMORY_V4_CLIENT_ID=claude-code' ")
    assert code.endswith(" 'memory-os-ai' '--' 'C:\\Users\\Jo Doe\\venv\\Scripts\\python.exe' '-m' 'memory_os_v4.ops.relay'")
    assert "'MEMORY_V4_TOKEN_FILE=C:\\Users\\Jo Doe\\t.token'" in code and code.count("\n") == 1
    assert clients.windows_snippet(_client("codex"), py, env).startswith("# PowerShell\n& 'codex' 'mcp' 'add' 'memory-os-ai' '--env' ")
    # W5 r2 (Codex r1, blocking 1): a value outside the strict set gives NO command, only the values (JSON).
    for value in ("C:\\x&echo.CANARY", "C:\\$env:USERNAME", "C:\\a'b", "C:\\@(1)", "C:\\J\u00e9r\u00f4me", "C:\\x;y",
                  "C:\\a`b", "C:\\{a}", "C:\\x%PATH%", "C:\\dir\\"):
        shown = clients.windows_snippet(_client("claude-code"), py, {**env, "MEMORY_V4_OPS_DIR": value})
        head, body = shown.split("\n", 1)
        assert head.startswith("# not a command: ") and "& '" not in shown, value
        assert f"MEMORY_V4_OPS_DIR={value}" in json.loads(body)["arguments"], value
    assert clients.windows_paste("x", ["it's"]).startswith("# not a command")
    assert clients.windows_quote("it's") == "'it''s'"
    for key in ("claude-desktop", "cursor", "gemini-cli", "zed", "antigravity", "devin", "windsurf"):
        fragment = json.loads(clients.windows_snippet(_client(key), py, env))
        servers = fragment.get("mcpServers") or fragment.get("context_servers")
        assert servers["memory-os-ai"]["command"] == py and servers["memory-os-ai"]["env"]["MEMORY_V4_CLIENT_ID"] == key
    assert "[mcp_servers.memory-os-ai]" in clients.windows_snippet(_client("grok"), py, env)
    text = clients.windows_setup_text(_client("claude-desktop"), py, env)
    assert text.startswith("## Claude Desktop (%APPDATA%\\Claude\\claude_desktop_config.json)")
    assert "Settings > Developer > Edit Config" in text
    text = clients.windows_setup_text(_client("zed"), py, env)
    assert text.startswith("## Zed — not configured automatically on Windows: ") and '"context_servers"' in text


def test_decision_gemini_system_settings_on_windows(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    system = tmp_path / "ProgramData" / "gemini-cli" / "settings.json"
    assert clients.client_notices(("gemini-cli",), home, platform=WINDOWS_OS, environ={},
                                  gemini_system_path=system) == []
    system.parent.mkdir(parents=True)
    system.write_text("{}")
    notices = clients.client_notices(("gemini-cli",), home, platform=WINDOWS_OS, environ={}, gemini_system_path=system)
    assert len(notices) == 1 and "takes precedence" in notices[0]


def test_decision_tasklist_answers_read_strictly():
    good = b'"System Idle Process","0","Services","0","8 K"\r\n"python.exe","4242","Console","1","12,345 K"\r\n'
    assert winproc.parse_tasklist(good, own_pid=4242) == [("System Idle Process", 0), ("python.exe", 4242)]
    assert winproc.parse_tasklist(good, own_pid=7) is None                     # our own process missing
    assert winproc.parse_tasklist(good[:-2], own_pid=4242) is None              # W5 r2: a cut last line
    assert winproc.parse_tasklist(b"", own_pid=4242) is None
    assert winproc.parse_tasklist(good + b'"x.exe","12"\r\n', own_pid=4242) is None          # 2 fields
    assert winproc.parse_tasklist(good + b'"x.exe","1a","C","1","1 K"\r\n', own_pid=4242) is None
    assert winproc.parse_tasklist(good + b'"x.exe","\xd9\xa1","C","1","1 K"\r\n', own_pid=4242) is None  # Arabic 1
    assert winproc.parse_tasklist(b"INFO: No tasks are running which match the specified criteria.\r\n",
                                  own_pid=4242) is None
    assert winproc.parse_tasklist(good.decode().encode("utf-16-le"), own_pid=4242) is None    # NUL bytes
    oem = '"cl\u00e9.exe","77","Console","1","1 234 Ko"\r\n"python.exe","4242","Console","1","1 K"\r\n'.encode("cp850")
    assert winproc.parse_tasklist(oem, own_pid=4242) is None              # not UTF-8, and no code page given
    rows = winproc.parse_tasklist(oem, own_pid=4242, codepages=("cp850",))
    assert rows == [("cl\u00e9.exe", 77), ("python.exe", 4242)]
    assert winproc.decode_console(oem, ("cp850",))[1] == "cp850"
    assert winproc.decode_console("\u00e9".encode("utf-8"), ("cp850",))[1] == "utf-8"
    assert winproc.decode_console(b"\x81", ()) is None


def test_decision_tasklist_failures_are_never_no_process(tmp_path):
    system = tmp_path / "System32"
    system.mkdir()
    calls = []

    def answer(code, out=b"", exc=None):
        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            if exc is not None:
                raise exc
            return subprocess.CompletedProcess(argv, code, out, b"")
        return run
    listing = f'"python.exe","{os.getpid()}","Console","1","1 K"\r\n"claude.exe","9","Console","1","1 K"\r\n'.encode()
    assert winproc.tasklist(run=answer(0, listing), system_dir=str(system)) is None            # no tasklist.exe
    (system / "tasklist.exe").write_bytes(b"MZ")
    assert winproc.tasklist(run=answer(0, listing), system_dir=str(system)) == [("python.exe", os.getpid()),
                                                                               ("claude.exe", 9)]
    assert calls[-1][0] == [str(system / "tasklist.exe"), "/FO", "CSV", "/NH"]
    assert calls[-1][1]["capture_output"] is True and calls[-1][1]["timeout"] > 0
    for run in (answer(1, listing), answer(0, b"\x00garbage"), answer(0, b"not,csv\r\n"),
                answer(0, listing, subprocess.TimeoutExpired("t", 1)), answer(0, listing, OSError(2, "x"))):
        assert winproc.tasklist(run=run, system_dir=str(system)) is None
        assert winproc.writer_processes(run=run, system_dir=str(system)) is None
        assert winproc.claude_app_code(run=run, system_dir=str(system)) is None        # never 1 ("not running")
    assert winproc.claude_app_code(run=answer(0, listing), system_dir=str(system)) == 0
    alone = f'"python.exe","{os.getpid()}","Console","1","1 K"\r\n'.encode()
    assert winproc.claude_app_code(run=answer(0, alone), system_dir=str(system)) == 1
    assert winproc.tasklist(system_dir=None) is None


def test_decision_writers_read_from_a_listing():
    rows = [("System", 4), ("python.exe", 10), ("python.exe", 11), ("PYTHONW.EXE", 12), ("memory-os-v4.exe", 13),
            ("memory-os-admin.exe", 14), ("Code.exe", 15)]
    # W5 r2 (Codex r1, blocking 3): only this very process is left out; a python.exe parent (venv launcher or a real
    # writer: not attested) stays a possible writer.
    assert winproc.writers_in(rows, own_pid=11) == ["10 python.exe", "12 PYTHONW.EXE", "13 memory-os-v4.exe"]
    assert winproc.writers_in([("python.exe", 11)], own_pid=11) == []
    assert winproc.writers_in([("python.exe", 10), ("python.exe", 11)], own_pid=11) == ["10 python.exe"]


def test_decision_stepped_wait_is_bounded_and_kills():
    class Slow:
        returncode = None
        killed = False

        def __init__(self, *args, **kwargs):
            self.waits = []

        def communicate(self, timeout=None):
            self.waits.append(timeout)
            if self.killed:
                return b"", b""
            time.sleep(min(timeout, 0.05))
            raise subprocess.TimeoutExpired("slow", timeout)

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True
    made = []

    def popen(*args, **kwargs):
        made.append(Slow())
        return made[-1]
    start = time.monotonic()
    assert winproc.run_stepped(["x"], timeout=0.3, popen=popen) is None
    assert time.monotonic() - start < 2 and made[0].killed
    assert all(t is None or t <= winproc.WAIT_STEP for t in made[0].waits)
    assert winproc.WAIT_STEP <= 0.5


def test_decision_claude_cli_resolution_follows_pathext_in_absolute_directories():
    files = set()

    def isfile(path):
        return path.lower() in files
    env = {"PATH": "relative\\bin;\\drive;C:rel;;\"C:\\A B\";C:\\npm;C:\\bin", "PATHEXT": ".COM;.EXE;.BAT;.CMD;.JS"}
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile) == {"kind": "absent", "path": None}
    files.add("c:\\bin\\claude.ps1")
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile) == {"kind": "powershell-only",
                                                                          "path": "C:\\bin\\claude.ps1"}
    files.add("c:\\bin\\claude.cmd")
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile) == {"kind": "batch", "path": "C:\\bin\\claude.CMD"}
    files.add("c:\\bin\\claude.exe")      # same directory: .EXE comes before .CMD in PATHEXT
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile)["path"] == "C:\\bin\\claude.EXE"
    files.add("c:\\npm\\claude.js")       # an earlier directory wins, whatever the extension
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile) == {"kind": "other", "path": "C:\\npm\\claude.JS"}
    files.add("c:\\a b\\claude.cmd")      # quoted PATH entry
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile)["path"] == "C:\\A B\\claude.CMD"
    files.add("relative\\bin\\claude.exe")  # a relative directory (the current one included) is never searched
    files.add("\\drive\\claude.exe")         # W5 r2: relative to the current drive
    files.add("c:rel\\claude.exe")             # W5 r2: relative to the current directory of C:
    assert winproc.resolve_cli("claude", environ=env, isfile=isfile)["path"] == "C:\\A B\\claude.CMD"
    for path, qualified in (("C:\\npm", True), ("\\\\srv\\share\\bin", True), ("C:/x", True), ("\\npm", False),
                            ("C:npm", False), ("npm", False), ("", False), ("\\\\srv\\share", True),
                            ("//srv/share", True), ("\\\\srv", False), ("\\\\srv\\", False)):
        assert winproc.fully_qualified(path) is qualified, path
    # W5 r3 (Codex r2): a CLI directly in the root of a UNC share is resolved.
    share = {"PATH": "\\\\srv\\tools;C:\\bin", "PATHEXT": ".EXE;.CMD"}
    assert winproc.resolve_cli("claude", environ=share, isfile=lambda p: p.lower() == "\\\\srv\\tools\\claude.exe") == \
        {"kind": "exe", "path": "\\\\srv\\tools\\claude.EXE"}


def test_decision_batch_arguments_cmd_would_interpret_are_refused():
    safe = ["mcp", "add", "--env", "MEMORY_V4_URL=http://127.0.0.1:9/mcp/", "C:\\Users\\Jo Doe\\py.exe",
            "x=y", "~", "JOHNDO~1", "a-b_c.d:e/f"]
    assert winproc.batch_problem(safe) is None
    # W5 r2: the strict ASCII set of clients.SAFE_ARGUMENT_CHARS (also what PowerShell would interpret).
    for bad in ('"', "%", "!", "^", "&", "|", "<", ">", "(", ")", "\n", "\r", "\t", ";", "\x00", "`", "\uff02", "*",
                "?", "$", "@", "#", "{", "}", ",", "'", "[", "]", "+", "\u00e9", "\u0661", "\uff21"):
        assert winproc.batch_problem(["mcp", f"a{bad}b"]) is not None, bad
    assert winproc.batch_problem([""]) == "an empty argument"
    assert "final backslash" in winproc.batch_problem(["C:\\dir\\"])
    batch = {"kind": "batch", "path": "C:\\npm\\claude.cmd"}
    assert winproc.cli_refusal(batch, safe, paste="p") is None
    refusal = winproc.cli_refusal(batch, ["x&calc"], paste="claude x&calc")
    assert refusal.code == "client_cli_unsafe_arguments" and "claude x&calc" in str(refusal)
    assert winproc.cli_refusal({"kind": "batch", "path": "C:\\a&b\\claude.cmd"}, ["x"], paste="p").code == \
        "client_cli_unsafe_arguments"
    assert winproc.cli_refusal({"kind": "exe", "path": "C:\\a&b\\claude.exe"}, ['x"&y'], paste="p") is None
    assert winproc.cli_refusal({"kind": "powershell-only", "path": "C:\\b\\claude.ps1"}, [], paste="P").code == \
        "client_cli_powershell_only"
    assert winproc.cli_refusal({"kind": "absent", "path": None}, [], paste="P").code == "client_cli_missing"
    assert winproc.cli_refusal({"kind": "other", "path": "C:\\b\\claude.js"}, [], paste="P").code == \
        "client_cli_unsupported"
    line = winproc.command_line(batch, ["mcp", "add", "C:\\Jo Doe\\p.exe"], cmd_exe="C:\\Windows\\System32\\cmd.exe")
    assert line == '"C:\\Windows\\System32\\cmd.exe" /d /s /c "C:\\npm\\claude.cmd mcp add "C:\\Jo Doe\\p.exe""'
    assert winproc.command_line({"kind": "exe", "path": "C:\\b\\claude.exe"}, ['a"b'], cmd_exe="c") == \
        'C:\\b\\claude.exe a\\"b'
    with pytest.raises(winproc.CliRefused):
        winproc.command_line(batch, ["a&b"], cmd_exe="c")
    with pytest.raises(winproc.CliRefused):
        winproc.command_line({"kind": "powershell-only", "path": "x"}, [], cmd_exe="c")


def test_decision_claude_add_arguments_are_those_of_the_add(monkeypatch):
    entry = qs.desired_entry(_client("claude-code"), "C:\\py.exe", {"MEMORY_V4_URL": "http://127.0.0.1:9/mcp/"})
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0)
    monkeypatch.setattr(qs, "_claude_guard", lambda *a, **k: None)
    qs._claude_add(_client("claude-code", "darwin"), Path("/nonexistent"), entry, run=run)
    assert seen == [["claude", *qs.claude_add_args(entry)]]


def test_decision_relay_form_names_python_exe_on_windows():
    """Run a075c92: on Windows the relay entry's interpreter is ``...\\Scripts\\python.exe``; the POSIX pattern
    (``python``, ``python3``, ``python3.11``) never matched it, so no entry was ever proven ours (uninstall kept it
    ``unproven``). ``windows_interpreter``: an absolute Windows path whose name is ``python[3[.N]].exe``."""
    for good in ("C:\\a\\Scripts\\python.exe", "D:\\Jo Doe\\venv\\Scripts\\Python.EXE", "C:\\py\\python3.11.exe",
                 "C:\\py\\python3.exe"):
        assert qs.windows_interpreter(good), good
    for bad in ("python.exe", "C:python.exe", "Scripts\\python.exe", "C:\\a\\pythonw.exe", "C:\\a\\python",
                "/usr/bin/python3", "C:\\a\\python.exe.bat", "C:\\a\\cpython.exe", None, 3):
        assert not qs.windows_interpreter(bad), bad
    if not WINDOWS:     # the POSIX form is unchanged
        entry = {"command": "/v/bin/python3", "args": ["-m", "memory_os_v4.ops.relay"], "env": {}}
        assert qs.relay_form(entry) and not qs.relay_form({**entry, "command": "C:\\v\\Scripts\\python.exe"})


# ----------------------------------------------------------------------------------------------------- guards
def _tree(relative):
    return ast.parse((SRC / "memory_os_v4" / relative).read_text(encoding="utf-8"))


def test_guard_no_shell_and_tasklist_by_absolute_path():
    """``winproc``: never ``shell=True``, ``tasklist`` named only through the system directory (never PATH), no
    ``/FI`` filter (its "no match" answer is a localized line with code 0)."""
    tree = _tree("ops/winproc.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "shell":
            raise AssertionError("shell= in winproc")
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert "/FI" not in strings and winproc.TASKLIST_ARGS == ("/FO", "CSV", "/NH")
    assert "tasklist.exe" in strings and "tasklist" not in strings


def test_guard_every_pgrep_site_has_its_windows_branch():
    """The three ``pgrep`` sites (backup writers, uninstall and quickstart ``Claude``) are reached under Windows only
    through ``winproc``; ``_claude`` and the claude preflight have their Windows branch."""
    for relative, windows_call in (("ops/backup.py", "winproc.writer_processes"),
                                   ("ops/uninstall.py", "winproc.claude_app_code"),
                                   ("ops/quickstart.py", "winproc.claude_app_code")):
        text = (SRC / "memory_os_v4" / relative).read_text(encoding="utf-8")
        assert text.count('"pgrep"') + text.count("'pgrep'") == 1, relative
        assert windows_call in text, relative
    text = (SRC / "memory_os_v4/ops/quickstart.py").read_text(encoding="utf-8")
    assert "if _winfs.WINDOWS and run is subprocess.run:\n        return _claude_windows(argv, home)" in text
    assert "_windows_claude_preflight(block, client_cli, result, python, client_env)" in text


# ---------------------------------------------------------------------------------------------- Windows (real)
FAKE_CLAUDE = r'''
import json, os, sys, time
args = sys.argv[1:]
log = os.environ.get("MEMORY_OS_W5_FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "args": args}) + "\n")
if args[:1] == ["sleep"]:
    time.sleep(float(args[1]))
    sys.exit(0)
path = os.path.join(os.environ["USERPROFILE"], ".claude.json")
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
servers = data.setdefault("mcpServers", {})
if args[:4] == ["mcp", "add", "--scope", "user"]:
    rest, i, env, transport, name = args[4:], 0, {}, None, None
    while rest[i] != "--":
        if rest[i] == "--transport":
            transport, i = rest[i + 1], i + 2
        elif rest[i] == "--env":
            key, value = rest[i + 1].split("=", 1)
            env[key], i = value, i + 2
        else:
            name, i = rest[i], i + 1
    command, *cargs = rest[i + 1:]
    servers[name] = {"type": transport, "command": command, "args": cargs, "env": env}
elif args[:4] == ["mcp", "remove", "--scope", "user"]:
    servers.pop(args[4], None)
else:
    sys.exit(2)
with open(path, "w", encoding="utf-8") as stream:
    json.dump(data, stream, indent=2)
'''


def _launcher_exe(path: Path, script: str) -> Path:
    """A real Windows executable as pip builds console scripts: distlib's launcher, a shebang naming this Python,
    and a zip holding ``__main__.py``."""
    launcher = Path(os.environ["MEMORY_OS_W5_LAUNCHER"]).read_bytes()
    exe = sys.executable
    shebang = ("#!" + (f'"{exe}"' if " " in exe else exe) + "\n").encode("utf-8")     # distlib: b'\n'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("__main__.py", script)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(launcher + shebang + buffer.getvalue())
    return path


def _system32() -> str:
    return winproc.system_directory()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Install:
    """A test installation: HOME with a space, its %APPDATA% and %LOCALAPPDATA%, settings on a free port, and the
    environment of the client entries quickstart writes (``prepare``'s ``client_env``)."""

    def __init__(self, tmp_path: Path, monkeypatch, *, name="Jo Doe", bin_dir=None):
        from memory_os_v4.ops.settings import OpsSettings
        self.home = tmp_path / name
        for folder in ("AppData/Roaming", "AppData/Local"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        for key, value in _env(self.home).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("USERPROFILE", str(self.home))
        path = [str(bin_dir)] if bin_dir else []
        monkeypatch.setenv("PATH", ";".join(path + [_system32()]))
        self.log = tmp_path / "fake-claude.log"
        monkeypatch.setenv("MEMORY_OS_W5_FAKE_LOG", str(self.log))
        port = _free_port()
        self.settings = OpsSettings(url=f"http://127.0.0.1:{port}/mcp/",
                                    token_file=self.home / ".config/memory-os/http.token",
                                    store_dir=self.home / ".local/share/memory-os/store",
                                    backup_dir=self.home / "memory-os-backups",
                                    backup_key=self.home / ".config/memory-os/backup.key",
                                    ops_dir=self.home / ".local/state/memory-os", service_label=None)
        self.env = {"MEMORY_V4_URL": self.settings.url, "MEMORY_V4_TOKEN_FILE": str(self.settings.token_file),
                    "MEMORY_V4_OPS_DIR": str(self.settings.ops_dir)}
        self.python = sys.executable
        self.journal_root = self.home / qs.JOURNAL_SUBDIR

    def preview(self, keys):
        return qs.preview(home=self.home, python=self.python, env=self.env, clients=tuple(keys),
                          port=self.settings.port, journal_root=self.journal_root)

    def apply(self, plan):
        return qs.apply_clients(plan, home=self.home, python=self.python, env=self.env, journal_root=self.journal_root)

    def uninstall(self, keys):
        from memory_os_v4.ops import uninstall
        plan = uninstall.plan(self.settings, home=self.home, python=self.python, run=subprocess.run,
                              clients=tuple(keys))
        if not plan["ok"]:
            return plan, None
        return plan, uninstall.apply(plan, self.settings, home=self.home, run=subprocess.run)

    def files(self):
        """Every file under HOME outside ``.local`` (the journals); ``os.walk`` never fails on a dangling junction."""
        found = []
        for root, directories, names in os.walk(self.home):
            directories[:] = [d for d in directories if not (root == str(self.home) and d == ".local")]
            found += [str((Path(root) / name).relative_to(self.home)) for name in names
                      if os.path.isfile(os.path.join(root, name))]   # a dangling junction is not a file
        return sorted(found)


def _acl(path: Path) -> dict:
    security = _winfs.security_of(path=str(path))
    return {"private": _winfs.is_private(os.stat(path), mode=0o600, path=path), "owner": security["owner"],
            "protected": security["protected"], "sids": sorted({ace[3] for ace in security["aces"]}),
            "current": _winfs.current_sid(), "owner_ok": security["owner"] in _winfs.owner_sids()}


def _json_client_cycle(tmp_path, monkeypatch, key):
    install = _Install(tmp_path, monkeypatch)
    client = _client(key)
    path = client.config_path(install.home)
    plan = install.preview([key])
    item = plan["clients"][0]
    assert item["action"] == "create" and item["path"] == str(path), item
    result = install.apply(plan)
    record = result["records"][0]
    assert record["status"] == "applied" and record["method"] == "json-merge", record
    state, entry = clients.read_entry(client, install.home)
    want = qs.desired_entry(client, install.python, install.env)
    assert state == "ok" and entry == want and clients.classify(entry) == "relay"
    acl = _acl(path)
    assert acl["private"] and acl["owner_ok"] and acl["sids"] == [acl["current"]], acl
    again = install.preview([key])
    assert again["clients"][0]["action"] == "unchanged"
    before = path.read_bytes()
    second = install.apply(again)
    assert second["records"][0]["status"] == "unchanged" and path.read_bytes() == before
    plan_u, done = install.uninstall([key])
    assert plan_u["ok"] and done is not None, plan_u.get("blockers")
    status = next(c for c in done["clients"] if c["client"] == key)
    assert not path.exists(), status                        # the file the install created is taken out
    assert clients.read_entry(client, install.home)[0] == "missing-config"
    measure(f"client_{key}", path=str(path), method=record["method"], acl=acl, idempotent=again["clients"][0]["action"],
            uninstall=status, file_after=path.exists(), service=done["service"].get("outcome"))
    return install


def test_windows_claude_desktop_classic_written_reread_private_idempotent_uninstalled(tmp_path, monkeypatch):
    _json_client_cycle(tmp_path, monkeypatch, "claude-desktop")


def test_windows_vscode_copilot_written_reread_private_idempotent_uninstalled(tmp_path, monkeypatch):
    _json_client_cycle(tmp_path, monkeypatch, "vscode")


def test_windows_gemini_cli_written_reread_private_idempotent_uninstalled(tmp_path, monkeypatch):
    _json_client_cycle(tmp_path, monkeypatch, "gemini-cli")


def test_windows_vscode_existing_file_merged_foreign_content_kept(tmp_path, monkeypatch):
    """A file that existed before: our entry merged, the foreign entry and CRLF line endings kept; uninstall removes
    only our entry and leaves the file."""
    install = _Install(tmp_path, monkeypatch)
    client = _client("vscode")
    path = client.config_path(install.home)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{\r\n "mcpServers": {\r\n  "other": {"command": "x"}\r\n }\r\n}\r\n')
    result = install.apply(install.preview(["vscode"]))
    assert result["records"][0]["status"] == "applied"
    data = json.loads(path.read_bytes())
    assert set(data["mcpServers"]) == {"other", "memory-os-ai"} and b"\r\n" in path.read_bytes()
    _, done = install.uninstall(["vscode"])
    assert done is not None and json.loads(path.read_bytes()) == {"mcpServers": {"other": {"command": "x"}}}
    measure("client_vscode_merge", backup=result["records"][0].get("backup") is not None, acl=_acl(path),
            after=sorted(json.loads(path.read_bytes())["mcpServers"]))


def _claude_cycle(tmp_path, monkeypatch, kind):
    bin_dir = tmp_path / f"bin-{kind}"
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    if kind == "exe":
        _launcher_exe(bin_dir / "claude.exe", FAKE_CLAUDE)
    else:
        bin_dir.mkdir()
        (bin_dir / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    install = _Install(tmp_path, monkeypatch, bin_dir=bin_dir)
    client = _client("claude-code")
    plan = install.preview(["claude-code"])
    assert plan["clients"][0]["action"] == "create"
    blocked, cli = [], {}
    qs._windows_claude_preflight(lambda code, message: blocked.append(code), cli, plan, install.python, install.env)
    assert blocked == [] and cli["claude_kind"] == kind.replace("cmd", "batch"), (blocked, cli)
    started = time.monotonic()
    result = install.apply(plan)
    elapsed = time.monotonic() - started
    record = result["records"][0]
    assert record["status"] == "applied" and record["method"] == "claude-cli", record
    want = qs.desired_entry(client, install.python, install.env)
    assert clients.read_entry(client, install.home) == ("ok", want)
    calls = [json.loads(line) for line in install.log.read_text(encoding="utf-8").splitlines()]
    assert calls[-1]["args"] == qs.claude_add_args(want)           # every argument intact (spaces included)
    assert install.preview(["claude-code"])["clients"][0]["action"] == "unchanged"
    plan_u, done = install.uninstall(["claude-code"])
    assert done is not None, plan_u.get("blockers")
    assert clients.read_entry(client, install.home) == ("ok", None)
    calls = [json.loads(line) for line in install.log.read_text(encoding="utf-8").splitlines()]
    assert calls[-1]["args"] == ["mcp", "remove", "--scope", "user", "memory-os-ai"]
    measure(f"claude_code_{kind}", path=cli["claude"], seconds=round(elapsed, 3), calls=len(calls),
            add_args=calls[0]["args"], uninstall=next(c for c in done["clients"] if c["client"] == "claude-code"))


def test_windows_claude_code_through_a_claude_exe(tmp_path, monkeypatch):
    _claude_cycle(tmp_path, monkeypatch, "exe")


def test_windows_claude_code_through_npm_claude_cmd(tmp_path, monkeypatch):
    _claude_cycle(tmp_path, monkeypatch, "cmd")


def test_windows_claude_ps1_alone_or_absent_refused_nothing_run(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin-ps1"
    bin_dir.mkdir()
    (bin_dir / "claude.ps1").write_text("New-Item -Path $env:USERPROFILE\\ran.txt\r\n", encoding="ascii")
    install = _Install(tmp_path, monkeypatch, bin_dir=bin_dir)
    plan = install.preview(["claude-code"])
    outcomes = {}
    for case in ("ps1", "absent"):
        if case == "absent":
            (bin_dir / "claude.ps1").unlink()
        blocked, cli = [], {}
        qs._windows_claude_preflight(lambda code, message: blocked.append((code, message)), cli, plan,
                                     install.python, install.env)
        with pytest.raises(qs.QuickstartError) as caught:
            qs._claude_windows(["mcp", "remove", "--scope", "user", "memory-os-ai"], install.home)
        with pytest.raises(qs.QuickstartError) as applied:
            install.apply(plan)
        outcomes[case] = {"preflight": [code for code, _ in blocked], "direct": caught.value.code,
                          "apply": applied.value.code}
        assert not (install.home / ".claude.json").exists() and not (install.home / "ran.txt").exists()
        assert not install.log.exists()
    assert outcomes["ps1"]["preflight"] == ["client_cli_powershell_only"] == [outcomes["ps1"]["direct"]]
    assert outcomes["absent"]["preflight"] == ["client_cli_missing"] == [outcomes["absent"]["direct"]]
    assert outcomes["ps1"]["apply"] == outcomes["absent"]["apply"] == "client_write_failed"
    measure("claude_ps1_absent", **outcomes)


def test_windows_claude_cmd_injection_refused_and_control_executes(tmp_path, monkeypatch):
    """A ``.cmd`` and an argument holding ``&``: refused before anything runs (no canary). Control (discriminant):
    the same command line given to ``cmd.exe`` without the guard runs the injected command."""
    bin_dir = tmp_path / "bin-cmd"
    bin_dir.mkdir()
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    cmd_file = bin_dir / "claude.cmd"
    cmd_file.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    install = _Install(tmp_path, monkeypatch, bin_dir=bin_dir)
    canary = tmp_path / "canary.txt"
    install.env["MEMORY_V4_URL"] = f"http://127.0.0.1:9/mcp/&echo.>{canary}"     # no space: never quoted
    plan = install.preview(["claude-code"])
    blocked = []
    qs._windows_claude_preflight(lambda code, message: blocked.append(code), {}, plan, install.python, install.env)
    with pytest.raises(qs.QuickstartError) as applied:
        install.apply(plan)
    assert blocked == ["client_cli_unsafe_arguments"] and applied.value.code == "client_write_failed"
    assert not canary.exists() and not install.log.exists()
    assert " " not in str(canary)
    line = subprocess.list2cmdline([str(cmd_file), "mcp", f"x&echo.>{canary}"])
    cmd_exe = os.path.join(_system32(), "cmd.exe")
    control = subprocess.run(f'"{cmd_exe}" /d /s /c "{line}"', capture_output=True, timeout=60)
    measure("claude_cmd_injection", blocked=blocked, control_rc=control.returncode, control_canary=canary.exists())
    assert canary.exists()


def test_windows_claude_command_cut_at_its_deadline_with_its_tree(tmp_path, monkeypatch):
    exe = _launcher_exe(tmp_path / "bin-exe" / "claude.exe", FAKE_CLAUDE)
    install = _Install(tmp_path, monkeypatch, bin_dir=exe.parent)
    resolution = winproc.resolve_cli("claude", environ=os.environ)
    assert resolution["kind"] == "exe" and os.path.normcase(resolution["path"]) == os.path.normcase(str(exe))
    started = time.monotonic()
    code = winproc.run_cli(resolution, ["sleep", "60"], env=dict(os.environ), timeout=2.0)
    elapsed = time.monotonic() - started
    pids = [json.loads(line)["pid"] for line in install.log.read_text(encoding="utf-8").splitlines()]
    time.sleep(0.5)
    rows = winproc.tasklist()
    alive = [pid for pid in pids if rows is not None and pid in {p for _, p in rows}]
    measure("claude_deadline", code=code, seconds=round(elapsed, 3), script_pids=pids, alive_after=alive)
    assert code is None and elapsed < 2.0 + 2 * winproc.WAIT_STEP + 1.0 and rows is not None and alive == []


def test_windows_claude_resolution_is_shutil_which_without_the_current_directory(tmp_path, monkeypatch):
    first, second, cwd = tmp_path / "first", tmp_path / "second", tmp_path / "cwd"
    for directory in (first, second, cwd):
        directory.mkdir()
    (second / "claude.cmd").write_text("@exit /b 0\r\n")
    (cwd / "claude.exe").write_bytes(b"MZ")
    monkeypatch.chdir(cwd)
    path = f"{first};{second}"
    monkeypatch.setenv("PATH", path)
    mine = winproc.resolve_cli("claude", environ=os.environ)
    theirs = shutil.which("claude", path=path)
    measure("claude_which", mine=mine, which=theirs, pathext=os.environ.get("PATHEXT"))
    assert mine["kind"] == "batch" and os.path.normcase(mine["path"]) == os.path.normcase(str(second / "claude.cmd"))
    (cwd / "claude.exe").unlink()
    assert os.path.normcase(shutil.which("claude", path=path)) == os.path.normcase(mine["path"])


def test_windows_claude_resolved_through_a_unc_path(tmp_path, monkeypatch):
    """W5 r3 (Codex r2): a CLI in a directory reached through a UNC path (the administrative share of this runner,
    ``\\\\localhost\\C$\\…``) is resolved and run. A share that cannot be reached is measured and FAILS the case
    (W5 r4)."""
    exe = _launcher_exe(tmp_path / "unc-bin" / "claude.exe", FAKE_CLAUDE)
    drive, rest = os.path.splitdrive(str(exe.parent))
    unc = f"\\\\localhost\\{drive[0]}$" + rest
    reachable = os.path.isdir(unc)
    install = _Install(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", unc)
    resolution = winproc.resolve_cli("claude", environ=os.environ)
    code = winproc.run_cli(resolution, ["sleep", "0"], env=dict(os.environ), timeout=30) if reachable else None
    measure("claude_unc", unc=unc, reachable=reachable, resolution=resolution, code=code,
            fully_qualified=winproc.fully_qualified(unc))
    assert winproc.fully_qualified(unc)
    # W5 r4 (Codex W5 r3): an unreachable share is a FAILURE of the step (--no-skip), never a pass without a launch.
    assert reachable, f"{unc} is not reachable on this runner: the real UNC measure is absent"
    assert resolution["kind"] == "exe" and resolution["path"].lower().startswith("\\\\localhost\\") and code == 0
    del install


def test_windows_claude_desktop_msix_refused_nothing_written(tmp_path, monkeypatch):
    install = _Install(tmp_path, monkeypatch)
    (install.home / "AppData" / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc").mkdir(parents=True)
    plan = install.preview(["claude-desktop"])
    item = plan["clients"][0]
    assert item["action"] == "refuse-client-desktop-msix" and item["path"] is None
    assert "Settings > Developer > Edit Config" in item["refusal"]
    snippet = json.loads(item["manual_snippet"])
    assert snippet["mcpServers"]["memory-os-ai"]["args"] == ["-m", "memory_os_v4.ops.relay"]
    result = install.apply(plan)
    assert result["records"][0]["status"] == "refuse-client-desktop-msix"
    assert not (install.home / "AppData" / "Roaming" / "Claude").exists() and install.files() == []
    plan_u, _ = install.uninstall(["claude-desktop"])
    measure("claude_desktop_msix", action=item["action"], apply=result["records"][0]["status"],
            uninstall_codes=plan_u["blocker_codes"], uninstall_action=plan_u["clients"][0]["action"])
    assert plan_u["ok"] is False and plan_u["clients"][0]["action"] == "keep-unsafe-path"


def test_windows_refused_clients_named_with_what_to_paste_nothing_written(tmp_path, monkeypatch):
    install = _Install(tmp_path, monkeypatch)
    plan = install.preview(REFUSED)
    actions = {item["client"]: item["action"] for item in plan["clients"]}
    assert actions == {key: "refuse-client-unsupported-on-os" for key in REFUSED}
    for item in plan["clients"]:
        assert item["refusal_code"] == "client_unsupported_on_os" and item["refusal"] == \
            clients.WINDOWS_UNSUPPORTED_REASONS[item["client"]]
        assert "memory-os-ai" in item["manual_snippet"]
    codex = next(item for item in plan["clients"] if item["client"] == "codex")
    assert codex["manual_snippet"].startswith("# PowerShell\n& 'codex' 'mcp' 'add' 'memory-os-ai' ")
    result = install.apply(plan)
    assert {r["client"]: r["status"] for r in result["records"]} == actions
    assert install.files() == []
    measure("refused_clients", actions=actions, files=install.files())


def test_windows_tasklist_reads_the_whole_list_with_this_process():
    exe = os.path.join(_system32(), "tasklist.exe")
    raw = subprocess.run([exe, *winproc.TASKLIST_ARGS], capture_output=True, timeout=60)
    decoded = winproc.decode_console(raw.stdout, winproc.console_codepages())
    rows = winproc.tasklist()
    measure("tasklist", rc=raw.returncode, bytes=len(raw.stdout), codec=decoded and decoded[1],
            codepages=winproc.console_codepages(), rows=rows and len(rows), pid=os.getpid(), ppid=os.getppid(),
            parent=rows and next((i for i, p in rows if p == os.getppid()), None))
    assert raw.returncode == 0 and rows is not None and os.getpid() in {pid for _, pid in rows}
    assert winproc.writer_processes() is not None


def test_windows_tasklist_failures_are_never_no_process(tmp_path):
    exe = os.path.join(_system32(), "tasklist.exe")

    def bogus(argv, **kwargs):
        return subprocess.run([*argv, "/FI", "BOGUS"], **kwargs)

    def utf16(argv, **kwargs):
        done = subprocess.run(argv, **kwargs)
        return subprocess.CompletedProcess(argv, done.returncode, done.stdout.decode("utf-8", "replace")
                                           .encode("utf-16-le"), b"")

    def garbage(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, b"\x81\x8d\xff\xfe garbage", b"")
    measured = {}
    for name, kwargs in {"absent": {"system_dir": str(tmp_path)}, "failing": {"run": bogus},
                         "utf16": {"run": utf16}, "garbage": {"run": garbage}}.items():
        measured[name] = {"tasklist": winproc.tasklist(**kwargs), "writers": winproc.writer_processes(**kwargs),
                          "claude": winproc.claude_app_code(**kwargs)}
    failing_rc = bogus([exe, *winproc.TASKLIST_ARGS], capture_output=True, timeout=60).returncode
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        started = time.monotonic()
        cut = winproc.run_stepped([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1.0)
        cut_seconds = time.monotonic() - started
    finally:
        sleeper.kill()
        sleeper.wait(30)
    measure("tasklist_failures", failing_rc=failing_rc, cut=cut, cut_seconds=round(cut_seconds, 3),
            **{k: {"tasklist": v["tasklist"], "writers": v["writers"], "claude": v["claude"]}
               for k, v in measured.items()})
    assert failing_rc != 0
    for name, values in measured.items():
        assert values == {"tasklist": None, "writers": None, "claude": None}, name
    assert cut is None and cut_seconds < 1.0 + 2 * winproc.WAIT_STEP + 1.0


def test_windows_writer_and_claude_processes_seen_non_utf8_names_read(tmp_path):
    """A Python process is a possible writer (backup's reading is "alive"); a ``claude.exe`` is Claude Desktop
    possibly running; an image name outside ASCII (``clé.exe``) is read in the console code page."""
    from memory_os_v4.ops import backup
    python = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    claude = subprocess.Popen([str(_launcher_exe(tmp_path / "a" / "claude.exe", FAKE_CLAUDE)), "sleep", "60"])
    accented = subprocess.Popen([str(_launcher_exe(tmp_path / "b" / "cl\u00e9.exe", FAKE_CLAUDE)), "sleep", "60"])
    try:
        time.sleep(1.5)
        exe = os.path.join(_system32(), "tasklist.exe")
        raw = subprocess.run([exe, *winproc.TASKLIST_ARGS], capture_output=True, timeout=60).stdout
        decoded = winproc.decode_console(raw, winproc.console_codepages())
        writers = backup._writer_processes()
        rows = winproc.tasklist()
        app = winproc.claude_app_code()
        names = sorted({image for image, _ in rows or [] if image.casefold() in ("claude.exe", "cl\u00e9.exe")})
        measure("processes_seen", writers=writers, python_pid=python.pid, claude_app=app, names=names,
                codec=decoded and decoded[1], ascii=raw.isascii())
        assert any(line.split()[0] == str(python.pid) for line in writers or []), writers
        assert app == 0 and "cl\u00e9.exe" in names
    finally:
        for process in (python, claude, accented):
            process.kill()
            process.wait(30)
    time.sleep(1.0)
    assert winproc.claude_app_code() == 1


def test_windows_tasklist_in_an_oem_code_page_is_read(tmp_path):
    """Run a075c92: the runner's tasklist answered in UTF-8, so the code-page path was not reached for real. Here the
    real list is re-encoded in cp437 and cp1252 and read through the product's ``run`` path: an image name outside
    ASCII (``clé.exe``) is read from bytes that are NOT UTF-8, and the same bytes without any code page are refused
    (never "no process"). Also measured: tasklist run after ``chcp 437`` / ``chcp 850`` inside ``cmd.exe``."""
    accented = subprocess.Popen([str(_launcher_exe(tmp_path / "b" / "cl\u00e9.exe", FAKE_CLAUDE)), "sleep", "60"])
    try:
        time.sleep(1.5)
        exe = os.path.join(_system32(), "tasklist.exe")
        cmd = os.path.join(_system32(), "cmd.exe")
        chcp = {}
        for page in ("437", "850"):
            line = f'"{cmd}" /d /c "chcp {page} >nul & "{exe}" /FO CSV /NH"'
            raw = subprocess.run(line, capture_output=True, timeout=60).stdout
            try:
                raw.decode("utf-8")
                utf8 = True
            except UnicodeDecodeError:
                utf8 = False
            rows = winproc.parse_tasklist(raw, own_pid=accented.pid, codepages=(f"cp{page}",))
            chcp[page] = {"utf8": utf8, "rows": rows and len(rows),
                          "found": bool(rows) and any(i == "cl\u00e9.exe" for i, _ in rows)}
        real = subprocess.run([exe, *winproc.TASKLIST_ARGS], capture_output=True, timeout=60).stdout
        text = winproc.decode_console(real, winproc.console_codepages())[0]
        encoded = {}
        for codec in ("cp437", "cp1252"):
            data = text.encode(codec, "replace")

            def run(argv, data=data, **kwargs):
                return subprocess.CompletedProcess(argv, 0, data, b"")
            rows = winproc.tasklist(run=run, codepages=(codec,))
            refused = winproc.tasklist(run=run, codepages=())
            encoded[codec] = {"found": bool(rows) and any(i == "cl\u00e9.exe" for i, _ in rows),
                              "no_codepage": refused, "is_utf8": data.isascii()}
        measure("tasklist_oem", chcp=chcp, encoded=encoded)
        for codec, values in encoded.items():
            assert values == {"found": True, "no_codepage": None, "is_utf8": False}, codec
        for page, values in chcp.items():
            assert values["rows"], page             # read (never None); which bytes chcp gives is measured
    finally:
        accented.kill()
        accented.wait(30)


def _powershells() -> dict:
    """The PowerShells of the runner: Windows PowerShell 5.1 (always there) and PowerShell 7 (``pwsh``) when present."""
    found = {"5.1": os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")}
    seven = shutil.which("pwsh")
    if seven and os.path.isabs(seven):
        found["7"] = seven
    return found


def _run_ps1(shell: str, script: Path, text: str) -> int:
    script.write_text(text, encoding="utf-8-sig")
    return subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                          capture_output=True, timeout=120).returncode


def test_windows_paste_command_is_safe_by_construction_in_powershell(tmp_path, monkeypatch):
    """W5 r2 (Codex r1, blocking 1): the command shown to be pasted names its shell (PowerShell), and is run here as a
    person would, in Windows PowerShell 5.1 and in PowerShell 7, against a fake ``claude.cmd`` (PowerShell -> .cmd ->
    cmd.exe): with safe values the fake receives exactly the arguments; with a value holding ``&echo.>canary`` no
    command is shown (values only), and running that text creates no canary and calls nothing. Control
    (discriminant): the same arguments put naively into a single-quoted PowerShell command DO run the canary command
    through cmd.exe."""
    shells = _powershells()                     # before _Install narrows PATH
    assert set(shells) == {"5.1", "7"}, shells
    bin_dir = tmp_path / "bin-cmd"
    bin_dir.mkdir()
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    (bin_dir / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    install = _Install(tmp_path, monkeypatch, bin_dir=bin_dir)
    client = _client("claude-code")
    canary = tmp_path / "canary.txt"
    assert " " not in str(canary)
    safe_env = {**install.env, "MEMORY_V4_OPS_DIR": str(install.home / "OPS~1" / "state")}   # W5 r3: a ~ transmitted
    entry = qs.desired_entry(client, install.python, safe_env)
    safe = clients.windows_snippet(client, install.python, safe_env)
    assert safe.startswith("# PowerShell\n& 'claude' ") and "~" in safe
    bad_env = {**install.env, "MEMORY_V4_OPS_DIR": f"C:\\x&echo.>{canary}"}
    bad = clients.windows_snippet(client, install.python, bad_env)
    assert bad.startswith("# not a command: ") and "& '" not in bad
    bad_args = qs.claude_add_args(qs.desired_entry(client, install.python, bad_env))
    naive = "& 'claude' " + " ".join(clients.windows_quote(a) for a in bad_args)
    results = {}
    for name, shell in shells.items():
        for path in (install.log, canary):
            path.unlink(missing_ok=True)
        rc_safe = _run_ps1(shell, tmp_path / f"safe-{name}.ps1", safe)
        calls = [json.loads(line)["args"] for line in install.log.read_text(encoding="utf-8").splitlines()] \
            if install.log.exists() else []
        install.log.unlink(missing_ok=True)
        rc_bad = _run_ps1(shell, tmp_path / f"bad-{name}.ps1", bad)
        bad_canary, bad_called = canary.exists(), install.log.exists()
        rc_naive = _run_ps1(shell, tmp_path / f"naive-{name}.ps1", naive)
        results[name] = {"safe_rc": rc_safe, "safe_args_exact": calls == [qs.claude_add_args(entry)],
                         "tilde_received": any(f"MEMORY_V4_OPS_DIR={install.home}\\OPS~1\\state" in c for c in calls),
                         "bad_rc": rc_bad, "bad_canary": bad_canary, "bad_called": bad_called,
                         "naive_rc": rc_naive, "naive_canary": canary.exists()}
        (install.home / ".claude.json").unlink(missing_ok=True)
    measure("paste_powershell", shells=sorted(results), **results)
    for name, values in results.items():
        assert values["safe_rc"] == 0 and values["safe_args_exact"] and values["tilde_received"], (name, values)
        assert values["bad_canary"] is False and values["bad_called"] is False, (name, values)
        assert values["naive_canary"] is True, (name, values)   # the danger is real in BOTH shells


def test_windows_msix_dangling_junction_refused_product_and_bootstrap(tmp_path, monkeypatch):
    """W5 r2 (Codex r1, blocking 2): ``%LOCALAPPDATA%\\Packages`` replaced by a real junction whose target is gone:
    ``lstat`` sees a reparse point; the product and the bootstrap refuse (``client_desktop_install_unknown``), the
    quickstart preview refuses Claude Desktop and nothing is written. Control: the listing alone (``os.scandir``) of
    that dangling junction fails (measured; r1 took ``FileNotFoundError`` for "no package")."""
    import _winapi
    install = _Install(tmp_path, monkeypatch)
    local = install.home / "AppData" / "Local"
    target = tmp_path / "packages-target"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(local / "Packages"))
    target.rmdir()
    info = os.lstat(local / "Packages")
    try:
        os.scandir(local / "Packages").close()
        listing = "listed"
    except FileNotFoundError:
        listing = "FileNotFoundError"
    except OSError as exc:
        listing = type(exc).__name__
    with pytest.raises(ClientPathError) as caught:
        _client("claude-desktop").config_path(install.home)
    mine = _bootstrap().client_path("claude-desktop", str(install.home), os_kind=WINDOWS_OS, environ=dict(os.environ))
    plan = install.preview(["claude-desktop"])
    result = install.apply(plan)
    measure("msix_dangling_junction", reparse=_winfs.is_reparse(info), listing=listing, product=caught.value.code,
            bootstrap=mine[1], preview=plan["clients"][0]["action"], apply=result["records"][0]["status"],
            files=install.files())
    assert _winfs.is_reparse(info) and caught.value.code == "client_desktop_install_unknown"
    assert "link or a junction" in str(caught.value) and mine == (None, caught.value.code, str(caught.value))
    assert plan["clients"][0]["action"] == "refuse-client-desktop-install-unknown" and "manual_snippet" in plan["clients"][0]
    assert install.files() == [] and not (install.home / "AppData" / "Roaming" / "Claude").exists()
    assert listing != "listed"              # r1 absorbed FileNotFoundError here as "no MSIX package"


def test_windows_uninstall_refused_while_a_claude_exe_runs(tmp_path, monkeypatch):
    """The uninstall site (Claude Desktop entry to remove): a running ``claude.exe`` blocks ``client_app_running``;
    once it is gone, the plan passes."""
    install = _Install(tmp_path, monkeypatch)
    install.apply(install.preview(["claude-desktop"]))
    claude = subprocess.Popen([str(_launcher_exe(tmp_path / "a" / "claude.exe", FAKE_CLAUDE)), "sleep", "60"])
    try:
        time.sleep(1.5)
        from memory_os_v4.ops import uninstall
        running = uninstall.plan(install.settings, home=install.home, python=install.python, run=subprocess.run,
                                 clients=("claude-desktop",))
    finally:
        claude.kill()
        claude.wait(30)
    time.sleep(1.0)
    plan_u, done = install.uninstall(["claude-desktop"])
    measure("uninstall_claude_running", running=running["blocker_codes"], after=plan_u["blocker_codes"],
            done=done and done["clients"])
    assert "client_app_running" in running["blocker_codes"] and running["ok"] is False
    assert plan_u["ok"] and done is not None


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
