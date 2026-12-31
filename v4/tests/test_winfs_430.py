"""4.3.0, W1: the portable file layer ``memory_os_v4._winfs`` (contract 4.3.0 §3, E2, E3, D7, D8, D23).

Four groups:

- ``test_posix_*``: the POSIX branch is the exact call the product made before 4.3.0 (macOS and Linux).
- ``test_windows_*``: the Windows branch, measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml``. On
  Windows, none of them may be skipped except with a reason starting ``declared:`` (a reparse point that the runner
  cannot create); ``tools/w1/winfs_report.py`` checks it from the JUnit file, with the exact inventory of this module.
- ``test_guard_*``: the E2 guard, on every system, by whitelist: outside ``_winfs.py`` the product imports os only
  as ``import os`` and uses the name only as ``os.<attribute>`` (no alias can exist), never ``os.open``,
  ``os.O_NOFOLLOW`` nor ``os.O_NONBLOCK``; no module-level ``import fcntl``.
- ``test_decision_*``: the pure decisions of the Windows branch (ACL parsing and reading, the key path rule, the
  volume rule, the retry loop of ``replace``), on built inputs, on every system.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped: the P1 and
TZ gates of the cells block on any skip that their lists do not declare (run 46395083163).
"""
from __future__ import annotations

import ast
import errno
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
import time

import pytest

from memory_os_v4 import _winfs

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "v4/src"
WINDOWS = os.name == "nt"
posix = pytest.mark.skipif(WINDOWS, reason="POSIX branch (macOS, Linux)")
windows = pytest.mark.skipif(not WINDOWS, reason="Windows branch: measured on windows-2025 (windows-dev.yml)")

KEY = bytes([0x0A, 0x1A, 0x0D, 0x00, 0xFF]) + bytes(range(0x20, 0x20 + 27))      # 32 bytes, LF/EOF/CR inside
ARCHIVE = bytes(range(256)) * 256                                                   # 64 KiB, every byte value
assert len(KEY) == 32 and KEY.count(b"\x1a") and KEY.count(b"\n")


# ------------------------------------------------------------------------------------------------------ the guard
def _product_files():
    return sorted(p for p in SRC.rglob("*.py") if "egg-info" not in p.parts)


_OS_MODULES = ("os", "nt", "posix")                  # nt/posix: the C modules behind os
_REFUSED = ("open", "O_NOFOLLOW", "O_NONBLOCK")


def _violations(tree: ast.AST, *, module_level_fcntl=True):
    """The E2 guard, by WHITELIST (Codex 4.3.0 W1 r2, after two refusals of alias heuristics): in the code it covers,
    the os module enters only as ``import os`` (``import os.path`` binds the same name), and the name ``os`` is used
    only as ``os.<attribute>``. Every other form is a violation whatever it does: ``import os as x``, any
    ``from os import ...``, ``import nt``/``posix``, ``os`` passed, assigned, put in a tuple or a list, returned,
    deleted, rebound (parameter, ``def``, ``class``, ``import y as os``, ``global``). Among the attributes,
    ``os.open``, ``os.O_NOFOLLOW``, ``os.O_NONBLOCK`` and every dunder (``os.__dict__``, ``os.__getattribute__``…)
    are refused; ``getattr``/``vars`` of os and ``sys.modules['os']`` keep their own messages. Dynamic imports and
    code (Codex r3-r4): any import of ``builtins``, ANY reference to the name ``__import__`` (an import alias
    included), ``import_module`` with an argument that is not a literal or that names os, nt or posix, and the names
    ``exec``, ``eval`` and ``compile`` (absent from the product) are refused.

    Bound of the guarantee: this is a STATIC guard of the source. It covers the spellings above; it does not see code
    built at run time outside them, nor a reflective access that is not written in the syntax (for example an object
    of another module that exposes os, or a C extension)."""
    found = []
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            # Codex r4: the builtins module is never imported (it holds __import__), and no imported name or alias
            # is __import__, whatever the module.
            module = (node.module or "") if isinstance(node, ast.ImportFrom) else ""
            if module.split(".")[0] == "builtins" or any(a.name.split(".")[0] == "builtins"
                                                          for a in node.names if isinstance(node, ast.Import)):
                found.append((node.lineno, "import of builtins"))
            if any("__import__" in (a.name, a.asname) for a in node.names):
                found.append((node.lineno, "__import__"))
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in ("nt", "posix"):
                    found.append((node.lineno, f"import {alias.name}"))
                elif top == "os" and alias.asname is not None and alias.asname != "os":
                    found.append((node.lineno, f"import {alias.name} as {alias.asname}"))
                elif top != "os" and alias.asname == "os":
                    found.append((node.lineno, f"os rebound (import {alias.name} as os)"))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if not node.level and module.split(".")[0] in _OS_MODULES:
                found += [(node.lineno, f"from {module} import {alias.name}") for alias in node.names]
            elif any((alias.asname or alias.name) == "os" for alias in node.names):
                found.append((node.lineno, f"os rebound (from {'.' * node.level}{module} import ...)"))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "os":
            found.append((node.lineno, "os rebound (def/class os)"))
        elif isinstance(node, ast.arg) and node.arg == "os":
            found.append((node.lineno, "os rebound (parameter)"))
        elif isinstance(node, (ast.Global, ast.Nonlocal)) and "os" in node.names:
            found.append((node.lineno, "os rebound (global/nonlocal)"))
        elif isinstance(node, ast.Name) and node.id == "os":
            parent = parents.get(node)
            if isinstance(parent, ast.Attribute) and parent.value is node and isinstance(node.ctx, ast.Load):
                if parent.attr in _REFUSED or (parent.attr.startswith("__") and parent.attr.endswith("__")):
                    found.append((node.lineno, f"os.{parent.attr}"))
            elif isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.args \
                    and parent.args[0] is node and parent.func.id in ("getattr", "vars"):
                if parent.func.id == "vars":
                    found.append((node.lineno, "vars(os)"))
                elif len(parent.args) < 2 or not isinstance(parent.args[1], ast.Constant):
                    found.append((node.lineno, "getattr(os, <dynamic>)"))
                else:
                    found.append((node.lineno, f"getattr(os, {parent.args[1].value!r})"))
            else:
                found.append((node.lineno, f"bare os ({type(parent).__name__})"))
        elif (isinstance(node, ast.Name) and node.id == "__import__") \
                or (isinstance(node, ast.Attribute) and node.attr == "__import__"):
            found.append((node.lineno, "__import__"))
        elif isinstance(node, ast.Name) and node.id in ("exec", "eval", "compile"):
            found.append((node.lineno, f"{node.id} (code built at run time)"))
        elif isinstance(node, ast.Call) and ((isinstance(node.func, ast.Attribute) and node.func.attr == "import_module")
                                             or (isinstance(node.func, ast.Name) and node.func.id == "import_module")):
            names = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "name")]
            if not names or not all(isinstance(n, ast.Constant) and isinstance(n.value, str) for n in names):
                found.append((node.lineno, "import_module(<dynamic>)"))
            elif any(n.value.split(".")[0] in _OS_MODULES for n in names):
                found.append((node.lineno, f"dynamic import of {names[0].value}"))
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) \
                and node.value.attr == "modules" and isinstance(node.slice, ast.Constant) \
                and node.slice.value in _OS_MODULES:
            found.append((node.lineno, f"sys.modules[{node.slice.value!r}]"))
    if module_level_fcntl:
        for node in tree.body:
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) else [])
            if "fcntl" in names:
                found.append((node.lineno, "module-level import fcntl"))
    return found


def test_guard_no_direct_os_open_in_the_product_outside_winfs():
    """E2: every ``os.open`` of the product goes through ``_winfs.open`` (``O_BINARY | O_NOINHERIT`` on Windows)."""
    files = _product_files()
    assert SRC / "memory_os_v4/_winfs.py" in files and len(files) > 50
    report = {}
    for path in files:
        if path.name == "_winfs.py" and path.parent.name == "memory_os_v4":
            continue
        found = _violations(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if found:
            report[str(path.relative_to(SRC))] = found
    assert report == {}


def test_guard_detects_every_spelling_it_refuses():
    sources = {
        "os.open(p, os.O_RDONLY)": {"os.open"},
        "fd = os.open": {"os.open"},
        "flags = os.O_RDONLY | os.O_NOFOLLOW": {"os.O_NOFOLLOW"},
        "x = os.O_NONBLOCK": {"os.O_NONBLOCK"},
        "os.__dict__['open']": {"os.__dict__"},
        "os.__name__": {"os.__name__"},
        "from os import open": {"from os import open"},
        "from os import *": {"from os import *"},
        "from os import open as y\ny(p, 0)": {"from os import open"},
        "from os import environ": {"from os import environ"},              # whitelist: no from-import of os at all
        "from os.path import join": {"from os.path import join"},
        "from posix import open": {"from posix import open"},
        "f = getattr(os, 'O_NOFOLLOW', 0)": {"getattr(os, 'O_NOFOLLOW')"},
        "f = getattr(os, 'open')": {"getattr(os, 'open')"},
        "getattr(os, 'environ')": {"getattr(os, 'environ')"},
        "getattr(os, name)(p, 0)": {"getattr(os, <dynamic>)"},
        "vars(os)['open']": {"vars(os)"},
        # Dunders and dynamic imports (Codex r3).
        "os.__getattribute__('open')(p, 0)": {"os.__getattribute__"},
        "os.__class__": {"os.__class__"},
        "os.__spec__": {"os.__spec__"},
        "__import__('os').open(p, 0)": {"__import__"},
        "__import__(name='os').open(p, 0)": {"__import__"},
        "__import__('json')": {"__import__"},                               # any reference, whatever the argument
        "f = __import__": {"__import__"},
        # builtins (Codex r4): never imported, and no import alias named __import__.
        "from builtins import __import__ as load\nload(name='os').open(p, 0)": {"import of builtins", "__import__"},
        "import builtins\nbuiltins.__import__('os')": {"import of builtins", "__import__"},
        "import builtins as b": {"import of builtins"},
        "from builtins import open": {"import of builtins"},
        "from x import __import__": {"__import__"},
        "from x import y as __import__": {"__import__"},
        "builtins.__import__('os')": {"__import__"},
        "importlib.import_module('nt')": {"dynamic import of nt"},
        "importlib.import_module('os.path')": {"dynamic import of os.path"},
        "importlib.import_module(name='posix')": {"dynamic import of posix"},
        "importlib.import_module(name)": {"import_module(<dynamic>)"},
        "importlib.import_module('o' + 's')": {"import_module(<dynamic>)"},
        "import_module(n)": {"import_module(<dynamic>)"},
        "importlib.import_module('json')": set(),
        "exec('import os')": {"exec (code built at run time)"},
        "eval('__imp' + 'ort__')": {"eval (code built at run time)"},
        "compile(src, 'x', 'exec')": {"compile (code built at run time)"},
        "re.compile('x')": set(),
        "sys.modules['os'].open(p, 0)": {"sys.modules['os']"},
        # Aliases (Codex 4.3.0 W1 r1 and r2): the name os never leaves ``os.<attribute>``, so no alias can exist.
        "import os as autre\nautre.open(p, 0)": {"import os as autre"},
        "import os.path as p": {"import os.path as p"},
        "import nt\nnt.open(p, 0)": {"import nt"},
        "import posix": {"import posix"},
        "import os\nautre, = (os,)\nautre.open(p, 0)": {"bare os (Tuple)"},           # the destructuring of r2
        "import os\n[autre] = [os]": {"bare os (List)"},
        "import os\nx = os\nx.open(p, 0)": {"bare os (Assign)"},
        "import os\nx = y = os": {"bare os (Assign)"},
        "import os\n(x := os)": {"bare os (NamedExpr)"},
        "import os\nf(os)": {"bare os (Call)"},
        "import os\nf(module=os)": {"bare os (keyword)"},
        "import os\nd = {'m': os}": {"bare os (Dict)"},
        "import os\ng = lambda: os": {"bare os (Lambda)"},
        "import os\nx = os if c else None": {"bare os (IfExp)"},
        "import os\ndef f():\n    return os": {"bare os (Return)"},
        "import os\ndel os": {"bare os (Delete)"},
        "os = None": {"bare os (Assign)"},
        "def f(os):\n    pass": {"os rebound (parameter)"},
        "def os():\n    pass": {"os rebound (def/class os)"},
        "import json as os": {"os rebound (import json as os)"},
        "from x import y as os": {"os rebound (from x import ...)"},
        "def f():\n    global os": {"os rebound (global/nonlocal)"},
        "import fcntl": {"module-level import fcntl"},
        # Allowed: the whitelist itself.
        "import os\nos.environ.get('X')": set(),
        "import os.path\nos.path.join('a')": set(),
        "def f():\n    import os\n    return os.getpid()": set(),
        "def f():\n    import fcntl\n": set(),                       # lazy and behind a platform test: allowed
        "_winfs.open(p, os.O_RDONLY | _winfs.O_NOFOLLOW)": set(),
        "open(p, 'rb')": set(),
        "x.os.open": set(),                                             # an attribute named os of something else
        "x = {'os': 1}": set(),
    }
    for source, expected in sources.items():
        assert {what for _, what in _violations(ast.parse(source))} == expected, source


def test_guard_winfs_is_standard_library_only_and_imports_nothing_of_the_package():
    tree = ast.parse((SRC / "memory_os_v4/_winfs.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative import: memory_os_constraints loads this file by path"
            imported.add(node.module.split(".")[0])
    # 4.3.0, W4 r2: subprocess and _winapi (the process created suspended in its Job Object, as subprocess creates
    # it) and threading (the bounded SID lookup): standard library still.
    assert imported <= {"__future__", "errno", "os", "stat", "struct", "time", "pathlib", "tempfile", "fcntl",
                        "ctypes", "msvcrt", "subprocess", "_winapi", "threading", "builtins"}, imported


def test_guard_the_constraints_locator_loads_winfs_by_path_without_the_package():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import memory_os_constraints as m; "
            "w = m._winfs(); assert w.open is not None and w.WINDOWS == (__import__('os').name == 'nt'); "
            "assert 'memory_os_v4' not in sys.modules and not any(n.startswith('memory_os_v4') for n in sys.modules)")
    done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code, str(SRC)], capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]


def test_guard_the_relay_journal_imports_no_fcntl_at_load():
    """W0: ``import fcntl`` at the top of ``request_journal`` made the relay unimportable on Windows."""
    for name in ("ops/request_journal.py", "ops/relay.py", "ops/durable_relay.py"):
        path = SRC / "memory_os_v4" / name
        if path.exists():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            assert not [n for n in tree.body if isinstance(n, ast.Import) and any(a.name == "fcntl" for a in n.names)]


# ------------------------------------------------- pure decisions (every system: the Windows rules, on built inputs)
ME, BU, AU, WD = "S-1-5-21-1-2-3-1001", "S-1-5-32-545", "S-1-5-11", "S-1-1-0"
SY, BA, TI = "S-1-5-18", "S-1-5-32-544", "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
APP = "S-1-15-3-65536-1888954469-739942743-1668119174-2468466756-4239452838-1296943325-355587736-700089176"
GUID = bytes(range(16))


def _sid_bytes(text: str) -> bytes:
    parts = text.split("-")
    assert parts[:2] == ["S", "1"]
    subs = [int(x) for x in parts[3:]]
    return bytes([1, len(subs)]) + int(parts[2]).to_bytes(6, "big") + b"".join(x.to_bytes(4, "little") for x in subs)


def _ace(kind: int, flags: int, mask: int, sid: str, *, object_flags=None, tail=b"") -> bytes:
    body = mask.to_bytes(4, "little")
    if object_flags is not None:
        body += object_flags.to_bytes(4, "little") + GUID * bool(object_flags & 1) + GUID * bool(object_flags & 2)
    body += _sid_bytes(sid) + tail
    body += b"\0" * (-len(body) % 4)
    return bytes([kind, flags]) + (4 + len(body)).to_bytes(2, "little") + body


def _acl(*aces: bytes, revision=4) -> bytes:
    data = b"".join(aces)
    return bytes([revision, 0]) + (8 + len(data)).to_bytes(2, "little") + len(aces).to_bytes(2, "little") + b"\0\0" \
        + data


# The runner's C:\ (run 46409392444, acl-diagnostic.txt): owner TrustedInstaller,
# D:AI(A;OICIIO;SDGXGWGR;;;AU)(A;;LC;;;AU)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)(A;;0x1000a1;;;APP)
RUNNER_C_ROOT = _acl(_ace(0, 0x0B, 0x0001_0000 | 0x2000_0000 | 0x4000_0000 | 0x8000_0000, AU), _ace(0, 0, 0x4, AU),
                     _ace(0, 3, 0x1F01FF, SY), _ace(0, 3, 0x1F01FF, BA), _ace(0, 3, 0x1200A9, BU),
                     _ace(0, 0, 0x1000A1, APP))


