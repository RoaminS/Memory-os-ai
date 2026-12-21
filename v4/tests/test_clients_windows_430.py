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
import hashlib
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
# W5 r5 (rule 4, Codex W5 r4): a CLOSED-WORLD guard. In every function reachable from the Windows entry points, each
# call must resolve to one target of this allow-list; anything else is refused. (a) functions of the module (the
# shared block, the wrappers), followed, at the call sites of the expected table; (b) os.lstat and os.scandir, only at
# their expected sites; (c) a small set of PURE callables:
PURE_BUILTINS = frozenset({"len", "isinstance", "tuple", "frozenset", "str", "int", "list", "sorted", "any", "ord",
                           "enumerate", "getattr"})
PURE_METHODS = frozenset({"get", "items", "replace", "split", "casefold", "startswith", "append", "joinpath"})
PURE_OS_PATH = frozenset({"isabs", "normpath", "abspath", "normcase", "join"})
PURE_STAT = frozenset({"S_ISDIR", "S_ISLNK"})
CONSTRUCTORS = frozenset({"Path", "PureWindowsPath", "ClientPathError", "_WindowsRefusal"})
OBSERVERS = frozenset({"os.lstat", "os.scandir"})
PURE_FUNCTIONS = ("desktop_install_kind",)     # may call category (c) only
ENTRIES = {"product": {"functions": ("desktop_decision", "windows_folder_decision", "desktop_package", "windows_folder",
                                     "Client._windows_config_path"),
                       "dispatch": ("Client.config_path", "os_kind == WINDOWS_OS")},
           "bootstrap": {"functions": ("desktop_decision", "windows_folder_decision", "windows_desktop_package",
                                       "windows_folder", "windows_client_path"),
                         "dispatch": ("client_path", "os_kind == 'win32'")}}
# The EXACT table (caller, callee) -> number of call sites, per side; the rows of the shared block are the same.
_SHARED_TABLE = {
    ("desktop_decision", "fn:desktop_install_kind"): 1, ("desktop_decision", "fn:desktop_observations"): 1,
    ("desktop_decision", "fn:windows_folder_decision"): 1,
    ("desktop_install_kind", "builtin:enumerate"): 1, ("desktop_install_kind", "builtin:isinstance"): 2,
    ("desktop_install_kind", "builtin:len"): 1, ("desktop_install_kind", "builtin:sorted"): 1,
    ("desktop_install_kind", "method:casefold"): 1, ("desktop_install_kind", "method:startswith"): 1,
    ("desktop_observations", "builtin:sorted"): 1, ("desktop_observations", "fn:install_observation_kind"): 1,
    ("desktop_observations", "method:append"): 1, ("desktop_observations", "os.path.join"): 1,
    ("desktop_observations", "os.scandir"): 1,
    ("install_observation_kind", "builtin:getattr"): 1, ("install_observation_kind", "builtin:isinstance"): 1,
    ("install_observation_kind", "os.lstat"): 1, ("install_observation_kind", "stat.S_ISDIR"): 1,
    ("install_observation_kind", "stat.S_ISLNK"): 1,
    ("windows_folder_decision", "builtin:any"): 1, ("windows_folder_decision", "builtin:len"): 2,
    ("windows_folder_decision", "builtin:list"): 1, ("windows_folder_decision", "builtin:ord"): 2,
    ("windows_folder_decision", "builtin:str"): 1, ("windows_folder_decision", "ctor:Path"): 3,
    ("windows_folder_decision", "fn:install_observation_kind"): 1, ("windows_folder_decision", "method:get"): 1,
    ("windows_folder_decision", "method:replace"): 1, ("windows_folder_decision", "method:split"): 1,
    ("windows_folder_decision", "os.path.abspath"): 1, ("windows_folder_decision", "os.path.isabs"): 1,
    ("windows_folder_decision", "os.path.join"): 1, ("windows_folder_decision", "os.path.normcase"): 2,
    ("windows_folder_decision", "os.path.normpath"): 2,
}
EXPECTED_TABLES = {
    "product": {
        ("Client.config_path[windows]", "fn:Client._windows_config_path"): 1,
        ("Client._windows_config_path", "builtin:tuple"): 1, ("Client._windows_config_path", "ctor:ClientPathError"): 2,
        ("Client._windows_config_path", "ctor:Path"): 3, ("Client._windows_config_path", "ctor:PureWindowsPath"): 1,
        ("Client._windows_config_path", "fn:desktop_package"): 1, ("Client._windows_config_path", "fn:windows_folder"): 1,
        ("Client._windows_config_path", "method:get"): 2, ("Client._windows_config_path", "method:joinpath"): 1,
        ("desktop_package", "ctor:ClientPathError"): 1, ("desktop_package", "fn:desktop_decision"): 1,
        ("windows_folder", "ctor:ClientPathError"): 1, ("windows_folder", "ctor:Path"): 1,
        ("windows_folder", "fn:windows_folder_decision"): 1,
    },
    "bootstrap": {
        ("client_path[windows]", "fn:windows_client_path"): 1,
        ("windows_client_path", "builtin:str"): 3, ("windows_client_path", "ctor:Path"): 1,
        ("windows_client_path", "fn:client_override_env"): 1, ("windows_client_path", "fn:windows_desktop_package"): 1,
        ("windows_client_path", "fn:windows_folder"): 1, ("windows_client_path", "method:get"): 2,
        ("windows_client_path", "method:split"): 1, ("windows_client_path", "os.path.join"): 1,
        ("client_override_env", "builtin:tuple"): 3, ("client_override_env", "fn:normalize_os"): 2,
        ("client_override_env", "method:get"): 2, ("client_override_env", "method:items"): 3,
        ("normalize_os", "builtin:str"): 1, ("normalize_os", "method:startswith"): 1,
        ("windows_desktop_package", "ctor:_WindowsRefusal"): 1, ("windows_desktop_package", "fn:desktop_decision"): 1,
        ("windows_folder", "ctor:_WindowsRefusal"): 1, ("windows_folder", "fn:windows_folder_decision"): 1,
    },
}


def _definitions(tree):
    """{name: [node]} of the module functions and of the methods (``Class.method``)."""
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            found.setdefault(node.name, []).append(node)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef):
                    found.setdefault(f"{node.name}.{member.name}", []).append(member)
    return found


def _dispatch(definitions, name, test):
    """What the guard reads of the dispatching function ``name`` (W5 r5, declared): the TEST of its Windows branch,
    the BODY of that branch, and the DEFAULT values of its parameters. Not read: the platform prelude
    (``os_kind = normalize_platform(platform)``; bootstrap: ``normalize_os``), platform detection, not a client
    file; and the other branches (``darwin``, ``linux``), comparisons that do not run any call on Windows."""
    for function in definitions.get(name, []):
        for node in ast.walk(function):
            if isinstance(node, ast.If) and ast.unparse(node.test) == test:
                defaults = [d for d in (*function.args.defaults, *function.args.kw_defaults) if d is not None]
                return ast.Module(body=[ast.Expr(node.test), *node.body, *(ast.Expr(d) for d in defaults)],
                                  type_ignores=[])
    return None