def test_decision_parse_acl_reads_every_allow_and_deny_form():
    """Codex 4.3.0 W1 r1, point 1: object and callback ACEs were read as a zero mask and ignored."""
    data = _acl(_ace(0, 0, 0x1F01FF, ME), _ace(1, 0, 0x2, BU),
                _ace(5, 0, 0x1F01FF, BU, object_flags=1), _ace(5, 0, 0x2, WD, object_flags=3),
                _ace(5, 0, 0x4, AU, object_flags=0), _ace(6, 0, 0x2, BU, object_flags=2),
                _ace(9, 0, 0x1F01FF, WD, tail=b"artx\x01\x02\x03"), _ace(10, 0x08, 0x40, BU, tail=b"artx"),
                _ace(11, 0, 0x10000, AU, object_flags=1, tail=b"artx"), _ace(12, 0, 0x2, WD, object_flags=0),
                _ace(4, 0, 0x2, BU), _ace(21, 0x08, 0x2, BU), _ace(0, 3, 0x1F01FF, TI))
    assert _winfs.parse_acl(data) == [
        (0, 0, 0x1F01FF, ME), (1, 0, 0x2, BU), (5, 0, 0x1F01FF, BU), (5, 0, 0x2, WD), (5, 0, 0x4, AU),
        (6, 0, 0x2, BU), (9, 0, 0x1F01FF, WD), (10, 0x08, 0x40, BU), (11, 0, 0x10000, AU), (12, 0, 0x2, WD),
        (4, 0, None, None), (21, 0x08, None, None), (0, 3, 0x1F01FF, TI)]
    assert _winfs.parse_acl(_acl()) == []
    for broken in (b"\x02\x00\x08", _acl(_ace(0, 0, 1, ME))[:-4], _acl(_ace(0, 0, 1, ME))[:8] + b"\x00\x00\x02\x00",
                   bytes([2, 0, 16, 0, 1, 0, 0, 0, 0, 0, 4, 0, 0, 0, 0, 0]),                 # ACE shorter than 8
                   _acl(bytes([0, 0, 16, 0]) + b"\xff\x01\x1f\x00" + bytes([1, 15, 0, 0, 0, 0, 0, 5]))):  # SID overrun
        with pytest.raises(ValueError):
            _winfs.parse_acl(broken)


def test_decision_aces_grant_counts_object_callback_and_unknown_aces():
    trusted = {ME, SY, BA}
    write = _winfs.WRITE_RIGHTS
    assert not _winfs.aces_grant([(0, 0, 0x1F01FF, ME), (0, 3, 0x1F01FF, SY), (0, 0, 0x1200A9, BU)], write,
                                 trusted=trusted)
    assert _winfs.aces_grant(None, write, trusted=trusted)                                   # NULL DACL
    assert _winfs.aces_grant([(5, 0, 0x1F01FF, BU)], write, trusted=trusted)                 # object ACE
    assert _winfs.aces_grant([(9, 0, 0x2, WD)], write, trusted=trusted)                      # callback: condition true
    assert _winfs.aces_grant([(11, 0, 0x10000, AU)], write, trusted=trusted)                 # callback object
    assert _winfs.aces_grant([(1, 0, 0x1F01FF, BU), (0, 0, 0x2, BU)], write, trusted=trusted)  # deny never narrows
    assert not _winfs.aces_grant([(0, 0x0B, 0x1F01FF, BU)], write, trusted=trusted)          # inherit-only: not here
    assert _winfs.aces_grant([(4, 0, None, None)], write, trusted=trusted)                   # not interpreted
    assert _winfs.aces_grant([(21, 0x08, None, None)], write, trusted=trusted)
    assert _winfs.aces_grant([(17, 0, 0x2, ME)], write, trusted=trusted)                     # a type out of place
    assert not _winfs.aces_grant([(0, 0, 0x1200A9, BU), (1, 0, 0x2, BU)], write, trusted=trusted)


def _decision(rights):
    return {key: rights[key] for key in ("owner", "mine", "root", "shared", "replaceable")}


def test_decision_directory_rights_runner_drive_root_and_open_dacls():
    """Codex 4.3.0 W1 r1, point 2: a root-owned ancestor passes only when nobody else may replace or modify an entry
    of it; Authenticated Users' "create folders" on C:\\ is the sticky /tmp and passes while the next entry exists."""
    root = _winfs.parse_acl(RUNNER_C_ROOT)
    rights = _winfs.directory_rights(TI, root, mine={ME, BA})
    assert _decision(rights) == {"owner": TI, "mine": False, "root": True, "shared": True, "replaceable": False}
    assert rights["replacers"] == [] and rights["writers"]          # W4 r1, point 6: who, for the refusal text
    assert _winfs.directory_rights(TI, root, mine={ME}, next_exists=False)["replaceable"]  # AU could create it
    for added in ((0, 0, 0x1F01FF, WD), (0, 3, 0x1F01FF, WD), (0, 0, 0x40, AU), (0, 0, 0x10000, BU),
                  (0, 0, 0x40000, AU), (0, 0, 0x80000, AU), (0, 0, 0x1000_0000, AU), (0, 0, 0x4000_0000, AU),
                  (0, 0, 0x100, AU), (5, 0, 0x1F01FF, WD), (9, 0, 0x40, WD), (11, 0, 0x10000, AU),
                  (4, 0, None, None)):
        assert _winfs.directory_rights(TI, [*root, added], mine={ME})["replaceable"], added
    for owner in (SY, BA, TI):
        assert _decision(_winfs.directory_rights(owner, [(0, 3, 0x1F01FF, SY), (0, 0, 0x4, BU)], mine={ME})) == {
            "owner": owner, "mine": False, "root": True, "shared": True, "replaceable": False}
    other = _winfs.directory_rights("S-1-5-20", [(0, 3, 0x1F01FF, SY)], mine={ME})        # NETWORK SERVICE (D:\)
    assert not other["mine"] and not other["root"]
    mine = _winfs.directory_rights(ME, [(0, 3, 0x1F01FF, ME), (0, 3, 0x1F01FF, "S-1-3-4")], mine={ME})
    assert mine == {"owner": ME, "mine": True, "root": False, "shared": False, "replaceable": False,
                    "writers": [], "replacers": []}
    assert _winfs.directory_rights(ME, [(0, 0, 0x4, AU)], mine={ME})["shared"]             # mine: no sticky
    assert _winfs.directory_rights(BU, [(0, 0, 0x1F01FF, "S-1-3-4")], mine={ME})["shared"]   # OWNER RIGHTS of BU


def test_decision_key_directory_refusal_lets_a_root_ancestor_pass_whoever_this_process_is():
    """Codex 4.3.0 W1 r2, point 1: an ancestor owned by Administrators while this process's TokenOwner is
    Administrators is "mine" AND "root"; with only a create right for others it is "shared" but not "replaceable",
    and must pass as it does when it is not "mine". The directory of the key stays strict (no create exception)."""
    from memory_os_v4.ops.backup import key_directory_refusal

    def guard(mine, root, shared, replaceable):
        return {"owner": "S-1-5-32-544", "mine": mine, "root": root, "shared": shared, "replaceable": replaceable}
    for mine, root, shared, replaceable, passes in (
            (True, True, True, False, True),        # the counter-example of r2
            (False, True, True, False, True), (True, False, False, False, True), (True, True, False, False, True),
            (True, False, True, False, False), (True, True, True, True, False), (False, True, True, True, False),
            (False, False, False, False, False), (False, False, True, True, False)):
        refusal = key_directory_refusal("D", guard(mine, root, shared, replaceable), last=False)
        assert (refusal is None) is passes, (mine, root, shared, replaceable, refusal)
    for mine, root, shared, replaceable, passes in (
            (True, True, True, False, False), (True, False, True, False, False), (False, True, False, False, False),
            (True, False, False, False, True), (True, True, False, False, True)):
        refusal = key_directory_refusal("D", guard(mine, root, shared, replaceable), last=True)
        assert (refusal is None) is passes, ("last", mine, root, shared, replaceable, refusal)
    assert "entries replaceable by others: True" in key_directory_refusal("D", guard(True, True, True, True),
                                                                          last=False)
    assert "writable by others: True" in key_directory_refusal("D", guard(True, False, True, False), last=False)
    assert "neither this user nor" in key_directory_refusal("D", guard(False, False, False, False), last=False)
    assert "not private to this user" in key_directory_refusal("D", guard(True, True, True, False), last=True)
    # From the DACL: Administrators-owned, Authenticated Users may create, this process's owners include BA.
    rights = _winfs.directory_rights(BA, [(0, 3, 0x1F01FF, SY), (0, 3, 0x1F01FF, BA), (0, 0, 0x4, AU)],
                                     mine={ME, BA})
    assert rights == {"owner": BA, "mine": True, "root": True, "shared": True, "replaceable": False,
                      "writers": [AU], "replacers": []}
    assert key_directory_refusal("D", rights, last=False) is None
    assert key_directory_refusal("D", rights, last=True) is not None
    rights = _winfs.directory_rights(BA, [(0, 3, 0x1F01FF, SY), (0, 3, 0x1F01FF, WD)], mine={ME, BA})
    assert rights["mine"] and rights["replaceable"] and key_directory_refusal("D", rights, last=False) is not None


def test_decision_final_path_within_is_exact_and_stops_at_component_boundaries():
    """Codex 4.3.0 W1 r4 (non-blocking 2): the comparison of a handle's final path with the frozen root."""
    within = _winfs.final_path_within
    root = "\\\\?\\C:\\a\\docs"
    assert within(root + "\\x.txt", root, strict=True) and within(root + "\\sub\\x.txt", root, strict=True)
    assert not within(root, root, strict=True) and within(root, root, strict=False)
    assert within(root + "\\", root, strict=False) and not within(root + "\\", root, strict=True)
    for sibling in ("\\\\?\\C:\\a\\docs2\\x.txt", "\\\\?\\C:\\a\\docs2", "\\\\?\\C:\\a\\docs.old\\x", "\\\\?\\C:\\a\\doc"):
        assert not within(sibling, root, strict=True) and not within(sibling, root, strict=False), sibling
    for spelling in ("\\\\?\\C:\\a\\DOCS\\x.txt", "\\\\?\\c:\\a\\docs\\x.txt", "C:\\a\\docs\\x.txt",
                     "\\\\.\\C:\\a\\docs\\x.txt", "\\\\?\\UNC\\srv\\share\\a\\docs\\x.txt"):
        assert not within(spelling, root, strict=True), spelling           # another case or prefix: refused
    unc = "\\\\?\\UNC\\srv\\share\\docs"
    assert within(unc + "\\x", unc, strict=True) and not within("\\\\?\\UNC\\srv\\share\\docs2\\x", unc, strict=True)
    assert not within("\\\\?\\UNC\\srv\\other\\docs\\x", unc, strict=True)
    volume = "\\\\?\\C:\\"
    assert within("\\\\?\\C:\\x.txt", volume, strict=True) and within("\\\\?\\C:\\a\\b", volume, strict=True)
    assert within(volume, volume, strict=False) and not within(volume, volume, strict=True)
    assert not within("\\\\?\\D:\\x.txt", volume, strict=True)
    assert not within("", root, strict=False) and not within(root, "", strict=False)
    # The perimeter (HOME) contains the root; a sibling of HOME with its name as prefix does not.
    home = "\\\\?\\C:\\Users\\me"
    assert within("\\\\?\\C:\\Users\\me\\docs", home, strict=False) and within(home, home, strict=False)
    assert not within("\\\\?\\C:\\Users\\me2\\docs", home, strict=False)


def test_decision_volume_refusal_fat_exfat_refs_and_network_shares():
    """D7 (D11 of 4.2.0): only local NTFS. The decision of ``require_local_ntfs`` on simulated volume readings."""
    assert _winfs.volume_refusal({"filesystem": "NTFS", "remote": False}) is None
    for name in ("FAT", "FAT32", "exFAT", "ReFS", "CDFS", "UDF", "ntfs"):
        assert _winfs.volume_refusal({"filesystem": name, "remote": False}) == name
    assert _winfs.volume_refusal({"filesystem": "", "remote": False}) == "?"
    assert _winfs.volume_refusal({"filesystem": "NTFS", "remote": True}) == "a network share"
    assert _winfs.volume_refusal({"filesystem": "NTFS"}) == "a network share"               # remoteness unknown
    classify = _winfs.classify_volume
    assert classify("NTFS", remote_protocol=False, final_path="\\\\?\\C:\\mos-w1\\x") == {"filesystem": "NTFS",
                                                                                         "remote": False}
    assert classify("NTFS", remote_protocol=True, final_path="\\\\?\\C:\\x")["remote"]       # SMB redirector
    assert classify("NTFS", remote_protocol=False, final_path="\\\\?\\UNC\\srv\\share\\x")["remote"]
    assert classify("NTFS", remote_protocol=False, final_path="\\\\?\\unc\\srv\\share\\x")["remote"]
    assert _winfs.volume_refusal(classify("NTFS", remote_protocol=False, final_path="\\\\?\\UNC\\s\\x")) \
        == "a network share"


def _busy(winerror=32):
    error = PermissionError(13, "The process cannot access the file because it is being used by another process")
    error.winerror = winerror
    return error


def test_decision_replace_retrying_runs_the_last_look_before_every_attempt(tmp_path):
    """Codex 4.3.0 W1 r1, point 3: the Windows loop of ``replace`` (E3, D8) with a simulated rename."""
    events = []

    def rename(source, target):
        events.append("rename")
        if events.count("rename") < 3:
            raise _busy()
    _winfs.replace_retrying("s", tmp_path / "t", before=lambda: events.append("before"), rename=rename,
                            sleep=lambda delay: events.append(delay))
    assert events == ["before", "rename", _winfs.REPLACE_DELAY] * 2 + ["before", "rename"]
    events.clear()
    with pytest.raises(_winfs.FileBusyError) as caught:
        _winfs.replace_retrying("s", tmp_path / "t", before=lambda: events.append("before"),
                                rename=lambda s, t: (events.append("rename"), (_ for _ in ()).throw(_busy(5))),
                                sleep=lambda delay: None)
    assert events == ["before", "rename"] * (_winfs.REPLACE_ATTEMPTS + 1)
    assert caught.value.code == "file_busy" and caught.value.__cause__.winerror == 5
    for error in (_busy(2), FileNotFoundError(2, "missing")):                               # not a sharing refusal
        def refuse(s, t, error=error):
            raise error
        with pytest.raises(type(error)):
            _winfs.replace_retrying("s", tmp_path / "t", before=None, rename=refuse, sleep=pytest.fail)

    def stop():
        raise RuntimeError("target changed")
    with pytest.raises(RuntimeError):
        _winfs.replace_retrying("s", tmp_path / "t", before=stop, rename=pytest.fail, sleep=pytest.fail)