def closed_world(source: str, side: str) -> tuple:
    """``(table, problems)``: the exact (caller, callee) -> call-site counts of the code reachable from the Windows
    entry points of ``side``, and every call outside the allow-list, every module function used as a value, every
    decorator, ``os`` used bare, and module-level ``from os… import`` / ``x = os…`` aliases."""
    tree = ast.parse(source)
    definitions = _definitions(tree)
    imported = {(a.asname or a.name).split(".")[0] for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in n.names}
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in ("os", "nt", "posix", "ntpath",
                                                                                       "posixpath"):
            problems.append(f"{side}: from {node.module} import")
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and isinstance(node.value, ast.Name) \
                and node.value.id == "os":
            problems.append(f"{side}: alias of os ({ast.unparse(node)[:50]})")   # any call through it is unresolved
    entries = ENTRIES[side]
    pending = [(name, node, name.split(".")[0] if "." in name else None)
               for name in entries["functions"] for node in definitions.get(name, [])[:1]]
    problems += [f"{side}: entry {name} defined {len(definitions.get(name, []))} times"
                 for name in entries["functions"] if len(definitions.get(name, [])) != 1]
    dispatch_name, test = entries["dispatch"]
    dispatch = _dispatch(definitions, dispatch_name, test)
    if dispatch is None:
        problems.append(f"{side}: the Windows dispatch of {dispatch_name} is not found")
    else:
        pending.append((f"{dispatch_name}[windows]", dispatch, dispatch_name.split(".")[0] if "." in dispatch_name else None))
    table, seen = {}, set()
    while pending:
        name, node, owner = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        if isinstance(node, ast.FunctionDef) and node.decorator_list:
            problems.append(f"{side} {name}: decorated")
        parents = {child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}
        for inner in ast.walk(node):
            parent = parents.get(inner)
            if isinstance(inner, ast.Name) and inner.id == "os" and not (
                    isinstance(parent, ast.Attribute) and parent.value is inner):
                problems.append(f"{side} {name}: os used bare")
            if isinstance(inner, (ast.Name, ast.Attribute)) and not (isinstance(parent, ast.Call)
                                                                      and parent.func is inner):
                text = ast.unparse(inner)
                if (isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Load) and inner.id in definitions) \
                        or text in OBSERVERS:
                    problems.append(f"{side} {name}: function used as a value: {text}")
            if not isinstance(inner, ast.Call):
                continue
            func, target = inner.func, None
            if isinstance(func, ast.Name):
                if func.id in definitions:
                    target = f"fn:{func.id}"
                    pending.append((func.id, definitions[func.id][0], None))
                elif func.id in PURE_BUILTINS:
                    target = f"builtin:{func.id}"
                    # W5 r6 (Codex W5 r5): EVERY keyword (key=...) to a builtin is refused; of the arguments, only
                    # some SYNTACTIC forms that may be callables are refused (an attribute, a lambda, a module
                    # function); an imported function passed by name is not; no type analysis (form check only).
                    if inner.keywords or any(isinstance(arg, (ast.Attribute, ast.Lambda)) or (
                            isinstance(arg, ast.Name) and arg.id in definitions) for arg in inner.args):
                        problems.append(f"{side} {name}: callable or keyword argument to {func.id}")
                    if func.id == "getattr" and (len(inner.args) < 2 or not isinstance(inner.args[1], ast.Constant)
                                                 or ast.unparse(inner.args[0]).split(".")[0] == "os"):
                        target = None
                elif func.id in CONSTRUCTORS:
                    target = f"ctor:{func.id}"
            elif isinstance(func, ast.Attribute):
                receiver = ast.unparse(func.value)
                root = receiver.split(".")[0].split("(")[0]
                if receiver == "os" and f"os.{func.attr}" in OBSERVERS:
                    target = f"os.{func.attr}"
                elif receiver == "os.path" and func.attr in PURE_OS_PATH:
                    target = f"os.path.{func.attr}"
                elif receiver == "stat" and func.attr in PURE_STAT:
                    target = f"stat.{func.attr}"
                elif receiver == "self" and owner and f"{owner}.{func.attr}" in definitions:
                    target = f"fn:{owner}.{func.attr}"
                    pending.append((f"{owner}.{func.attr}", definitions[f"{owner}.{func.attr}"][0], owner))
                elif root not in imported and root not in ("os", "self", "stat") and func.attr in PURE_METHODS:
                    target = f"method:{func.attr}"
            if target is None:
                problems.append(f"{side} {name}: unresolved call {ast.unparse(func)}")
                continue
            table[(name, target)] = table.get((name, target), 0) + 1
    for pure in PURE_FUNCTIONS:
        for (caller, callee) in table:
            if caller == pure and not callee.startswith(("builtin:", "method:")):
                problems.append(f"{side} {pure}: impure call to {callee}")
    return table, problems


def shared_guard_problems(product_source: str, bootstrap_source: str) -> list:
    """W5 r3-r5: the shared block identical (AST, docstrings included) in both files; the closed world on each side;
    each side's call-site table EXACTLY equal to its expected table, the rows of the shared block identical."""
    problems = []
    trees = {"product": ast.parse(product_source), "bootstrap": ast.parse(bootstrap_source)}
    defs = {side: _definitions(tree) for side, tree in trees.items()}
    for name in SHARED_WINDOWS:
        nodes = {side: defs[side].get(name, []) for side in trees}
        if any(len(found) != 1 for found in nodes.values()):
            problems.append(f"{name}: defined {[len(found) for found in nodes.values()]} times (product, bootstrap)")
        elif ast.dump(nodes["product"][0]) != ast.dump(nodes["bootstrap"][0]):
            problems.append(f"{name}: product and bootstrap differ")
    tables = {}
    for side, source in (("product", product_source), ("bootstrap", bootstrap_source)):
        tables[side], found = closed_world(source, side)
        problems += found
        expected = {**_SHARED_TABLE, **EXPECTED_TABLES[side]}
        for key in sorted(set(tables[side]) | set(expected)):
            if tables[side].get(key, 0) != expected.get(key, 0):
                problems.append(f"{side} call sites {key[0]} -> {key[1]}: {tables[side].get(key, 0)} != "
                                f"{expected.get(key, 0)}")
    shared = {side: {k: v for k, v in tables[side].items() if k[0] in SHARED_WINDOWS} for side in tables}
    if shared["product"] != shared["bootstrap"]:
        problems.append("shared call sites differ between product and bootstrap")
    return problems


# ---- W5 r6 (rule 4, Codex W5 r5): the GUARANTEE is a PIN. The normalized AST of every object of the guarded
# perimeter, in the product and in the bootstrap, is frozen below as {qualified name: SHA-256}; any change of one of
# them, any object entering or leaving the perimeter, fails, with the name of the object. An evolution needs a
# deliberate, reviewed update of the table. The closed-world guard (form) and StrictFS (behaviour) stay secondary.
PIN_ROOTS = {
    "product": ("install_observation_kind", "windows_folder_decision", "desktop_observations", "desktop_install_kind",
                "desktop_decision", "windows_folder", "desktop_package", "Client"),
    "bootstrap": ("install_observation_kind", "windows_folder_decision", "desktop_observations", "desktop_install_kind",
                  "desktop_decision", "windows_folder", "windows_desktop_package", "client_path",
                  "windows_client_path"),
}


def canonical(node) -> str:
    """A normalized dump of an AST: node type and fields, positions dropped, fields that are None or empty left out
    (``type_params`` of 3.12, ``type_comment``, ``kind`` of ``Constant``…). Docstrings are part of it. Its stability
    across CPython versions is shown by REPLAYING the frozen tables under 3.11, 3.12 and 3.13 (W5_mesures.md), not by
    ``test_decision_w5r6_the_pin_is_stable_across_python_versions`` alone."""
    if isinstance(node, ast.AST):
        fields = []
        for name in node._fields:
            value = getattr(node, name, None)
            if value is None or value == []:
                continue
            fields.append(f"{name}={canonical(value)}")
        return f"{type(node).__name__}({','.join(fields)})"
    if isinstance(node, list):
        return "[" + ",".join(canonical(item) for item in node) + "]"
    return repr(node)


def _digest(node) -> str:
    return hashlib.sha256(canonical(node).encode()).hexdigest()