def test_decision_atomic_write_never_replaces_a_target_changed_during_the_busy_wait(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r1, point 3: another process holds the target (simulated ``file_busy``), changes it while
    ``replace`` waits, then lets go: the next attempt looks again, finds the change and replaces nothing."""
    import hashlib

    from memory_os_v4.ops import quickstart

    target = tmp_path / "config.json"
    target.write_bytes(b'{"old": 1}')
    expected = hashlib.sha256(b'{"old": 1}').hexdigest()
    renames = []

    def rename(source, destination):
        renames.append(destination)
        if len(renames) == 1:
            raise _busy()
        os.replace(source, destination)

    def wait(delay):                                   # the holder changes the target during the wait
        target.write_bytes(b'{"theirs": 2}')
    monkeypatch.setattr(quickstart._winfs, "replace", lambda source, destination, *, before=None:
                        _winfs.replace_retrying(source, destination, before=before, rename=rename, sleep=wait))
    with pytest.raises(quickstart.EntryChanged):
        quickstart._atomic_write(target, '{"ours": 3}', expected=expected)
    assert target.read_bytes() == b'{"theirs": 2}' and renames == [target]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]                  # temporary file removed
    renames.clear()                                    # unchanged during the wait: the second attempt replaces
    monkeypatch.setattr(quickstart._winfs, "replace", lambda source, destination, *, before=None:
                        _winfs.replace_retrying(source, destination, before=before, rename=rename,
                                                sleep=lambda delay: None))
    quickstart._atomic_write(target, '{"ours": 3}', expected=hashlib.sha256(b'{"theirs": 2}').hexdigest())
    assert target.read_bytes() == b'{"ours": 3}' and len(renames) == 2


# --------------------------------------------------------------------------------------------------- POSIX branch
def test_decision_d9b_the_windows_lock_byte_is_one_reserved_byte_outside_any_content():
    """D9-B (contract 4.3.0, D9 amended by Romain): ONE named constant, far beyond any reachable file size (an NTFS
    file stays near or below 2**53 bytes), on the model of SQLite's PENDING_BYTE; its OVERLAPPED split; offset plus
    length stays a positive signed 64-bit LARGE_INTEGER."""
    assert _winfs.WINDOWS_LOCK_OFFSET == 1 << 62 and _winfs.WINDOWS_LOCK_LENGTH == 1
    assert _winfs.lock_overlapped_offsets() == (0, 0x4000_0000)
    low, high = _winfs.lock_overlapped_offsets()
    assert (high << 32) | low == _winfs.WINDOWS_LOCK_OFFSET
    assert _winfs.lock_overlapped_offsets(0x1_2345_6789) == (0x2345_6789, 1)
    assert _winfs.WINDOWS_LOCK_OFFSET + _winfs.WINDOWS_LOCK_LENGTH < 1 << 63
    assert _winfs.WINDOWS_LOCK_OFFSET > 1 << 53


_RECORD_LOCKS = frozenset({"locking", "lockf", "F_SETLK", "F_SETLKW", "F_OFD_SETLK", "F_OFD_SETLKW"})
_WIN_LOCK_NAMES = frozenset({"LockFile", "LockFileEx", "UnlockFile", "UnlockFileEx", "_LockFileEx", "_UnlockFileEx",
                             "OVERLAPPED", "_overlapped", "_lock_windows", "_unlock_windows",
                             "lock_overlapped_offsets"})
_OVERLAPPED_FIELDS = frozenset({"Internal", "InternalHigh", "Offset", "OffsetHigh", "Pointer", "hEvent"})
_LOCK_CONSTANTS = ("WINDOWS_LOCK_OFFSET", "WINDOWS_LOCK_LENGTH")
# The one call of each Windows lock function: (binding, Win32 name, enclosing function, expected arguments).
_LOCK_SITES = {
    "_LockFileEx": ("LockFileEx", "_lock_windows",
                    "msvcrt.get_osfhandle(fd), flags, 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)"),
    "_UnlockFileEx": ("UnlockFileEx", "_unlock_windows",
                      "msvcrt.get_osfhandle(fd), 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)"),
}


def _scoped(tree):
    """Every node with the names of its enclosing functions and classes (outermost first) and its parent."""
    out = []
    stack = [(tree, (), None)]
    while stack:
        node, scope, parent = stack.pop()
        out.append((node, scope, parent))
        inner = scope + (node.name,) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
            else scope
        stack.extend((child, inner, node) for child in ast.iter_child_nodes(node))
    return out


def _targets(node):
    """The assignment targets of a statement, unpacked (tuples, lists, starred)."""
    if isinstance(node, ast.Assign):
        pending = list(node.targets)
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.For, ast.AsyncFor)):
        pending = [node.target]
    elif isinstance(node, ast.NamedExpr):
        pending = [node.target]
    elif isinstance(node, ast.Delete):
        pending = list(node.targets)
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        pending = [item.optional_vars for item in node.items if item.optional_vars is not None]
    else:
        return []
    found = []
    while pending:
        target = pending.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            pending.extend(target.elts)
        elif isinstance(target, ast.Starred):
            pending.append(target.value)
        else:
            found.append(target)
    return found


def _args_text(call):
    return ", ".join(ast.unparse(arg) for arg in call.args)


def lock_guard_problems(sources: dict, winfs: str) -> list:
    """Structural guard of the Windows lock byte (D9-B; Codex D9-B r1, non-blocking point, W4-0), on the AST.

    ``sources`` maps a file name to its source; ``winfs`` names the ``_winfs.py`` among them. The list of problems is
    empty only when ALL of these hold:

    - everywhere: no record lock (``locking``, ``lockf``, ``F_SETLK``, ``F_SETLKW``, ``F_OFD_SETLK*``) as a name, an
      attribute or a string; no write of a field of an ``OVERLAPPED`` (``Offset``, ``OffsetHigh``, ``Internal``,
      ``InternalHigh``, ``Pointer``, ``hEvent``) through ANY attribute target (assignment, augmented or annotated
      assignment, unpacking, ``for``/``with`` target, ``del``) nor through ``setattr``/``delattr`` with that constant
      name: e.g. ``overlapped.OffsetHigh = 0`` is rejected wherever it is written; ``WINDOWS_LOCK_OFFSET`` and
      ``WINDOWS_LOCK_LENGTH`` are bound exactly once, at module level of ``_winfs.py`` (``1 << 62`` and ``1``), and
      never rebound as a name or an attribute anywhere (``_winfs.WINDOWS_LOCK_OFFSET = 0`` is rejected);
    - outside ``_winfs.py``: none of the Windows lock names (``LockFile``, ``LockFileEx``, ``UnlockFile``,
      ``UnlockFileEx``, their ``_`` bindings, ``OVERLAPPED``, ``_overlapped``, ``_lock_windows``, ``_unlock_windows``,
      ``lock_overlapped_offsets``) nor ``flock``, as a name, an attribute or a string;
    - in ``_winfs.py``: ``_LockFileEx`` and ``_UnlockFileEx`` are bound once each, by ``_fn(_k32, "<Win32 name>", ...,
      ctypes.POINTER(OVERLAPPED))``, and named exactly once more each: as the function of ONE call, in
      ``_lock_windows`` and ``_unlock_windows`` respectively, whose arguments are exactly
      ``msvcrt.get_osfhandle(fd), flags, 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)`` (lock) and
      ``msvcrt.get_osfhandle(fd), 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped)`` (unlock), no keyword; the
      Win32 names appear as strings only there, as attributes never (no ``kernel32.LockFileEx``); ``flags`` of the
      lock is bound once and includes ``LOCKFILE_FAIL_IMMEDIATELY`` (never blocking); in each of these two functions
      ``overlapped`` is bound once, by ``_overlapped()``, and read only in that ``byref``; ``_overlapped`` is called
      exactly twice, without argument, from these two functions, and named nowhere else; ``OVERLAPPED`` (one class)
      is named only in the two ``POINTER`` of the bindings, in the return annotation of ``_overlapped`` and as the
      function of the ONE construction of the product, ``OVERLAPPED(0, 0, low, high, None)`` in ``_overlapped``,
      where ``low, high`` are bound once, by ``lock_overlapped_offsets(WINDOWS_LOCK_OFFSET)``, the only call of that
      function in the product; ``flock`` is called exactly twice, as ``fcntl.flock`` in ``lock`` and ``unlock``.

    Scope (what an AST cannot see, declared): code built at run time (``eval``, ``exec``, ``compile``, ``importlib``
    of a file outside these sources), an attribute or a Win32 function named by a computed string (``getattr(x,
    name)``, ``kernel32[name]``), a write into the memory of a structure through ``ctypes`` (``memmove``, ``cast``,
    ``from_buffer``, a pointer obtained elsewhere), aliases created by a test (``monkeypatch``), and any module outside
    ``v4/src``. The semantics of the constants is pinned by
    ``test_decision_d9b_the_windows_lock_byte_is_one_reserved_byte_outside_any_content``; the real byte is measured on
    Windows by ``test_windows_locks_are_lockfileex_on_the_reserved_byte``."""
    problems = []
    trees = {name: ast.parse(source, filename=name) for name, source in sources.items()}
    for name, tree in trees.items():
        nodes = _scoped(tree)
        own = name == winfs
        module_binds = []
        for node, scope, parent in nodes:
            where = f"{name}:{getattr(node, 'lineno', '?')}"
            words = ({node.id} if isinstance(node, ast.Name) else {node.attr} if isinstance(node, ast.Attribute)
                     else {node.value} if isinstance(node, ast.Constant) and isinstance(node.value, str) else set())
            if words & _RECORD_LOCKS:
                problems.append(f"{where}: record lock {sorted(words & _RECORD_LOCKS)}")
            if not own and words & (_WIN_LOCK_NAMES | {"flock"}):
                problems.append(f"{where}: Windows lock name outside _winfs.py {sorted(words)}")
            for target in _targets(node):
                if isinstance(target, ast.Attribute) and target.attr in _OVERLAPPED_FIELDS:
                    problems.append(f"{where}: OVERLAPPED field written ({ast.unparse(target)})")
                bound = target.id if isinstance(target, ast.Name) else \
                    target.attr if isinstance(target, ast.Attribute) else None
                if bound in _LOCK_CONSTANTS:
                    first = (own and scope == () and parent is tree and isinstance(target, ast.Name)
                             and isinstance(node, ast.Assign) and len(node.targets) == 1 and bound not in module_binds)
                    if first:
                        module_binds.append(bound)
                    else:
                        problems.append(f"{where}: {bound} rebound ({ast.unparse(target)})")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id in ("setattr", "delattr") and len(node.args) >= 2 \
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value in _OVERLAPPED_FIELDS:
                problems.append(f"{where}: OVERLAPPED field written through {node.func.id}")
        if not own:
            continue
        # ------------------------------------------------------------------------------------------- _winfs.py
        module_constants = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                            for target in node.targets if isinstance(target, ast.Name) and target.id in _LOCK_CONSTANTS}
        if {k: ast.unparse(v) for k, v in module_constants.items()} != {"WINDOWS_LOCK_OFFSET": "1 << 62",
                                                                       "WINDOWS_LOCK_LENGTH": "1"}:
            problems.append(f"{name}: the lock constants are not bound once at module level as 1 << 62 and 1")
        classes = [node for node, _, _ in nodes if isinstance(node, ast.ClassDef) and node.name == "OVERLAPPED"]
        functions = {}
        for node, scope, _ in nodes:
            if isinstance(node, ast.FunctionDef):
                functions.setdefault(node.name, []).append(node)
        if len(classes) != 1:
            problems.append(f"{name}: {len(classes)} OVERLAPPED classes, expected 1")
        for function in ("_overlapped", "_lock_windows", "_unlock_windows", "lock", "unlock"):
            if len(functions.get(function, [])) != 1:
                problems.append(f"{name}: {len(functions.get(function, []))} definitions of {function}, expected 1")
        seen = {key: [] for key in ("bind", "call", "overlapped_call", "construct", "offsets_call", "flock")}
        for node, scope, parent in nodes:
            where = f"{name}:{getattr(node, 'lineno', '?')}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and node.value in {"LockFile", "LockFileEx", "UnlockFile", "UnlockFileEx"}:
                binding = next((b for b, (win32, _, _) in _LOCK_SITES.items() if win32 == node.value), None)
                if not (binding and isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
                        and parent.func.id == "_fn" and len(parent.args) > 1 and parent.args[1] is node):
                    problems.append(f"{where}: Win32 lock name {node.value!r} outside its _fn binding")
            elif isinstance(node, ast.Attribute) and node.attr in _WIN_LOCK_NAMES:
                problems.append(f"{where}: Windows lock name as an attribute ({ast.unparse(node)})")
            elif isinstance(node, ast.Attribute) and node.attr == "flock":
                if not (isinstance(parent, ast.Call) and parent.func is node and ast.unparse(node) == "fcntl.flock"
                        and scope in (("lock",), ("unlock",))):
                    problems.append(f"{where}: flock outside fcntl.flock(...) in lock/unlock")
                else:
                    seen["flock"].append(scope[-1])
            if isinstance(node, ast.Name) and node.id in _LOCK_SITES:
                win32, function, expected = _LOCK_SITES[node.id]
                if isinstance(node.ctx, ast.Store):
                    value = parent.value if isinstance(parent, ast.Assign) and len(parent.targets) == 1 else None
                    if not (isinstance(value, ast.Call) and ast.unparse(value.func) == "_fn" and len(value.args) > 2
                            and ast.unparse(value.args[0]) == "_k32" and isinstance(value.args[1], ast.Constant)
                            and value.args[1].value == win32 and not value.keywords
                            and ast.unparse(value.args[-1]) == "ctypes.POINTER(OVERLAPPED)"):
                        problems.append(f"{where}: {node.id} bound otherwise than by _fn(_k32, {win32!r}, ...)")
                    seen["bind"].append(node.id)
                elif isinstance(parent, ast.Call) and parent.func is node and scope[-1:] == (function,):
                    if _args_text(parent) != expected or parent.keywords:
                        problems.append(f"{where}: {node.id}({_args_text(parent)}), expected {node.id}({expected})")
                    seen["call"].append(node.id)
                else:
                    problems.append(f"{where}: {node.id} named outside its one call in {function}")
            if isinstance(node, ast.Name) and node.id == "_overlapped":
                if isinstance(parent, ast.Call) and parent.func is node and not parent.args and not parent.keywords \
                        and scope[-1:] in (("_lock_windows",), ("_unlock_windows",)):
                    seen["overlapped_call"].append(scope[-1])
                else:
                    problems.append(f"{where}: _overlapped named outside a call without argument in "
                                    "_lock_windows/_unlock_windows")
            if isinstance(node, ast.Name) and node.id == "OVERLAPPED":
                pointer = (isinstance(parent, ast.Call) and ast.unparse(parent.func) == "ctypes.POINTER"
                           and parent.args == [node] and scope == ())
                annotation = isinstance(parent, ast.FunctionDef) and parent.name == "_overlapped" \
                    and parent.returns is node
                construct = isinstance(parent, ast.Call) and parent.func is node and scope[-1:] == ("_overlapped",)
                if construct:
                    seen["construct"].append(_args_text(parent))
                    if _args_text(parent) != "0, 0, low, high, None" or parent.keywords:
                        problems.append(f"{where}: OVERLAPPED({_args_text(parent)}), expected "
                                        "OVERLAPPED(0, 0, low, high, None)")
                elif not (pointer or annotation):
                    problems.append(f"{where}: OVERLAPPED named outside the two POINTER bindings, the annotation and "
                                    "the one construction")
            if isinstance(node, ast.Name) and node.id == "lock_overlapped_offsets" and isinstance(node.ctx, ast.Load):
                if isinstance(parent, ast.Call) and parent.func is node and scope[-1:] == ("_overlapped",) \
                        and _args_text(parent) == "WINDOWS_LOCK_OFFSET" and not parent.keywords:
                    seen["offsets_call"].append(scope[-1])
                else:
                    problems.append(f"{where}: lock_overlapped_offsets used otherwise than "
                                    "lock_overlapped_offsets(WINDOWS_LOCK_OFFSET) in _overlapped")
        if sorted(seen["bind"]) != ["_LockFileEx", "_UnlockFileEx"]:
            problems.append(f"{name}: bindings {sorted(seen['bind'])}, expected one of each")
        if sorted(seen["call"]) != ["_LockFileEx", "_UnlockFileEx"]:
            problems.append(f"{name}: calls {sorted(seen['call'])}, expected one of each")
        if sorted(seen["overlapped_call"]) != ["_lock_windows", "_unlock_windows"]:
            problems.append(f"{name}: _overlapped() called from {sorted(seen['overlapped_call'])}")
        if len(seen["construct"]) != 1:
            problems.append(f"{name}: {len(seen['construct'])} OVERLAPPED constructions, expected 1")
        if seen["offsets_call"] != ["_overlapped"]:
            problems.append(f"{name}: lock_overlapped_offsets called {len(seen['offsets_call'])} times, expected 1")
        if sorted(seen["flock"]) != ["lock", "unlock"]:
            problems.append(f"{name}: fcntl.flock called in {sorted(seen['flock'])}, expected lock and unlock")
        for function, local, value in (("_lock_windows", "overlapped", "_overlapped()"),
                                       ("_unlock_windows", "overlapped", "_overlapped()"),
                                       ("_lock_windows", "flags", None),
                                       ("_overlapped", "low", "lock_overlapped_offsets(WINDOWS_LOCK_OFFSET)"),
                                       ("_overlapped", "high", "lock_overlapped_offsets(WINDOWS_LOCK_OFFSET)")):
            for definition in functions.get(function, [])[:1]:
                stores = [(node, parent) for node, _, parent in _scoped(definition) if isinstance(node, ast.Name)
                          and node.id == local and isinstance(node.ctx, (ast.Store, ast.Del))]
                loads = [(node, parent) for node, _, parent in _scoped(definition) if isinstance(node, ast.Name)
                         and node.id == local and isinstance(node.ctx, ast.Load)]
                assigned = [parent for _, parent in stores if isinstance(parent, ast.Assign)]
                assigned += [owner for node, parent in stores if isinstance(parent, ast.Tuple)
                             for owner, _, _ in _scoped(definition)
                             if isinstance(owner, ast.Assign) and parent in owner.targets]
                if len(stores) != 1 or len(assigned) != 1:
                    problems.append(f"{name}: {local} bound {len(stores)} times in {function}, expected once")
                    continue
                if value is not None and ast.unparse(assigned[0].value) != value:
                    problems.append(f"{name}: {local} = {ast.unparse(assigned[0].value)} in {function}, "
                                    f"expected {value}")
                if local == "flags" and "LOCKFILE_FAIL_IMMEDIATELY" not in {
                        n.id for n in ast.walk(assigned[0].value) if isinstance(n, ast.Name)}:
                    problems.append(f"{name}: the lock flags of {function} miss LOCKFILE_FAIL_IMMEDIATELY")
                if local == "overlapped":
                    uses = [parent for _, parent in loads]
                    if len(uses) != 1 or not (isinstance(uses[0], ast.Call)
                                              and ast.unparse(uses[0].func) == "ctypes.byref"):
                        problems.append(f"{name}: overlapped read {len(uses)} times in {function}, expected only "
                                        "in ctypes.byref(overlapped)")
    return problems


def test_guard_d9b_every_lock_of_the_product_goes_through_the_one_reserved_byte():
    """D9-B, structural (Codex D9-B r1, non-blocking point, W4-0): ``lock_guard_problems`` on the AST of every file of
    the product finds nothing. Its docstring states exactly what the guard requires and what it cannot see."""
    winfs = SRC / "memory_os_v4" / "_winfs.py"
    sources = {str(path): path.read_text(encoding="utf-8") for path in _product_files()}
    assert str(winfs) in sources
    assert lock_guard_problems(sources, str(winfs)) == []


def test_guard_d9b_rejects_synthetic_counterexamples():
    """W4-0: the guard REJECTS each synthetic source below (the real ``_winfs.py`` with one edit, or one more file of
    the product), and names the cause. Among them, the counterexample of Codex D9-B r1: ``overlapped.OffsetHigh = 0``
    after the ``OVERLAPPED`` is built, in ``_lock_windows``, which the substring counts of D9-B did not see."""
    winfs = SRC / "memory_os_v4" / "_winfs.py"
    real = winfs.read_text(encoding="utf-8")
    other = str(SRC / "memory_os_v4" / "synthetic_other.py")
    lock_line = "        overlapped = _overlapped()\n        if not _LockFileEx("
    unlock_line = "        overlapped = _overlapped()\n        _check(_UnlockFileEx("
    construct = "        return OVERLAPPED(0, 0, low, high, None)\n"
    assert real.count(lock_line) == real.count(unlock_line) == real.count(construct) == 1

    def edit(old, new):
        assert real.count(old) == 1, old
        return {str(winfs): real.replace(old, new)}

    cases = {
        "OffsetHigh after the construction (Codex D9-B r1)": (
            edit(lock_line, "        overlapped = _overlapped()\n        overlapped.OffsetHigh = 0\n"
                            "        if not _LockFileEx("), "OVERLAPPED field written (overlapped.OffsetHigh)"),
        "Offset augmented in the unlock": (
            edit(unlock_line, "        overlapped = _overlapped()\n        overlapped.Offset += 1\n"
                              "        _check(_UnlockFileEx("), "OVERLAPPED field written (overlapped.Offset)"),
        "field through setattr": (
            edit(lock_line, "        overlapped = _overlapped()\n        setattr(overlapped, 'OffsetHigh', 0)\n"
                            "        if not _LockFileEx("), "OVERLAPPED field written through setattr"),
        "field in a tuple unpacking": (
            edit(construct, "        made = OVERLAPPED(0, 0, low, high, None)\n        made.Offset, x = 0, 0\n"
                            "        return made\n"), "OVERLAPPED field written (made.Offset)"),
        "second construction": (
            edit(unlock_line, "        overlapped = OVERLAPPED(0, 0, 0, 0, None)\n        _check(_UnlockFileEx("),
            "OVERLAPPED named outside"),
        "construction with other offsets": (
            edit(construct, "        return OVERLAPPED(0, 0, 0, 0, None)\n"), "expected OVERLAPPED(0, 0, low, high"),
        "construction by keywords": (
            edit(construct, "        return OVERLAPPED(Offset=low, OffsetHigh=high)\n"),
            "expected OVERLAPPED(0, 0, low, high"),
        "other offset source": (
            edit("lock_overlapped_offsets(WINDOWS_LOCK_OFFSET)  #", "lock_overlapped_offsets(0)  #"),
            "lock_overlapped_offsets used otherwise"),
        "longer range": (
            edit("flags, 0, WINDOWS_LOCK_LENGTH, 0, ctypes.byref(overlapped))",
                 "flags, 0, 2, 0, ctypes.byref(overlapped))"), "expected _LockFileEx("),
        "blocking lock": (
            edit("flags = LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else LOCKFILE_EXCLUSIVE_LOCK)",
                 "flags = 0 if shared else LOCKFILE_EXCLUSIVE_LOCK"), "miss LOCKFILE_FAIL_IMMEDIATELY"),
        "alias of the binding": (
            edit("    def _overlapped() -> OVERLAPPED:", "    lock_any = _LockFileEx\n\n"
                                                         "    def _overlapped() -> OVERLAPPED:"),
            "_LockFileEx named outside its one call"),
        "raw kernel32 call": (
            edit(unlock_line, "        overlapped = _overlapped()\n        _k32.LockFileEx(0, 0, 0, 9, 0, None)\n"
                              "        _check(_UnlockFileEx("), "Windows lock name as an attribute"),
        "rebound constant in _winfs": (
            edit("WINDOWS_LOCK_LENGTH = 1\n", "WINDOWS_LOCK_LENGTH = 1\nWINDOWS_LOCK_OFFSET = 0\n"),
            "WINDOWS_LOCK_OFFSET rebound"),
        "rebound constant elsewhere": (
            {str(winfs): real, other: "from memory_os_v4 import _winfs\n_winfs.WINDOWS_LOCK_OFFSET = 0\n"},
            "WINDOWS_LOCK_OFFSET rebound"),
        "lock name elsewhere": (
            {str(winfs): real, other: "import ctypes\nctypes.windll.kernel32.LockFileEx(0, 2, 0, 1, 0, None)\n"},
            "Windows lock name outside _winfs.py"),
        "record lock elsewhere": (
            {str(winfs): real, other: "import msvcrt\nmsvcrt.locking(0, 1, 1)\n"}, "record lock"),
    }
    for label, (sources, cause) in cases.items():
        problems = lock_guard_problems(sources, str(winfs))
        assert any(cause in problem for problem in problems), (label, problems)


@posix
def test_posix_open_is_os_open_with_the_same_arguments(monkeypatch, tmp_path):
    calls = []
    real = os.open
    monkeypatch.setattr(os, "open", lambda *a: calls.append(a) or real(*a))
    target = tmp_path / "f"
    fd = _winfs.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    os.close(fd)
    assert calls == [(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)]
    assert _winfs.O_NOFOLLOW == os.O_NOFOLLOW and _winfs.O_NONBLOCK == os.O_NONBLOCK
    assert _winfs.O_BINARY == 0 and _winfs.O_NOINHERIT == 0


@posix
def test_posix_nofollow_refuses_a_symlink_with_eloop(tmp_path):
    (tmp_path / "real").write_bytes(b"x")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(OSError) as caught:
        _winfs.open(tmp_path / "link", os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    assert caught.value.errno == errno.ELOOP


@posix
def test_posix_private_owned_and_shared_are_the_mode_and_uid_rules(tmp_path, monkeypatch):
    path = tmp_path / "secret"
    path.write_bytes(KEY)
    os.chmod(path, 0o600)
    info = os.stat(path)
    assert _winfs.is_private(info, mode=0o600) and not _winfs.is_private(info, mode=0o700)
    assert _winfs.is_owned(info) and _winfs.is_owned(info, effective=False)
    assert not _winfs.writable_by_others(info)
    assert _winfs.owner_fields(info) == {"mode": 0o600, "uid": os.getuid()}
    assert _winfs.owner_fields_private({"mode": 0o600, "uid": os.getuid()}, mode=0o600)
    assert _winfs.describe_owner({"mode": 0o644}) == "0o644"
    os.chmod(path, 0o620)
    assert _winfs.writable_by_others(os.stat(path)) and not _winfs.is_private(os.stat(path), mode=0o600)
    monkeypatch.setattr(os, "geteuid", lambda: info.st_uid + 1)
    assert not _winfs.is_private(info, mode=0o600) and not _winfs.is_owned(info)
    assert _winfs.is_owned(info, effective=False)                     # getuid() is untouched
    monkeypatch.setattr(os, "getuid", lambda: info.st_uid + 1)
    assert not _winfs.is_private(info, mode=0o600, effective=False)


@posix
def test_posix_directories_files_and_locks(tmp_path):
    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    assert stat.S_IMODE(os.stat(private).st_mode) == 0o700
    with pytest.raises(FileExistsError):
        _winfs.mkdir_private(private)
    deep = tmp_path / "a" / "b" / "c"
    _winfs.makedirs_private(deep)
    _winfs.makedirs_private(deep)                                     # exist_ok
    assert stat.S_IMODE(os.stat(deep).st_mode) == 0o700
    _winfs.sync_dir(deep)
    _winfs.sync_dir(deep, nofollow=True)
    (tmp_path / "dirlink").symlink_to(deep)
    with pytest.raises(OSError):
        _winfs.sync_dir(tmp_path / "dirlink", nofollow=True)
    lock = tmp_path / "x.lock"
    first = _winfs.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    second = _winfs.open(lock, os.O_RDONLY)
    try:
        _winfs.lock(first)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second)
        _winfs.unlock(first)
        _winfs.lock(second, shared=True)
        _winfs.lock(first, shared=True)
    finally:
        os.close(first)
        os.close(second)
    fd, name = _winfs.mkstemp(dir=tmp_path, prefix=".x.")
    os.close(fd)
    assert Path(name).parent == tmp_path and Path(name).name.startswith(".x.")
    (tmp_path / "src").write_bytes(b"new")
    _winfs.replace(tmp_path / "src", tmp_path / "x.lock")
    assert (tmp_path / "x.lock").read_bytes() == b"new"
    assert _winfs.free_bytes(tmp_path) > 0
    with pytest.raises(OSError):
        _winfs.current_sid()


@posix
def test_posix_secret_round_trip_is_byte_exact(tmp_path):
    from memory_os_v4.ops.auth import read_secret_file, write_secret_file

    write_secret_file(tmp_path / "keys" / "k", KEY)
    assert (tmp_path / "keys" / "k").stat().st_size == 32
    assert read_secret_file(tmp_path / "keys" / "k", max_bytes=32, exact=32) == KEY


@posix
def test_posix_replace_is_the_last_look_then_os_replace(tmp_path, monkeypatch):
    events = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda s, t: events.append("replace") or real(s, t))
    (tmp_path / "s").write_bytes(b"new")
    _winfs.replace(tmp_path / "s", tmp_path / "t", before=lambda: events.append("before"))
    assert events == ["before", "replace"] and (tmp_path / "t").read_bytes() == b"new"

    def stop():
        raise RuntimeError("changed")
    (tmp_path / "s").write_bytes(b"newer")
    with pytest.raises(RuntimeError):
        _winfs.replace(tmp_path / "s", tmp_path / "t", before=stop)
    assert (tmp_path / "t").read_bytes() == b"new" and events == ["before", "replace"]


@posix
def test_posix_tree_is_rglob_and_is_reparse_is_s_islnk(tmp_path):
    (tmp_path / "d" / "e").mkdir(parents=True)
    (tmp_path / "d" / "f").write_bytes(b"x")
    (tmp_path / "link").symlink_to(tmp_path / "d")
    assert list(_winfs.tree(tmp_path)) == list(tmp_path.rglob("*"))
    assert sorted(_winfs.tree(tmp_path)) == sorted(tmp_path.rglob("*"))
    assert tmp_path / "link" in list(_winfs.tree(tmp_path)) and tmp_path / "link" / "f" not in list(
        _winfs.tree(tmp_path))
    assert _winfs.is_reparse(os.lstat(tmp_path / "link")) and not _winfs.is_reparse(os.lstat(tmp_path / "d"))
    with pytest.raises(OSError):
        _winfs.directory_guard(path=tmp_path)
    for windows_only in (lambda: _winfs.confined_root(tmp_path), lambda: _winfs.read_confined(tmp_path, "/"),
                         lambda: _winfs.final_path(0), lambda: _winfs.directory_final_path(tmp_path)):
        with pytest.raises(OSError):
            windows_only()


@posix
def test_posix_build_descriptor_and_ingest_walks_are_the_pathlib_calls(tmp_path):
    """Codex 4.3.0 W1 r2, points 2 and 3: on POSIX the walks of ``build_descriptor`` and of ``memory_ingest`` are the
    very calls made before 4.3.0 (``rglob``, ``is_symlink``)."""
    from memory_os_v4 import build_descriptor, server

    (tmp_path / "d" / "e").mkdir(parents=True)
    (tmp_path / "d" / "f.txt").write_text("x")
    (tmp_path / "link").symlink_to(tmp_path / "d")
    (tmp_path / "flink.txt").symlink_to(tmp_path / "d" / "f.txt")
    assert list(build_descriptor._entries(tmp_path)) == list(tmp_path.rglob("*"))
    for path in (tmp_path / "link", tmp_path / "flink.txt", tmp_path / "d", tmp_path / "missing"):
        assert build_descriptor._is_link(path) is path.is_symlink(), path
    assert server._ingest_files(tmp_path) == sorted(p for p in tmp_path.rglob("*") if p.is_file())
    assert tmp_path / "flink.txt" in server._ingest_files(tmp_path)          # POSIX unchanged: a file link is read


# ------------------------------------------------------------------------------------------------- Windows branch
def _win_child(code: str, *args: str) -> subprocess.Popen:
    """A child process that runs ``code``, prints READY, then waits for a line on stdin before exiting."""
    return subprocess.Popen([sys.executable, "-I", "-c", code, *args], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)


def _ready(child: subprocess.Popen) -> None:
    assert child.stdout.readline().strip() == "READY"


def _release(child: subprocess.Popen) -> None:
    child.stdin.write("\n")
    child.stdin.flush()
    assert child.wait(timeout=30) == 0


@windows
def test_windows_volume_is_local_ntfs(tmp_path):
    """D11: the runner's temporary directory must be on local NTFS, otherwise nothing private can be created."""
    fd = _winfs.open(tmp_path / "probe", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        import msvcrt

        volume = _winfs.volume_of(msvcrt.get_osfhandle(fd))
    finally:
        os.close(fd)
    print("volume", tmp_path.anchor, volume)
    assert volume == {"filesystem": "NTFS", "remote": False}


@windows
def test_windows_e2_secret_key_round_trip_is_byte_exact(tmp_path):
    """E2 (W0: 32 bytes became 40 on disk and read back as 1): binary on write and on read."""
    from memory_os_v4.ops.auth import read_secret_file, write_secret_file

    path = tmp_path / "keys" / "backup.key"
    write_secret_file(path, KEY)
    assert os.path.getsize(path) == 32
    assert read_secret_file(path, max_bytes=32, exact=32) == KEY
    with path.open("rb") as raw:
        assert raw.read() == KEY


@windows
def test_windows_e2_descriptors_are_binary_and_not_inherited(tmp_path):
    fd = _winfs.open(tmp_path / "b", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        assert os.get_inheritable(fd) is False
        assert os.write(fd, b"\n\x1a\r\n") == 4
        os.lseek(fd, 0, os.SEEK_SET)
        assert os.read(fd, 16) == b"\n\x1a\r\n"
    finally:
        os.close(fd)
    assert os.path.getsize(tmp_path / "b") == 4
    fd = _winfs.open(tmp_path / "b", os.O_WRONLY | os.O_APPEND)
    try:
        os.write(fd, b"\n")
    finally:
        os.close(fd)
    assert (tmp_path / "b").read_bytes() == b"\n\x1a\r\n\n"


@windows
def test_windows_e2_encrypted_archive_round_trip_is_byte_exact(tmp_path):
    """E2 (W0: a 64 KiB archive read back as 26 bytes): the SQLite archive written and read by the product."""
    from memory_os_v4.ops import sqlite_archive
    from memory_os_v4.ops.sqlite_limits import Limits

    database = tmp_path / "store.sqlite3"
    database.write_bytes(ARCHIVE)
    limits, key = Limits(64 * 1024**2), os.urandom(32)
    archive = tmp_path / "out.mosb"
    sqlite_archive.build(database, {"format": "w1"}, archive, key, limits, lambda: None)
    with archive.open("rb") as raw:
        assert raw.read(5) == sqlite_archive.MAGIC
    target = tmp_path / "unpacked"
    with sqlite_archive.unpacked(archive, key, limits, lambda: None, tmp_path) as clear:
        sqlite_archive.extract(clear, target, limits, lambda: None)
    assert (target / "store.sqlite3").read_bytes() == ARCHIVE
    from memory_os_v4.ops.backup import _publish

    published = _publish(tmp_path / "published", "blob.bin", ARCHIVE)
    assert published.read_bytes() == ARCHIVE and os.path.getsize(published) == len(ARCHIVE)


@windows
def test_windows_private_file_acl_is_set_at_creation(tmp_path):
    """D7/D13, Q1: protected DACL, one ACE (full access, current user, no inheritance), owner = current user, read
    through the SAME descriptor right after CreateFileW: no inherited window."""
    sid = _winfs.current_sid()
    fd = _winfs.open(tmp_path / "secret", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    try:
        security = _winfs.security_of(fd=fd)
        info = os.fstat(fd)
        assert _winfs.is_private(info, mode=0o600, fd=fd)
        assert _winfs.owner_fields(info, fd=fd) == {"acl": "private", "owner": sid}
    finally:
        os.close(fd)
    print("sid", sid, "owner sids", sorted(_winfs.owner_sids()), "security", security)
    assert security == {"owner": sid, "protected": True, "aces": [(0, 0, 0x1F01FF, sid)]}
    assert "S-1-5-18" not in str(security)                            # no SYSTEM (D13 of 4.2.0)
    assert _winfs.is_private(os.stat(tmp_path / "secret"), mode=0o600, path=tmp_path / "secret")


@windows
def test_windows_private_directory_acl_and_refusals(tmp_path):
    sid = _winfs.current_sid()
    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    assert _winfs.security_of(path=private) == {"owner": sid, "protected": True, "aces": [(0, 3, 0x1F01FF, sid)]}
    assert _winfs.is_private(os.stat(private), mode=0o700, path=private)
    with pytest.raises(FileExistsError):
        _winfs.mkdir_private(private)
    _winfs.makedirs_private(tmp_path / "a" / "b")
    assert _winfs.is_private(os.stat(tmp_path / "a" / "b"), mode=0o700, path=tmp_path / "a" / "b")
    # A file created by ordinary means inherits: not private, even inside a private directory.
    inherited = private / "inherited"
    inherited.write_bytes(b"x")
    security = _winfs.security_of(path=inherited)
    assert security["protected"] is False and not _winfs.is_private(os.stat(inherited), mode=0o600, path=inherited)
    assert _winfs.is_owned(os.stat(inherited), path=inherited)
    outside = tmp_path / "plain"
    outside.write_bytes(b"x")
    assert not _winfs.is_private(os.stat(outside), mode=0o600, path=outside)
    with pytest.raises(ValueError):
        _winfs.open(tmp_path / "open-to-all", os.O_WRONLY | os.O_CREAT, 0o644)
    fd, name = _winfs.mkstemp(dir=private, prefix=".tmp.")
    try:
        assert _winfs.is_private(os.fstat(fd), mode=0o600, fd=fd)
    finally:
        os.close(fd)


@windows
def test_windows_mkdir_0o700_owner_rights_ace_is_not_another_user(tmp_path):
    """Run 46404879336: CPython 3.11.18 creates ``os.mkdir(path, 0o700)`` with a protected DACL that holds an OWNER
    RIGHTS (S-1-3-4) ACE (CVE-2024-4030); pytest's ``pytest-of-<user>`` and every temporary file below it inherit it.
    OWNER RIGHTS grants its rights to the object's owner: for an object owned by this user it is not another user."""
    directory = tmp_path / "m700"
    os.mkdir(directory, 0o700)
    inside = directory / "x.json"
    inside.write_text("{}")
    print("mkdir 0o700", _winfs.security_of(path=directory), _winfs.security_of(path=inside))
    for path in (directory, inside):
        info = os.stat(path)
        assert _winfs.is_owned(info, path=path), path
        assert not _winfs.writable_by_others(info, path=path), path


@windows
def test_windows_a_write_ace_for_users_is_writable_by_others(tmp_path):
    """The positive case, never exercised before: an ACE granting a write right to BUILTIN\\Users counts."""
    target = tmp_path / "shared.txt"
    target.write_text("x")
    subprocess.run(["icacls", str(target), "/grant", "*S-1-5-32-545:(W)"], check=True, capture_output=True)
    assert _winfs.writable_by_others(os.stat(target), path=target)


@windows
def test_windows_ordinary_file_in_a_private_directory_is_owned_and_not_shared(tmp_path):
    """Run 46399016363 (suite B, TEMP under a profile-like DACL): every registry written by ``Path.write_text`` was
    refused (``projects.py:107``). An ordinary file of this process, under a private directory, is owned by this
    user (owner = TokenUser or TokenOwner) and writable by nobody else, read through a path AND a descriptor."""
    from memory_os_v4.projects import ProjectRegistry

    private = tmp_path / "private"
    _winfs.mkdir_private(private)
    registry = private / "projects.json"
    registry.write_text(json.dumps({"schema_version": 1, "projects": [{"id": "prj_w1", "aliases": ["w1"],
                        "contexts": [{"id": "main", "root": str(tmp_path / "work")}]}]}))
    info = os.stat(registry)
    facts = {"owner_sids": sorted(_winfs.owner_sids()), "current": _winfs.current_sid()}
    try:
        facts["by_path"] = _winfs.security_of(path=registry)
    except OSError as exc:
        facts["by_path"] = repr(exc)
    fd = _winfs.open(registry, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    try:
        try:
            facts["by_fd"] = _winfs.security_of(fd=fd)
        except OSError as exc:
            facts["by_fd"] = repr(exc)
        import msvcrt

        facts["volume"] = _winfs.volume_of(msvcrt.get_osfhandle(fd))
        facts["fd"] = {"owned": _winfs.is_owned(info, fd=fd), "shared": _winfs.writable_by_others(info, fd=fd),
                       "fields": _winfs.owner_fields(info, fd=fd)}
    finally:
        os.close(fd)
    facts["path"] = {"owned": _winfs.is_owned(info, path=registry),
                     "shared": _winfs.writable_by_others(info, path=registry),
                     "fields": _winfs.owner_fields(info, path=registry)}
    print("ordinary file", facts)
    assert facts["fd"]["owned"] and facts["path"]["owned"], facts
    assert not facts["fd"]["shared"] and not facts["path"]["shared"], facts
    assert facts["fd"]["fields"]["acl"] == "other" and facts["fd"]["fields"]["owner"] in facts["owner_sids"], facts
    assert ProjectRegistry.load(str(registry)).resolve("w1") == "prj_w1"


@windows
def test_windows_identity_by_descriptor(tmp_path):
    import ctypes
    import msvcrt

    fd = _winfs.open(tmp_path / "id", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        info = os.fstat(fd)
        raw = _winfs.BY_HANDLE_FILE_INFORMATION()
        assert _winfs._GetFileInformationByHandle(msvcrt.get_osfhandle(fd), ctypes.byref(raw))
        assert info.st_ino == (raw.nFileIndexHigh << 32) | raw.nFileIndexLow and info.st_ino != 0
        assert info.st_dev == raw.dwVolumeSerialNumber and info.st_nlink == raw.nNumberOfLinks == 1
        os.link(tmp_path / "id", tmp_path / "id2")
        assert os.fstat(fd).st_nlink == 2
        assert (os.lstat(tmp_path / "id").st_dev, os.lstat(tmp_path / "id").st_ino) == (info.st_dev, info.st_ino)
    finally:
        os.close(fd)


@windows
def test_windows_nofollow_refuses_a_symbolic_link(tmp_path):
    target = tmp_path / "real"
    target.write_bytes(b"x")
    link = tmp_path / "link"
    try:
        os.symlink(target, link)
    except OSError as exc:
        pytest.skip(f"declared: no symbolic link on this runner ({exc.winerror})")
    with pytest.raises(OSError) as caught:
        _winfs.open(link, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    assert caught.value.errno == errno.ELOOP
    fd = _winfs.open(link, os.O_RDONLY)                               # without O_NOFOLLOW: followed, as POSIX
    os.close(fd)
    assert _winfs.is_reparse(os.lstat(link))
    assert not _winfs.is_private(os.lstat(link), mode=0o600, path=link)


@windows
def test_windows_reparse_point_junction_is_refused(tmp_path):
    import _winapi

    real = tmp_path / "real-dir"
    _winfs.mkdir_private(real)
    junction = tmp_path / "junction"
    try:
        _winapi.CreateJunction(str(real), str(junction))
    except OSError as exc:
        pytest.skip(f"declared: no junction on this runner ({exc.winerror})")
    info = os.lstat(junction)
    assert _winfs.is_reparse(info)
    assert not _winfs.is_private(info, mode=0o700, path=junction)
    with pytest.raises(OSError):
        _winfs.security_of(path=junction)
    from memory_os_v4.ops import request_journal

    with pytest.raises(ValueError):
        request_journal._parent(junction)


@windows
def test_windows_backup_key_path_walk(tmp_path):
    """The Windows walk of the backup key's directories (``backup._check_key_directories_windows``) under the
    profile-like root of the workflow (C:\\mos-w1): created when every ancestor is owned by this user or by a system
    principal; a junction on the path is refused. The rule is never relaxed for the runner's D:\\ (NETWORK SERVICE)."""
    import _winapi
    from memory_os_v4.ops import backup
    from memory_os_v4.ops.auth import SecretFileError

    chain = [Path(tmp_path.anchor), *reversed(tmp_path.parents[:-1]), tmp_path]
    print("key path walk", [(str(p), _winfs.security_of(path=p)["owner"]) for p in chain])
    key = tmp_path / "keys" / "backup.key"
    assert len(backup.new_backup_key(key)) == 16
    assert os.path.getsize(key) == 32 and _winfs.is_private(os.stat(key), mode=0o600, path=key)
    assert _winfs.is_private(os.stat(key.parent), mode=0o700, path=key.parent)
    real = tmp_path / "real"
    _winfs.mkdir_private(real)
    _winapi.CreateJunction(str(real), str(tmp_path / "junction"))
    assert _winfs.is_link(tmp_path / "junction") and not (tmp_path / "junction").is_symlink()
    assert not _winfs.is_link(real) and not _winfs.is_link(tmp_path / "missing")
    with pytest.raises(SecretFileError, match="junction"):
        backup.new_backup_key(tmp_path / "junction" / "k" / "backup.key")


@windows
def test_windows_client_backup_is_a_private_copy(tmp_path):
    from memory_os_v4.ops import quickstart

    source = tmp_path / "config.json"
    source.write_bytes(b'{"a": 1}\r\n\x1a')
    journal = tmp_path / "journal"
    _winfs.mkdir_private(journal)
    digest = quickstart.backup_client_file(source, journal / "config.json.bak")
    copy = journal / "config.json.bak"
    assert copy.read_bytes() == source.read_bytes() and len(digest) == 64
    assert _winfs.is_private(os.stat(copy), mode=0o600, path=copy)
    assert os.stat(copy).st_mtime_ns == os.stat(source).st_mtime_ns
    with pytest.raises(FileExistsError):
        quickstart.backup_client_file(source, copy)


@windows
def test_windows_only_disk_files_are_opened():
    with pytest.raises(OSError) as caught:
        _winfs.open("NUL", os.O_RDONLY | _winfs.O_NONBLOCK)
    print("NUL refused with", caught.value)
    assert caught.value.errno in (errno.ENXIO, errno.EACCES)          # not a disk file, or no READ_CONTROL on it


@windows
def test_windows_e3_replace_of_a_held_target_is_file_busy(tmp_path):
    """E3/D8: another process holds the target open: 10 more attempts at 50 ms, then file_busy with the path; the
    source and the target are left as they were (never delete-then-rename)."""
    target, source = tmp_path / "target", tmp_path / "source"
    target.write_bytes(b"old")
    source.write_bytes(b"new")
    child = _win_child("import sys; f = open(sys.argv[1], 'rb'); print('READY', flush=True); sys.stdin.readline()",
                       str(target))
    try:
        _ready(child)
        started = time.monotonic()
        with pytest.raises(_winfs.FileBusyError) as caught:
            _winfs.replace(source, target)
        elapsed = time.monotonic() - started
    finally:
        _release(child)
    assert caught.value.code == "file_busy" and str(target) in str(caught.value)
    assert caught.value.errno == errno.EBUSY and caught.value.__cause__.winerror in (5, 32)
    assert elapsed >= _winfs.REPLACE_ATTEMPTS * _winfs.REPLACE_DELAY * 0.9, elapsed
    assert target.read_bytes() == b"old" and source.read_bytes() == b"new"
    _winfs.replace(source, target)                                    # released: replaced
    assert target.read_bytes() == b"new" and not source.exists()


@windows
def test_windows_e3_replace_succeeds_when_the_holder_lets_go_during_the_retries(tmp_path):
    target, source = tmp_path / "target", tmp_path / "source"
    target.write_bytes(b"old")
    source.write_bytes(b"new")
    held = open(target, "rb")                                         # noqa: SIM115 - closed by the timer
    timer = threading.Timer(0.12, held.close)
    timer.start()
    try:
        _winfs.replace(source, target)
    finally:
        timer.join()
        held.close()
    assert target.read_bytes() == b"new"


@windows
def test_windows_locks_are_lockfileex_on_the_reserved_byte(tmp_path):
    """D9-B: ``_winfs.lock``/``unlock`` are ``LockFileEx``/``UnlockFileEx`` on ``WINDOWS_LOCK_OFFSET``, never blocking:
    exclusive against exclusive and shared, shared with shared, in this process (two handles) and across processes."""
    lock = tmp_path / "w.lock"
    first = _winfs.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    second = _winfs.open(lock, os.O_RDONLY)
    try:
        _winfs.lock(first)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second)
        with pytest.raises(BlockingIOError):
            _winfs.lock(second, shared=True)
        _winfs.unlock(first)
        _winfs.lock(first, shared=True)
        _winfs.lock(second, shared=True)
        with pytest.raises(BlockingIOError):
            _winfs.lock(first)                                       # exclusive refused while shared is held
    finally:
        os.close(first)
        os.close(second)
    code = ("import os, sys; sys.path.insert(0, sys.argv[2]); from memory_os_v4 import _winfs; "
            "fd = _winfs.open(sys.argv[1], os.O_RDONLY); _winfs.lock(fd); print('READY', flush=True); "
            "sys.stdin.readline()")
    child = subprocess.Popen([sys.executable, "-c", code, str(lock), str(SRC)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    try:
        _ready(child)
        fd = _winfs.open(lock, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                _winfs.lock(fd)
        finally:
            os.close(fd)
    finally:
        _release(child)
    fd = _winfs.open(lock, os.O_RDONLY)                               # the child exited: its lock is gone
    try:
        _winfs.lock(fd)
    finally:
        os.close(fd)


def _raw_lock(fd, offset, *, exclusive=True):
    """``LockFileEx`` on ONE byte at ``offset`` of ``fd``, never blocking: 0 when obtained, else the Windows error."""
    import ctypes
    import msvcrt

    low, high = _winfs.lock_overlapped_offsets(offset)
    overlapped = _winfs.OVERLAPPED(0, 0, low, high, None)
    flags = _winfs.LOCKFILE_FAIL_IMMEDIATELY | (_winfs.LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0)
    if _winfs._LockFileEx(msvcrt.get_osfhandle(fd), flags, 0, 1, 0, ctypes.byref(overlapped)):
        return 0
    return ctypes.get_last_error()


def _raw_unlock(fd, offset):
    import ctypes
    import msvcrt

    low, high = _winfs.lock_overlapped_offsets(offset)
    overlapped = _winfs.OVERLAPPED(0, 0, low, high, None)
    return 0 if _winfs._UnlockFileEx(msvcrt.get_osfhandle(fd), 0, 1, 0, ctypes.byref(overlapped)) else \
        ctypes.get_last_error()


@windows
def test_windows_d9b_the_reserved_byte_lies_outside_the_content_of_an_empty_or_a_small_file(tmp_path):
    """D9-B, measured: ``LockFileEx``/``UnlockFileEx`` at ``Offset``/``OffsetHigh`` = ``WINDOWS_LOCK_OFFSET`` (2**62)
    on an empty and on a small file. While ``_winfs.lock`` holds it, another handle reads AND writes the whole content
    and locks byte 0 itself (byte 0 is no longer the lock), but cannot lock the reserved byte; the size of the file is
    unchanged (a lock beyond the end of file creates nothing); once unlocked, the reserved byte is free again. Another
    PROCESS holding the lock does not prevent this process from reading the content either."""
    measured = {}
    for name, content in (("empty", b""), ("small", bytes(range(256)) * 16 + b"\r\n\x1a\x00")):
        path = tmp_path / (name + ".lock")
        path.write_bytes(content)
        first = _winfs.open(path, os.O_RDWR)
        second = _winfs.open(path, os.O_RDWR)
        try:
            _winfs.lock(first)
            with open(path, "rb") as reader:
                read = reader.read()
            os.lseek(second, 0, os.SEEK_SET)
            rewritten = os.write(second, content) if content else 0
            byte0 = _raw_lock(second, 0)
            byte0_unlocked = _raw_unlock(second, 0) if byte0 == 0 else None
            reserved_exclusive = _raw_lock(second, _winfs.WINDOWS_LOCK_OFFSET)
            reserved_shared = _raw_lock(second, _winfs.WINDOWS_LOCK_OFFSET, exclusive=False)
            size_held = os.fstat(second).st_size
            _winfs.unlock(first)
            reserved_after = _raw_lock(second, _winfs.WINDOWS_LOCK_OFFSET)
            reserved_after_unlocked = _raw_unlock(second, _winfs.WINDOWS_LOCK_OFFSET) if reserved_after == 0 else None
        finally:
            os.close(first)
            os.close(second)
        measured[name] = {"bytes": len(content), "read_equal": read == content, "rewritten": rewritten,
                          "byte0_lock": byte0, "byte0_unlock": byte0_unlocked,
                          "reserved_exclusive_while_held": reserved_exclusive,
                          "reserved_shared_while_held": reserved_shared, "size_while_held": size_held,
                          "reserved_after_unlock": reserved_after, "reserved_unlock": reserved_after_unlocked,
                          "size_after": path.stat().st_size}
        assert read == content and rewritten == len(content)
        assert (byte0, byte0_unlocked) == (0, 0)                              # byte 0 is no longer the lock
        assert reserved_exclusive == reserved_shared == _winfs.ERROR_LOCK_VIOLATION
        assert size_held == len(content) and path.stat().st_size == len(content)
        assert (reserved_after, reserved_after_unlocked) == (0, 0)
        assert path.read_bytes() == content
    code = ("import os, sys; sys.path.insert(0, sys.argv[2]); from memory_os_v4 import _winfs; "
            "fd = _winfs.open(sys.argv[1], os.O_RDONLY); _winfs.lock(fd); print('READY', flush=True); "
            "sys.stdin.readline()")
    path = tmp_path / "small.lock"
    child = subprocess.Popen([sys.executable, "-c", code, str(path), str(SRC)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    try:
        _ready(child)
        read_across = path.read_bytes()
        fd = _winfs.open(path, os.O_RDONLY)
        try:
            refused = _raw_lock(fd, _winfs.WINDOWS_LOCK_OFFSET)
        finally:
            os.close(fd)
    finally:
        _release(child)
    measured["across_processes"] = {"read_equal": read_across == path.read_bytes(), "reserved_lock": refused}
    print("W1-MEASURE " + json.dumps({"measure": "d9b_reserved_byte", "offset": _winfs.WINDOWS_LOCK_OFFSET,
                                      "overlapped": _winfs.lock_overlapped_offsets(), **measured}, sort_keys=True),
          flush=True)
    assert read_across == bytes(range(256)) * 16 + b"\r\n\x1a\x00"
    assert refused == _winfs.ERROR_LOCK_VIOLATION


@windows
def test_windows_free_bytes_and_sync_dir(tmp_path):
    from memory_os_v4.ops import storage

    assert _winfs.free_bytes(tmp_path) > 0 and storage.statvfs_free_bytes(tmp_path) > 0
    assert _winfs.sync_dir(tmp_path) is None and _winfs.sync_dir(tmp_path / "missing") is None   # no effect, D23


@windows
def test_windows_relay_journal_is_importable_and_private(tmp_path):
    """W0: the relay could not be imported (``import fcntl``); its journal now runs on Windows."""
    from memory_os_v4.ops import relay  # noqa: F401 - the import itself is the proof
    from memory_os_v4.ops import request_journal

    directory = tmp_path / "relay"
    journal = request_journal.RelayJournal(directory, "http://127.0.0.1:1/mcp/", "w1")
    try:
        record = {"request_id": "r1", "scope": "s", "operation": "op", "raw_args_sha256": "0" * 64,
                  "store_instance_id": "i"}
        journal.append(record, "prepared")
        journal.append({**record, "result_sha256": "1" * 64}, "completed")
        status = journal.status()
        assert status["active_journals"] == 0 and status["errors"] == [] and status["unresolved_count"] == 0
        assert _winfs.is_private(os.stat(directory), mode=0o700, path=directory)
        other = request_journal.scan(directory)                       # the live journal is busy: not adopted
        assert other["active_journals"] == 1 and other["entries"] == []
    finally:
        journal.close()
    assert len(request_journal.scan(directory)["entries"]) == 1


@windows
def test_windows_token_and_secret_checks(tmp_path):
    from memory_os_v4.http_security import load_http_token
    from memory_os_v4.ops import auth

    token = tmp_path / "cfg" / "token"
    assert auth.create_token(token) is True and auth.create_token(token) is False
    assert len(load_http_token(token)) >= 43 and auth.read_token(token)
    plain = tmp_path / "plain-token"
    plain.write_bytes(b"A" * 43)                                     # inherited ACL: refused like a 0644 file
    with pytest.raises(auth.SecretFileError):
        auth.read_token(plain)
    with pytest.raises(ValueError):
        load_http_token(plain)


@windows
def test_windows_p4_plain_file_read_no_longer_raises(tmp_path):
    """E8 (W0: ``check_no_extra_packages`` raised AttributeError at ``qualified_runtime.py:143``, ``O_NOFOLLOW``)."""
    from memory_os_v4.ops import qualified_runtime
    import memory_os_constraints

    plain = tmp_path / "plain.txt"
    plain.write_bytes(b"line\r\n\x1a tail")
    assert qualified_runtime._read_plain_file(plain) == b"line\r\n\x1a tail"
    assert memory_os_constraints._read_plain_regular_file(plain) == b"line\r\n\x1a tail"


# Codex 4.3.0 W1 r1: ACLs set on purpose, in a CHILD process (SeRestorePrivilege, needed to give a directory to
# SYSTEM, is never enabled in the test process itself: with it, backup semantics would bypass access checks there).
_SET_SECURITY = r"""
import ctypes, sys
from ctypes import wintypes
adv = ctypes.WinDLL("advapi32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]
class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]
class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]
k32.GetCurrentProcess.restype = wintypes.HANDLE
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.LocalFree.argtypes = [ctypes.c_void_p]
adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(LUID)]
adv.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES),
                                      wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                                                     ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
adv.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
path, sddl, info = sys.argv[1], sys.argv[2], int(sys.argv[3])
if info & 1:
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x28, ctypes.byref(token)):
        print("token", ctypes.get_last_error()); sys.exit(3)
    luid = LUID()
    if not adv.LookupPrivilegeValueW(None, "SeRestorePrivilege", ctypes.byref(luid)):
        print("lookup", ctypes.get_last_error()); sys.exit(3)
    wanted = TOKEN_PRIVILEGES(1, (LUID_AND_ATTRIBUTES * 1)(LUID_AND_ATTRIBUTES(luid, 2)))
    ok = adv.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
    code = ctypes.get_last_error()
    k32.CloseHandle(token)
    if not ok or code == 1300:
        print("privilege", code); sys.exit(3)
descriptor = ctypes.c_void_p()
if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
    print("sddl", ctypes.get_last_error()); sys.exit(4)
try:
    if not adv.SetFileSecurityW(path, info, descriptor):
        print("set", ctypes.get_last_error()); sys.exit(5)
finally:
    k32.LocalFree(descriptor)
print("OK")
"""


def _set_security(path, sddl: str, *, owner=False) -> None:
    """``SetFileSecurityW`` of ``sddl`` (DACL, and the owner when asked) on ``path``, from a child process."""
    done = subprocess.run([sys.executable, "-I", "-c", _SET_SECURITY, str(path), sddl, str(5 if owner else 4)],
                          capture_output=True, text=True, timeout=60)
    print("set security", path, sddl, done.returncode, done.stdout.strip(), done.stderr[-500:])
    assert done.returncode == 0 and done.stdout.strip() == "OK", (done.stdout, done.stderr[-2000:])


@windows
def test_windows_object_and_callback_aces_count_as_writable_by_others(tmp_path):
    """Codex 4.3.0 W1 r1, point 1: an object ACE (``OA``) and a conditional callback ACE (``XA``) that grant a write
    to another principal are read with their SID and mask, and make the file shared and not private, by path and by
    descriptor."""
    me = _winfs.current_sid()
    for name, ace, kind, sid in (
            ("object", "(OA;;FA;bf967aba-0de6-11d0-a285-00aa003049e2;;BU)", 5, "S-1-5-32-545"),
            ("callback", "(XA;;FA;;;WD;(Member_of {SID(BA)}))", 9, "S-1-1-0"),
            ("callback-write", "(XA;;0x2;;;BU;(Member_of {SID(BU)}))", 9, "S-1-5-32-545")):
        target = tmp_path / name
        fd = _winfs.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        assert _winfs.is_private(os.stat(target), mode=0o600, path=target)
        _set_security(target, f"D:P(A;;FA;;;{me}){ace}")
        security = _winfs.security_of(path=target)
        print(name, security)
        assert [a for a in security["aces"] if a[0] == kind and a[3] == sid], security
        info = os.stat(target)
        assert _winfs.writable_by_others(info, path=target), name
        assert not _winfs.is_private(info, mode=0o600, path=target), name
        fd = _winfs.open(target, os.O_RDONLY | _winfs.O_NOFOLLOW)
        try:
            assert _winfs.writable_by_others(os.fstat(fd), fd=fd)
            assert _winfs.owner_fields(os.fstat(fd), fd=fd)["acl"] == "other"
        finally:
            os.close(fd)
    deny = tmp_path / "deny-first"                      # a deny ACE before the allow one never narrows the answer
    deny.write_bytes(b"x")
    _set_security(deny, f"D:P(D;;FA;;;BG)(A;;FA;;;{me})(A;;FA;;;BG)")             # BG: Guests
    assert _winfs.writable_by_others(os.stat(deny), path=deny)


@windows
def test_windows_backup_key_ancestor_owned_by_system_is_judged_by_its_dacl(tmp_path):
    """Codex 4.3.0 W1 r1, point 2: an ancestor owned by SYSTEM passes when it only lets others CREATE entries (the
    sticky /tmp, as Authenticated Users on C:\\) and is refused when its DACL lets anyone else replace or modify an
    entry (Everyone full control, delete-child, write-DAC, a conditional ACE).

    Codex r2, point 1: the same with an ancestor owned by Administrators. On the runner (elevated administrator) the
    TokenOwner is Administrators, so that ancestor is both "mine" and "root" (and "shared" by the create right): the
    root rule still lets it pass, and the Everyone case is still refused."""
    from memory_os_v4.ops import backup
    from memory_os_v4.ops.auth import SecretFileError

    me = _winfs.current_sid()
    owners = sorted(_winfs.owner_sids())
    print("owner sids", owners)
    assert "S-1-5-32-544" in owners                     # the runner is an elevated administrator (TokenOwner BA)

    def base(owner):
        return f"O:{owner}D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{me})"
    # SDDL: LC = 0x4 (FILE_ADD_SUBDIRECTORY on a directory), 0x40 = FILE_DELETE_CHILD, WD = WRITE_DAC as a right.
    cases = {"sticky": ("SY", "(A;;LC;;;AU)", True), "everyone": ("SY", "(A;OICI;FA;;;WD)", False),
             "delete-child": ("SY", "(A;;0x40;;;AU)", False), "write-dac": ("SY", "(A;;WD;;;BU)", False),
             "conditional": ("SY", "(XA;;FA;;;WD;(Member_of {SID(BA)}))", False),
             "ba-sticky": ("BA", "(A;;LC;;;AU)", True), "ba-add-file": ("BA", "(A;;0x2;;;AU)", True),
             "ba-everyone": ("BA", "(A;OICI;FA;;;WD)", False), "ba-delete-child": ("BA", "(A;;0x40;;;AU)", False)}
    sids = {"SY": "S-1-5-18", "BA": "S-1-5-32-544"}
    for name, (owner, extra, accepted) in cases.items():
        ancestor = tmp_path / name
        _winfs.mkdir_private(ancestor)
        _winfs.mkdir_private(ancestor / "inner")
        _set_security(ancestor, base(owner) + extra, owner=True)
        guard = _winfs.directory_guard(path=ancestor)
        print(name, guard, _winfs.security_of(path=ancestor))
        assert guard["owner"] == sids[owner] and guard["root"], name
        assert guard["mine"] is (owner == "BA"), name     # Administrators-owned: "mine" for this elevated process
        assert guard["shared"] and guard["replaceable"] is (not accepted), name
        key = ancestor / "inner" / "keys" / "backup.key"
        if accepted:
            assert len(backup.new_backup_key(key)) == 16 and _winfs.is_private(os.stat(key), mode=0o600, path=key)
        else:
            with pytest.raises(SecretFileError, match="may be changed by another user"):
                backup.new_backup_key(key)
            assert not key.parent.exists()


@windows
def test_windows_atomic_write_rechecks_the_target_held_by_another_handle(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r1, point 3, for real: a handle holds the target (sharing violation on os.replace); the target
    is changed through it during the retries, then released: the change is kept, nothing replaced."""
    import hashlib

    from memory_os_v4.ops import quickstart

    target = tmp_path / "config.json"
    target.write_bytes(b'{"old": 1}')
    looks = []
    real = quickstart._verify_target
    monkeypatch.setattr(quickstart, "_verify_target", lambda *a: looks.append(1) or real(*a))
    held = open(target, "r+b")                                        # noqa: SIM115 - closed by the timer

    def change():
        held.seek(0)
        held.write(b'{"theirs": 2}')
        held.truncate()
        held.flush()
    timers = [threading.Timer(0.15, change), threading.Timer(0.3, held.close)]
    for timer in timers:
        timer.start()
    try:
        with pytest.raises(quickstart.EntryChanged):
            quickstart._atomic_write(target, '{"ours": 3}', expected=hashlib.sha256(b'{"old": 1}').hexdigest())
    finally:
        for timer in timers:
            timer.join()
        held.close()
    print("last looks", len(looks))
    assert len(looks) >= 2 and target.read_bytes() == b'{"theirs": 2}'
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


@windows
def test_windows_o_trunc_never_destroys_before_the_check(tmp_path):
    """Codex 4.3.0 W1 r1, point 4: ``O_TRUNC`` opens without destroying, checks the handle, then empties that very
    object. A link or a junction refused by ``O_NOFOLLOW`` keeps every byte of its target."""
    import _winapi

    data = b"keep \x1a\r\n bytes"
    plain = tmp_path / "plain"
    plain.write_bytes(data)
    for flags in (os.O_WRONLY | os.O_TRUNC, os.O_RDWR | os.O_TRUNC | _winfs.O_NOFOLLOW,
                  os.O_WRONLY | os.O_CREAT | os.O_TRUNC, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _winfs.O_NOFOLLOW):
        plain.write_bytes(data)
        fd = _winfs.open(plain, flags, 0o600)
        try:
            assert os.fstat(fd).st_size == 0 and os.write(fd, b"z") == 1
        finally:
            os.close(fd)
        assert plain.read_bytes() == b"z", flags
    assert not _winfs.is_private(os.stat(plain), mode=0o600, path=plain)   # existing: its DACL is not touched
    fresh = tmp_path / "fresh"
    fd = _winfs.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _winfs.O_NOFOLLOW, 0o600)
    try:
        assert _winfs.is_private(os.fstat(fd), mode=0o600, fd=fd)
    finally:
        os.close(fd)
    with pytest.raises(OSError) as caught:
        _winfs.open(plain, os.O_RDONLY | os.O_TRUNC)
    assert caught.value.errno == errno.EINVAL
    real = tmp_path / "real"
    real.write_bytes(data)
    link = tmp_path / "link"
    os.symlink(real, link)
    for flags in (os.O_WRONLY | os.O_TRUNC | _winfs.O_NOFOLLOW, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _winfs.O_NOFOLLOW,
                  os.O_RDWR | os.O_CREAT | os.O_TRUNC | _winfs.O_NOFOLLOW):
        with pytest.raises(OSError) as caught:
            _winfs.open(link, flags, 0o600)
        assert caught.value.errno == errno.ELOOP, flags
        assert real.read_bytes() == data and _winfs.is_reparse(os.lstat(link))
    directory = tmp_path / "directory"
    _winfs.mkdir_private(directory)
    (directory / "inside").write_bytes(data)
    junction = tmp_path / "junction"
    _winapi.CreateJunction(str(directory), str(junction))
    for flags in (os.O_WRONLY | os.O_TRUNC | _winfs.O_NOFOLLOW, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _winfs.O_NOFOLLOW,
                  os.O_WRONLY | os.O_TRUNC, os.O_WRONLY | os.O_CREAT | os.O_TRUNC):
        with pytest.raises(OSError):
            _winfs.open(junction, flags, 0o600)
        assert (directory / "inside").read_bytes() == data and _winfs.is_reparse(os.lstat(junction))
    fd = _winfs.open(link, os.O_WRONLY | os.O_TRUNC)                   # without O_NOFOLLOW: followed, as POSIX
    os.close(fd)
    assert real.read_bytes() == b""


@windows
def test_windows_junctions_are_never_entered_by_backup_and_quickstart(tmp_path):
    """Codex 4.3.0 W1 r1, point 5: ``snapshot``, ``verify_manifest``, ``_sqlite_store_entries``, the migration
    snapshot and ``target_identity`` see a junction as a link, list it and never enter it (a loop included)."""
    import _winapi

    from memory_os_v4 import sqlite_migrate
    from memory_os_v4.ops import backup, quickstart

    outside = tmp_path / "outside"
    _winfs.mkdir_private(outside)
    (outside / "secret.txt").write_bytes(b"not for the archive")
    (outside / "x.sqlite3").write_bytes(b"")
    store = tmp_path / "store"
    _winfs.mkdir_private(store)
    (store / "items.jsonl").write_bytes(b"")
    _winapi.CreateJunction(str(outside), str(store / "j"))
    _winapi.CreateJunction(str(store), str(store / "loop"))           # a junction to its own directory
    try:
        listed = sorted(_winfs.tree(store))
        assert listed == [store / "items.jsonl", store / "j", store / "loop"], listed
        with pytest.raises(backup.BackupError, match="link or special file refused in store: j"):
            backup.snapshot(store)
        assert backup._sqlite_store_entries(store) == []
        with pytest.raises(ValueError, match="Linked snapshot entry refused"):
            sqlite_migrate._files(store)
        (store / "MANIFEST.json").write_bytes(json.dumps({"files": {"items.jsonl": {"bytes": 0, "sha256": "0" * 64}},
                                                          "items": 0}).encode())
        _manifest, problems = backup.verify_manifest(store)
        print("verify_manifest", problems)
        assert "special:j" in problems and "special:loop" in problems
        assert not [p for p in problems if "secret" in p or "x.sqlite3" in p or p.startswith(("extra:j/", "extra:loop/"))]
        identity = quickstart.target_identity(store / "j", count_entries=True)
        assert identity["kind"] == "link" and identity["acl"] is None and "entries" not in identity
        assert quickstart.target_identity(outside, count_entries=True)["entries"] == 2
    finally:                                            # the junctions only (RemoveDirectoryW), never their targets
        for junction in (store / "loop", store / "j"):
            os.rmdir(junction)


@windows
def test_windows_mkdir_private_checks_the_created_directory_by_handle(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r1, point 6 (D7): after CreateDirectoryW the directory is read by handle; a DACL that is not
    the private one, or a volume that is not local NTFS, is refused, and the handle is closed on every path."""
    opened, closed = [], []
    real_meta, real_close = _winfs._meta_handle, _winfs._CloseHandle
    monkeypatch.setattr(_winfs, "_meta_handle", lambda path: opened.append(real_meta(path)) or opened[-1])
    monkeypatch.setattr(_winfs, "_CloseHandle", lambda handle: closed.append(handle) or real_close(handle))
    _winfs.mkdir_private(tmp_path / "nominal")
    assert opened and all(handle in closed for handle in opened)
    real_sddl = _winfs._sddl
    monkeypatch.setattr(_winfs, "_sddl", lambda sid, directory: real_sddl(sid, directory) + "(A;OICI;FA;;;BU)")
    opened.clear()
    closed.clear()
    with pytest.raises(PermissionError, match="private DACL was not applied"):
        _winfs.mkdir_private(tmp_path / "shared")
    assert opened and all(handle in closed for handle in opened) and (tmp_path / "shared").is_dir()
    monkeypatch.setattr(_winfs, "_sddl", real_sddl)
    readings = []
    real_volume = _winfs.volume_of

    def volume(handle):                                 # the parent is NTFS, the created directory is not
        readings.append(real_volume(handle))
        return readings[-1] if len(readings) == 1 else {"filesystem": "exFAT", "remote": False}
    monkeypatch.setattr(_winfs, "volume_of", volume)
    opened.clear()
    closed.clear()
    with pytest.raises(_winfs.UnsupportedVolumeError, match="exFAT"):
        _winfs.mkdir_private(tmp_path / "exfat")
    assert opened and all(handle in closed for handle in opened) and len(readings) == 2


@windows
def test_windows_non_ntfs_or_network_volumes_are_refused_before_creation(tmp_path, monkeypatch):
    """D7 (D11 of 4.2.0), the counter-proofs on simulated volume readings: FAT, FAT32, exFAT, ReFS and a network
    share are refused for a private file and a private directory, and nothing is created."""
    for volume in ({"filesystem": "FAT32", "remote": False}, {"filesystem": "FAT", "remote": False},
                   {"filesystem": "exFAT", "remote": False}, {"filesystem": "ReFS", "remote": False},
                   {"filesystem": "NTFS", "remote": True}):
        monkeypatch.setattr(_winfs, "volume_of", lambda handle, volume=volume: dict(volume))
        name = volume["filesystem"] + ("-remote" if volume["remote"] else "")
        with pytest.raises(_winfs.UnsupportedVolumeError) as caught:
            _winfs.open(tmp_path / f"{name}.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        assert caught.value.code == "unsupported_volume"
        with pytest.raises(_winfs.UnsupportedVolumeError):
            _winfs.mkdir_private(tmp_path / f"{name}.dir")
        assert not (tmp_path / f"{name}.key").exists() and not (tmp_path / f"{name}.dir").exists()
        print(name, caught.value)


def _descriptor_tree(root: Path, version: str) -> Path:
    """A minimal installed payload with its build descriptor (as ``test_ready_audit_408`` builds one)."""
    import hashlib

    from memory_os_v4.build_descriptor import NAME

    package = root / "memory_os_v4"
    package.mkdir(parents=True)
    payload = package / "fixture.py"
    payload.write_text("synthetic = 1\n")
    files = {"memory_os_v4/fixture.py": hashlib.sha256(payload.read_bytes()).hexdigest()}
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    (package / NAME).write_text(json.dumps({"schema_version": 1, "version": version, "source_commit": "a" * 40,
                                            "source_inventory_sha256": "b" * 64, "files": files,
                                            "payload_sha256": hashlib.sha256(canonical).hexdigest()}))
    return package


@windows
def test_windows_build_descriptor_never_enters_a_junction(tmp_path):
    """Codex 4.3.0 W1 r2, point 2: the payload check lists a junction (to the outside, or a loop) and refuses it
    without entering it; the legacy leftover check sees a junction as a link. Nominal payload: verified."""
    import _winapi

    from memory_os_v4 import build_descriptor

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.py").write_text("evil = 1\n")
    root = tmp_path / "site"
    package = _descriptor_tree(root, "9.9.9")
    assert build_descriptor.verify(root, "9.9.9")["ok"], build_descriptor.verify(root, "9.9.9")
    junctions = [package / "j", package / "loop", root / "memory_os_ai"]
    _winapi.CreateJunction(str(outside), str(package / "j"))
    _winapi.CreateJunction(str(package), str(package / "loop"))          # a cycle
    try:
        entries = sorted(build_descriptor._entries(package))
        print("entries", entries)
        assert package / "j" in entries and package / "loop" in entries
        assert not [p for p in entries if p.parent in (package / "j", package / "loop")]
        assert build_descriptor._is_link(package / "j") and not (package / "j").is_symlink()
        assert not build_descriptor._is_link(package) and not build_descriptor._is_link(package / "missing")
        result = build_descriptor.verify(root, "9.9.9")
        print("verify", result)
        assert result["ok"] is False and result["error"] == "symlinked payload"
        stamp = build_descriptor._stamp(root)
        assert not [name for name, _ in stamp if "evil" in name or "loop\\" in name or "j\\" in name]
        _winapi.CreateJunction(str(outside), str(root / "memory_os_ai"))  # a legacy leftover that is a junction
        assert build_descriptor._importable_legacy(root / "memory_os_ai")
    finally:
        for junction in junctions:
            if os.path.lexists(junction):
                os.rmdir(junction)
    legacy = root / "memory_os_ai"
    (legacy / "__pycache__").mkdir(parents=True)
    _winapi.CreateJunction(str(outside), str(legacy / "__pycache__" / "j"))
    try:
        assert build_descriptor._importable_legacy(legacy)               # a junction inside it: a link, refused
    finally:
        os.rmdir(legacy / "__pycache__" / "j")
    assert not build_descriptor._importable_legacy(legacy)               # empty leftover: tolerated, as before
    assert (outside / "evil.py").read_text() == "evil = 1\n"


def _spy_reads(monkeypatch) -> list:
    """Windows: the final path of every open file read through ``os.read`` (the confined reads read from their own
    handle with it), and every path read by ``Path.read_bytes``/``read_text`` (the unconfined way)."""
    import pathlib

    seen = []
    real_read = os.read

    def read(fd, size):
        try:
            seen.append(_winfs.final_path(fd))
        except (OSError, ValueError):
            pass                                        # a pipe, a console: no final path
        return real_read(fd, size)
    monkeypatch.setattr(os, "read", read)
    for name in ("read_bytes", "read_text"):
        real = getattr(pathlib.Path, name)
        monkeypatch.setattr(pathlib.Path, name, lambda self, *a, real=real, **k: seen.append(str(self)) or
                            real(self, *a, **k))
    return seen


def _ingest(tmp_path, monkeypatch, home: Path, path: Path):
    """``memory_ingest`` of ``path`` by the real handler, with a lexical engine of its own and HOME = ``home``."""
    from memory_os_v4 import server
    from memory_os_v4.config import Config
    from memory_os_v4.memory import MemoryV4

    monkeypatch.setattr(server.Path, "home", classmethod(lambda cls: home))
    data = tmp_path / f"data-{len(list(tmp_path.glob('data-*')))}"
    engine = MemoryV4(config=Config(data_dir=str(data), retrieval_profile="lexical", store_backend="sqlite_s1",
                                    use_dense=False))
    try:
        monkeypatch.setattr(server, "get_engine", lambda: engine)
        monkeypatch.setattr(server, "_engine", engine)
        result = server.local_call("memory_ingest", {"path": str(path), "project": "p1"})
        refs = sorted(item.doc_ref for item in engine.store.all(include_deleted=False) if item.kind == "doc")
    finally:
        engine.close()
    print("ingest", result, refs)
    return result, refs


@windows
def test_windows_ingest_never_reads_through_a_reparse_point(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r2, point 3: below the validated root, a junction to the outside and a file link to the
    outside are neither entered nor read nor ingested."""
    import _winapi

    from memory_os_v4 import server

    home = tmp_path / "home"
    docs = home / "docs"
    docs.mkdir(parents=True)
    (docs / "a.txt").write_text("Inside alpha document for the ingest walk.", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("Outside secret never to be ingested.", encoding="utf-8")
    (outside / "secret2.txt").write_text("Outside second secret never to be ingested.", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(docs / "j"))
    os.symlink(outside / "secret2.txt", docs / "s.txt")
    try:
        assert server._ingest_files(docs) == [docs / "a.txt"]
        real_outside = _winfs.directory_final_path(outside)
        seen = _spy_reads(monkeypatch)
        result, refs = _ingest(tmp_path, monkeypatch, home, docs)
        assert result.get("documents") == 1 and refs == [str(docs / "a.txt")], (result, refs)
        assert not [p for p in seen if p.startswith(real_outside) or p.startswith(str(outside))], seen
        assert [p for p in seen if p.endswith("\\a.txt")], seen                  # the spy does see the reads
    finally:
        os.rmdir(docs / "j")


@windows
def test_windows_ingest_refuses_a_file_replaced_by_a_link_after_the_inventory(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r3, point B2 (a): ``b.txt`` is replaced by a link to the outside between the inventory and its
    read (just before it): the confined read refuses it explicitly, the target is neither read nor ingested, and
    ``a.txt`` is ingested."""
    home = tmp_path / "home"
    docs = home / "docs"
    docs.mkdir(parents=True)
    (docs / "a.txt").write_text("Inside alpha document for the ingest walk.", encoding="utf-8")
    (docs / "b.txt").write_text("Inside beta document, replaced before its read.", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("Outside secret never to be ingested.", encoding="utf-8")
    real_read = _winfs.read_confined
    swapped = []

    def read_confined(path, root, **kwargs):
        if Path(path).name == "b.txt" and not swapped:   # after the inventory, just before the read of b.txt
            os.remove(docs / "b.txt")
            os.symlink(outside / "secret.txt", docs / "b.txt")
            swapped.append(path)
        return real_read(path, root, **kwargs)
    monkeypatch.setattr(_winfs, "read_confined", read_confined)
    real_outside = _winfs.directory_final_path(outside)
    seen = _spy_reads(monkeypatch)
    result, refs = _ingest(tmp_path, monkeypatch, home, docs)
    assert swapped and _winfs.is_link(docs / "b.txt")
    assert result.get("documents") == 1 and refs == [str(docs / "a.txt")], (result, refs)
    assert [m for m in result["skipped"] if "b.txt: refused, not read" in m], result
    assert not [p for p in seen if p.startswith(real_outside)], seen
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "Outside secret never to be ingested."


@windows
def test_windows_ingest_refuses_a_directory_replaced_by_a_junction_after_the_inventory(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r3, point B2 (b): the directory holding ``b.txt`` is replaced by a junction to the outside
    (where a ``b.txt`` exists) between the inventory and the read: the handle's final path leaves the ingest root, the
    read is refused explicitly, nothing outside is read or ingested, and ``a.txt`` is ingested."""
    home = tmp_path / "home"
    docs = home / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.txt").write_text("Inside alpha document for the ingest walk.", encoding="utf-8")
    (docs / "sub" / "b.txt").write_text("Inside beta document, its directory replaced.", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "b.txt").write_text("Outside secret never to be ingested.", encoding="utf-8")
    real_read = _winfs.read_confined
    swapped = []

    def read_confined(path, root, **kwargs):
        if Path(path).name == "b.txt" and not swapped:
            swapped.append(_swap_directory(docs / "sub", outside))
        return real_read(path, root, **kwargs)
    monkeypatch.setattr(_winfs, "read_confined", read_confined)
    real_outside = _winfs.directory_final_path(outside)
    seen = _spy_reads(monkeypatch)
    try:
        result, refs = _ingest(tmp_path, monkeypatch, home, docs)
        print("directory swap", swapped, result)
        assert not [p for p in seen if p.startswith(real_outside)], seen
        assert str(docs / "a.txt") in refs and not [r for r in refs if "outside" in r], refs
        if swapped == ["swapped"]:
            assert _winfs.is_link(docs / "sub")
            assert result.get("documents") == 1 and refs == [str(docs / "a.txt")], (result, refs)
            refusals = [m for m in result["skipped"] if "b.txt: refused, not read" in m]
            assert refusals and "outside the confined root" in refusals[0], result
        else:                                           # the held root made the replacement itself impossible
            assert swapped and swapped[0].startswith("rename refused"), swapped
            assert result.get("documents") == 2, result
    finally:
        if _winfs.is_link(docs / "sub"):
            os.rmdir(docs / "sub")


@windows
def test_windows_build_descriptor_refuses_a_package_that_is_a_junction(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r3, point B1: ``memory_os_v4`` itself is a junction to a complete payload elsewhere: with and
    without the cache, the package root is refused before any walk and any read (spies on ``os.scandir`` and on the
    reads). The same payload reached directly verifies, and the spies do see its reads."""
    import _winapi

    from memory_os_v4 import build_descriptor

    real_site = tmp_path / "real-site"
    real_package = _descriptor_tree(real_site, "9.9.8")
    site = tmp_path / "site"
    site.mkdir()
    _winapi.CreateJunction(str(real_package), str(site / "memory_os_v4"))
    listed = []
    real_scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path=".": listed.append(str(path)) or real_scandir(path))
    seen = _spy_reads(monkeypatch)
    real_root = _winfs.directory_final_path(real_package)
    try:
        for max_age in (0, 1):
            result = build_descriptor.verify(site, "9.9.8", max_age=max_age)
            print("junction package", max_age, result)
            assert result["ok"] is False and result["error"].startswith("package root refused"), result
        assert not [p for p in listed if p.startswith((str(site), str(real_site)))], listed
        assert not [p for p in seen if p.startswith((real_root, str(real_site), str(site)))], seen
        assert build_descriptor.verify(real_site, "9.9.8")["ok"]           # control: the payload itself is valid
        assert [p for p in seen if p.startswith(real_root)], seen            # and the spies see its reads
        with pytest.raises(OSError):
            _winfs.read_confined(site / "memory_os_v4" / "fixture.py", real_root.rsplit("\\", 1)[0] + "\\other")
    finally:
        os.rmdir(site / "memory_os_v4")


class _HandleLedger:
    """Codex 4.3.0 W1 r5: every acquisition and every release of a handle, PAIRED, in order. Windows reuses the value
    of a closed handle, so membership (``all(h in closed for h in created)``) hides a leak: ``created=[h, h]``,
    ``closed=[h]`` passes. Here each value carries a counter: an acquisition adds one, a SUCCESSFUL release removes
    one. A failed ``CloseHandle``, a release of a value that is not held (double close, or a handle not acquired
    here) and any value still held at the end are problems; with no acquisition at all nothing was measured, which
    is not balanced either."""

    def __init__(self):
        self.events = []

    def acquired(self, handle):
        self.events.append(("acquired", handle, True))

    def released(self, handle, ok):
        self.events.append(("released", handle, bool(ok)))

    def problems(self) -> list:
        held, problems = {}, []
        for kind, handle, ok in self.events:
            if kind == "acquired":
                held[handle] = held.get(handle, 0) + 1
            elif not ok:
                problems.append(("close failed", handle))
            elif not held.get(handle):
                problems.append(("released but not held", handle))
            else:
                held[handle] -= 1
        return problems + [("leaked", handle, count) for handle, count in held.items() if count]

    def balanced(self) -> bool:
        return any(kind == "acquired" for kind, _, _ in self.events) and not self.problems()

    def report(self):
        return {"problems": self.problems(), "events": self.events}


def _handle_accounting(monkeypatch) -> _HandleLedger:
    """Windows: every handle ``_winfs`` creates (``_create_handle``) and every ``CloseHandle`` it makes, with its
    result, in one ``_HandleLedger``. The SIDs of the process are read first: ``_token_sid`` opens and closes a token
    handle outside ``_create_handle`` the first time only, and is cached after."""
    _winfs.owner_sids()
    ledger = _HandleLedger()
    real_create, real_close = _winfs._create_handle, _winfs._CloseHandle

    def create(*args, **kwargs):
        handle = real_create(*args, **kwargs)
        ledger.acquired(handle)
        return handle

    def close(handle):
        ok = real_close(handle)
        ledger.released(handle, ok)
        return ok
    monkeypatch.setattr(_winfs, "_create_handle", create)
    monkeypatch.setattr(_winfs, "_CloseHandle", close)
    return ledger


def test_decision_handle_ledger_pairs_every_acquisition_with_one_successful_release():
    """Codex 4.3.0 W1 r5, the counter-example itself: Windows hands a closed handle's value out again, so the former
    check ``all(handle in closed for handle in created)`` passes ``created=[h, h]``, ``closed=[h]`` (one leak). The
    ledger refuses it, and also a failed ``CloseHandle``, a double close and a release of a handle not acquired here;
    a reused value correctly paired (acquire, release, acquire, release) is balanced; nothing measured is not."""
    h, k = 0x1A4, 0x2B8

    def former(created, closed):                     # the predicate of W1 r4 (test_winfs_430.py:1721 and :1758)
        return bool(created) and all(handle in closed for handle in created)

    def ledger_of(*events):
        ledger = _HandleLedger()
        for event in events:
            ledger.acquired(event[1]) if event[0] == "+" else ledger.released(event[1], event[2])
        return ledger

    leak = ledger_of(("+", h), ("+", h), ("-", h, True))
    assert former([h, h], [h]) is True                                  # the leak the former check hid
    assert not leak.balanced() and leak.problems() == [("leaked", h, 1)]

    reused = ledger_of(("+", h), ("-", h, True), ("+", h), ("-", h, True), ("+", k), ("-", k, True))
    assert reused.balanced() and reused.problems() == []

    failed = ledger_of(("+", h), ("-", h, False))
    assert former([h], [h]) is True                                     # a failed close also passed
    assert not failed.balanced() and failed.problems() == [("close failed", h), ("leaked", h, 1)]

    double = ledger_of(("+", h), ("-", h, True), ("-", h, True))
    assert not double.balanced() and double.problems() == [("released but not held", h)]

    foreign = ledger_of(("-", k, True))
    assert not foreign.balanced() and foreign.problems() == [("released but not held", k)]

    early = ledger_of(("-", h, True), ("+", h))                        # released BEFORE it was acquired: order counts
    assert not early.balanced() and early.problems() == [("released but not held", h), ("leaked", h, 1)]

    assert not _HandleLedger().balanced()                               # nothing acquired: nothing measured


@windows
def test_windows_confined_root_is_held_and_every_refusal_closes_its_handle(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r4: the root is held without FILE_SHARE_DELETE (renaming it is refused while held, allowed
    after); every refusal of ``confined_root``/``read_confined`` is an ``OSError`` and closes the handle it opened."""
    import _winapi

    root = tmp_path / "root"
    (root / "d").mkdir(parents=True)
    (root / "a.txt").write_text("a")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("x")
    os.symlink(outside / "x.txt", root / "link.txt")
    _winapi.CreateJunction(str(outside), str(root / "j"))
    try:
        with _winfs.confined_root(root, within=[_winfs.directory_final_path(tmp_path)]) as held:
            assert held.final == _winfs.directory_final_path(root)
            with pytest.raises(PermissionError) as caught:
                os.rename(root, tmp_path / "renamed")
            print("rename of the held root", caught.value)
            assert _winfs.read_confined(root / "a.txt", held) == b"a"
            ledger = _handle_accounting(monkeypatch)
            refusals = {"link": (root / "link.txt", errno.ELOOP), "junction": (root / "j" / "x.txt", errno.EACCES),
                        "directory": (root / "d", None), "missing": (root / "missing.txt", errno.ENOENT)}
            for name, (path, expected) in refusals.items():
                with pytest.raises(OSError) as caught:
                    _winfs.read_confined(path, held)
                print("refused", name, repr(caught.value))
                assert expected is None or caught.value.errno == expected, (name, caught.value)
            with pytest.raises(PermissionError):
                _winfs.read_confined(root / "a.txt", held.final + "-other")
            for path, within in ((root / "a.txt", None), (root / "j", None),
                                 (root, [_winfs.directory_final_path(outside)])):
                with pytest.raises(OSError) as caught:
                    _winfs.confined_root(path, within=within)
                print("root refused", path, repr(caught.value))
            monkeypatch.undo()
            assert ledger.balanced(), ledger.report()
        os.rename(root, tmp_path / "renamed")                             # released: allowed
        os.rename(tmp_path / "renamed", root)
    finally:
        os.rmdir(root / "j")


@windows
def test_windows_open_rechecks_the_volume_of_the_opened_handle(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r4, point B3: the parent reads as NTFS, the handle actually opened as ReFS (simulated volume
    readings, in call order): refused, the handle closed, nothing truncated, no descriptor returned; a file this call
    created is deleted (``CREATE_NEW``, and since Codex W1 r5 ``OPEN_ALWAYS`` too), an existing file is left as it
    was, whatever the flags."""
    real_volume = _winfs.volume_of
    readings = []

    def volume(handle):                                 # 1st reading (the parent) real, the next ones ReFS
        readings.append(handle)
        return real_volume(handle) if len(readings) == 1 else {"filesystem": "ReFS", "remote": False}
    data = b"keep these bytes"
    existing = tmp_path / "existing"
    existing.write_bytes(data)
    cases = [("exclusive", tmp_path / "new-exclusive", os.O_WRONLY | os.O_CREAT | os.O_EXCL, False),
             ("open-always", tmp_path / "new-open-always", os.O_WRONLY | os.O_CREAT, False),
             ("open-always-existing", existing, os.O_WRONLY | os.O_CREAT, True),
             ("create-trunc", existing, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, True),
             ("trunc", existing, os.O_WRONLY | os.O_TRUNC, True)]
    for name, path, flags, remains in cases:
        readings.clear()
        if name == "trunc":                             # no creation: the first reading is already the handle's
            monkeypatch.setattr(_winfs, "volume_of", lambda handle: readings.append(handle) or
                                {"filesystem": "ReFS", "remote": False})
        else:
            monkeypatch.setattr(_winfs, "volume_of", volume)
        ledger = _handle_accounting(monkeypatch)
        with pytest.raises(_winfs.UnsupportedVolumeError, match="ReFS") as caught:
            _winfs.open(path, flags, 0o600)
        monkeypatch.undo()
        print(name, caught.value, "readings", len(readings), "exists", path.exists())
        assert ledger.balanced(), (name, ledger.report())
        assert path.exists() is remains, name
        if path == existing:
            assert existing.read_bytes() == data, name                    # never truncated
    assert existing.read_bytes() == data
    assert sorted(p.name for p in tmp_path.iterdir()) == ["existing"]     # nothing created by a refused call is left


@windows
def test_windows_open_always_creation_refused_is_removed_only_if_still_that_file(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r5: a file created by ``OPEN_ALWAYS`` (``O_CREAT`` without ``O_EXCL``) and then refused is
    removed by handle like a ``CREATE_NEW`` one, but only once its identity (volume serial, file index) is checked:
    - refused for its volume (simulated ReFS on the handle): removed, nothing left whose DACL nobody verified;
    - refused for its DACL (simulated: not private): removed too;
    - replaced between the refusal and the removal (the race, real: the created file is renamed away and another
      file put at its path): the other file is NOT removed, and the created one is not touched either."""
    real_volume, real_security, real_remove = _winfs.volume_of, _winfs._read_security, _winfs._remove_created

    def refs_after_parent():
        readings = []

        def volume(handle):
            readings.append(handle)
            return real_volume(handle) if len(readings) == 1 else {"filesystem": "ReFS", "remote": False}
        return volume

    target = tmp_path / "created-by-open-always"
    monkeypatch.setattr(_winfs, "volume_of", refs_after_parent())
    ledger = _handle_accounting(monkeypatch)
    with pytest.raises(_winfs.UnsupportedVolumeError, match="ReFS"):
        _winfs.open(target, os.O_RDWR | os.O_CREAT | _winfs.O_NOFOLLOW, 0o600)
    monkeypatch.undo()
    assert ledger.balanced(), ledger.report()
    assert not target.exists()

    class NotPrivate:
        def private(self, *, directory):
            return False
    monkeypatch.setattr(_winfs, "_read_security", lambda handle: NotPrivate())
    ledger = _handle_accounting(monkeypatch)
    with pytest.raises(PermissionError, match="private DACL"):
        _winfs.open(target, os.O_WRONLY | os.O_CREAT, 0o600)
    monkeypatch.undo()
    assert ledger.balanced(), ledger.report()
    assert not target.exists()

    moved, other = tmp_path / "moved-away", b"another file, put there after the refusal"

    def swap_then_remove(path, identity):
        os.rename(path, moved)                          # the created file goes away (its handle is closed by now)
        Path(path).write_bytes(other)                   # and another file takes its path
        return real_remove(path, identity)
    monkeypatch.setattr(_winfs, "volume_of", refs_after_parent())
    monkeypatch.setattr(_winfs, "_remove_created", swap_then_remove)
    with pytest.raises(_winfs.UnsupportedVolumeError):
        _winfs.open(target, os.O_WRONLY | os.O_CREAT, 0o600)
    monkeypatch.undo()
    assert target.read_bytes() == other                 # not the file this call created: never removed
    assert moved.exists() and moved.stat().st_size == 0
    assert real_security is _winfs._read_security and real_volume is _winfs.volume_of


def _swap_directory(directory: Path, target: Path) -> str:
    """Replace ``directory`` by a junction to ``target`` (rename, then junction): "swapped", or the refusal."""
    import _winapi

    try:
        os.rename(directory, directory.with_name(directory.name + "-old"))
    except OSError as exc:
        return f"rename refused: {exc!r}"
    _winapi.CreateJunction(str(target), str(directory))
    return "swapped"


@windows
def test_windows_ingest_root_ancestor_replaced_after_the_inventory(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r4, point B1, its exact counter-example: ``HOME\\groupe\\docs`` is ingested; just before the
    first read, ``groupe`` is replaced by a junction to an outside directory holding a regular ``docs`` with files of
    the same names. Either the replacement is refused (the root is held), or every read is refused (final paths
    outside the frozen root): no outside file is read nor ingested."""
    home = tmp_path / "home"
    docs = home / "groupe" / "docs"
    docs.mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "docs").mkdir(parents=True)
    for name in ("a.txt", "b.txt"):
        (docs / name).write_text(f"Inside {name} document for the ingest walk.", encoding="utf-8")
        (outside / "docs" / name).write_text(f"Outside secret {name} never to be ingested.", encoding="utf-8")
    real_outside = _winfs.directory_final_path(outside)
    real_read = _winfs.read_confined
    outcome = []

    def read_confined(path, root, **kwargs):
        if not outcome:                                 # after the inventory, just before the first read
            outcome.append(_swap_directory(home / "groupe", outside))
        return real_read(path, root, **kwargs)
    monkeypatch.setattr(_winfs, "read_confined", read_confined)
    seen = _spy_reads(monkeypatch)
    try:
        result, refs = _ingest(tmp_path, monkeypatch, home, docs)
        print("ancestor swap", outcome, result)
        assert not [p for p in seen if p.startswith(real_outside)], seen
        assert not [r for r in refs if "outside" in r or "secret" in r], refs
        if outcome == ["swapped"]:
            assert result.get("documents") == 0, result
            assert len([m for m in result["skipped"] if "refused, not read" in m and "outside the confined root"
                        in m]) == 2, result
        else:
            assert outcome[0].startswith("rename refused"), outcome
            assert result.get("documents") == 2 and refs == [str(docs / "a.txt"), str(docs / "b.txt")], refs
    finally:
        if _winfs.is_link(home / "groupe"):
            os.rmdir(home / "groupe")


@windows
def test_windows_ingest_root_ancestor_replaced_before_the_call(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r4, point B1: ``groupe`` is already a junction to the outside. ``resolve_under_home`` refuses
    the resolved path; and if that textual check is passed (a race between it and the opening, simulated by
    returning the unresolved path), the root's FINAL path is outside HOME: refused before any inventory or read."""
    import _winapi

    from memory_os_v4 import server

    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    (outside / "docs").mkdir(parents=True)
    (outside / "docs" / "a.txt").write_text("Outside secret never to be ingested.", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(home / "groupe"))
    real_outside = _winfs.directory_final_path(outside)
    seen = _spy_reads(monkeypatch)
    try:
        result, refs = _ingest(tmp_path, monkeypatch, home, home / "groupe" / "docs")
        assert result["ok"] is False and "path traversal blocked" in result["error"] and refs == [], result
        monkeypatch.setattr(server, "_resolve_under_home", lambda text: Path(text))
        listed = []
        real_files = server._ingest_files
        monkeypatch.setattr(server, "_ingest_files", lambda root: listed.append(root) or real_files(root))
        result, refs = _ingest(tmp_path, monkeypatch, home, home / "groupe" / "docs")
        assert result["ok"] is False and "outside the allowed perimeter" in result["error"], result
        assert refs == [] and listed == [], (refs, listed)                 # no inventory, no read
        assert not [p for p in seen if p.startswith(real_outside)], seen
    finally:
        os.rmdir(home / "groupe")


@windows
def test_windows_build_descriptor_site_replaced_between_validation_and_reads(tmp_path, monkeypatch):
    """Codex 4.3.0 W1 r4, point B2: the ``site`` directory (ancestor of the package) is replaced, just before the
    first read, by a junction to another site holding an ordinary and coherent package. With and without the cache:
    either the replacement is refused (the package root is held), or the reads are refused against the root frozen
    in ``verify`` (no read of the other site, the verification fails)."""
    from memory_os_v4 import build_descriptor

    other = tmp_path / "other-site"
    _descriptor_tree(other, "9.9.7")
    real_other = _winfs.directory_final_path(other)
    for max_age in (0, 1):
        site = tmp_path / f"site-{max_age}"
        _descriptor_tree(site, "9.9.7")
        assert build_descriptor.verify(site, "9.9.7")["ok"]
        real_read = _winfs.read_confined
        outcome = []

        def read_confined(path, root, site=site, outcome=outcome, real_read=real_read, **kwargs):
            if not outcome:
                outcome.append(_swap_directory(site, other))
            return real_read(path, root, **kwargs)
        monkeypatch.setattr(_winfs, "read_confined", read_confined)
        seen = _spy_reads(monkeypatch)
        try:
            result = build_descriptor.verify(site, "9.9.7", max_age=max_age)
            print("site swap", max_age, outcome, result)
            assert not [p for p in seen if p.startswith(real_other)], seen
            if outcome == ["swapped"]:
                # Without the cache: the confined read's refusal. With it, the audit's second stamp sees the change too
                # and reports it; either way the verification fails and nothing of the other site was read.
                assert result["ok"] is False and ("outside the confined root" in result["error"] or (
                    max_age and result["error"] == "Payload changed during verification")), result
            else:
                assert outcome[0].startswith("rename refused") and result["ok"] is True, (outcome, result)
        finally:
            monkeypatch.undo()
            if _winfs.is_link(site):
                os.rmdir(site)


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