def module_objects(tree) -> dict:
    """{name: node} of the module: functions, classes (WHOLE: W5 r7, every member, special methods included),
    module-level assignments by target name, and every import statement of the module."""
    objects = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            objects[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                for name in ast.walk(target):
                    if isinstance(name, ast.Name):
                        objects.setdefault(name.id, node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            objects[f"import {ast.unparse(node)}"] = node
    return objects


def perimeter(source: str, roots) -> dict:
    """The guarded perimeter (for the NAMED per-object table): the roots, then by transitive closure every module
    object referenced by name from an object of the perimeter (a class: whole), and every import statement."""
    objects = module_objects(ast.parse(source))
    chosen = {name: node for name, node in objects.items() if name.startswith("import ")}
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in chosen or name not in objects:
            continue
        node = chosen[name] = objects[name]
        pending += [inner.id for inner in ast.walk(node) if isinstance(inner, ast.Name) and inner.id in objects]
    return chosen


def pin_table(source: str, side: str) -> dict:
    return {name: _digest(node) for name, node in sorted(perimeter(source, PIN_ROOTS[side]).items())}


def statement_label(node) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return f"def {node.name}"
    if isinstance(node, ast.ClassDef):
        return f"class {node.name}"
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return f"import {ast.unparse(node)}"
    if isinstance(node, ast.Assign):
        return "assign " + ", ".join(ast.unparse(target) for target in node.targets)
    if isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        return f"{type(node).__name__.lower()} {ast.unparse(node.target)}"
    return f"statement {type(node).__name__}"


def skeleton(source: str, side: str) -> list:
    """W5 r8: the ORDERED sequence of every top-level statement, ``(label, SHA-256 prefix)``, EVERY statement pinned
    WHOLE in both modules, functions and classes included (bodies, special methods): the module digests
    (``PINNED_MODULE``) are the guarantee, this sequence names what changed. (r7 reduced the bootstrap functions and
    classes outside the perimeter to their signature: Codex W5 r7 showed that a ``global`` reassignment in such a body
    changes the decision.)"""
    return [(statement_label(node), _digest(node)[:16]) for node in ast.parse(source).body]


def skeleton_problems(source: str, side: str, expected) -> list:
    """Named differences of the ordered skeleton: ``<side> module statement n°k: <label> added|removed|changed``."""
    import difflib
    actual = skeleton(source, side)
    if actual == list(expected):
        return []
    problems = []
    matcher = difflib.SequenceMatcher(a=list(expected), b=actual, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        before = {label for label, _ in expected[i1:i2]}
        for j in range(j1, j2):
            verb = "changed" if actual[j][0] in before else "added"
            problems.append(f"{side} module statement n°{j}: {actual[j][0]} {verb} (new fingerprint {actual[j][1]})")
        after = {label for label, _ in actual[j1:j2]}
        for i in range(i1, i2):
            if expected[i][0] not in after:
                problems.append(f"{side} module statement n°{i}: {expected[i][0]} removed")
    return problems


def pin_problems(product_source: str, bootstrap_source: str, pinned=None) -> list:
    """Every difference with the frozen tables, named: each WHOLE module, product and bootstrap alike (the digest of
    its normalized AST, ``PINNED_MODULE``: since W5 r8 the bootstrap is pinned whole too, not only by its skeleton),
    then its ordered skeleton (``PINNED_SKELETON``: which statement changed), the per-object tables of the perimeter
    (changed, entered, left), and the five shared functions not identical between the product and the bootstrap. Any
    change of the normalized AST of either module is reported; a change that leaves it identical (comments, spaces,
    an equivalent spelling) is not, and ``scripts/install.ps1`` is not pinned here at all."""
    pinned = PINNED if pinned is None else pinned
    problems, tables = [], {}
    for side, source, path in (("product", product_source, "v4/src/memory_os_v4/ops/clients.py"),
                               ("bootstrap", bootstrap_source, "scripts/memory_os_bootstrap.py")):
        digest = _digest(ast.parse(source))
        if digest != PINNED_MODULE[side]:
            # Never rewritten automatically: the message gives what to review and the new expected value.
            problems.append(f"{side} module changed: {path} (new PINNED_MODULE[{side!r}] = {digest!r}; review the "
                            "diff, then update PINNED_MODULE, PINNED_SKELETON and PINNED by hand)")
    for side, source in (("product", product_source), ("bootstrap", bootstrap_source)):
        problems += skeleton_problems(source, side, PINNED_SKELETON[side])
        tables[side] = pin_table(source, side)
        for name in sorted(set(tables[side]) | set(pinned[side])):
            if name not in pinned[side]:
                problems.append(f"{side} perimeter: {name} entered")
            elif name not in tables[side]:
                problems.append(f"{side} perimeter: {name} left")
            elif tables[side][name] != pinned[side][name]:
                problems.append(f"{side} pinned object changed: {name} (new fingerprint {tables[side][name]})")
    for name in SHARED_WINDOWS:
        if tables["product"].get(name) != tables["bootstrap"].get(name):
            problems.append(f"shared function differs between product and bootstrap: {name}")
    return problems


PINNED = {
    "product": {
        'CLAUDE_DESKTOP_EDIT_HINT': "2001f171153e21082fc011b6399a26fbb176683ead08a35c4041132a903413a8",
        'CLAUDE_DESKTOP_PACKAGE_PREFIX': "dcb6f5cea9a6748689f29b76f8443a1cc5f0a45d10c06b231cc07b113d87e988",
        'Client': "1383f1afc44c8443b2a7f95c8e065315b0a7995ca6055b2c27ffa6151163c5d3",
        'ClientPathError': "aaacfec9f02c0acf22040fb2c0e23eba90f1a6457e858dbb0e8da0b994c54786",
        'LINUX_UNSUPPORTED_REASONS': "fd57ac38b6104bfc18ef63c738a31455ff7c034afe04b0a338ad483ed523d0c8",
        'WINDOWS_FMT': "ec7ea89ceaf13b3c56921a4e774b27f72c64e2537ee1032cefc147e48c81fe68",
        'WINDOWS_OS': "f6fc961f62b77980524272a909939d23902bdb8dff1257a6178ef71d1d3ad7e7",
        'WINDOWS_OVERRIDE_ENV': "d7ff26c48a1afb8c163c8a6a274107a220e72903fad495c7b706ae077828d3a6",
        'WINDOWS_PATHS': "b32556340bbf7b3e1c362b77fadae8a64825d6e36808e617949a4b628d0ef126",
        'WINDOWS_UNSUPPORTED_REASONS': "c1aa8dd444ecb8888c4a74fdf96da54ceccb5701e398017ddb6a0451b506d369",
        '_WINDOWS_REFUSED': "52d1ca335bc5f95039789e039ca622fd4eeeb5e5ecd48a6389fe9e02fb4b03f2",
        '_WINDOWS_UNDOCUMENTED': "7461fb46ae72a485d060e2e65c95ef9fce56270bc5deff0d0a8351caf6ce19f5",
        'desktop_decision': "0a02f21bf8d89157f48e3997badb373ee9af13c0ee3b95253cfc4082e00c1314",
        'desktop_install_kind': "e1507146eb3f6f488a95bb3168de4d42568977e0be4f8be0867857f2f7a8cfc7",
        'desktop_observations': "9469c38b9688faa4808123482f7fb3a1f072958103917693a0f4908aa9523747",
        'desktop_package': "654f4cef1bb172f58ec119a2d1dafea1325502190fcebf9a503c8fdd7c314409",
        'host_platform': "11821e969c4fb65a4ce04194aa72638b82bdeb0acf9a277c5b3a8b5244e11886",
        'import from .. import _winfs': "64d86d29441d810fb8d7823d8225bea9a85739fb8fa0c296812ba72acf361a17",
        'import from __future__ import annotations': "a93a37fbc054b1d78827de2d609503131c97bf5476ad719d4ab72752df35c91d",
        'import from collections.abc import Mapping': "3987ca1b4d07854c7d62680bbf030913f5d4ac591ed8dba4ad2418606d727333",
        'import from dataclasses import dataclass, replace': "92a5ff75ac9b487d61484d9110c3e005d6e95e9cb3f17aee383d3a691ce93fb2",
        'import from pathlib import Path': "103cb266715a59e176852620502e8bce42e7432aa239d42dc2e09cfa169428d4",
        'import from pathlib import PureWindowsPath': "76aa6ff6c2751e24cce64226e15ec1ba556f6b0fe4a0ad2567ef465ad13362cc",
        'import import json': "211ee42757705c7e350e70e36b762987a737f5e9c268f2a343e2dbfcb8fbea75",
        'import import os': "ac3a74d6dd975a8e8fe4b7f85fce794793a9355595b850e3926964913948d386",
        'import import shlex': "7159ff9f451ba939512f02dfc8541d2967cba52178ae7f8a024892d7d9e0911a",
        'import import stat': "c22b5a111acc3bea9e5136e41e207f1f95083e90d861516ce34d682526721c86",
        'import import sys': "f7252e3c1dbe1d5edf1f34c020a58a05b55f706b2c1d9479eae91f9a9d4be275",
        'install_observation_kind': "4bcfc73b5d72b0227b6719ee747b8226295453e0a9520aead748e66380988595",
        'normalize_platform': "a7a78651e28bc3b81740c4d9e6c6b499111f5588ffdff856352ea3459fd740a8",
        'windows_folder': "e3aa178724021e74724a822cf78ff1c9e0c07e6702d57cbb20943a042b91762b",
        'windows_folder_decision': "7f1890905df9125613d16b8310863975c10af49ae2f02d3804a0943676836327",
    },
    "bootstrap": {
        'CLAUDE_DESKTOP_EDIT_HINT': "2001f171153e21082fc011b6399a26fbb176683ead08a35c4041132a903413a8",
        'CLAUDE_DESKTOP_PACKAGE_PREFIX': "dcb6f5cea9a6748689f29b76f8443a1cc5f0a45d10c06b231cc07b113d87e988",
        'CLIENT_OVERRIDE_ENV': "085f034c62a8596d3690b4ca1bca0990ba1e2fdac05cf9fe19446905586146af",
        'CLIENT_TABLE': "65d2e66b2be6034b277b3cee50ebbb30eb4293dc9123dd86ebda802d08d796fd",
        'LINUX_CLIENT_OVERRIDE_ENV': "a68fca808c32a7b8edf9c10fdf8410fac3bc40dd0e5df413a02139746d7ad9bd",
        'LINUX_UNSUPPORTED_REASONS': "fd57ac38b6104bfc18ef63c738a31455ff7c034afe04b0a338ad483ed523d0c8",
        'WINDOWS_CLIENT_OVERRIDE_ENV': "51823053896d416e58facec985060a784c3038caa6e74b9edcf0c0a9ff849fe7",
        'WINDOWS_CLIENT_TABLE': "60c20f0605218188734c03fa22bc4eac714cf1c9aa32812c719b9cad466bec7d",
        'WINDOWS_UNSUPPORTED_REASONS': "c1aa8dd444ecb8888c4a74fdf96da54ceccb5701e398017ddb6a0451b506d369",
        '_WINDOWS_REFUSED': "52d1ca335bc5f95039789e039ca622fd4eeeb5e5ecd48a6389fe9e02fb4b03f2",
        '_WINDOWS_UNDOCUMENTED': "7461fb46ae72a485d060e2e65c95ef9fce56270bc5deff0d0a8351caf6ce19f5",
        '_WindowsRefusal': "885c2e5bca091c6960ddcdbe22fdaf76c8d229b8719b7ff5081bef6b98aa3989",
        '_under': "06f3dd94b117ab1269019a095b33dde306c4f0f2e60368df4ed0806eff8df18f",
        'client_override_env': "fe221d1618af210587b822202244512d6adf858e2b59108d67f9ded5bd2a94c7",
        'client_path': "5cd9c4f1ff70592f141ad58cbb49865d469b2dee94677457d189f43ebbfafe0a",
        'desktop_decision': "0a02f21bf8d89157f48e3997badb373ee9af13c0ee3b95253cfc4082e00c1314",
        'desktop_install_kind': "e1507146eb3f6f488a95bb3168de4d42568977e0be4f8be0867857f2f7a8cfc7",
        'desktop_observations': "9469c38b9688faa4808123482f7fb3a1f072958103917693a0f4908aa9523747",
        'import from __future__ import annotations': "a93a37fbc054b1d78827de2d609503131c97bf5476ad719d4ab72752df35c91d",
        'import from pathlib import Path, PurePosixPath': "7ad9db646e41a0e9e802b1d53ed2634a10dd0a1f19e0d6384e5c3ec2d7e614ef",
        'import import argparse': "356e6775028bc09e699d8b986887aaebc5e3e8e414a507fe911e3ba7da1264d9",
        'import import hashlib': "092cb77ae0770f1627b29bf41b2732722fbcc3a0e1d77a79674801800a2721d1",
        'import import json': "211ee42757705c7e350e70e36b762987a737f5e9c268f2a343e2dbfcb8fbea75",
        'import import os': "ac3a74d6dd975a8e8fe4b7f85fce794793a9355595b850e3926964913948d386",
        'import import platform': "734591fe6aee43764b2c7feaf69f806fec1f5a58bedee51bc0cf5e1c5b36a4de",
        'import import re': "6b81b4ca19c88ec507aad63f1f49291209368a9490113655a68e994c91d092c1",
        'import import shlex': "7159ff9f451ba939512f02dfc8541d2967cba52178ae7f8a024892d7d9e0911a",
        'import import shutil': "b461ae95c16c1e73a466fdd306ad6da693ead3a324e5d33627958cc4a2f47e36",
        'import import stat': "c22b5a111acc3bea9e5136e41e207f1f95083e90d861516ce34d682526721c86",
        'import import struct': "02c4f206b5ca701c4f80f6fe639783461d1e6598f215a852527737808731d3cb",
        'import import subprocess': "9d97d469cf8d66465563e1e22c6dab3b6107819aba2d9956c7080016c1ab9c1b",
        'import import sys': "f7252e3c1dbe1d5edf1f34c020a58a05b55f706b2c1d9479eae91f9a9d4be275",
        'import import sysconfig': "a732057bd36792e647df33a62afb566c8875ed624da69f3650fc8462d63e7299",
        'import import time': "ff05bad0fd9a7212d3cd85fd2726055168be21bc8f6e0d93b29965794b0675d4",
        'import import urllib.error': "532ccfe0e99dc9f7dd9a19d39a519260f8bf1f46371d3201bb6e5911bc220869",
        'import import urllib.request': "6e0f76526c6d4c47fb54fd80b1a9075af18e040d8abcba786757ca55a9676c61",
        'import import zipfile': "4123c8e546e07497699149dda363dc8539207c3974a8a7d70400f73212c30178",
        'install_observation_kind': "4bcfc73b5d72b0227b6719ee747b8226295453e0a9520aead748e66380988595",
        'normalize_os': "e6956615547b3c0ba336518b92239a0e2ff9862e65d63763db75819c29f0aa23",
        'windows_client_path': "391dbd25878589494697a1227aaab1fc7179600066bc8d58f54ffc73d9e83a09",
        'windows_desktop_package': "c6fd26cf109b21e6a8603756db1c7da21d1e8688b48e78e0a165703864b1fa8a",
        'windows_folder': "e8a52d5e41239eb09ad2155f9342f0ab7bbb9844941ca10669c95e209108381a",
        'windows_folder_decision': "7f1890905df9125613d16b8310863975c10af49ae2f02d3804a0943676836327",
    },
}
PINNED_MODULE = {
    "product": "9c25a56df5807cd842cb81c832b64f1ea9b887946c0fd8a4b690c6892f8c5580",
    "bootstrap": "15f2c926b1775106c0a66ee80a206bc7b03751f6279fd8fd98e93a00120c8fbf",
}
PINNED_SKELETON = {
    "product": [
        ('statement Expr', "8bc33fd468c08fad"),
        ('import from __future__ import annotations', "a93a37fbc054b1d7"),
        ('import from collections.abc import Mapping', "3987ca1b4d07854c"),
        ('import from dataclasses import dataclass, replace', "92a5ff75ac9b487d"),
        ('import import json', "211ee42757705c7e"),
        ('import import os', "ac3a74d6dd975a8e"),
        ('import from pathlib import Path', "103cb266715a59e1"),
        ('import import shlex', "7159ff9f451ba939"),
        ('import import sys', "f7252e3c1dbe1d5e"),
        ('import from .. import _winfs', "64d86d29441d810f"),
        ('import from pathlib import PureWindowsPath', "76aa6ff6c2751e24"),
        ('import import stat', "c22b5a111acc3bea"),
        ('assign SERVER', "15172caccb63f444"),
        ('assign RELAY_MARKERS', "03571a51b958ecae"),
        ('assign GEMINI_SYSTEM_SETTINGS', "f65f1e29b02037ec"),
        ('assign LINUX_UNSUPPORTED_REASONS', "fd57ac38b6104bfc"),
        ('assign WINDOWS_OS', "f6fc961f62b77980"),
        ('assign WINDOWS_PATHS', "b32556340bbf7b3e"),
        ('assign WINDOWS_FMT', "ec7ea89ceaf13b3c"),
        ('assign WINDOWS_OVERRIDE_ENV', "d7ff26c48a1afb8c"),
        ('assign GEMINI_SYSTEM_SETTINGS_WINDOWS', "a0c6509ebb94e1de"),
        ('assign CLAUDE_DESKTOP_PACKAGE_PREFIX', "dcb6f5cea9a67486"),
        ('assign CLAUDE_DESKTOP_EDIT_HINT', "2001f171153e2108"),
        ('assign _WINDOWS_UNDOCUMENTED', "7461fb46ae72a485"),
        ('assign _WINDOWS_REFUSED', "52d1ca335bc5f950"),
        ('assign WINDOWS_UNSUPPORTED_REASONS', "c1aa8dd444ecb888"),
        ('def windows_display', "e732caf460cb1b5e"),
        ('def install_observation_kind', "4bcfc73b5d72b022"),
        ('def windows_folder_decision', "7f1890905df91256"),
        ('def desktop_observations', "9469c38b9688faa4"),
        ('def desktop_install_kind', "e1507146eb3f6f48"),
        ('def desktop_decision', "0a02f21bf8d89157"),
        ('def windows_folder', "e3aa178724021e74"),
        ('def desktop_package', "654f4cef1bb172f5"),
        ('class ClientPathError', "aaacfec9f02c0acf"),
        ('def normalize_platform', "a7a78651e28bc3b8"),
        ('def host_platform', "11821e969c4fb65a"),
        ('def is_macos', "6d988ba7a639e182"),
        ('class Client', "1383f1afc44c8443"),
        ('annassign CLIENTS', "0e5c6e52b4672dfc"),
        ('def platform_clients', "798d6a18bb49b082"),
        ('def clients_for_platform', "eae6674be9cd1709"),
        ('def unsupported_clients_for_platform', "3381e83905475a56"),
        ('def gemini_system_settings_notice', "3849ea81bea773c6"),
        ('def grok_claude_duplicate_notice', "4f885cf0ac92f20d"),
        ('def client_notices', "57a86f94b90794af"),
        ('def classify', "ef96722ad937ea47"),
        ('class DuplicateKey', "fda8f22d5b9a523c"),
        ('def _no_duplicates', "4568518b992bc91c"),
        ('def strict_loads', "daba6edda9db4f8c"),
        ('def _toml_entry', "74fb00088a057b58"),
        ('def read_entry', "aa0e65f08cd0b217"),
        ('def relay_command', "5ffca9892df72a38"),
        ('def snippet', "31466a3ada45ad1d"),
        ('assign SAFE_ARGUMENT_CHARS', "81b6fe99dd8505d2"),
        ('assign PASTE_SHELL', "8a513972ae2d7374"),
        ('def argument_problem', "0c16495dff35d470"),
        ('def windows_quote', "66003e98f4479b16"),
        ('def windows_paste', "84d8e2edd4261614"),
        ('def windows_snippet', "30e816f51a6406d6"),
        ('def windows_setup_text', "53b7a174b8231865"),
        ('def _jsonc', "aa438a00af982594"),
    ],
    "bootstrap": [
        ('statement Expr', "de7fa812dd7ae5e1"),
        ('import from __future__ import annotations', "a93a37fbc054b1d7"),
        ('import import argparse', "356e6775028bc09e"),
        ('import import hashlib', "092cb77ae0770f16"),
        ('import import json', "211ee42757705c7e"),
        ('import import os', "ac3a74d6dd975a8e"),
        ('import from pathlib import Path, PurePosixPath', "7ad9db646e41a0e9"),
        ('import import platform', "734591fe6aee4376"),
        ('import import re', "6b81b4ca19c88ec5"),
        ('import import shlex', "7159ff9f451ba939"),
        ('import import shutil', "b461ae95c16c1e73"),
        ('import import stat', "c22b5a111acc3bea"),
        ('import import struct', "02c4f206b5ca701c"),
        ('import import subprocess', "9d97d469cf8d6646"),
        ('import import sys', "f7252e3c1dbe1d5e"),
        ('import import sysconfig', "a732057bd36792e6"),
        ('import import time', "ff05bad0fd9a7212"),
        ('import import urllib.error', "532ccfe0e99dc9f7"),
        ('import import urllib.request', "6e0f76526c6d4c47"),
        ('import import zipfile', "4123c8e546e07497"),
        ('assign BOOTSTRAP_FORMAT', "fc6b0f769e600efb"),
        ('assign PIN_BEGIN', "8c7467fef81b825f"),
        ('assign PIN_END', "68604584a7f4ed4b"),
        ('assign RELEASE_PIN', "5aa800c119540af6"),
        ('assign PACKAGE', "54ca70ab7f7bd6b4"),
        ('assign MODULE', "112a7be0c660f231"),
        ('assign PROFILES', "8f5c4e5d52974a75"),
        ('assign EXTRAS', "eb42eb2a8f7d4773"),
        ('assign ARCH_MACHINES', "1f68f2ae87a08e3a"),
        ('assign CELLS', "69156bcf67c3f9d3"),
        ('assign SEMANTIC_CELLS', "67596be0beefde5f"),
        ('assign WINDOWS_MACHINE_NAMES', "f7b462f8c3baa976"),
        ('assign WINDOWS_NATIVE_ARCH', "a78773b4f12f2846"),
        ('assign WINDOWS_INTERPRETER_MACHINES', "d82fe6458781bca0"),
        ('assign MIN_SQLITE', "8eacec62b6fc6a07"),
        ('assign UV_MINIMUM', "3cf5b988fac5e3fe"),
        ('assign STANDALONE_BUILD', "ed6349f93cbb17de"),
        ('assign STANDALONE_SOURCE', "3b2b6153a83b7710"),
        ('assign STANDALONE_SQLITE_DECLARED', "f39002fc0cbe90f2"),
        ('assign STANDALONE', "1a9b11881b6ab6ca"),
        ('assign STANDALONE_ONLY_CELLS', "a262c925fa3e5684"),
        ('assign STANDALONE_BINARIES', "f9b7b394f3b3d0cd"),
        ('assign STANDALONE_BINARY_MAX_BYTES', "f509531435a226bc"),
        ('assign VENV_CONFIG', "d08bdb42cde12876"),
        ('assign DEFAULT_VENV', "69b8c3db6f653b20"),
        ('assign EPHEMERAL_MARKERS', "6c84cda6e222cc64"),
        ('assign (NOT_TESTED, UNSIGNED)', "30d26aedb65a1113"),
        ('assign (P9_KIND, P9_MAX_BYTES)', "4be87c0940087f6a"),
        ('assign OS_RELEASE_PATHS', "c6dbbdfa958d1ab3"),
        ('assign KERNEL_RELEASE_PATH', "a02d3ce1935c33c6"),
        ('assign INSTALLER_FILES', "ad8c5191123dbdf7"),
        ('assign HEX64', "755b2a62fc376adc"),
        ('assign CONSTRAINT', "69a328406e42d0d9"),
        ('assign UV_ENV_KEEP', "1480cded6b4aba52"),
        ('assign CHILD_ENV_KEEP', "be3d741e2817a76e"),
        ('assign WINDOWS', "8d55eda8cd621464"),
        ('assign WINDOWS_ENV_KEEP', "b819b0bd25081d0b"),
        ('assign DEFAULT_CLIENTS', "992aae4b7e9377ca"),
        ('assign CLIENT_OVERRIDE_ENV', "085f034c62a8596d"),
        ('assign LINUX_CLIENT_OVERRIDE_ENV', "a68fca808c32a7b8"),
        ('assign CLIENT_TABLE', "65d2e66b2be6034b"),
        ('assign WINDOWS_CLIENT_TABLE', "60c20f0605218188"),
        ('assign WINDOWS_CLIENT_OVERRIDE_ENV', "51823053896d416e"),
        ('assign CLAUDE_DESKTOP_PACKAGE_PREFIX', "dcb6f5cea9a67486"),
        ('assign CLAUDE_DESKTOP_EDIT_HINT', "2001f171153e2108"),
        ('assign _WINDOWS_UNDOCUMENTED', "7461fb46ae72a485"),
        ('assign _WINDOWS_REFUSED', "52d1ca335bc5f950"),
        ('assign WINDOWS_UNSUPPORTED_REASONS', "c1aa8dd444ecb888"),
        ('assign LINUX_UNSUPPORTED_REASONS', "fd57ac38b6104bfc"),
        ('assign (SERVICE_LABEL, SERVICE_PORT)', "28a11980204e484d"),
        ('assign SERVICE_URL', "b2b19a86a0171570"),
        ('assign READY_URL', "f0cccb389eab221c"),
        ('assign (TOKEN_SUBPATH, STORE_SUBPATH, OPS_SUBPATH)', "556b046a33378e09"),
        ('assign BACKUP_KEY_SUBPATH', "7a40c494dc0b3fb0"),
        ('assign NEW_STORE_SUBPATH', "3ecbc4bb63033064"),
        ('assign JOURNAL_SUBPATH', "aebe086aca399aea"),
        ('assign WRITING_ACTIONS', "1e47cc71010c8fb4"),
        ('assign CONFIRM_PROMPT', "9dafa265bccd7915"),
        ('assign PLAN_DIGEST_VERSION', "8aa838d6e791999a"),
        ('assign PLAN_DIGEST_CLIENT_KEYS', "b4da3df7bdfb71d6"),
        ('assign PLAN_DIGEST_SERVICE_KEYS', "52a5cc893103a3cd"),
        ('assign WRITES_BEFORE_ANSWER', "dfcf302e4ae8760d"),
        ('assign CHECKED_BEFORE', "edff397ee602e970"),
        ('assign CHECKED_AFTER', "0def90aca3686c8f"),
        ('assign EXIT_NOT_CONFIRMED', "8b5b01dc2e35c1e7"),
        ('assign WINDOWS_FOREGROUND_NOTICE', "fb3396889da51b71"),
        ('assign WINDOWS_NO_CONSOLE', "d7498aa74495ea40"),
        ('assign WINDOWS_ASK_AGAIN', "14907075fd26efaf"),
        ('assign WINDOWS_AFTER_Y', "4833d00e394686cf"),
        ('assign ENTRY_SCAN_MAX_BYTES', "cd61b1015880d5f3"),
        ('assign TOKEN_PATTERN', "0d774e56a93759f7"),
        ('assign PREVIEW_WRITES', "e8819d3dc0e8dd81"),
        ('assign PREVIEW_NETWORK', "fd695e212a283330"),
        ('assign (PROBE_TIMEOUT, UV_TIMEOUT, QUICKSTART_TIMEOUT)', "50ac25a8604a81bc"),
        ('assign (QUICKSTART_APPLY_TIMEOUT, READY_TIMEOUT, READY_ATTEMPTS, READY_PAUSE)', "3f6cdc73b74fd741"),
        ('assign PROBE_SCRIPT', "ec3dbc7eb42b8b80"),
        ('assign PRODUCT_E1_SCRIPT', "4dd0abec398f7410"),
        ('assign INSTALLED_SCRIPT', "d25847e98e1b7160"),
        ('def _dotted', "e883c76e26d45019"),
        ('def _sha256_bytes', "f6b5ea6ae02127ae"),
        ('def sha256_file', "4c43715d8e86a79d"),
        ('def canonical_name', "c5a1a296bf65b4c2"),
        ('def quote', "a89e17b714e946c4"),
        ('assign SAFE_ARGUMENT_CHARS', "81b6fe99dd8505d2"),
        ('assign PASTE_SHELL', "8a513972ae2d7374"),
        ('def argument_problem', "0c16495dff35d470"),
        ('def windows_quote', "66003e98f4479b16"),
        ('def windows_paste', "84d8e2edd4261614"),
        ('def windows_command', "d461342c65871f8a"),
        ('def windows_follow_up', "140ab4ad1298af71"),
        ('def user_home', "db9767993da09de4"),
        ('def native_path', "eee6f66e68dfd01a"),
        ('def is_ephemeral', "22de7fd5c8086d35"),
        ('def lock_fingerprint', "9b7208c14d9f9d6b"),
        ('def _lock_problem', "111f33595ad3f05a"),
        ('def load_pin', "5afc729c904aeacc"),
        ('def render_pin_block', "da1578e32efdd310"),
        ('def fill_pin', "4505c579fad7da52"),
        ('def wheel_content_fingerprint', "c8de7efc3c4d5b2f"),
        ('def parse_os_release', "0949be6137bf6267"),
        ('def _read_first', "887d4aac18418de2"),
        ('assign _READ', "4979a042888088b9"),
        ('def architecture', "5d980f6a9c09c214"),
        ('def windows_machine_facts', "87daa6113da6848b"),
        ('def windows_architecture', "f4fddfbfe4db8f2f"),
        ('def detect_host', "14bf5ec63345b597"),
        ('def match_cell', "9e19a4b48068c1b7"),
        ('def standalone_minors', "6a833c1745120b7b"),
        ('def _run', "872c6e6d9630f3f6"),
        ('def uv_environment', "2d13f688c3961870"),
        ('def child_environment', "1701d9050150dbc2"),
        ('def quickstart_environment', "81978fc92ec9edf1"),
        ('def parse_clients_arg', "bb36ba379e068bfb"),
        ('def normalize_os', "e6956615547b3c0b"),
        ('def client_override_env', "fe221d1618af2105"),
        ('def detect_client_env_overrides', "570318d2ceb3a0ef"),
        ('def path_problem', "6b9598e294076d7a"),
        ('def write_new', "bf6dfbe8abf3851b"),
        ('assign PRIVATE_FILE_SDDL', "cad00f2b69ebf1dd"),
        ('assign PRIVATE_DIRECTORY_SDDL', "801f1a02d0cacd48"),
        ('assign FILE_ALL_ACCESS', "0a8f614c1c7178d7"),
        ('def windows_sid_text', "0dc32434281ddf9c"),
        ('def private_dacl_problem', "b43fe00195767fde"),
        ('class _WindowsSecurity', "48dac78e5b354fac"),
        ('def windows_user_sid', "171aa118123ff271"),
        ('def windows_identity_private', "39678264ff944fca"),
        ('def windows_mkdir_private', "2e981644bdbc29fc"),
        ('def windows_private_directory_problem', "68f421ad97b3e08c"),
        ('assign ANCHOR_RISKY', "030fa75cc247cdf2"),
        ('assign ANCHOR_TRUSTED', "001412c9e4ba7114"),
        ('assign TRUSTED_INSTALLER', "9304ceea191933da"),
        ('def windows_acl_entries', "1ffcfd977e125de9"),
        ('def anchor_folder_problem', "65a8dc1cbc23335c"),
        ('def anchor_created_problem', "45388e6bd0a64374"),
        ('def anchor_chain_problem', "6591b858abcc00e6"),
        ('def anchor_real_path_problem', "4932eb884d96e5c5"),
        ('def windows_anchor_problem', "41b63030c8850613"),
        ('def windows_unanchored', "3d7ba0720e7c9138"),
        ('def windows_create_private', "e7bbbd1a0625a0d7"),
        ('def windows_require_private', "2fd14d0130b449df"),
        ('def check_uv', "8afd37a92e826338"),
        ('def probe_python', "7741fdd4fb2fd2a6"),
        ('def _unfollowed_entry', "1e4af2bdaafb77f2"),
        ('def _read_unfollowed', "64bdd654c1a3773e"),
        ('def plain_final_path', "16fa500768caa943"),
        ('def _final_directory', "1fd4236b916b24a7"),
        ('def _read_installed', "a2a9033b09f7335a"),
        ('def venv_home', "3f8f81dc17520da5"),
        ('def standalone_installation', "75c4f91ff276c222"),
        ('def proof_state', "d58e6ebac18a9dca"),
        ('def _inventory', "351e64ac77184b6d"),
        ('def requirements_text', "aac570908171a1db"),
        ('def uv_commands', "1495966d31232a0f"),
        ('def quickstart_command', "5036d243fa86afcc"),
        ('def build_plan', "9e08d6f0a183a80e"),
        ('def _attestation', "cbb811e6eb86e10b"),
        ('assign _OWN', "a68b7ee7e1255bd8"),
        ('def _own', "85f7a43ba3824401"),
        ('def apply_plan', "9a2e40ec70fc76d1"),
        ('def _public', "12394d6207da1690"),
        ('def _under', "06f3dd94b117ab12"),
        ('def client_path', "5cd9c4f1ff70592f"),
        ('class _WindowsRefusal', "885c2e5bca091c69"),
        ('def install_observation_kind', "4bcfc73b5d72b022"),
        ('def windows_folder_decision', "7f1890905df91256"),
        ('def desktop_observations', "9469c38b9688faa4"),
        ('def desktop_install_kind', "e1507146eb3f6f48"),
        ('def desktop_decision', "0a02f21bf8d89157"),
        ('def windows_folder', "e8a52d5e41239eb0"),
        ('def windows_desktop_package', "c6fd26cf109b21e6"),
        ('def windows_client_path', "391dbd2587858949"),
        ('def windows_config_file_problem', "061c43c71b290284"),
        ('def config_file_problem', "964d2249c2deb097"),
        ('def mentions_server', "aa4df682669326bd"),
        ('def detect_clients', "04af3a05b4bf9416"),
        ('def service_definition', "fa06cd2ee6427850"),
        ('def store_directory', "ac6afe62fbbda412"),
        ('def interactive_extras', "7a744ccd005bc9c0"),
        ('def quickstart_plan_digest', "02e3bb072dfc1d9e"),
        ('def expected_service', "d26d91d6b387055c"),
        ('def installation_env', "fd17283279561a6a"),
        ('def follow_up', "ded9b2a023035f23"),
        ('def compare_preview', "6ee08d3ad7603429"),
        ('class Terminal', "fc519d475d8d923b"),
        ('assign (STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, FILE_TYPE_CHAR)', "933dfb5329dfc219"),
        ('def _console_api', "aae040b06a195c9e"),
        ('def standard_console', "344e0bcecdca8a68"),
        ('class WindowsConsole', "ad637e4ad26fc0c6"),
        ('def open_console', "6f17b676aaab32d1"),
        ('def open_terminal', "ba601eee9685f44c"),
        ('def confirmed', "492a3e4e6fe7f85b"),
        ('def read_token_file', "b24ca8ace5c34635"),
        ('class _NoRedirect', "c27e0e4c771ca38d"),
        ('def check_ready', "1934effedf598702"),
        ('def render_interactive', "9667e592088ef106"),
        ('def _announcement', "756c857967d92059"),
        ('def interactive', "ca61c3dd3aaa5ae7"),
        ('def render', "ef1a5875843efa51"),
        ('def parser', "048a258bd02384ba"),
        ('def main', "662a2403f8d3fd41"),
        ('statement If', "648c6528dcc9dbd0"),
    ],
}


def test_guard_w5r6_the_guarded_perimeter_is_pinned():
    """W5 r6: the GUARANTEE. The normalized AST of every object of the perimeter (product and bootstrap) equals the
    frozen table; the five shared functions are the same on both sides."""
    product, bootstrap = _sources()
    assert pin_problems(product, bootstrap) == []
    assert set(PINNED["product"]) >= set(PIN_ROOTS["product"])
    assert set(PINNED["bootstrap"]) >= set(PIN_ROOTS["bootstrap"])
    for name in SHARED_WINDOWS:
        assert PINNED["product"][name] == PINNED["bootstrap"][name], name


def test_guard_w5r6_every_change_is_named():
    """Mutations, each refused with the NAME of the object changed: the 3 of Codex W5 r5 (``sorted(key=
    os.path.isdir)`` in both copies; a homonymous method ``p.replace`` in place of an existing site; ``os.stat(".")``
    in ``ClientPathError.__init__``), a change of the platform prelude, a change of a POSIX branch of each dispatch,
    an object entering the perimeter, and a module import added."""
    product, bootstrap = _sources()
    sorted_old = ("    found = sorted(name for name in listing if isinstance(name, str)\n"
                  "                   and name.casefold().startswith(CLAUDE_DESKTOP_PACKAGE_PREFIX))\n")
    sorted_new = ("    found = sorted((name for name in listing if isinstance(name, str)\n"
                  "                   and name.casefold().startswith(CLAUDE_DESKTOP_PACKAGE_PREFIX)), key=os.path.isdir)\n")
    replace_old = '    if ".." in value.replace("/", "\\\\").split("\\\\"):\n'
    replace_new = '    p = Path(value)\n    if ".." in str(p.replace(value)).split("\\\\"):\n'
    observe_old = "        kind = install_observation_kind(cursor)\n        steps.append((part, kind))\n"
    observe_new = "        kind = install_observation_kind(_peek(cursor))\n        steps.append((part, kind))\n"
    future = "from __future__ import annotations\n"
    mutations = {
        "sorted(key=os.path.isdir) in both": (
            _both(product, bootstrap, sorted_old, sorted_new),
            ["product pinned object changed: desktop_install_kind",
             "bootstrap pinned object changed: desktop_install_kind"]),
        "a homonymous method p.replace in place of an existing site": (
            _both(product, bootstrap, replace_old, replace_new),
            ["product pinned object changed: windows_folder_decision",
             "bootstrap pinned object changed: windows_folder_decision"]),
        "os.stat in ClientPathError.__init__": (
            (product.replace("        super().__init__(message)\n        self.code = code\n",
                             '        super().__init__(message)\n        os.stat(".")\n        self.code = code\n', 1),
             bootstrap),
            ["product pinned object changed: ClientPathError", "product module changed",
             "product module statement n°"]),
        "the platform prelude": (
            (product.replace("    raw = host_platform() if platform is None else platform\n",
                             "    raw = host_platform() if platform is None else platform\n    os.stat('.')\n", 1),
             bootstrap),
            ["product pinned object changed: normalize_platform"]),
        "a POSIX branch of config_path": (
            (product.replace('        if os_kind == "darwin":\n            rel_path = self.path\n',
                             '        if os_kind == "darwin":\n            os.stat(".")\n            rel_path = self.path\n',
                             1), bootstrap),
            ["product pinned object changed: Client", "product module statement n°", ": class Client changed"]),
        "a POSIX branch of client_path": (
            (product, bootstrap.replace('    if os_kind == "darwin":\n        relative = record["darwin"]\n',
                                        '    if os_kind == "darwin":\n        os.stat(".")\n'
                                        '        relative = record["darwin"]\n', 1)),
            ["bootstrap pinned object changed: client_path", ": def client_path changed"]),
        "an object entering the perimeter": (
            _both(*_both(product, bootstrap, "def desktop_observations(base, parts) -> tuple:",
                         "def _peek(path):\n    return path\n\n\ndef desktop_observations(base, parts) -> tuple:"),
                  observe_old, observe_new),
            ["product perimeter: _peek entered", "bootstrap perimeter: _peek entered",
             "product pinned object changed: desktop_observations"]),
        "a module import added": (
            (product.replace(future, future + "import ctypes\n", 1), bootstrap),
            ["product perimeter: import import ctypes entered", ": import import ctypes added"]),
    }
    for name, ((mutated_product, mutated_bootstrap), diagnostics) in mutations.items():
        assert (mutated_product, mutated_bootstrap) != (product, bootstrap), name
        problems = pin_problems(mutated_product, mutated_bootstrap)
        for expected in diagnostics:
            assert any(expected in problem for problem in problems), (name, expected, problems)


def test_guard_w5r7_the_frontier_is_closed():
    """W5 r7 (Codex W5 r6): the module frontier. Each mutation refused with its NAMED diagnostic, in the product and
    in the bootstrap where it applies: a ``__getattribute__`` with an observation added to a class of the perimeter;
    ``if sys.platform == "win32": CLAUDE_DESKTOP_PACKAGE_PREFIX = "claude_msix_"`` at module level; ``….update({...})``
    of a table of the perimeter at module level; an augmented assignment of a constant of the perimeter; a
    conditional import; a decorator added to a bootstrap function outside the perimeter; and (W5 r8) a change in the
    body of a bootstrap function outside the perimeter, a ``global`` reassignment in the body of class ``Terminal`` and
    in ``detect_clients`` before its call to ``client_path``.

    Consequence for W6 (bootstrap and install.ps1, %TEMP%, SSLKEYLOGFILE, Windows quoting of commands/next): every
    change of the normalized AST of scripts/memory_os_bootstrap.py (and of ops/clients.py) fails this module until the
    pin tables (PINNED_MODULE, PINNED_SKELETON, PINNED) are updated BY HAND, reviewed with the diff; a failure lists
    the objects changed and their new fingerprints. Nothing rewrites the tables automatically. A change that leaves
    the normalized AST identical (comments, spaces, an equivalent spelling) passes, and scripts/install.ps1 is not
    pinned by this module (W6 updated the tables by hand: revues/W6_mesures.md)."""
    product, bootstrap = _sources()
    tail = "\n\nif sys.platform == 'win32':\n    CLAUDE_DESKTOP_PACKAGE_PREFIX = 'claude_msix_'\n"
    getattribute = ("    def __getattribute__(self, name):\n        os.stat('.')\n"
                    "        return object.__getattribute__(self, name)\n\n")
    mutations = {
        "Client.__getattribute__ (product)": (
            (product.replace("    def on(self, platform: str | None = None) -> \"Client\":",
                             getattribute + "    def on(self, platform: str | None = None) -> \"Client\":", 1), bootstrap),
            ["product module changed", ": class Client changed", "product pinned object changed: Client"]),
        "_WindowsRefusal.__getattribute__ (bootstrap)": (
            (product, bootstrap.replace("class _WindowsRefusal(Exception):\n",
                                        "class _WindowsRefusal(Exception):\n" + getattribute, 1)),
            ["bootstrap module statement n°", ": class _WindowsRefusal changed",
             "bootstrap pinned object changed: _WindowsRefusal"]),
        "a conditional reassignment of the package prefix": (
            (product + tail, bootstrap + tail),
            ["product module changed", "product module statement n°62: statement If added",
             "bootstrap module statement n°221: statement If added"]),
        "WINDOWS_PATHS.update at module level": (
            (product + "\nWINDOWS_PATHS.update({'codex': ('USERPROFILE', '.codex\\\\config.toml')})\n",
             bootstrap + "\nWINDOWS_CLIENT_TABLE.update({'codex': ('USERPROFILE', '.codex\\\\config.toml')})\n"),
            ["product module statement n°62: statement Expr added", "bootstrap module statement n°221: statement Expr added"]),
        "an augmented assignment of a constant of the perimeter": (
            (product + "\nCLAUDE_DESKTOP_PACKAGE_PREFIX += 'x'\n", bootstrap + "\nCLAUDE_DESKTOP_PACKAGE_PREFIX += 'x'\n"),
            ["product module statement n°62: augassign CLAUDE_DESKTOP_PACKAGE_PREFIX added",
             "bootstrap module statement n°221: augassign CLAUDE_DESKTOP_PACKAGE_PREFIX added"]),
        "a conditional import": (
            (product + "\ntry:\n    import ctypes\nexcept ImportError:\n    pass\n",
             bootstrap + "\ntry:\n    import ctypes\nexcept ImportError:\n    pass\n"),
            ["product module statement n°62: statement Try added", "bootstrap module statement n°221: statement Try added"]),
        "a decorator on a bootstrap function outside the perimeter": (
            (product, bootstrap.replace("\ndef canonical_name(name: str) -> str:",
                                        "\n@functools.lru_cache\ndef canonical_name(name: str) -> str:", 1)),
            ["bootstrap module statement n°", ": def canonical_name changed"]),
    }
    for name, ((mutated_product, mutated_bootstrap), diagnostics) in mutations.items():
        assert (mutated_product, mutated_bootstrap) != (product, bootstrap), name
        problems = pin_problems(mutated_product, mutated_bootstrap)
        for expected in diagnostics:
            assert any(expected in problem for problem in problems), (name, expected, problems)
    # W5 r8 (Codex W5 r7): the bootstrap is pinned WHOLE. A change in the body of a function or class outside the
    # perimeter now fails, named; so do a `global` reassignment of guarded state in the body of a class executed at
    # import (Terminal) and in a function that prepares the call to client_path (detect_clients).
    reassign = "    global CLAUDE_DESKTOP_PACKAGE_PREFIX\n    CLAUDE_DESKTOP_PACKAGE_PREFIX = 'claude_msix_'\n"
    r8 = {
        "the body of canonical_name (outside the perimeter)": (
            bootstrap.replace('    return re.sub(r"[-_.]+", "-", name).lower()',
                              '    return re.sub(r"[-_.]+", "-", name).lower().strip()', 1),
            ["bootstrap module changed", ": def canonical_name changed (new fingerprint "]),
        "global reassignment in the body of class Terminal": (
            bootstrap.replace('class Terminal:\n    """The controlling terminal, read and written directly (``curl ... | sh``: '
                              'stdin is the script)."""\n',
                              'class Terminal:\n    """The controlling terminal, read and written directly (``curl ... | sh``: '
                              'stdin is the script)."""\n' + reassign, 1),
            ["bootstrap module changed", ": class Terminal changed"]),
        "global reassignment in detect_clients before client_path": (
            bootstrap.replace("        path, code, message = client_path(key, home, os_kind=os_kind, environ=environ)\n",
                              reassign.replace("    ", "        ")
                              + "        path, code, message = client_path(key, home, os_kind=os_kind, environ=environ)\n",
                              1),
            ["bootstrap module changed", ": def detect_clients changed"]),
    }
    for name, (mutated, diagnostics) in r8.items():
        assert mutated != bootstrap, name
        problems = pin_problems(product, mutated)
        for expected in diagnostics:
            assert any(expected in problem for problem in problems), (name, expected, problems)
        assert any("new PINNED_MODULE['bootstrap'] = " in problem for problem in problems), name


def test_decision_w5r6_the_pin_is_stable_across_python_versions():
    """``canonical`` leaves out positions and empty or None fields: the dump does not depend on the optional fields
    of the running CPython (the full table was measured identical on 3.11.14, 3.12.13 and 3.13.12)."""
    source = 'def f(a, *, b=None):\n    "doc"\n    return [x for x in a if x]\n'
    text = canonical(ast.parse(source).body[0])
    assert "lineno" not in text and "type_params" not in text and "'doc'" in text
    assert canonical(ast.parse(source).body[0]) == text
    assert canonical(ast.parse(source.replace('"doc"', '"changed"')).body[0]) != text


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
    """Synthetic counterexamples, each refused WITH ITS EXPECTED DIAGNOSTIC (W5 r5): the 6 of r3, the 9 of r4 and
    the 6 of Codex W5 r4 (ctypes, importlib, an unknown method, a second call site, an observer reached from the
    pure decision, a function passed as a value), all symmetric unless stated."""
    product, bootstrap = _sources()
    lstat_line = '        info = os.lstat(path)\n    except FileNotFoundError:\n        return "absent"\n'
    listing_line = "        with os.scandir(cursor) as entries:\n"
    observe_line = "        kind = install_observation_kind(cursor)\n        steps.append((part, kind))\n"
    peek = "def _peek(path):\n    return os.path.exists(path)\n\n\ndef desktop_observations(base, parts) -> tuple:"
    future = "from __future__ import annotations\n"
    mutations = {
        "the r2 defect: the bootstrap re-observes": ((product, bootstrap.replace(
            '    if stat.S_ISLNK(info.st_mode) or attributes & 0x400:',
            '    if stat.S_ISLNK(os.lstat(path).st_mode) or attributes & 0x400:', 1)),
            ["install_observation_kind: product and bootstrap differ",
             "bootstrap call sites install_observation_kind -> os.lstat: 2 != 1"]),
        "an error taken for an absence": ((product, bootstrap.replace(
            '    except (OSError, ValueError):\n        return "error"', '    except (OSError, ValueError):\n'
            '        return "absent"', 1)), ["install_observation_kind: product and bootstrap differ"]),
        "a listing failure taken for classic": ((product.replace('        return steps, "error"',
                                                                 '        return steps, []', 1), bootstrap),
                                                ["desktop_observations: product and bootstrap differ"]),
        "the pure decision observes": ((product.replace(
            '    for index, (name, kind) in enumerate(steps):',
            '    os.lstat(".")\n    for index, (name, kind) in enumerate(steps):', 1), bootstrap),
            ["desktop_install_kind: product and bootstrap differ", "product desktop_install_kind: impure call to os.lstat"]),
        "a wrapper observes": ((product, bootstrap.replace(
            '    refusal = desktop_decision(home, environ, who=who)\n    if refusal is not None:\n'
            '        raise _WindowsRefusal(',
            '    os.lstat(str(home))\n    refusal = desktop_decision(home, environ, who=who)\n'
            '    if refusal is not None:\n        raise _WindowsRefusal(', 1)),
            ["bootstrap call sites windows_desktop_package -> os.lstat: 1 != 0"]),
        "a shared function missing": ((product, bootstrap.replace("def desktop_install_kind(", "def _desktop_kind(", 1)),
                                      ["desktop_install_kind: defined [1, 0] times",
                                       "bootstrap desktop_decision: unresolved call desktop_install_kind"]),
        "a second lstat added to BOTH copies": (_both(product, bootstrap, lstat_line,
                                                      "        os.lstat(path)\n" + lstat_line),
                                                ["product call sites install_observation_kind -> os.lstat: 2 != 1",
                                                 "bootstrap call sites install_observation_kind -> os.lstat: 2 != 1"]),
        "a second listing added to BOTH copies": (_both(product, bootstrap, listing_line,
                                                        "        os.scandir(cursor).close()\n" + listing_line),
                                                  ["product call sites desktop_observations -> os.scandir: 2 != 1",
                                                   "product desktop_observations: unresolved call os.scandir(cursor).close"]),
        "an observation through an auxiliary, in both": (_both(*_both(
            product, bootstrap, "def desktop_observations(base, parts) -> tuple:", peek), observe_line,
            "        kind = install_observation_kind(cursor)\n        _peek(cursor)\n        steps.append((part, kind))\n"),
            ["product _peek: unresolved call os.path.exists", "product call sites desktop_observations -> fn:_peek: 1 != 0",
             "bootstrap _peek: unresolved call os.path.exists"]),
        "os.stat(APPDATA) in the Windows dispatch of config_path": ((product.replace(
            "        elif os_kind == WINDOWS_OS:\n            return self._windows_config_path(home, environ)",
            "        elif os_kind == WINDOWS_OS:\n            os.stat((environ or os.environ).get('APPDATA', '.'))\n"
            "            return self._windows_config_path(home, environ)", 1), bootstrap),
            ["product Client.config_path[windows]: unresolved call os.stat"]),
        "os.stat in the Windows dispatch of client_path": ((product, bootstrap.replace(
            '    elif os_kind == "win32":\n        return windows_client_path(key, home, environ=environ)',
            '    elif os_kind == "win32":\n        os.stat(environ.get("APPDATA", "."))\n'
            '        return windows_client_path(key, home, environ=environ)', 1)),
            ["bootstrap client_path[windows]: unresolved call os.stat"]),
        "alias: from os import lstat": (_both(product.replace(future, future + "from os import lstat as _l\n", 1),
                                              bootstrap.replace(future, future + "from os import lstat as _l\n", 1),
                                              lstat_line, lstat_line.replace("os.lstat(path)", "_l(path)")),
                                        ["product: from os import", "product install_observation_kind: unresolved call _l",
                                         "bootstrap install_observation_kind: unresolved call _l"]),
        "alias: o = os": (_both(product, bootstrap, listing_line, "        o = os\n        o.listdir(cursor)\n" + listing_line),
                          ["product: alias of os", "product desktop_observations: os used bare",
                           "product desktop_observations: unresolved call o.listdir"]),
        "pathlib observation in both": (_both(product, bootstrap, "    parts = list(Path(folder).parts[len(base_key):])\n",
                                              "    parts = list(Path(folder).parts[len(base_key):])\n"
                                              "    Path(folder).exists()\n"),
                                        ["product windows_folder_decision: unresolved call Path(folder).exists",
                                         "bootstrap windows_folder_decision: unresolved call Path(folder).exists"]),
        "a _winfs call in the Windows path of the product": ((product.replace(
            "        folder, relative = WINDOWS_PATHS[self.key]\n",
            "        folder, relative = WINDOWS_PATHS[self.key]\n        _winfs.is_link(home)\n", 1), bootstrap),
            ["product Client._windows_config_path: unresolved call _winfs.is_link"]),
        # W5 r5 (Codex W5 r4):
        "ctypes GetFileAttributesW in both": (_both(product, bootstrap, observe_line,
                                                    "        ctypes.windll.kernel32.GetFileAttributesW(str(cursor))\n"
                                                    + observe_line),
                                              ["product desktop_observations: unresolved call "
                                               "ctypes.windll.kernel32.GetFileAttributesW",
                                               "bootstrap desktop_observations: unresolved call "
                                               "ctypes.windll.kernel32.GetFileAttributesW"]),
        "importlib.import_module in both": (_both(product, bootstrap, observe_line,
                                                  "        importlib.import_module('os').stat(cursor)\n" + observe_line),
                                            ["product desktop_observations: unresolved call "
                                             "importlib.import_module('os').stat",
                                             "product desktop_observations: unresolved call importlib.import_module"]),
        "an unknown method in both": (_both(product, bootstrap, observe_line,
                                            "        probe.inspect(cursor)\n" + observe_line),
                                      ["product desktop_observations: unresolved call probe.inspect",
                                       "bootstrap desktop_observations: unresolved call probe.inspect"]),
        "a second call site of install_observation_kind in both": (_both(
            product, bootstrap, observe_line, "        install_observation_kind(cursor)\n" + observe_line),
            ["product call sites desktop_observations -> fn:install_observation_kind: 2 != 1",
             "bootstrap call sites desktop_observations -> fn:install_observation_kind: 2 != 1"]),
        "an observer called from the pure decision, in both": (_both(
            product, bootstrap, "    for index, (name, kind) in enumerate(steps):\n",
            "    install_observation_kind(\".\")\n    for index, (name, kind) in enumerate(steps):\n"),
            ["product desktop_install_kind: impure call to fn:install_observation_kind",
             "bootstrap desktop_install_kind: impure call to fn:install_observation_kind",
             "product call sites desktop_install_kind -> fn:install_observation_kind: 1 != 0"]),
        "a function passed as a value then called, in both": (_both(
            product, bootstrap, observe_line,
            "        observe = install_observation_kind\n        kind = observe(cursor)\n        steps.append((part, kind))\n"),
            ["product desktop_observations: function used as a value: install_observation_kind",
             "product desktop_observations: unresolved call observe",
             "bootstrap desktop_observations: function used as a value: install_observation_kind"]),
    }
    sorted_old = ("    found = sorted(name for name in listing if isinstance(name, str)\n"
                  "                   and name.casefold().startswith(CLAUDE_DESKTOP_PACKAGE_PREFIX))\n")
    mutations["sorted(key=os.path.isdir) in both (W5 r6)"] = (_both(
        product, bootstrap, sorted_old, sorted_old.replace("sorted(name", "sorted((name").replace(
            "PACKAGE_PREFIX))", "PACKAGE_PREFIX)), key=os.path.isdir)")),
        ["product desktop_install_kind: callable or keyword argument to sorted",
         "bootstrap desktop_install_kind: callable or keyword argument to sorted"])
    assert len(mutations) == 22
    for name, ((mutated_product, mutated_bootstrap), diagnostics) in mutations.items():
        assert (mutated_product, mutated_bootstrap) != (product, bootstrap), name
        problems = shared_guard_problems(mutated_product, mutated_bootstrap)
        for expected in diagnostics:
            assert any(expected in problem for problem in problems), (name, expected, problems)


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


class _FakeLstat:
    """4.3.1 Lot 2: the answer of the fake ``lstat``. ``os.stat_result(..., {"st_file_attributes": ...})`` is refused
    by CPython 3.13 off Windows (a field of Windows only; 3.11 and 3.12 ignored it), so the attribute is carried
    here; every other field comes from a real ``os.stat_result``. The code under test reads ``st_mode`` and
    ``getattr(info, "st_file_attributes", 0)`` (``ops/clients.py``), identically on every platform."""

    def __init__(self, base, attributes):
        self._base = base
        self.st_file_attributes = attributes

    def __getattr__(self, name):
        return getattr(self._base, name)


class StrictFS:
    """W5 r4 (Codex W5 r3, blocking 2): a fake file system for the parity runs. ``os.lstat`` and ``os.scandir``
    answer from a script (one answer consumed per call, per path); ``os.stat``, ``os.listdir``, ``os.access``,
    ``os.readlink``, the observing ``os.path`` functions listed below, the observing ``pathlib.Path`` methods listed
    below and ``builtins.open``, and any ``lstat``/``scandir`` outside the script, are recorded as UNEXPECTED and fail
    the call. SCOPE (W5 r5-r7): it does NOT divert ``io.open``, ``os.open`` nor native APIs (``ctypes``…); it is the
    BEHAVIOUR check on 12 sequences. The guarantee that no such call is added is the PIN (``pin_problems``); the
    closed-world check (``closed_world``) is a secondary check of form. ``trace`` is the exact sequence
    ``(primitive, normalized path)``."""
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
        return _FakeLstat(os.stat_result((mode, 1, 1, 1, 0, 0, 0, 0, 0, 0)), attributes)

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
    assert any("product Client.config_path[windows]: unresolved call os.stat" in p
               for p in shared_guard_problems(dispatched, bootstrap_source))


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
    assert time.monotonic() - start < 60 and made[0].killed          # 4.5.0 (Lot 0): a blocking bound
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
    code = winproc.run_cli(resolution, ["sleep", "600"], env=dict(os.environ), timeout=2.0)
    elapsed = time.monotonic() - started
    pids = [json.loads(line)["pid"] for line in install.log.read_text(encoding="utf-8").splitlines()]
    time.sleep(0.5)
    rows = winproc.tasklist()
    alive = [pid for pid in pids if rows is not None and pid in {p for _, p in rows}]
    measure("claude_deadline", code=code, seconds=round(elapsed, 3), script_pids=pids, alive_after=alive)
    assert code is None and elapsed < 300 and rows is not None and alive == []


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
        cut = winproc.run_stepped([sys.executable, "-c", "import time; time.sleep(600)"], timeout=1.0)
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
    assert cut is None and cut_seconds < 300           # 4.5.0 (Lot 0): cut, not waited for (600 s)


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
