"""4.3.0, W6: the bootstrap on Windows and ``install.ps1`` (contract 4.3.0 §3 W6, E4, E9, D15, D16, D20, Q4; 4.2.0
Lot 2 W6, D20).

Three groups, as in ``test_clients_windows_430.py``:

- ``test_windows_*``: measured on ``windows-2025`` by ``.github/workflows/windows-dev.yml`` (step "W6 bootstrap"),
  each measure printed on a line starting ``W6-MEASURE``; none may be skipped (``--no-skip``):
  - the bootstrap: ``Scripts\\python.exe`` in every command, the commands shown for PowerShell, the HOME of
    ``%USERPROFILE%``, the children started with the allow-list plus the Windows variables (and the control: a Python
    child without ``SYSTEMROOT`` cannot open a socket);
  - E4/D15 in both directions: standard input NUL, a pipe or a file → preview only, exit 3, nothing written; a console
    simulated by ``CreatePseudoConsole`` (Q4) → the question is asked and the answer read through the standard input
    handle; an audit hook proves that no ``CONIN$`` (nor ``CONOUT$``) is ever opened and that no ``CreateFile`` is
    looked up;
  - after ``y``, in process, the real uv (offline wheelhouse: the lock of the cell and the wheel of this commit), the
    real product (quickstart preview compared, ``quickstart --apply --expect-plan`` proving the installation with its
    temporary foreground server) on a FREE port (never 8765: the bootstrap's port constants and the quickstart
    environment are moved together for the test); and a false ``--expect-plan`` refused by the product before any
    write;
  - ``install.ps1`` under Windows PowerShell 5.1 AND PowerShell 7, served by a local HTTPS server whose test
    certificate the runner trusts (the workflow adds it to a certificate store; the published flags are never
    weakened): complete (the verified bootstrap runs with ``--interactive --uv`` and the route, in a private
    directory whose DACL is read back, removed afterwards), truncated at many points (never runs, never exits 0, no
    request made), a redirect to HTTP (refused by curl.exe, nothing run), a wrong / missing / repeated checksum, the
    Microsoft Store alias of python, no uv, no console, the answer ``n`` and Ctrl+C in a pseudo console;
    ``SSLKEYLOGFILE`` set → absent for the children; the test profile inventoried before and after;
  - the README command (exact text, only the URL replaced) under 5.1 and 7: complete (run), truncated (rc != 0, not
    run), redirected to HTTP (not run); its directory removed every time.
- ``test_posix_*``: none (POSIX keeps ``/dev/tty``; its tests are unchanged).
- ``test_decision_*`` and ``test_guard_*``: the pure parts and the static guards, on every system.
- 4.3.0 W7-FIX (``*_w7fix_*``, block at the end): the existing token judged by its private DACL on Windows (quickstart
  and bootstrap), proven by a real second install that reuses it and by a widened token refused by name; ``uninstall``
  with nothing to do on Windows (no journal); the private DACL of every file the bootstrap writes. W7-FIX r1 (Codex,
  D3): the work directory is created only under a safe anchor, the rule of install.ps1 (``Test-MemoryOsTempAnchor``)
  applied before anything is created; the same verdicts as install.ps1 on real folders, a named refusal with nothing
  created, and another real account unable to move what the bootstrap made; no token in what the tests print. W7-FIX
  r1b: the path rule of install.ps1 whole (the final path is the logical one: a drive letter standing for a folder is
  refused), and ``write_new`` itself writes only in a private directory under a safe anchor, judged at each write.

The tests of the OTHER system are not collected at all (removed at the end of this module), never skipped.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import types

import pytest

from memory_os_v4.ops import clients

WINDOWS = os.name == "nt"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOOTSTRAP = ROOT / "scripts" / "memory_os_bootstrap.py"
INSTALL_PS1 = ROOT / "scripts" / "install.ps1"
README = ROOT / "README.md"
CELL = "windows-x86_64-py311"
MANIFEST = ROOT / "v4/src/memory_os_v4/resources/qualified_runtime_manifest_lexical_windows-x86_64-py311_v1.json"
MARK = "--memory-os-install-script-complete"
README_BEGIN, README_END = "<!-- memory-os-ai:windows-one-command -->", "<!-- /memory-os-ai:windows-one-command -->"
RELEASE_URL = re.compile(r"https://github\.com/RoaminS/Memory-os-ai/releases/download/([^/\s'\"]+)/install\.ps1")


def measure(name, **values):
    print("W6-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


def _load_bootstrap(path=BOOTSTRAP, name="w6_bootstrap"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bs = _load_bootstrap()


def _load_release_assets():
    spec = importlib.util.spec_from_file_location("w6_release_assets_430", ROOT / "scripts" / "release_assets_430.py")
    module = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


ra = _load_release_assets()


def readme_command() -> str:
    text = README.read_text(encoding="utf-8")
    block = text[text.index(README_BEGIN) + len(README_BEGIN):text.index(README_END)].strip()
    assert block.startswith("```powershell\n") and block.endswith("\n```"), block
    lines = block[len("```powershell\n"):-len("\n```")].splitlines()
    assert len(lines) == 1, lines
    return lines[0]


def ps1_tag(text: str) -> str:
    tags = re.findall(r"^    \$ReleaseTag = '([^'\n]*)'$", text, re.M)
    assert len(tags) == 1 and text.count("$ReleaseTag =") == 1
    return tags[0]


# --------------------------------------------------------------------------------------------- decisions (pure)
def test_decision_the_windows_display_is_the_w5_rule_word_for_word():
    """6a (report of W5): the commands shown on Windows follow the W5 command to paste: the same characters, the same
    four functions (same AST as ``ops/clients.py``), PowerShell named, otherwise the values only."""
    assert bs.SAFE_ARGUMENT_CHARS == clients.SAFE_ARGUMENT_CHARS and bs.PASTE_SHELL == clients.PASTE_SHELL
    product = {node.name: ast.dump(node) for node in ast.parse((ROOT / "v4/src/memory_os_v4/ops/clients.py")
                                                               .read_text(encoding="utf-8")).body
               if isinstance(node, ast.FunctionDef)}
    mine = {node.name: ast.dump(node) for node in ast.parse(BOOTSTRAP.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef)}
    for name in ("argument_problem", "windows_quote", "windows_paste"):
        assert mine[name] == product[name], name
    python = "C:\\Users\\Jo Doe\\.memory-os\\venv\\Scripts\\python.exe"
    shown = bs.windows_command([python, "-I", "-B", "-m", "memory_os_v4.ops.cli", "quickstart", "--profile", "lexical"])
    assert shown == ("# PowerShell\n& 'C:\\Users\\Jo Doe\\.memory-os\\venv\\Scripts\\python.exe' '-I' '-B' '-m' "
                     "'memory_os_v4.ops.cli' 'quickstart' '--profile' 'lexical'")
    for unsafe in ("C:\\Users\\O'Brien\\x", "C:\\x$(calc)", "a&b", "C:\\dir\\", "", "C:\\Jérôme"):
        refused = bs.windows_command([python, unsafe])
        assert refused.startswith("# not a command: an argument holds ") and "& '" not in refused, unsafe
        assert json.loads(refused.split("\n", 1)[1]) == {"program": python, "arguments": [unsafe]}


def test_decision_follow_up_on_windows_sets_the_installation_then_runs(monkeypatch):
    """6a: ``follow_up`` on Windows: ``$env:NAME = 'value'`` for each variable naming the installation, then the
    command; a value outside SAFE_ARGUMENT_CHARS gives the values only. POSIX keeps ``env NAME=value …``."""
    announced = {"service": {"label": "local.memory-os-v4", "url": "http://127.0.0.1:8765/mcp/"},
                 "store": "C:\\Users\\Jo\\.local\\share\\memory-os\\store",
                 "token": {"path": "C:\\Users\\Jo\\.config\\memory-os\\http.token"},
                 "ops_dir": "C:\\Users\\Jo\\.local\\state\\memory-os"}
    admin = "C:\\Users\\Jo\\.memory-os\\venv\\Scripts\\memory-os-admin.exe"
    posix = bs.follow_up(announced, [admin, "doctor"]) if not bs.WINDOWS else None
    monkeypatch.setattr(bs, "WINDOWS", True)
    shown = bs.follow_up(announced, [admin, "doctor"])
    assert shown.splitlines() == [
        "# PowerShell (the $env: lines set these variables for this PowerShell session)",
        "$env:MEMORY_V4_SERVICE_LABEL = 'local.memory-os-v4'",
        "$env:MEMORY_V4_URL = 'http://127.0.0.1:8765/mcp/'",
        "$env:MEMORY_V4_DIR = 'C:\\Users\\Jo\\.local\\share\\memory-os\\store'",
        "$env:MEMORY_V4_TOKEN_FILE = 'C:\\Users\\Jo\\.config\\memory-os\\http.token'",
        "$env:MEMORY_V4_OPS_DIR = 'C:\\Users\\Jo\\.local\\state\\memory-os'",
        "& 'C:\\Users\\Jo\\.memory-os\\venv\\Scripts\\memory-os-admin.exe' 'doctor'"]
    unsafe = {**announced, "store": "C:\\Users\\O'Brien\\store"}
    refused = bs.follow_up(unsafe, [admin, "doctor"])
    assert refused.startswith("# not a command: a value holds ") and "$env:" not in refused
    values = json.loads(refused.split("\n", 1)[1])
    assert values["environment"]["MEMORY_V4_DIR"] == "C:\\Users\\O'Brien\\store" and values["arguments"] == ["doctor"]
    if posix is not None:
        assert posix.startswith("env MEMORY_V4_SERVICE_LABEL=local.memory-os-v4 ")


def test_decision_the_windows_service_is_the_foreground_one(monkeypatch):
    """W4 (D11) seen by the bootstrap: on Windows the quickstart preview announces no manager and no definition, state
    and job state ``foreground``; any other state is a difference. POSIX still requires a new (absent) service."""
    service = {"label": "local.memory-os-v4", "path": None, "manager": None, "state": "foreground",
               "loaded_state": "foreground", "argv": ["p"], "env": {"A": "1"}}
    announced = {"service": {"label": "local.memory-os-v4", "definition": None, "manager": None, "port": 8765,
                             "argv": ["p"], "env": {"A": "1"}}}

    def service_diffs():
        found = []
        for diff in bs.compare_preview({"ok": True, "stage": "preview", "writes": "none (preview)", "service": service,
                                        "port": 8765}, {**_announced_stub(), **announced}, cell_id=CELL):
            if diff.startswith(("service", "service manager", "service state", "service job state")):
                found.append(diff)
        return found
    monkeypatch.setattr(bs, "WINDOWS", True)
    assert service_diffs() == []
    service["state"] = "absent"
    assert service_diffs() == ["service state 'absent' (a new service was announced)"]
    service.update(state="foreground", loaded_state="absent", manager="launchd")
    assert sorted(service_diffs()) == ["service job state 'absent' (no job was announced)",
                                       "service manager 'launchd' instead of None"]
    monkeypatch.setattr(bs, "WINDOWS", False)
    service.update(state="foreground", loaded_state="foreground", manager=None)
    assert "service state 'foreground' (a new service was announced)" in service_diffs()


def _announced_stub() -> dict:
    return {"profile": "lexical", "clients": [], "token": {"path": "t", "exists": False},
            "backup_key": {"path": "k", "exists": False}, "resource_downloads_bytes": 0, "python": "p",
            "backend": "sqlite", "client_env": {}}


def test_decision_the_children_get_the_allow_list_plus_the_windows_variables(monkeypatch):
    """The Windows variables a child cannot run without are added on Windows only, nothing else: no PYTHON*, UV_*,
    MEMORY_V4_*, SSLKEYLOGFILE, VIRTUAL_ENV or client-relocating variable."""
    environ = {"PATH": "C:\\Windows\\System32", "SYSTEMROOT": "C:\\Windows", "USERPROFILE": "C:\\Users\\Jo",
               "APPDATA": "C:\\Users\\Jo\\AppData\\Roaming", "LOCALAPPDATA": "C:\\Users\\Jo\\AppData\\Local",
               "TEMP": "C:\\Users\\Jo\\AppData\\Local\\Temp", "PATHEXT": ".COM;.EXE;.BAT;.CMD", "COMSPEC": "cmd.exe",
               "PYTHONPATH": "x", "UV_CACHE_DIR": "x", "MEMORY_V4_DIR": "x", "SSLKEYLOGFILE": "C:\\k.log",
               "VIRTUAL_ENV": "x", "CLAUDE_CONFIG_DIR": "x", "COPILOT_HOME": "x", "PSModulePath": "x"}
    windows_keys = set(bs.WINDOWS_ENV_KEEP)
    assert windows_keys == {"SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "PATHEXT", "COMSPEC"}
    monkeypatch.setattr(bs, "WINDOWS", True)
    assert set(bs.child_environment(environ)) == {"PATH", "PYTHONDONTWRITEBYTECODE"} | windows_keys
    uv_env = bs.uv_environment(environ, offline=True)
    assert set(uv_env) == {"PATH", "UV_NO_CONFIG", "UV_PYTHON_DOWNLOADS", "UV_NO_PROGRESS", "UV_OFFLINE"} | windows_keys
    assert set(bs.quickstart_environment(environ)) == set(bs.child_environment(environ))
    monkeypatch.setattr(bs, "WINDOWS", False)
    assert set(bs.child_environment(environ)) == {"PATH", "PYTHONDONTWRITEBYTECODE"}


class _FakeKernel32:
    """GetStdHandle / GetFileType / GetConsoleMode / ReadConsoleW / WriteConsoleW of a scripted process."""

    def __init__(self, *, handle=7, file_type=2, mode_ok=True, reads=("y\r\n",)):
        self.handle, self.file_type, self.mode_ok, self.reads = handle, file_type, mode_ok, list(reads)
        self.calls, self.written = [], []

    def GetStdHandle(self, which):
        self.calls.append(("GetStdHandle", which))
        return self.handle

    def GetFileType(self, handle):
        self.calls.append(("GetFileType", handle))
        return self.file_type

    def GetConsoleMode(self, handle, mode):
        self.calls.append(("GetConsoleMode", handle))
        return 1 if self.mode_ok else 0

    def ReadConsoleW(self, handle, buffer, count, read, reserved):
        self.calls.append(("ReadConsoleW", handle, count))
        if not self.reads:
            read._obj.value = 0
            return 1
        chunk = self.reads.pop(0)
        if chunk is None:
            return 0
        buffer[0:len(chunk)] = chunk
        read._obj.value = len(chunk)
        return 1

    def WriteConsoleW(self, handle, text, count, written, reserved):
        self.calls.append(("WriteConsoleW", handle))
        self.written.append(text[:count])
        written._obj.value = count
        return 1


def _fake_api(kernel32):
    import ctypes
    wintypes = types.SimpleNamespace(DWORD=ctypes.c_uint32, HANDLE=ctypes.c_void_p)
    fake_ctypes = types.SimpleNamespace(byref=ctypes.byref, create_unicode_buffer=ctypes.create_unicode_buffer,
                                        get_last_error=lambda: 995)
    return kernel32, fake_ctypes, wintypes


def test_decision_d15_a_console_is_proven_by_file_type_and_console_mode():
    """D15: the question needs FILE_TYPE_CHAR AND GetConsoleMode on the standard input handle; NUL (a character
    device without console mode), a pipe, a disk file, a null or invalid handle: no console. Nothing is opened."""
    cases = {"console": ({}, True), "NUL": ({"mode_ok": False}, False), "pipe": ({"file_type": 3}, False),
             "disk file": ({"file_type": 1}, False), "unknown type": ({"file_type": 0}, False),
             "no handle": ({"handle": None}, False), "invalid handle": ({"handle": 2 ** 64 - 1}, False)}
    for label, (setup, proven) in cases.items():
        kernel32 = _FakeKernel32(**setup)
        console = bs.open_console(_fake_api(kernel32))
        assert (console is not None) is proven, label
        assert kernel32.calls[0] == ("GetStdHandle", 0xFFFFFFF6), label
        names = {call[0] for call in kernel32.calls}
        assert names <= {"GetStdHandle", "GetFileType", "GetConsoleMode"}, label


def test_decision_d15_the_answer_is_read_through_the_proven_handle():
    kernel32 = _FakeKernel32(handle=41, reads=("y", "es\r\n", "ignored"))
    console = bs.open_console(_fake_api(kernel32))
    console.write(bs.CONFIRM_PROMPT)
    assert console.readline() == "yes" and kernel32.written == [bs.CONFIRM_PROMPT]
    assert [call for call in kernel32.calls if call[0] == "ReadConsoleW"] == [("ReadConsoleW", 41, 256)] * 2
    assert bs.WindowsConsole(41, None, _fake_api(_FakeKernel32(reads=()))).readline() == ""      # end of input
    with pytest.raises(OSError):                                                                  # Ctrl+C aborts
        bs.WindowsConsole(41, None, _fake_api(_FakeKernel32(reads=(None,)))).readline()
    assert bs.confirmed(bs.WindowsConsole(41, None, _fake_api(_FakeKernel32(reads=("n\r\n",)))).readline()) is False


def test_decision_b2_the_console_answers_only_a_terminated_line():
    """Codex W6 r1 (B2): only a line ended by CR or LF is an answer; an end of input after ``y``, a line longer than
    the limit (``y`` + 1023 spaces + ``n``), Ctrl+C after a partial line, Ctrl+Z and non-ASCII answers are a no,
    never the prefix read; the fragmented positive case stays a yes."""
    def answer(*reads):
        console = bs.WindowsConsole(41, None, _fake_api(_FakeKernel32(reads=reads)))
        try:
            return console.readline()
        except OSError:
            return None
    cases = {
        "y then end of input": (("y",), ""),
        "yes then end of input": (("y", "es"), ""),
        "y + 1023 spaces + n + Enter": (tuple(("y" + " " * 1023 + "n\r\n")[i:i + 256] for i in range(0, 1027, 256)), ""),
        "y + 1024 spaces, then end": (tuple(("y" + " " * 1024)[i:i + 256] for i in range(0, 1025, 256)), ""),
        "Ctrl+C after y": (("y", None), None),
        "Ctrl+Z": (("\x1a\r\n",), "\x1a"),
        "y Ctrl+Z": (("y\x1a\r\n",), "y\x1a"),
        "fullwidth y": (("\uff59\r\n",), "\uff59"),
        "y + ideographic space": (("y\u3000\r\n",), "y\u3000"),
        "y with a combining accent": (("y\u0301\r\n",), "y\u0301"),
        "fragmented yes (positive)": (("y", "es\r\n"), "yes"),
        "1024 characters then Enter (limit)": (tuple(("y" * 1024 + "\r\n")[i:i + 256] for i in range(0, 1026, 256)),
                                               "y" * 1024),
    }
    for label, (reads, expected) in cases.items():
        got = answer(*reads)
        assert got == expected, (label, got)
        assert bs.confirmed(got) is (label == "fragmented yes (positive)"), label


def test_decision_b2_the_terminal_answers_only_a_terminated_line():
    """The same rule on the POSIX path (``/dev/tty``, a pipe stands in for it here): EOF after ``y``, a longer line,
    a byte sequence that is not UTF-8 or not ASCII: a no; ``yes`` + LF: a yes."""
    cases = {b"y": "", b"yes": "", b"y" + b" " * 1023 + b"n\n": "", b"y" * 1025 + b"\n": "", b"yes\n": "yes",
             b"y\xc3\xa9\n": "y\u00e9", b"\xff\n": "\ufffd", b"y" * 1024 + b"\n": "y" * 1024, b"": ""}
    for data, expected in cases.items():
        read, write = os.pipe()
        try:
            os.write(write, data)
            os.close(write)
            write = None
            got = bs.Terminal(read).readline()
        finally:
            os.close(read)
            if write is not None:
                os.close(write)
        assert got == expected, (data[:20], got[:20])
        assert bs.confirmed(got) is (data == b"yes\n"), data[:20]
    for text in ("y", "Y", " yes ", "YES\t"):
        assert bs.confirmed(text)
    for text in ("\uff59", "y\u3000", "\u3000y", "y\u00a0", "y\u0301", "yes\u200b", "", None, "n", "yy"):
        assert not bs.confirmed(text), repr(text)


def test_guard_conin_is_never_opened_nor_createfile_looked_up():
    """E4: the bootstrap names CONIN$ / CONOUT$ only in its message and docstrings, never as a value it uses, and
    never looks up CreateFile (the only way to open a console device by name)."""
    source = BOOTSTRAP.read_text(encoding="utf-8")
    tree = ast.parse(source)
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                  and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    message = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                   and ast.unparse(node.targets[0]) == "WINDOWS_NO_CONSOLE")
    allowed = {id(item) for item in ast.walk(message)} | docstrings
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in allowed:
            assert "CONIN$" not in node.value and "CONOUT$" not in node.value, node.value
    assert "CreateFile" not in source and "/dev/tty" in source


# ---- install.ps1 and the README command (static)
def test_guard_install_ps1_is_fail_closed_by_construction():
    text = INSTALL_PS1.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert text.isascii() and text.endswith("\n") and "\t" not in text
    code = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    assert lines[0] == "& {" and lines[-1] == ("Install-MemoryOsAi -Arguments $MemoryOsArguments -Marker "
                                               "$MemoryOsMarker } $args '" + MARK + "'")
    assert lines[-1] == ra.INSTALL_PS1_LAST_LINE and lines[0] == ra.INSTALL_PS1_FIRST_LINE
    body = "\n".join(code)
    assert lines.count("& {") == 1 and code[1] == "param([string[]] $MemoryOsArguments, [string] $MemoryOsMarker)"
    assert code[2] == "if ($MemoryOsMarker -ne '" + MARK + "') {"            # refused before anything else
    for forbidden in ("irm", "iex", "Invoke-Expression", "Invoke-RestMethod", "Invoke-WebRequest", "Set-ExecutionPolicy",
                      "DownloadString", "DownloadFile", "Start-BitsTransfer", "CONIN$", "--insecure", " -k ",
                      "--ssl-no-revoke", "uv python install", "astral.sh/uv/install"):
        assert re.search(r"(?<![\w-])" + re.escape(forbidden) + r"(?![\w-])", body, re.I) is None, forbidden
    assert re.search(r"(?<![\w$.\\-])curl(?![\w.])", body, re.I) is None              # never the alias curl
    downloads = [line.strip() for line in code if "& $Curl" in line]
    assert downloads == ["& $Curl -q -fsSL --proto $CurlProto --proto-redir $CurlProto --tlsv1.2 -o $BootPath "
                         "\"$ReleaseBase/$Bootstrap\"",
                         "$SumLines = @(& $Curl -q -fsSL --proto $CurlProto --proto-redir $CurlProto --tlsv1.2 -o - "
                         "\"$ReleaseBase/$Sums\")"]                       # r3: SHA256SUMS read into memory only
    assert "    $CurlProto = '=https'" in lines and "$Curl = Join-Path $SystemRoot 'System32\\curl.exe'" in body
    assert ps1_tag(text) == "v4.3.0"
    assert "    $ReleaseBase = \"https://github.com/RoaminS/Memory-os-ai/releases/download/$ReleaseTag\"" in lines
    first_curl = body.index("& $Curl")
    assert body.index("Remove-Item -LiteralPath 'Env:SSLKEYLOGFILE'") < first_curl
    assert body.index("[Environment]::SetEnvironmentVariable('SSLKEYLOGFILE', [NullString]::Value, 'Process')") < first_curl
    assert "[Environment]::Exit(130)" in body and body.count("$State.Exiting = $true") == 2
    for before in ("Get-Command -Name 'uv'", "Get-Command -Name 'python', 'python3'",
                   "$Made = New-MemoryOsPrivateDirectory $Base $Work $Progress", "AreAccessRulesProtected"):
        assert body.index(before) < first_curl, before
    # B1 r2 (rule 4): the anchor is judged before anything is created, and the cleanup knows a creation at once.
    assert body.index("$Anchor = Test-MemoryOsTempAnchor $Base") < body.index("$Made = New-MemoryOsPrivateDirectory")
    assert "if (([int]$Ace.AceFlags -band 0x08) -ne 0) { continue }" in body
    assert body.index("$Progress.Created = $true") > body.index("::CreateDirectory($Path, $Security)")
    assert "if ($Progress.Created -and (Test-Path -LiteralPath $Work)) {" in body
    # B1 (Codex W6 r1): the private directory gets its DACL IN the creation call, never afterwards.
    assert "Set-Acl" not in body and "New-Item" not in body and "mkdir" not in body.lower()
    assert "$null = [System.IO.FileSystemAclExtensions]::CreateDirectory($Security, $Path)" in body
    assert "$null = [System.IO.Directory]::CreateDirectory($Path, $Security)" in body
    assert body.count("CreateDirectory(") == 2 and "if ($PSVersionTable.PSEdition -eq 'Core') {" in body
    assert "Get-FileHash -LiteralPath $BootPath -Algorithm SHA256" in body
    run = "& $Python -I -S -B -c $Stub $BootPath $Expected[0] --interactive --uv $Uv @BootArguments"
    assert body.count(run) == 1 and body.index("Get-FileHash") < body.index(run)
    # r3 (rule 4): the stub runs exactly the verified bytes; no double quote in it (Windows PowerShell 5.1).
    stub = re.search(r"^ *\$Stub = '(.*)'$", body, re.M).group(1).replace("''", "'")
    assert '"' not in stub and "b=open(p,'rb').read()" in stub and "d==h or sys.exit(" in stub
    assert "exec(compile(b,p,'exec'),m.__dict__)" in stub and stub.count("open(") == 1
    assert "m._OWN.update(path=os.path.abspath(p),size=len(b),sha256=h)" in stub and stub.endswith("sys.exit(m.main())")
    assert "[IO.File]::ReadAllLines" not in body and "$Risky = 0x500D0152" in body
    # r4: the name in SHA256SUMS is compared EXACTLY (the bootstrap, or with the binary marker '*' once), never trimmed.
    assert "TrimStart(" not in body and "$Name = \"$Line\".Substring(66)" in body
    assert "if ($Name -ceq $Bootstrap -or $Name -ceq \"*$Bootstrap\") { $Expected += \"$Line\".Substring(0, 64) }" in body
    risky = int(re.search(r"\$Risky = (0x[0-9A-F]+)", body).group(1), 16)
    for right in (0x2, 0x10, 0x40, 0x100, 0x10000, 0x40000, 0x80000, 0x10000000, 0x40000000):
        assert risky & right, hex(right)              # write data/EA/attributes, delete child, delete, DAC, owner, generic
    assert not risky & 0x4 and not risky & 0x120089   # FILE_ADD_SUBDIRECTORY and the read rights stay admitted
    assert "RawSecurityDescriptor" in body and "GetAccessRules" not in body.split("function New-MemoryOsPrivateDirectory")[0]
    assert body.index("$Anchor = Test-MemoryOsTempPath $Base $Python") < body.index("$Made = New-MemoryOsPrivateDirectory")
    assert "} finally {" in body and "Remove-Item -LiteralPath $Work -Recurse -Force" in body
    assert "'--cpython', '3.11'" in body and "*\\Microsoft\\WindowsApps\\*" in body


def test_guard_the_readme_command_is_the_d16_text():
    """D16 and the precision of Romain (§6 bis), on the exact text of the README: curl.exe (never the alias), the
    strict flags, a NEW directory under %TEMP%, SSLKEYLOGFILE removed before curl.exe, -File only when
    $LASTEXITCODE is 0, the directory removed in a finally (Ctrl+C included); never irm | iex, Set-ExecutionPolicy."""
    command = readme_command()
    assert command.startswith("$d = Join-Path $env:TEMP ('memory-os-install-' + [guid]::NewGuid().ToString('N')); "
                              "New-Item -ItemType Directory -Path $d -ErrorAction Stop | Out-Null; try { ")
    assert " curl.exe -q -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 -o $f https://" in command
    assert command.index("Remove-Item -LiteralPath Env:SSLKEYLOGFILE") < command.index("curl.exe")
    assert "if ($LASTEXITCODE -eq 0) { powershell -NoProfile -ExecutionPolicy Bypass -File $f; if ($LASTEXITCODE -ne 0) " \
           "{ throw \"install.ps1 stopped (code $LASTEXITCODE)\" } } else { throw " \
           "\"download failed (curl.exe $LASTEXITCODE); nothing was run\" } } finally { " \
           "Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue }" in command
    assert not re.search(r"(?<![\w-])exit(?![\w-])", command)     # Romain: never 0 on failure; throw keeps the console
    assert command.count("curl.exe -q") == 1 and command.count("powershell") == 1
    assert re.findall(r"curl(?:\.exe)?", command) == ["curl.exe", "curl.exe"]      # the call, then its error text
    for forbidden in ("irm", "iex", "Invoke-Expression", "Invoke-RestMethod", "Invoke-WebRequest", "Set-ExecutionPolicy"):
        assert re.search(r"(?<![\w-])" + re.escape(forbidden) + r"(?![\w-])", command, re.I) is None, forbidden
    urls = RELEASE_URL.findall(command)
    assert urls == [ps1_tag(INSTALL_PS1.read_text(encoding="utf-8"))] == ["v4.3.0"]


# --------------------------------------------------------------------------------------------- Windows: helpers
def _system_dirs() -> list:
    root = os.environ.get("SYSTEMROOT", "C:\\Windows")
    dirs = [os.path.join(root, "System32"), root, os.path.join(root, "System32", "Wbem"),
            os.path.join(root, "System32", "WindowsPowerShell", "v1.0")]
    pwsh = shutil.which("pwsh")
    return dirs + ([os.path.dirname(pwsh)] if pwsh else [])


def _profile(tmp_path: Path, name="Jo Doe") -> dict:
    home = tmp_path / name
    temp = tmp_path / "temp"
    for path in (home / "AppData" / "Roaming", home / "AppData" / "Local", temp):
        path.mkdir(parents=True, exist_ok=True)
    return {"home": home, "temp": temp}


def _env(profile: dict, *, path_dirs=(), extra=None) -> dict:
    """A test user's environment: the profile and TEMP moved, PATH rebuilt (the given directories, then Windows'),
    no PYTHON*, UV_* (but the uv Python directory), MEMORY_V4_*, XDG_*, VIRTUAL_ENV or SSLKEYLOGFILE inherited."""
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PYTHON", "UV_", "MEMORY_V4_", "XDG_", "VIRTUAL_ENV", "MEMORY_OS_W"))
           and key.upper() not in ("HOME", "SSLKEYLOGFILE", "PSMODULEPATH")}
    home = profile["home"]
    env.update(USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
               LOCALAPPDATA=str(home / "AppData" / "Local"), TEMP=str(profile["temp"]), TMP=str(profile["temp"]),
               PATH=";".join([*map(str, path_dirs), *_system_dirs()]))
    if os.environ.get("UV_PYTHON_INSTALL_DIR"):
        env["UV_PYTHON_INSTALL_DIR"] = os.environ["UV_PYTHON_INSTALL_DIR"]
    env.update(extra or {})
    return env


# The folders where the PowerShell hosts write their startup profile data (Windows PowerShell 5.1, run 893a386;
# PowerShell 7, run 11cc39d).
POWERSHELL_OWN = ("AppData\\Local\\Microsoft\\Windows\\PowerShell", "AppData\\Local\\Microsoft\\PowerShell")


def own_cache(entry: str) -> bool:
    """An entry a PowerShell host itself creates at start under %LOCALAPPDATA% (``StartupProfileData-NonInteractive``)
    or one of its parent folders: written by the host before any line of the script, outside install.ps1's control
    (declared limit); reported apart, not counted as a write of the install."""
    return any(entry == own or (entry.startswith(own + "\\") and entry[len(own) + 1:].startswith("StartupProfileData-"))
               or own.startswith(entry + "\\") for own in POWERSHELL_OWN)


def profile_tree(home: Path) -> list:
    return [entry for entry in tree(home) if not own_cache(entry[0])]


def tree(root: Path) -> list:
    """Every entry under ``root`` (relative path, kind, size), links never followed."""
    found = []
    for directory, names, files in os.walk(root):
        for name in sorted(names + files):
            path = Path(directory) / name
            info = os.lstat(path)
            found.append((str(path.relative_to(root)), "d" if os.path.isdir(path) else "f",
                          None if os.path.isdir(path) else info.st_size))
    return sorted(found)


def _required(name: str) -> str:
    value = os.environ.get(name)
    assert value, f"{name} is set by the W6 step of windows-dev.yml"
    return value


def _wheelhouse() -> Path:
    return Path(_required("MEMORY_OS_W6_WHEELHOUSE"))


def windows_pin(wheelhouse: Path) -> dict:
    """A ``test`` release pin of the wheel of this commit and of the lock of windows-x86_64-py311 (its frozen
    manifest: names, versions, URLs, SHA-256 and sizes), validated by the bootstrap's own ``load_pin``."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    wheels = sorted(wheelhouse.glob("memory_os_ai-*-py3-none-any.whl"))
    assert len(wheels) == 1, wheels
    wheel = wheels[0]
    version = wheel.name.split("-")[1]
    artifacts = [{"name": item["name"], "version": item["version"], "filename": entry["filename"],
                  "url": entry["url"], "sha256": entry["sha256"], "size": entry["size"]}
                 for item in manifest["artifacts"] for entry in item["wheels"]
                 if bs.canonical_name(item["name"]) != bs.PACKAGE]
    lock = {"constraints": sorted({f"{a['name']}=={a['version']}" for a in artifacts}), "artifacts": artifacts}
    lock["lock_sha256"] = bs.lock_fingerprint(CELL, "lexical", lock)
    pin = {"schema_version": 1, "state": "test", "package": bs.PACKAGE, "version": version,
           "wheel": {"filename": wheel.name, "sha256": bs.sha256_file(wheel), "size": wheel.stat().st_size,
                     "content_sha256": bs.wheel_content_fingerprint(wheel), "source": "wheelhouse of this commit"},
           "cells": {CELL: {"lexical": lock}}}
    checked = bs.load_pin(json.dumps(pin))
    assert checked["ok"], checked
    return pin


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    """The served files: the bootstrap with the test pin filled in (the real script), its SHA256SUMS, and a probe."""
    root = tmp_path_factory.mktemp("w6-release")
    pin = windows_pin(_wheelhouse())
    filled = bs.fill_pin(BOOTSTRAP.read_text(encoding="utf-8"), pin)
    (root / "memory_os_bootstrap.py").write_bytes(filled.encode("utf-8"))
    return types.SimpleNamespace(root=root, pin=pin, bootstrap=root / "memory_os_bootstrap.py", text=filled)


def sums_for(data: bytes, name="memory_os_bootstrap.py") -> bytes:
    return f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode("ascii")


class Server:
    """A loopback HTTP(S) server: ``files`` by path; ``/truncated/<name>`` announces the whole length and sends half;
    ``/redirect/<name>`` answers 302 to ``redirect_to`` + name. Every request path is logged."""

    def __init__(self, files: dict, *, tls=True, redirect_to=None):
        self.files, self.log, self.redirect_to = dict(files), [], redirect_to
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                server.log.append(self.path)
                name = self.path.rsplit("/", 1)[-1]
                if self.path.startswith("/redirect/"):
                    self.send_response(302)
                    self.send_header("Location", server.redirect_to + name)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = server.files.get(name)
                if data is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.path.startswith("/truncated/"):
                    self.wfile.write(data[:len(data) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self.wfile.write(data)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(_required("MEMORY_OS_W6_TLS_CERT"), _required("MEMORY_OS_W6_TLS_KEY"))
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.base = f"{'https' if tls else 'http'}://localhost:{self.port}/"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def shells() -> list:
    """Windows PowerShell 5.1 and PowerShell 7, both required on the runner."""
    found = [os.path.join(os.environ.get("SYSTEMROOT", "C:\\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe"), shutil.which("pwsh")]
    assert all(found) and all(os.path.isfile(path) for path in found), found
    return found


def shell_name(shell: str) -> str:
    return "5.1" if os.path.basename(shell).lower() == "powershell.exe" else "7"


def ps1_copy(directory: Path, base: str, text: str | None = None) -> Path:
    """A copy of install.ps1 whose $ReleaseBase line is the test server (the only line rewritten)."""
    text = INSTALL_PS1.read_text(encoding="utf-8") if text is None else text
    line = "    $ReleaseBase = \"https://github.com/RoaminS/Memory-os-ai/releases/download/$ReleaseTag\"\n"
    assert text.count(line) == 1
    path = directory / "install.ps1"
    path.write_bytes(text.replace(line, f"    $ReleaseBase = \"{base.rstrip('/')}\"\n").encode("ascii"))
    return path


def run_ps1(shell: str, script: Path, args, *, env, stdin=subprocess.DEVNULL, timeout=600):
    started = time.monotonic()
    done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                          env=env, stdin=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=str(script.parent))
    done.elapsed = round(time.monotonic() - started, 3)
    return done


def leftovers(temp: Path) -> list:
    return sorted(p.name for p in temp.iterdir() if p.name.startswith("memory-os-install-"))


PROBE = r'''
import ctypes, json, os, subprocess, sys
from ctypes import wintypes
here = os.path.dirname(os.path.abspath(__file__))
kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetStdHandle.restype, kernel32.GetStdHandle.argtypes = wintypes.HANDLE, [wintypes.DWORD]
kernel32.GetFileType.restype, kernel32.GetFileType.argtypes = wintypes.DWORD, [wintypes.HANDLE]
acl = subprocess.run([os.path.join(os.environ["SYSTEMROOT"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
                      "-NoProfile", "-Command", "$a = Get-Acl -LiteralPath '" + here + "'; $a.AreAccessRulesProtected; "
                      "$a.GetOwner([System.Security.Principal.SecurityIdentifier]).Value; "
                      "($a.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) | ForEach-Object "
                      "{ $_.IdentityReference.Value + '|' + [int]$_.FileSystemRights + '|' + $_.AccessControlType + '|' + "
                      "$_.IsInherited + '|' + [int]$_.InheritanceFlags }) -join ';'; $a.Sddl"],
                     capture_output=True, text=True, stdin=subprocess.DEVNULL,
                     env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"})
record = {"argv": sys.argv[1:], "executable": sys.executable, "here": here, "listing": sorted(os.listdir(here)),
          "flags": [sys.flags.isolated, sys.flags.no_site, sys.flags.dont_write_bytecode],
          "sslkeylogfile": "SSLKEYLOGFILE" in os.environ, "stdin_type": kernel32.GetFileType(kernel32.GetStdHandle(-10 & 0xFFFFFFFF)),
          "acl": acl.stdout.split(), "acl_rc": acl.returncode}
with open(os.environ["W6_PROBE_OUT"] + ".tmp", "w", encoding="utf-8") as handle:
    json.dump(record, handle)
os.replace(os.environ["W6_PROBE_OUT"] + ".tmp", os.environ["W6_PROBE_OUT"])
hold = os.environ.get("W6_PROBE_HOLD")
if hold:
    import time
    deadline = time.monotonic() + 180
    while not os.path.exists(hold) and time.monotonic() < deadline:
        time.sleep(0.1)
sys.exit(int(os.environ.get("W6_PROBE_RC", "0")))
'''

# An audit wrapper served AS memory_os_bootstrap.py: it records every file opened and every ctypes function looked up,
# then runs the real bootstrap (pinned copy) given by W6_REAL_BOOTSTRAP as __main__.
AUDIT = r'''
import atexit, json, os, runpy, sys
record = {"open": [], "dlsym": []}
out, real = os.environ["W6_AUDIT_OUT"], os.environ["W6_REAL_BOOTSTRAP"]
def hook(event, args):
    if event == "open" and args:
        record["open"].append(str(args[0]))
    elif event == "ctypes.dlsym" and len(args) > 1:
        record["dlsym"].append(str(args[1]))
sys.addaudithook(hook)
def dump():
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
atexit.register(dump)
sys.argv = [real, *sys.argv[1:]]
runpy.run_path(real, run_name="__main__")
'''


def sddl_private(acl: list, sid: str) -> bool:
    """DACL protected, owner this user, exactly one rule: allow full control (2032127) to this user, not inherited,
    inherited by subfolders and files (ContainerInherit | ObjectInherit = 3). ``acl``: what the probe printed (read by
    SID, never by the SDDL abbreviations such as LA)."""
    return len(acl) >= 3 and acl[0] == "True" and acl[1] == sid and acl[2] == f"{sid}|2032127|Allow|False|3"


def my_sid() -> str:
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True).stdout
    return out.strip().split(",")[-1].strip('"')


# ---- ConPTY (Q4): a pseudo console whose input we write and whose output we read
def conpty_run(argv: list, *, env: dict, cwd: str, wait_for: str, answer: bytes, timeout=300, then=()) -> dict:
    """Start ``argv`` attached to a NEW pseudo console (CreatePseudoConsole), wait until its output shows
    ``wait_for``, write ``answer`` as typed keys, then wait for the exit. Returns the exit code, the output (VT
    sequences removed), whether the prompt was seen and the timings."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class COORD(ctypes.Structure):
        _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                    ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD)]

    kernel32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p,
                                    wintypes.DWORD]
    kernel32.CreatePseudoConsole.restype = ctypes.c_long
    kernel32.CreatePseudoConsole.argtypes = [COORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.HANDLE)]
    kernel32.ClosePseudoConsole.argtypes = [wintypes.HANDLE]
    kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                           ctypes.POINTER(ctypes.c_size_t)]
    kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                        ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                  ctypes.c_void_p]
    kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                   ctypes.c_void_p]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

    def check(ok, what):
        if not ok:
            raise OSError(ctypes.get_last_error(), what)
    in_read, in_write, out_read, out_write = (wintypes.HANDLE() for _ in range(4))
    check(kernel32.CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), None, 0), "CreatePipe in")
    check(kernel32.CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), None, 0), "CreatePipe out")
    console = wintypes.HANDLE()
    result = kernel32.CreatePseudoConsole(COORD(200, 60), in_read, out_write, 0, ctypes.byref(console))
    if result != 0:
        raise OSError(result & 0xFFFFFFFF, "CreatePseudoConsole failed")
    kernel32.CloseHandle(in_read)
    kernel32.CloseHandle(out_write)
    size = ctypes.c_size_t(0)
    kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    check(kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)), "attribute list")
    check(kernel32.UpdateProcThreadAttribute(attributes, 0, 0x00020016, console, ctypes.sizeof(wintypes.HANDLE),
                                             None, None), "PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE")
    info = STARTUPINFOEXW()
    info.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
    # Without STARTF_USESTDHANDLES, CreateProcess hands the child the standard handles of THIS process (redirected to
    # pipes under pytest: run 893a386, the child never saw the pseudo console). With the flag and three NULL handles,
    # the console initialization of the child gives it the pseudo console's own input and output.
    info.StartupInfo.dwFlags = 0x00000100
    info.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p).value
    block = "".join(f"{key}={value}\0" for key, value in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
    environment = (ctypes.c_wchar * len(block))(*block)
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
    process = PROCESS_INFORMATION()
    EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT = 0x00080000, 0x00000400
    check(kernel32.CreateProcessW(None, command, None, None, False,
                                  EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT, environment, cwd,
                                  ctypes.byref(info), ctypes.byref(process)), "CreateProcessW")
    chunks, lock = [], threading.Lock()

    def reader():
        buffer = ctypes.create_string_buffer(8192)
        while True:
            read = wintypes.DWORD(0)
            if not kernel32.ReadFile(out_read, buffer, 8192, ctypes.byref(read), None) or not read.value:
                return
            with lock:
                chunks.append(buffer.raw[:read.value])
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    vt = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[@-_]")

    def text():
        with lock:
            raw = b"".join(chunks)
        return vt.sub("", raw.decode("utf-8", "replace"))
    started, seen, answered = time.monotonic(), None, None
    while time.monotonic() - started < timeout:
        if wait_for in text().replace("\r", "").replace("\n", ""):
            seen = round(time.monotonic() - started, 3)
            break
        if kernel32.WaitForSingleObject(process.hProcess, 0) == 0:
            break
        time.sleep(0.2)
    if seen is not None:
        time.sleep(0.5)
        written = wintypes.DWORD(0)
        check(kernel32.WriteFile(in_write, answer, len(answer), ctypes.byref(written), None), "WriteFile")
        answered = round(time.monotonic() - started, 3)
        for later_wait, later_answer in then:      # further (text to wait for, keys to type) pairs
            while time.monotonic() - started < timeout and later_wait not in text().replace("\r", "").replace("\n", ""):
                if kernel32.WaitForSingleObject(process.hProcess, 0) == 0:
                    break
                time.sleep(0.2)
            check(kernel32.WriteFile(in_write, later_answer, len(later_answer), ctypes.byref(written), None),
                  "WriteFile")
    waited = kernel32.WaitForSingleObject(process.hProcess, int(max(1, timeout - (time.monotonic() - started)) * 1000))
    if waited != 0:
        kernel32.TerminateProcess(process.hProcess, 99)
        kernel32.WaitForSingleObject(process.hProcess, 10000)
    code = wintypes.DWORD(0)
    kernel32.GetExitCodeProcess(process.hProcess, ctypes.byref(code))
    time.sleep(0.5)
    kernel32.ClosePseudoConsole(console)
    thread.join(10)
    for handle in (in_write, out_read, process.hProcess, process.hThread):
        kernel32.CloseHandle(handle)
    return {"returncode": code.value, "output": text(), "prompt_seen_s": seen, "answered_s": answered,
            "timed_out": waited != 0, "elapsed_s": round(time.monotonic() - started, 3)}


class Answer:
    """A terminal factory for the in-process cases: answers ``text`` and records the prompt."""

    def __init__(self, text):
        self.text, self.prompts = text, []

    def __call__(self):
        return self

    def write(self, text):
        self.prompts.append(text)

    def readline(self, limit=1024):
        return self.text

    def close(self):
        pass


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# --------------------------------------------------------------------------------------------- Windows: bootstrap
def test_windows_the_plan_uses_scripts_python_exe_and_powershell_commands(tmp_path, release):
    """Scripts\\python.exe in every command (never bin/python), the HOME of %USERPROFILE% (HOME, when set, is not
    used), native paths, uv's own Windows default for its Python directory, and the commands shown for PowerShell."""
    assert bs.WINDOWS
    profile = _profile(tmp_path)
    env = _env(profile, extra={"HOME": str(tmp_path / "msys-home")})
    env.pop("UV_PYTHON_INSTALL_DIR", None)
    options = bs.parser().parse_args(["--uv", _required("MEMORY_OS_W6_UV"), "--profile", "lexical", "--cpython",
                                      "3.11", "--clients", "vscode", "--wheelhouse", str(_wheelhouse())])
    options.replay, options.host = [], None
    plan = bs.build_plan(options, pin=bs.load_pin(json.dumps(release.pin)), environ=env)
    home = str(profile["home"])
    measure("plan", ok=plan["ok"], blockers=plan["blockers"], venv=plan["venv"], uv_python_dir=plan["uv_python_dir"],
            commands=plan["commands"], next=plan["next"])
    assert plan["ok"] and plan["cell"]["cell_id"] == CELL and plan["route"] == "i", plan["blockers"]
    assert plan["venv"] == os.path.join(home, ".memory-os", "venv")
    assert plan["uv_python_dir"] == os.path.join(home, "AppData", "Roaming", "uv", "python")
    python = os.path.join(plan["venv"], "Scripts", "python.exe")
    assert plan["_argv"]["install"][plan["_argv"]["install"].index("--python") + 1] == python
    assert plan["_argv"]["quickstart_preview"][0] == python
    assert not any("bin/python" in " ".join(argv) or "bin\\python" in " ".join(argv) for argv in plan["_argv"].values())
    for name, shown in plan["commands"].items():
        assert shown.startswith("# PowerShell\n& '"), (name, shown)
    assert plan["next"].startswith("# PowerShell\n& '") and plan["next"].endswith("'--apply'")


def test_windows_children_get_the_windows_variables_and_need_them(tmp_path):
    """The allow-list of the children plus WINDOWS_ENV_KEEP, read back by a real child; the control: the same child
    without SYSTEMROOT cannot open a socket (why SYSTEMROOT is indispensable)."""
    profile = _profile(tmp_path)
    env = _env(profile, extra={"PYTHONPATH": "C:\\nowhere", "SSLKEYLOGFILE": str(tmp_path / "keys.log"),
                               "MEMORY_V4_DIR": "C:\\elsewhere"})
    child_env = bs.child_environment(env)
    script = "import json, os, socket; socket.socket().close(); print(json.dumps(sorted(os.environ)))"
    seen = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script], env=child_env, capture_output=True,
                          text=True, timeout=60)
    without = {key: value for key, value in child_env.items() if key != "SYSTEMROOT"}
    control = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script], env=without, capture_output=True,
                             text=True, timeout=60)
    keys = {key.upper() for key in json.loads(seen.stdout)} if seen.returncode == 0 else None
    measure("child_environment", keys=sorted(child_env), seen=sorted(keys or []), rc=seen.returncode,
            control_without_systemroot_rc=control.returncode, control_error=control.stderr.strip().splitlines()[-1:])
    assert seen.returncode == 0, seen.stderr
    assert {"SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "PATHEXT", "COMSPEC", "PATH"} <= keys
    assert not keys & {"PYTHONPATH", "SSLKEYLOGFILE", "MEMORY_V4_DIR", "HOME", "UV_PYTHON_INSTALL_DIR"}
    assert control.returncode != 0


def _bootstrap_args(*extra):
    return ["--interactive", "--uv", _required("MEMORY_OS_W6_UV"), "--cpython", "3.11", "--clients", "vscode",
            "--wheelhouse", str(_wheelhouse()), *extra]


def test_windows_without_a_console_it_is_the_preview_only(tmp_path, release):
    """E4/D15, negative direction: standard input NUL, a pipe, a disk file → the whole preview, no question, exit 3,
    nothing written (profile and TEMP inventoried); no CONIN$ / CONOUT$ opened, no CreateFile looked up."""
    profile = _profile(tmp_path)
    audit = tmp_path / "audit.py"
    audit.write_text(AUDIT, encoding="utf-8")
    answers = tmp_path / "answers.txt"
    answers.write_text("y\n", encoding="utf-8")
    results = {}
    for label in ("NUL", "pipe", "file"):
        out = tmp_path / f"audit-{label}.json"
        env = _env(profile, extra={"W6_AUDIT_OUT": str(out), "W6_REAL_BOOTSTRAP": str(release.bootstrap)})
        before = (tree(profile["home"]), tree(profile["temp"]))
        handle = open(answers, "rb") if label == "file" else None
        given = {"NUL": {"stdin": subprocess.DEVNULL}, "pipe": {"input": b"y\n"}, "file": {"stdin": handle}}[label]
        try:
            done = subprocess.run([sys.executable, "-I", "-S", "-B", str(audit), *_bootstrap_args()], env=env,
                                  capture_output=True, timeout=600, **given)
        finally:
            if handle:
                handle.close()
        text = done.stdout.decode("utf-8", "replace")
        record = json.loads(out.read_text(encoding="utf-8"))
        opened = [path for path in record["open"] if "CON" in path.upper()]
        results[label] = {"rc": done.returncode, "no_console": "No console to ask the question" in text,
                          "prompt": bs.CONFIRM_PROMPT.strip() in text, "console_opens": opened,
                          "createfile": [name for name in record["dlsym"] if "CreateFile" in name],
                          "unchanged": (tree(profile["home"]), tree(profile["temp"])) == before}
        assert done.returncode == bs.EXIT_NOT_CONFIRMED, (label, text[-3000:], done.stderr[-2000:])
        assert "ONE-COMMAND INSTALL" in text and results[label]["no_console"] and not results[label]["prompt"]
        assert not [p for p in opened if p.upper().rstrip("\\").endswith(("CONIN$", "CONOUT$"))]
        assert not results[label]["createfile"] and {"GetFileType", "GetConsoleMode"} <= set(record["dlsym"])
        assert results[label]["unchanged"], label
    measure("no_console", **results)


def test_windows_a_pseudo_console_is_proven_and_the_question_asked(tmp_path, release):
    """E4/D15, positive direction (Q4): the bootstrap attached to a pseudo console (CreatePseudoConsole) asks its
    question and reads the answer through its standard input handle: ``n`` → declined, exit 3, nothing written;
    and the console reader alone reads ``yes`` typed in a pseudo console. No CONIN$ / CONOUT$ opened."""
    profile = _profile(tmp_path)
    audit = tmp_path / "audit.py"
    audit.write_text(AUDIT, encoding="utf-8")
    out = tmp_path / "audit.json"
    env = _env(profile, extra={"W6_AUDIT_OUT": str(out), "W6_REAL_BOOTSTRAP": str(release.bootstrap)})
    before = (tree(profile["home"]), tree(profile["temp"]))
    seen = conpty_run([sys.executable, "-I", "-S", "-B", str(audit), *_bootstrap_args()], env=env, cwd=str(tmp_path),
                      wait_for="[y/N]", answer=b"n\r")
    record = json.loads(out.read_text(encoding="utf-8"))
    opened = [path for path in record["open"] if path.upper().rstrip("\\").endswith(("CONIN$", "CONOUT$"))]
    reader = tmp_path / "reader.py"
    reader.write_text("import importlib.util, sys\n"
                      f"spec = importlib.util.spec_from_file_location('b', {str(BOOTSTRAP)!r})\n"
                      "b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)\n"
                      "c = b.open_console()\n"
                      "print('CONSOLE', type(c).__name__, c is not None and c.output is not None, flush=True)\n"
                      "c.write('Type yes [y/N] '); answer = c.readline(); print('ANSWER=' + repr(answer), flush=True)\n",
                      encoding="utf-8")
    alone = conpty_run([sys.executable, "-I", "-B", str(reader)], env=_env(profile), cwd=str(tmp_path),
                       wait_for="[y/N]", answer=b"yes\r")
    measure("pseudo_console", rc=seen["returncode"], prompt_seen_s=seen["prompt_seen_s"], answered_s=seen["answered_s"],
            timed_out=seen["timed_out"], declined="Not confirmed" in seen["output"], console_opens=opened,
            dlsym=sorted(set(record["dlsym"])), reader_rc=alone["returncode"],
            reader=[line for line in alone["output"].splitlines() if line.startswith(("CONSOLE", "ANSWER"))],
            windows=sys.getwindowsversion().build)
    assert seen["prompt_seen_s"] is not None, seen["output"][-3000:]
    assert seen["returncode"] == bs.EXIT_NOT_CONFIRMED and "Not confirmed" in seen["output"], seen["output"][-3000:]
    assert not opened and not [name for name in record["dlsym"] if "CreateFile" in name]
    assert {"GetFileType", "GetConsoleMode", "ReadConsoleW"} <= set(record["dlsym"])
    assert (tree(profile["home"]), tree(profile["temp"])) == before
    assert "CONSOLE WindowsConsole True" in alone["output"] and "ANSWER='yes'" in alone["output"], alone["output"]


def _in_process(tmp_path, release, monkeypatch, *, tamper: bool, extra=()):
    """The one-command install in process after ``y``: real uv (offline wheelhouse), real product, on a free port."""
    profile = _profile(tmp_path)
    env = _env(profile)
    port = free_port()
    url = f"http://127.0.0.1:{port}/mcp/"
    monkeypatch.setattr(bs, "SERVICE_PORT", port)
    monkeypatch.setattr(bs, "SERVICE_URL", url)
    monkeypatch.setattr(bs, "READY_URL", f"http://127.0.0.1:{port}/ready")
    calls, results = [], []

    def run(argv, **kwargs):
        argv = [str(part) for part in argv]
        if "memory_os_v4.ops.cli" in argv and "quickstart" in argv:
            kwargs["env"] = {**(kwargs.get("env") or {}), "MEMORY_V4_URL": url}
            if tamper and "--expect-plan" in argv:
                argv[argv.index("--expect-plan") + 1] = "0" * 64
        calls.append(argv)
        completed = subprocess.run(argv, **kwargs)
        results.append((argv, completed))          # W7-FIX: what each child printed (never shown whole)
        return completed
    out, answer = io.StringIO(), Answer("y")
    started = time.monotonic()
    code = bs.main(_bootstrap_args(*extra), pin=bs.load_pin(json.dumps(release.pin)), run=run, environ=env, out=out,
                   terminal=answer)
    return types.SimpleNamespace(code=code, out=out.getvalue(), calls=calls, profile=profile, port=port, answer=answer,
                                 elapsed=round(time.monotonic() - started, 3), results=results, env=env, url=url)


def test_windows_after_y_the_install_completes_on_a_free_port(tmp_path, release, monkeypatch):
    """After ``y``: venv (Scripts\\python.exe), pinned wheels, product E1 check, the quickstart preview compared
    (foreground service, native paths), ``quickstart --apply --expect-plan`` proving the installation with its
    temporary foreground server, no /ready of the bootstrap, the next step ``serve`` shown for PowerShell."""
    done = _in_process(tmp_path, release, monkeypatch, tamper=False)
    home = done.profile["home"]
    steps = [argv[1:3] for argv in done.calls]
    measure("after_y", rc=done.code, elapsed_s=done.elapsed, port=done.port, prompts=done.answer.prompts,
            steps=steps, tail=done.out.splitlines()[-24:])
    assert done.code == 0, done.out[-6000:]
    assert done.answer.prompts == [bs.CONFIRM_PROMPT]
    venv_python = str(home / ".memory-os" / "venv" / "Scripts" / "python.exe")
    assert any(argv[0] == venv_python and "--apply" in argv and "--expect-plan" in argv for argv in done.calls)
    assert (home / ".copilot" / "mcp-config.json").is_file() and (home / ".config" / "memory-os" / "http.token").is_file()
    assert "memory-os-admin.exe' 'serve' '--profile' 'lexical'" in done.out and "$env:MEMORY_V4_URL = " in done.out
    assert f"127.0.0.1:{done.port}" in done.out and ":8765" not in done.out


def test_windows_a_false_expect_plan_is_refused_before_any_write(tmp_path, release, monkeypatch):
    """``--expect-plan`` bound to another plan (tampered on its way to the product): quickstart --apply refuses before
    any write: no token, no store, no client entry, no journal; only the venv and the work directory exist."""
    done = _in_process(tmp_path, release, monkeypatch, tamper=True)
    home = done.profile["home"]
    written = [entry for entry in tree(home) if not entry[0].startswith((".memory-os", "AppData"))]
    measure("false_expect_plan", rc=done.code, elapsed_s=done.elapsed, written_outside_venv=written,
            tail=done.out.splitlines()[-8:])
    assert done.code == 1 and "quickstart_apply_failed" in done.out, done.out[-6000:]
    assert written == [] and not (home / ".copilot").exists() and not (home / ".config").exists()
    assert (home / ".memory-os" / "venv" / "Scripts" / "python.exe").is_file()


# --------------------------------------------------------------------------------------------- Windows: install.ps1
def _probe_release(tmp_path, *, sums=None, bootstrap=None):
    data = PROBE.encode("utf-8") if bootstrap is None else bootstrap
    return {"memory_os_bootstrap.py": data, "SHA256SUMS": sums_for(data) if sums is None else sums}


def _path_with_python_and_uv(tmp_path, *, uv=True, python=True, alias=False) -> tuple:
    dirs = []
    profile_alias = None
    if alias:
        profile_alias = tmp_path / "alias"
        windowsapps = profile_alias / "Microsoft" / "WindowsApps"
        windowsapps.mkdir(parents=True)
        (windowsapps / "python.exe").write_bytes(b"")
        (windowsapps / "python3.exe").write_bytes(b"")
        dirs.append(windowsapps)
    if uv:
        uvdir = tmp_path / "uvbin"
        uvdir.mkdir(exist_ok=True)
        shutil.copy2(_required("MEMORY_OS_W6_UV"), uvdir / "uv.exe")
        dirs.append(uvdir)
    if python:
        dirs.append(Path(_required("MEMORY_OS_W6_PYTHON")).parent)
    return dirs, profile_alias


def test_windows_install_ps1_complete_runs_the_verified_bootstrap_in_a_private_directory(tmp_path):
    """Under 5.1 and 7: the verified bootstrap (a probe here) runs with -I -S -B, --interactive, --uv and the route,
    from ONE new directory under %TEMP% whose DACL is protected and holds this user alone (read back by the probe),
    removed afterwards; SSLKEYLOGFILE set before → absent for the child; the profile untouched; two requests only."""
    sid = my_sid()
    results = {}
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        profile = _profile(case)
        dirs, _ = _path_with_python_and_uv(case)
        server = Server(_probe_release(case))
        try:
            script = ps1_copy(case, server.base)
            probe_out = case / "probe.json"
            env = _env(profile, path_dirs=dirs, extra={"SSLKEYLOGFILE": str(case / "keys.log"),
                                                       "W6_PROBE_OUT": str(probe_out), "W6_PROBE_RC": "3"})
            before = (profile_tree(profile["home"]), leftovers(profile["temp"]))
            done = run_ps1(shell, script, ["--clients", "vscode"], env=env)
        finally:
            server.close()
        probe = json.loads(probe_out.read_text(encoding="utf-8")) if probe_out.exists() else {}
        results[shell_name(shell)] = {"rc": done.returncode, "elapsed_s": done.elapsed, "requests": server.log,
                                      "argv": probe.get("argv"), "flags": probe.get("flags"), "acl": probe.get("acl"),
                                      "listing": probe.get("listing"), "sslkeylogfile": probe.get("sslkeylogfile"),
                                      "keylog_written": (case / "keys.log").exists(),
                                      "left": leftovers(profile["temp"]),
                                      "powershell_own": [e for e in tree(profile["home"]) if own_cache(e[0])]}
        assert done.returncode == 3, (done.stdout[-3000:], done.stderr[-3000:])
        assert probe["argv"] == ["--interactive", "--uv", str(case / "uvbin" / "uv.exe"), "--cpython", "3.11",
                                 "--clients", "vscode"]
        assert probe["flags"] == [1, 1, 1] and probe["sslkeylogfile"] is False
        assert probe["listing"] == ["memory_os_bootstrap.py"]          # r3: SHA256SUMS is read into memory
        assert os.path.dirname(probe["here"]) == str(profile["temp"]) and \
            os.path.basename(probe["here"]).startswith("memory-os-install-")
        assert sddl_private(probe["acl"], sid), probe["acl"]
        assert sorted(server.log) == ["/SHA256SUMS", "/memory_os_bootstrap.py"]
        assert (profile_tree(profile["home"]), leftovers(profile["temp"])) == before
        assert not (case / "keys.log").exists()
        assert "memory_os_bootstrap.py verified: SHA-256" in done.stdout
    curl = subprocess.run([os.path.join(os.environ["SYSTEMROOT"], "System32", "curl.exe"), "-V"], capture_output=True,
                          text=True)
    measure("install_ps1_complete", sid=sid, curl=curl.stdout.splitlines()[:1], **results)


def test_windows_install_ps1_truncated_never_runs_and_never_exits_zero(tmp_path):
    """A copy cut at many points (inside the body, inside and before the last line): a parse error or the end marker
    refused; never exit 0, no request to the server, no directory under %TEMP%."""
    def cuts(text):
        last = text.rstrip("\n").rfind("\n") + 1
        guard = text.index(" } $args '", last)
        return sorted({1, 2, 3, 6} | {len(text) * k // 12 for k in range(1, 12)}
                      | {last, last + 5, last + 40, guard, guard + 2, guard + 4, guard + 8, guard + 10, guard + 14,
                         len(text) - 3, len(text) - 2})
    results = {}
    for shell in shells():
        rows = []
        for index in range(len(cuts(INSTALL_PS1.read_text(encoding="ascii")))):
            case = tmp_path / f"{shell_name(shell)}-{index}"
            case.mkdir()
            profile = _profile(case)
            dirs, _ = _path_with_python_and_uv(case)
            server = Server(_probe_release(case))
            try:
                script = ps1_copy(case, server.base)
                data = script.read_bytes()
                cut = cuts(data.decode("ascii"))[index]
                script.write_bytes(data[:cut])
                env = _env(profile, path_dirs=dirs, extra={"W6_PROBE_OUT": str(case / "probe.json")})
                done = run_ps1(shell, script, [], env=env, timeout=120)
            finally:
                server.close()
            rows.append({"cut": cut, "rc": done.returncode, "requests": len(server.log),
                         "stderr": done.stderr.strip().splitlines()[:1]})
            assert done.returncode != 0 and server.log == [] and leftovers(profile["temp"]) == [], rows[-1]
            assert not (case / "probe.json").exists() and "Memory OS AI" not in done.stdout, rows[-1]
        results[shell_name(shell)] = rows
    measure("install_ps1_truncated", size=INSTALL_PS1.stat().st_size, **results)


def test_windows_install_ps1_refuses_redirects_wrong_or_missing_checksums(tmp_path):
    """curl.exe strict: a redirect to HTTP is refused (nothing run); a SHA-256 mismatch, no line, two lines for the
    bootstrap, or its name with two binary markers (r4: ``**memory_os_bootstrap.py`` is not its line): refused, nothing
    run; the private directory removed every time."""
    results = {}
    for shell in shells():
        rows = {}
        for label in ("redirect", "mismatch", "no line", "two lines", "two stars"):
            case = tmp_path / f"{shell_name(shell)}-{label.replace(' ', '-')}"
            case.mkdir()
            profile = _profile(case)
            dirs, _ = _path_with_python_and_uv(case)
            plain = Server(_probe_release(case), tls=False)
            data = PROBE.encode("utf-8")
            sums = {"mismatch": sums_for(data + b"#"), "no line": sums_for(data, "other.py"),
                    "two lines": sums_for(data) + sums_for(data),
                    "two stars": sums_for(data, "**memory_os_bootstrap.py")}.get(label)
            server = Server(_probe_release(case, sums=sums), redirect_to=plain.base)
            try:
                base = server.base + ("redirect/" if label == "redirect" else "")
                script = ps1_copy(case, base)
                env = _env(profile, path_dirs=dirs, extra={"W6_PROBE_OUT": str(case / "probe.json")})
                done = run_ps1(shell, script, [], env=env, timeout=180)
            finally:
                server.close()
                plain.close()
            rows[label] = {"rc": done.returncode, "https": server.log, "http": plain.log,
                           "stderr": done.stderr.strip().splitlines()[-1:]}
            assert done.returncode == 1 and not (case / "probe.json").exists(), rows[label]
            assert leftovers(profile["temp"]) == [], rows[label]
            if label == "redirect":
                assert plain.log == [] and "download of memory_os_bootstrap.py" in done.stderr, rows[label]
            else:
                assert ("checksum mismatch" if label == "mismatch" else "exactly one is required") in done.stderr
        results[shell_name(shell)] = rows
    measure("install_ps1_refusals", **results)


def test_windows_install_ps1_refuses_the_store_alias_and_a_missing_uv(tmp_path):
    """The Microsoft Store alias of python (a zero-byte python.exe under ...\\Microsoft\\WindowsApps) is never run:
    alone, refused before any download; before a real python on PATH, skipped. Without uv: refused before any download
    or write, with how to install it."""
    results = {}
    for shell in shells():
        rows = {}
        for label in ("alias only", "alias then python", "no uv"):
            case = tmp_path / f"{shell_name(shell)}-{label.replace(' ', '-')}"
            case.mkdir()
            profile = _profile(case)
            dirs, alias = _path_with_python_and_uv(case, uv=label != "no uv", python=label != "alias only",
                                                   alias=label != "no uv")
            server = Server(_probe_release(case))
            try:
                script = ps1_copy(case, server.base)
                probe_out = case / "probe.json"
                extra = {"W6_PROBE_OUT": str(probe_out), "W6_PROBE_RC": "3"}
                if alias:
                    extra["LOCALAPPDATA"] = str(alias)
                done = run_ps1(shell, script, [], env=_env(profile, path_dirs=dirs, extra=extra), timeout=180)
            finally:
                server.close()
            probe = json.loads(probe_out.read_text(encoding="utf-8")) if probe_out.exists() else None
            rows[label] = {"rc": done.returncode, "requests": server.log, "stdout": done.stdout.strip().splitlines()[-3:],
                           "stderr": done.stderr.strip().splitlines()[-2:],
                           "python": probe and probe["executable"], "left": leftovers(profile["temp"])}
            assert leftovers(profile["temp"]) == [], rows[label]
            if label == "alias only":
                assert done.returncode == 1 and server.log == [] and probe is None, rows[label]
                assert "Microsoft Store alias" in done.stdout and "python.exe is required" in done.stderr
            elif label == "alias then python":
                assert done.returncode == 3 and probe is not None, rows[label]
                assert "WindowsApps" not in probe["executable"] and "Refused (never run)" in done.stdout
            else:
                assert done.returncode == 1 and server.log == [] and probe is None, rows[label]
                assert "uv >= 0.13.9 is required, and this script never downloads it" in done.stderr
        results[shell_name(shell)] = rows
    measure("install_ps1_alias_uv", **results)


def _real_release(tmp_path, release):
    """The real filled bootstrap behind the audit wrapper, served as memory_os_bootstrap.py with its SHA256SUMS."""
    data = AUDIT.encode("utf-8")
    return {"memory_os_bootstrap.py": data, "SHA256SUMS": sums_for(data)}


def test_windows_install_ps1_without_console_previews_and_in_a_pseudo_console_asks(tmp_path, release):
    """The real bootstrap through install.ps1, under 5.1 and 7: without a console, the complete preview and exit 3;
    in a pseudo console, the question, ``n`` → exit 3; Ctrl+C at the question → not 0; in every case nothing written
    in the profile, no CONIN$ opened, and the private directory removed."""
    results = {}
    for shell in shells():
        rows = {}
        for label in ("no console", "n", "ctrl+c"):
            case = tmp_path / f"{shell_name(shell)}-{label.replace('+', '')}".replace(" ", "-")
            case.mkdir()
            profile = _profile(case)
            dirs, _ = _path_with_python_and_uv(case)
            server = Server(_real_release(case, release))
            try:
                script = ps1_copy(case, server.base)
                out = case / "audit.json"
                env = _env(profile, path_dirs=dirs, extra={"W6_AUDIT_OUT": str(out),
                                                           "W6_REAL_BOOTSTRAP": str(release.bootstrap)})
                args = ["--clients", "vscode", "--wheelhouse", str(_wheelhouse())]
                before = profile_tree(profile["home"])
                if label == "no console":
                    done = run_ps1(shell, script, args, env=env)
                    seen = {"returncode": done.returncode, "output": done.stdout, "prompt_seen_s": None}
                else:
                    seen = conpty_run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                                      env=env, cwd=str(case), wait_for="[y/N]",
                                      answer=b"n\r" if label == "n" else b"\x03")
            finally:
                server.close()
            record = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"open": [], "dlsym": []}
            opened = [p for p in record["open"] if p.upper().rstrip("\\").endswith(("CONIN$", "CONOUT$"))]
            rows[label] = {"rc": seen["returncode"], "prompt_seen_s": seen["prompt_seen_s"], "console_opens": opened,
                           "left": leftovers(profile["temp"]), "unchanged": profile_tree(profile["home"]) == before,
                           "powershell_own": [e[0] for e in tree(profile["home"]) if own_cache(e[0])],
                           "tail": [line for line in seen["output"].splitlines() if line.strip()][-3:]}
            assert leftovers(profile["temp"]) == [] and profile_tree(profile["home"]) == before and not opened, rows[label]
            if label == "no console":
                assert seen["returncode"] == 3 and "No console to ask the question" in seen["output"], rows[label]
                assert "ONE-COMMAND INSTALL" in seen["output"]
            elif label == "n":
                assert seen["prompt_seen_s"] is not None and seen["returncode"] == 3, rows[label]
                assert "Not confirmed" in seen["output"]
            else:
                assert seen["prompt_seen_s"] is not None and seen["returncode"] == 130, rows[label]
        results[shell_name(shell)] = rows
    measure("install_ps1_console", **results)


# r4 (Codex W6, non-blocking): a test bootstrap served AS memory_os_bootstrap.py, verified by its SHA-256 like any
# bootstrap, that goes through the WHOLE stub: it records, in main(), what the stub seeded in _OWN, how many times main()
# ran, its module name and argv, then returns W6_STUB_RC (or waits for Ctrl+C when W6_STUB_WAIT is set and then
# returns 0, so that the 130 is PowerShell's own). Its __main__ block must never run (the stub loads it as a module).
STUB_BOOTSTRAP = r"""
import hashlib, json, os, sys, time
_OWN = {}
_CALLS = []


def _note(record):
    with open(os.environ["W6_STUB_OUT"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def main():
    _CALLS.append(len(_CALLS) + 1)
    path = os.path.abspath(__file__)
    with open(path, "rb") as handle:
        data = handle.read()
    module = sys.modules.get(__name__)
    _note({"event": "main", "calls": len(_CALLS), "own": dict(_OWN), "name": __name__, "file": __file__,
           "argv": sys.argv, "registered": module is not None and module.__dict__ is globals(),
           "on_disk": {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
           "flags": [sys.flags.isolated, sys.flags.no_site, sys.flags.dont_write_bytecode]})
    if os.environ.get("W6_STUB_WAIT"):
        print("W6-STUB-WAITING", flush=True)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                time.sleep(0.1)
        except KeyboardInterrupt:
            _note({"event": "interrupted"})
            return 0
    return int(os.environ.get("W6_STUB_RC", "0"))


if __name__ == "__main__":
    _note({"event": "__main__ block"})
    sys.exit(main())
"""


def test_windows_r4_the_stub_runs_the_verified_bytes_through_main(tmp_path, release):
    """Under 5.1 and 7, through the REAL stub of install.ps1 (only $ReleaseBase rewritten): a test bootstrap verified
    by its SHA-256 is loaded as the module memory_os_bootstrap, its _OWN holds the verified path, size and digest when
    main() runs, main() runs exactly once (never the __main__ block), argv is the path then the route; its codes 0, 1
    and 3 come out of install.ps1 unchanged (code 1 with the binary marker '*' in SHA256SUMS); Ctrl+C in a pseudo
    console → 130 even though the bootstrap then returns 0. Then the REAL filled bootstrap, served as is (no audit
    wrapper), goes through the stub to its preview without a console: code 3, its own digest, size and path shown."""
    data = STUB_BOOTSTRAP.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    results = {}
    for shell in shells():
        rows = {}
        for label in ("rc 0", "rc 1", "rc 3", "ctrl+c", "real bootstrap"):
            case = tmp_path / f"{shell_name(shell)}-{label.replace('+', '').replace(' ', '-')}"
            case.mkdir()
            profile = _profile(case)
            dirs, _ = _path_with_python_and_uv(case)
            out = case / "stub.jsonl"
            if label == "real bootstrap":
                served = release.bootstrap.read_bytes()
                files = {"memory_os_bootstrap.py": served, "SHA256SUMS": sums_for(served)}
                args = ["--clients", "vscode", "--wheelhouse", str(_wheelhouse())]
            else:
                served = data
                files = {"memory_os_bootstrap.py": data,
                         "SHA256SUMS": sums_for(data, "*memory_os_bootstrap.py" if label == "rc 1" else
                                                "memory_os_bootstrap.py")}
                args = ["--clients", "vscode"]
            extra = {"W6_STUB_OUT": str(out)}
            if label.startswith("rc "):
                extra["W6_STUB_RC"] = label[3:]
            elif label == "ctrl+c":
                extra["W6_STUB_WAIT"] = "1"
            env = _env(profile, path_dirs=dirs, extra=extra)
            server = Server(files)
            before = profile_tree(profile["home"])
            try:
                script = ps1_copy(case, server.base)
                if label == "ctrl+c":
                    seen = conpty_run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                                      env=env, cwd=str(case), wait_for="W6-STUB-WAITING", answer=b"\x03")
                else:
                    done = run_ps1(shell, script, args, env=env)
                    seen = {"returncode": done.returncode, "output": done.stdout + done.stderr, "prompt_seen_s": None,
                            "elapsed_s": done.elapsed}
            finally:
                server.close()
            events = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
            calls = [e for e in events if e["event"] == "main"]
            row = {"rc": seen["returncode"], "elapsed_s": seen.get("elapsed_s"), "requests": sorted(server.log),
                   "events": [e["event"] for e in events], "left": leftovers(profile["temp"]),
                   "unchanged": profile_tree(profile["home"]) == before}
            if calls:
                row.update(own=calls[0]["own"], on_disk=calls[0]["on_disk"], name=calls[0]["name"],
                           argv=calls[0]["argv"], registered=calls[0]["registered"], flags=calls[0]["flags"])
            rows[label] = row
            assert sorted(server.log) == ["/SHA256SUMS", "/memory_os_bootstrap.py"], row
            assert leftovers(profile["temp"]) == [] and profile_tree(profile["home"]) == before, row
            flat = seen["output"].replace("\r", "").replace("\n", "")      # a pseudo console may break long lines
            assert f"memory_os_bootstrap.py verified: SHA-256 {hashlib.sha256(served).hexdigest()}" in flat, row
            if label == "real bootstrap":
                text = seen["output"]
                row["tail"] = [line for line in text.splitlines() if line.strip()][-3:]
                assert seen["returncode"] == 3 and events == [], row
                assert "No console to ask the question" in text and "ONE-COMMAND INSTALL" in text, row
                assert f"bootstrap sha256 : {hashlib.sha256(served).hexdigest()}" in text, row
                own = re.search(r"- bootstrap \(this script\) \| [^|]* \| (\d+) \| [^|]* \| ([^|]+?) \| already acquired",
                                text)
                assert own and int(own.group(1)) == len(served), row
                row["own_path"] = own.group(2)
                assert os.path.dirname(os.path.dirname(own.group(2))) == str(profile["temp"]), row
                assert os.path.basename(own.group(2)) == "memory_os_bootstrap.py", row
                assert os.path.basename(os.path.dirname(own.group(2))).startswith("memory-os-install-"), row
                continue
            assert len(calls) == 1 and calls[0]["calls"] == 1 and "__main__ block" not in row["events"], row
            path = calls[0]["own"].get("path")
            assert calls[0]["own"] == {"path": path, "size": len(data), "sha256": digest}, row
            assert calls[0]["on_disk"] == calls[0]["own"], row          # _OWN is the verified file, as found by main()
            assert os.path.dirname(os.path.dirname(path)) == str(profile["temp"]), row
            assert os.path.basename(os.path.dirname(path)).startswith("memory-os-install-"), row
            assert calls[0]["name"] == "memory_os_bootstrap" and calls[0]["registered"] is True, row
            assert calls[0]["flags"] == [1, 1, 1], row
            assert calls[0]["argv"] == [path, "--interactive", "--uv", str(case / "uvbin" / "uv.exe"), "--cpython",
                                        "3.11", "--clients", "vscode"], row
            if label == "ctrl+c":
                row["prompt_seen_s"] = seen["prompt_seen_s"]
                assert seen["prompt_seen_s"] is not None and seen["returncode"] == 130, (row, seen["output"][-3000:])
                # Codex W6 r5 (non-blocking): the interruption is received by main() itself, which then returns.
                assert row["events"] == ["main", "interrupted"], row
            else:
                assert seen["returncode"] == int(label[3:]), (row, seen["output"][-3000:])
        results[shell_name(shell)] = rows
    measure("install_ps1_stub_positive", bootstrap_sha256=digest, bootstrap_size=len(data), **results)


# --------------------------------------------------------------------------------------------- Windows: README
CANARY = r'''
$out = [Environment]::GetEnvironmentVariable('W6_CANARY', 'Process')
[IO.File]::WriteAllText($out, ($args -join ' '))
exit 0
'''
CANARY_7 = CANARY.replace("exit 0", "exit 7")    # install.ps1 ending with a code of its own (propagation measured)
MANUAL_BEGIN, MANUAL_END = "<!-- memory-os-ai:windows-manual -->", "<!-- /memory-os-ai:windows-manual -->"


def readme_manual() -> list:
    text = README.read_text(encoding="utf-8")
    block = text[text.index(MANUAL_BEGIN) + len(MANUAL_BEGIN):text.index(MANUAL_END)].strip()
    assert block.startswith("```powershell\n") and block.endswith("\n```"), block
    lines = block[len("```powershell\n"):-len("\n```")].splitlines()
    assert len(lines) == 3, lines
    return lines


def test_windows_the_readme_command_runs_only_a_complete_https_download(tmp_path):
    """The exact README command (only its URL replaced by the test server), under 5.1 and 7: complete → run; cut
    download → curl.exe fails, not run; redirect to HTTP → refused, not run; its directory removed every time."""
    command = readme_command()
    url = RELEASE_URL.search(command).group(0)
    results = {}
    codes = {"complete": 0, "install.ps1 fails (1)": 1, "declined or no console (3)": 3, "truncated": 0, "redirect": 0}
    for shell in shells():
        rows = {}
        for label, code in codes.items():
            case = tmp_path / f"{shell_name(shell)}-{label.split(' ')[0]}-{code}"
            case.mkdir()
            profile = _profile(case)
            plain = Server({"install.ps1": CANARY.encode("ascii")}, tls=False)
            served = CANARY.replace("exit 0", f"exit {code}").encode("ascii")
            server = Server({"install.ps1": served + b"# " + b"x" * 4096 + b"\n"}, redirect_to=plain.base)
            prefix = {"truncated": "truncated/", "redirect": "redirect/"}.get(label, "")
            text = command.replace(url, f"{server.base}{prefix}install.ps1")
            assert text.replace(f"{server.base}{prefix}install.ps1", url) == command
            canary = case / "canary.txt"
            env = _env(profile, extra={"W6_CANARY": str(canary)})
            encoded = base64.b64encode(text.encode("utf-16-le")).decode("ascii")
            try:
                done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
                                      cwd=str(case))
            finally:
                server.close()
                plain.close()
            rows[label] = {"rc": done.returncode, "ran": canary.exists(), "https": server.log, "http": plain.log,
                           "left": leftovers(profile["temp"]), "stderr": done.stderr.strip().splitlines()[-1:]}
            assert leftovers(profile["temp"]) == [], rows[label]
            if label == "complete":
                assert canary.exists() and done.returncode == 0, rows[label]
            elif label in ("truncated", "redirect"):
                assert not canary.exists() and plain.log == [] and done.returncode != 0, rows[label]
                assert re.search(r"download failed \(curl\.exe \d+\)", done.stderr), rows[label]
            else:          # Codex W6 r3, bloquant 2: install.ps1's failure is the command's failure, never 0
                assert canary.exists() and done.returncode != 0, rows[label]
                assert f"install.ps1 stopped (code {code})" in done.stderr, rows[label]
        results[shell_name(shell)] = rows
    measure("readme_command", command=command, **results)


def test_windows_the_readme_command_pasted_in_a_console_keeps_it_open(tmp_path):
    """Romain's decision (code != 0, never 0, on a failed download): the README line PASTED into an interactive
    console (a pseudo console running PowerShell 5.1, then 7): a cut or redirected download shows its error, runs
    nothing, removes the directory and leaves the console open with $LASTEXITCODE = curl.exe's code; a complete one
    runs install.ps1 and leaves its code (7 here) in $LASTEXITCODE."""
    command = readme_command()
    url = RELEASE_URL.search(command).group(0)
    marker = "Write-Output ('AL' + 'IVE:' + $LASTEXITCODE + ':' + (Test-Path -LiteralPath $d))\r"
    results = {}
    for shell in shells():
        rows = {}
        for label in ("complete", "truncated", "redirect"):
            case = tmp_path / f"{shell_name(shell)}-paste-{label}"
            case.mkdir()
            profile = _profile(case)
            plain = Server({"install.ps1": CANARY.encode("ascii")}, tls=False)
            server = Server({"install.ps1": CANARY_7.encode("ascii") + b"# " + b"x" * 4096 + b"\n"},
                            redirect_to=plain.base)
            prefix = {"complete": "", "truncated": "truncated/", "redirect": "redirect/"}[label]
            text = command.replace(url, f"{server.base}{prefix}install.ps1")
            canary = case / "canary.txt"
            try:
                seen = conpty_run([shell, "-NoProfile", "-NoLogo"], env=_env(profile, extra={"W6_CANARY": str(canary)}),
                                  cwd=str(case), wait_for="PS ", answer=(text + "\r" + marker).encode("utf-8"),
                                  then=[("ALIVE:", b"exit\r")], timeout=180)
            finally:
                server.close()
                plain.close()
            found = re.search(r"ALIVE:(-?\d*):(True|False)", seen["output"].replace("\r", "").replace("\n", ""))
            flat = seen["output"].replace("\r", "").replace("\n", "")
            # the PRODUCED message (a number in place of $LASTEXITCODE), never the echo of the pasted line
            shown = re.search(r"download failed \(curl\.exe \d+\)|install\.ps1 stopped \(code \d+\)", flat)
            rows[label] = {"alive": found.group(0) if found else None, "ran": canary.exists(),
                           "error_shown": shown.group(0) if shown else None, "left": leftovers(profile["temp"]),
                           "rc": seen["returncode"]}
            assert found is not None and found.group(2) == "False", (rows[label], seen["output"][-2000:])
            assert leftovers(profile["temp"]) == [] and plain.log == [], rows[label]
            if label == "complete":
                assert canary.exists() and found.group(1) == "7", rows[label]
                assert rows[label]["error_shown"] == "install.ps1 stopped (code 7)", rows[label]
            else:
                assert not canary.exists() and found.group(1) not in ("", "0"), rows[label]
                assert rows[label]["error_shown"] == f"download failed (curl.exe {found.group(1)})", rows[label]
        results[shell_name(shell)] = rows
    measure("readme_command_pasted", **results)


PYTHON_CANARY = (b"import json, os, sys\nopen(os.environ['W6_CANARY'], 'w').write(json.dumps(sys.argv[1:]))\n"
                 b"sys.exit(3)\n")


def test_windows_the_manual_route_runs_only_a_verified_bootstrap(tmp_path):
    """Romain's decision: the manual Windows route of the README (exact text; only the release URL replaced), under
    5.1 and 7: complete with the right SHA-256 → the preview line runs the bootstrap (a canary) with its options;
    wrong checksum, cut download → stopped with an error, the bootstrap not run."""
    function, preview, _ = readme_manual()
    assert "--apply" not in preview and "# preview" in preview
    url = "https://github.com/RoaminS/Memory-os-ai/releases/latest/download"
    assert function.count(url) == 1
    results = {}
    for shell in shells():
        rows = {}
        for label in ("complete", "mismatch", "truncated", "store alias only", "store alias first"):
            case = tmp_path / f"{shell_name(shell)}-manual-{label.replace(' ', '-')}"
            case.mkdir()
            profile = _profile(case)
            dirs, _ = _path_with_python_and_uv(case, python=label != "store alias only",
                                               alias=label.startswith("store alias"))
            sums = sums_for(PYTHON_CANARY + (b"#" if label == "mismatch" else b""))
            server = Server({"memory_os_bootstrap.py": PYTHON_CANARY, "SHA256SUMS": sums})
            base = (server.base + ("truncated" if label == "truncated" else "")).rstrip("/")
            text = function.replace(url, base) + "\n" + preview
            canary = case / "canary.json"
            try:
                done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-EncodedCommand",
                                       base64.b64encode(text.encode("utf-16-le")).decode("ascii")],
                                      env=_env(profile, path_dirs=dirs, extra={"W6_CANARY": str(canary)}),
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
                                      cwd=str(case))
            finally:
                server.close()
            ran = json.loads(canary.read_text()) if canary.exists() else None
            rows[label] = {"rc": done.returncode, "ran": ran, "requests": server.log,
                           "stderr": done.stderr.strip().splitlines()[-1:]}
            if label in ("complete", "store alias first"):
                assert ran is not None and ran[0] == "--uv" and ran[1].lower().endswith("uv.exe"), rows[label]
                assert ran[2:] == ["--profile", "lexical", "--cpython", "3.11"], rows[label]
            elif label == "store alias only":
                assert ran is None and done.returncode != 0, rows[label]
                assert "other than the Microsoft Store alias" in done.stderr, rows[label]
            else:
                assert ran is None and done.returncode != 0, rows[label]
                assert ("checksum mismatch" if label == "mismatch" else "download of") in done.stderr, rows[label]
        results[shell_name(shell)] = rows
    measure("readme_manual_route", **results)

# --------------------------------------------------------------------------------------------- Windows: B1, B2 (r1)
PRIVATE_BEGIN, PRIVATE_END = "# ---- BEGIN New-MemoryOsPrivateDirectory", "# ---- END New-MemoryOsPrivateDirectory"


def read_sddl(path) -> str | None:
    """Owner and DACL of ``path`` as SDDL (GetNamedSecurityInfoW), or None when it cannot be read."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD] + [ctypes.c_void_p] * 5
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor, text = ctypes.c_void_p(), ctypes.c_void_p()
    if advapi32.GetNamedSecurityInfoW(str(path), 1, 0x5, None, None, None, None, ctypes.byref(descriptor)) != 0:
        return None
    try:
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x5, ctypes.byref(text),
                                                                              ctypes.byref(wintypes.ULONG())):
            return None
        return ctypes.wstring_at(text.value)
    finally:
        kernel32.LocalFree(descriptor)
        if text.value:
            kernel32.LocalFree(text)


class Observer:
    """Watches ``root`` as fast as it can and records the FIRST owner/DACL seen of each new ``prefix*`` entry."""

    def __init__(self, root: Path, prefix: str):
        self.root, self.prefix, self.first, self.stop = root, prefix, {}, threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                names = os.listdir(self.root)
            except OSError:
                continue
            for name in names:
                if name.startswith(self.prefix) and name not in self.first:
                    sddl = read_sddl(self.root / name)
                    if sddl:
                        self.first[name] = sddl

    def close(self) -> dict:
        self.stop.set()
        self.thread.join(10)
        return dict(self.first)


def everyone_temp(base: Path, rights: str = "F", sid: str = "S-1-1-0", name: str = "shared-temp") -> Path:
    """A TEMP whose inheritable DACL grants ``sid`` (Everyone by default) ``rights``: a directory carrying an INHERITED
    DACL shows that entry (WD for Everyone). Full control (F) makes it an unsafe anchor (Codex W6 r2); read and
    execute (RX) keeps it safe while still showing an inherited entry."""
    temp = base / name
    temp.mkdir(parents=True)
    subprocess.run(["icacls", str(temp), "/grant", f"*{sid}:(OI)(CI)({rights})"], check=True, capture_output=True)
    return temp


def private_sddl(sddl: str, sid: str) -> bool:
    dacl = sddl.split("D:", 1)[1] if sddl and "D:" in sddl else ""
    aces = re.findall(r"\(([^)]*)\)", dacl)
    owner = sddl.split("G:", 1)[0].split("D:", 1)[0][2:] if sddl.startswith("O:") else None
    alias = {"LA": sid if sid.endswith("-500") else None}.get(owner, owner)
    return (alias == sid and dacl.startswith("P") and len(aces) == 1 and aces[0].startswith("A;OICI;FA;;;")
            and aces[0].split(";")[5] in (sid, "LA" if sid.endswith("-500") else sid) and "WD" not in sddl)


def private_function_script(directory: Path) -> Path:
    """The function New-MemoryOsPrivateDirectory of install.ps1, as written there, in a script that runs it once."""
    text = INSTALL_PS1.read_text(encoding="ascii")
    function = text[text.index(PRIVATE_BEGIN):text.index(PRIVATE_END)]
    script = directory / "private-directory.ps1"
    script.write_text("Set-StrictMode -Version 2.0\n$ErrorActionPreference = 'Stop'\n" + function
                      + "$r = New-MemoryOsPrivateDirectory $args[0] $args[1] @{ Created = $false }\n"
                      + "[Console]::Out.WriteLine('RESULT ' + $r.Created + '|' + $r.Reason)\n", encoding="ascii")
    return script


def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def test_windows_b1_the_private_directory_function_refuses_and_creates(tmp_path, record_property):
    """B1, the function of install.ps1 as written, under 5.1 and 7: a new path → created, owned by this user, DACL
    protected with one rule from the creation; refused, nothing created or changed: an existing directory, an existing
    file, a dangling junction at the path, a base that is or traverses a junction."""
    sid = my_sid()
    results, seconds = {}, {}
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        script = private_function_script(case)
        timed = seconds[shell_name(shell)] = []        # W7-P1b r2: per call, to characterise the P1 slowness
        base = everyone_temp(case)
        elsewhere = case / "elsewhere"
        elsewhere.mkdir()
        (base / "existing-dir").mkdir()
        (base / "existing-file").write_text("x")
        junction(base / "dangling", case / "gone")
        junction(case / "linked-temp", base)
        before = {name: read_sddl(base / name) for name in ("existing-dir", "existing-file")}

        def run(base_dir, path):
            began = time.monotonic()
            try:
                done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                                       str(base_dir), str(path)], capture_output=True, text=True, timeout=120,
                                      stdin=subprocess.DEVNULL, env=_env(_profile(case)))
            finally:
                timed.append(round(time.monotonic() - began, 3))
                measure("b1_private_directory_function_call", shell=shell_name(shell), seconds=timed[-1])
                # in the JUnit report too (P1 does not show the output of a passing test): the same profile serves
                # the 6 calls of a shell, so a first-call cost and a per-call cost can be told apart
                record_property("b1_call_seconds", f"{shell_name(shell)}:{len(timed)}:{timed[-1]}")
            line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT ")), "RESULT ?|" + done.stderr)
            return line[len("RESULT "):].split("|", 1)
        rows = {}
        rows["new"] = run(base, base / "new-private")
        rows["new_sddl"] = read_sddl(base / "new-private")
        rows["existing dir"] = run(base, base / "existing-dir")
        rows["existing file"] = run(base, base / "existing-file")
        rows["dangling junction"] = run(base, base / "dangling" )
        rows["base is a junction"] = run(case / "linked-temp", case / "linked-temp" / "x")
        rows["base traverses a junction"] = run(case / "linked-temp" / "existing-dir", case / "linked-temp" / "existing-dir" / "y")
        results[shell_name(shell)] = rows
        assert rows["new"] == ["True", ""] and private_sddl(rows["new_sddl"], sid), rows
        for label in ("existing dir", "existing file", "dangling junction"):
            assert rows[label][0] == "False" and "already exists" in rows[label][1], (label, rows[label])
        for label in ("base is a junction", "base traverses a junction"):
            assert rows[label][0] == "False" and "reparse point" in rows[label][1], (label, rows[label])
        assert not (case / "gone").exists() and not (base / "x").exists() and not (base / "existing-dir" / "y").exists()
        assert {name: read_sddl(base / name) for name in before} == before
    measure("b1_private_directory_function", sid=sid, seconds=seconds, **results)


CONTROL = r"""
$d = Join-Path $env:TEMP 'memory-os-install-control'
New-Item -ItemType Directory -Path $d | Out-Null
Start-Sleep -Milliseconds 1500
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($me, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
Set-Acl -LiteralPath $d -AclObject $acl
"""


def test_windows_b1_install_ps1_dir_is_private_from_its_creation(tmp_path):
    """B1: under a TEMP whose inherited DACL grants Everyone READ (a safe anchor, r2), a watcher reads the DACL of the
    private directory of install.ps1 the first time it sees it: protected, this user alone, no Everyone, under 5.1
    and 7. Control: the old way (New-Item, then Set-Acl) IS seen with the inherited Everyone rule by the same watcher.
    A TEMP that is a junction: refused before any download."""
    sid = my_sid()
    results = {}
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        profile = _profile(case)
        temp = everyone_temp(case, rights="RX")
        profile["temp"] = temp
        dirs, _ = _path_with_python_and_uv(case)
        server = Server(_probe_release(case))
        try:
            script = ps1_copy(case, server.base)
            env = _env(profile, path_dirs=dirs, extra={"W6_PROBE_OUT": str(case / "probe.json"), "W6_PROBE_RC": "3"})
            watcher = Observer(temp, "memory-os-install-")
            done = run_ps1(shell, script, [], env=env)
            first = watcher.close()
            control_script = case / "control.ps1"
            control_script.write_text(CONTROL, encoding="ascii")
            watcher = Observer(temp, "memory-os-install-control")
            subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(control_script)], env=env,
                           capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
            control = watcher.close()
            linked = case / "linked-temp"
            junction(linked, temp)
            requests_before = len(server.log)
            refused = run_ps1(shell, script, [], env={**env, "TEMP": str(linked), "TMP": str(linked)}, timeout=180)
            junction_requests = len(server.log) - requests_before
        finally:
            server.close()
        results[shell_name(shell)] = {"rc": done.returncode, "first_seen": first, "control_first_seen": control,
                                      "junction_rc": refused.returncode, "junction_requests": junction_requests,
                                      "junction_stderr": refused.stderr.strip().splitlines()[-1:]}
        assert done.returncode == 3 and len(first) == 1, results[shell_name(shell)]
        assert all(private_sddl(sddl, sid) for sddl in first.values()), first
        assert control and all("WD" in sddl for sddl in control.values()), control      # the watcher discriminates
        assert refused.returncode == 1 and junction_requests == 0, results[shell_name(shell)]
        assert ("reparse point" in refused.stderr or "not a safe anchor" in refused.stderr) and [
            p for p in temp.iterdir() if p.name.startswith(
            "memory-os-install-") and p.name != "memory-os-install-control"] == []
    measure("b1_install_ps1_private_from_creation", sid=sid, **results)


def test_windows_b2_incomplete_answers_in_a_pseudo_console_are_no(tmp_path):
    """B2 on a real console (pseudo console): y then Ctrl+Z then Enter, y then Ctrl+C, a line longer than the limit,
    a fullwidth y, an ideographic space after y: never a yes; the plain ``yes`` stays a yes."""
    profile = _profile(tmp_path)
    reader = tmp_path / "reader.py"
    reader.write_text("import importlib.util, sys\n"
                      f"spec = importlib.util.spec_from_file_location('b', {str(BOOTSTRAP)!r})\n"
                      "b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)\n"
                      "import signal; signal.signal(signal.SIGINT, lambda *a: None)\n"
                      "c = b.open_console()\n"
                      "c.write('Answer [y/N] ')\n"
                      "try:\n    answer = c.readline()\nexcept BaseException as exc:\n    answer = type(exc).__name__\n"
                      "print('ANSWER=' + ascii(answer) + ' CONFIRMED=' + str(b.confirmed(answer)), flush=True)\n",
                      encoding="utf-8")
    cases = {"yes": "yes\r".encode(), "y Ctrl+Z Enter": b"y\x1a\r", "y Ctrl+C": b"y\x03",
             "y + 1100 spaces + n": b"y" + b" " * 1100 + b"n\r", "fullwidth y": "ｙ\r".encode("utf-8"),
             "y + ideographic space": "y　\r".encode("utf-8")}
    results = {}
    for label, keys in cases.items():
        seen = conpty_run([sys.executable, "-I", "-B", str(reader)], env=_env(profile), cwd=str(tmp_path),
                          wait_for="[y/N]", answer=keys, timeout=120)
        found = re.search(r"ANSWER=(.*?) CONFIRMED=(True|False)", seen["output"].replace("\r", "").replace("\n", ""))
        line = found.group(0) if found else None
        results[label] = {"rc": seen["returncode"], "line": line}
        assert line is not None, (label, seen["output"][-2000:])
        assert line.endswith("CONFIRMED=True") is (label == "yes"), (label, line)
    measure("b2_pseudo_console_answers", **results)


# The README command with the private directory created by the creation call (B1), MEASURED here as an option; the
# README keeps its text until the decision (Codex W6 r1: one readable command for 5.1 and 7, or a decision).
README_CANDIDATE = (
    "$u = [Security.Principal.WindowsIdentity]::GetCurrent().User; $s = New-Object Security.AccessControl."
    "DirectorySecurity; $s.SetOwner($u); $s.SetAccessRuleProtection($true, $false); $s.AddAccessRule((New-Object "
    "Security.AccessControl.FileSystemAccessRule($u, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', "
    "'Allow'))); $d = Join-Path $env:TEMP ('memory-os-install-' + [guid]::NewGuid().ToString('N')); if (Test-Path "
    "-LiteralPath $d) { throw \"$d exists\" }; if ($PSVersionTable.PSEdition -eq 'Core') { $null = "
    "[IO.FileSystemAclExtensions]::CreateDirectory($s, $d) } else { $null = [IO.Directory]::CreateDirectory($d, $s) }; "
    "try { $a = Get-Acl -LiteralPath $d; if ($a.GetOwner([Security.Principal.SecurityIdentifier]) -ne $u -or -not "
    "$a.AreAccessRulesProtected -or @($a.Access).Count -ne 1) { throw \"$d is not private\" }; $f = Join-Path $d "
    "'install.ps1'; Remove-Item -LiteralPath Env:SSLKEYLOGFILE -ErrorAction SilentlyContinue; curl.exe -q -fsSL "
    "--proto '=https' --proto-redir '=https' --tlsv1.2 -o $f "
    "https://github.com/RoaminS/Memory-os-ai/releases/download/v4.3.0/install.ps1; if ($LASTEXITCODE -eq 0) { "
    "powershell -NoProfile -ExecutionPolicy Bypass -File $f } } finally { Remove-Item -LiteralPath $d -Recurse -Force "
    "-ErrorAction SilentlyContinue }")


def test_windows_readme_candidate_with_a_private_directory_is_measured(tmp_path):
    """MEASURE of an option (B1 for the README): the candidate one-line command, 5.1 and 7, under a TEMP granting
    Everyone: its directory seen private from its creation by the watcher; complete → run; cut → not run; redirect
    to HTTP → not run; directory removed. Its length is recorded (readability is a decision)."""
    sid = my_sid()
    url = RELEASE_URL.search(README_CANDIDATE).group(0)
    results = {"length": len(README_CANDIDATE), "published_length": len(readme_command())}
    for shell in shells():
        rows = {}
        for label in ("complete", "truncated", "redirect"):
            case = tmp_path / f"{shell_name(shell)}-{label}"
            case.mkdir()
            profile = _profile(case)
            temp = everyone_temp(case)
            profile["temp"] = temp
            plain = Server({"install.ps1": CANARY.encode("ascii")}, tls=False)
            server = Server({"install.ps1": CANARY.encode("ascii") + b"# " + b"x" * 4096 + b"\n"},
                            redirect_to=plain.base)
            prefix = {"complete": "", "truncated": "truncated/", "redirect": "redirect/"}[label]
            text = README_CANDIDATE.replace(url, f"{server.base}{prefix}install.ps1")
            canary = case / "canary.txt"
            env = _env(profile, extra={"W6_CANARY": str(canary)})
            watcher = Observer(temp, "memory-os-install-")
            try:
                done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-EncodedCommand",
                                       base64.b64encode(text.encode("utf-16-le")).decode("ascii")], env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
                                      cwd=str(case))
            finally:
                first = watcher.close()
                server.close()
                plain.close()
            rows[label] = {"rc": done.returncode, "ran": canary.exists(), "first_seen_private":
                           [private_sddl(sddl, sid) for sddl in first.values()], "left": leftovers(temp),
                           "stderr": done.stderr.strip().splitlines()[-1:]}
            assert leftovers(temp) == [] and first and all(rows[label]["first_seen_private"]), rows[label]
            assert canary.exists() is (label == "complete") and plain.log == [], rows[label]
        results[shell_name(shell)] = rows
    measure("readme_candidate", candidate=README_CANDIDATE, **results)


# --------------------------------------------------------------------------------------------- Windows: B1 r2 (anchor)
def anchor_script(directory: Path) -> Path:
    """Test-MemoryOsTempAnchor of install.ps1, as written there, in a script that judges each argument; then, for the
    measure, the owner and the access list (SDDL) of each folder of the first argument's chain."""
    text = INSTALL_PS1.read_text(encoding="ascii")
    functions = text[text.index(PRIVATE_BEGIN):text.index(PRIVATE_END)]
    script = directory / "anchor.ps1"
    script.write_text("Set-StrictMode -Version 2.0\n$ErrorActionPreference = 'Stop'\n" + functions
                      + "foreach ($p in $args) { $r = Test-MemoryOsTempAnchor $p; "
                        "[Console]::Out.WriteLine('ANCHOR ' + $p + '|' + $r) }\n"
                      + "$c = $args[0]; while ($c) { [Console]::Out.WriteLine('CHAIN ' + $c + '|' + "
                        "(Get-Acl -LiteralPath $c).Sddl); $c = [IO.Path]::GetDirectoryName($c) }\n", encoding="ascii")
    return script


def run_anchor(shell, script, *paths) -> tuple:
    done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *map(str, paths)],
                          capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                          env=_env(_profile(script.parent / "anchor-profile")))
    verdicts = dict(line[len("ANCHOR "):].split("|", 1) for line in done.stdout.splitlines()
                    if line.startswith("ANCHOR "))
    chain = [line[len("CHAIN "):].split("|", 1) for line in done.stdout.splitlines() if line.startswith("CHAIN ")]
    assert done.returncode == 0 and len(verdicts) == len(paths), done.stderr
    return verdicts, chain


def default_temp() -> Path:
    """The default %TEMP% of this account: its profile as Windows records it (ProfileList of its SID in the registry,
    never the environment, which this test session moves) + AppData\\Local\\Temp. (Run df7f546: the known folder read
    through a child process followed the moved %USERPROFILE%.)"""
    import winreg
    key = "\\".join(["SOFTWARE", "Microsoft", "Windows NT", "CurrentVersion", "ProfileList", my_sid()])
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
        profile = winreg.QueryValueEx(handle, "ProfileImagePath")[0]
    temp = Path(winreg.ExpandEnvironmentStrings(profile)) / "AppData" / "Local" / "Temp"
    assert temp.is_dir(), temp
    return temp


def test_windows_b1r2_the_anchor_rule(tmp_path):
    """The anchor rule of install.ps1, as written, under 5.1 and 7: the default %TEMP% (LocalApplicationData\\Temp) and
    its chain pass (measured, access list of each folder recorded); refused: Everyone full control, Everyone modify
    (DELETE), Everyone delete-child only (DC), a parent granting Everyone delete-child, Everyone full control next to a
    Deny for Everyone; accepted: Everyone read and execute, an inherit-only full control for Everyone (children only:
    the private directory protects its own DACL), CREATOR OWNER full control."""
    default = default_temp()
    results = {"default": str(default)}
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        script = anchor_script(case)
        temps = {
            "everyone F": everyone_temp(case, "F", name="t-f"),
            "everyone M": everyone_temp(case, "M", name="t-m"),
            "everyone DC": everyone_temp(case, "DC", name="t-dc"),
            "everyone RX": everyone_temp(case, "RX", name="t-rx"),
            "everyone WD": everyone_temp(case, "WD", name="t-wd"),          # r3 (a): FILE_WRITE_DATA / ADD_FILE
            "everyone WA": everyone_temp(case, "WA", name="t-wa"),          # FILE_WRITE_ATTRIBUTES
            "everyone WEA": everyone_temp(case, "WEA", name="t-wea"),       # FILE_WRITE_EA
            "everyone AD": everyone_temp(case, "AD", name="t-ad"),          # FILE_ADD_SUBDIRECTORY alone: admitted
        }
        callback = case / "t-callback"                                       # r3 (b): a conditional (callback) entry
        callback.mkdir()
        set_dacl(callback, f"D:P(A;OICI;FA;;;{my_sid()})(XA;OICI;FA;;;WD;(Member_of {{SID(BA)}}))")
        temps["callback entry"] = callback
        inherit_only = case / "t-io"
        inherit_only.mkdir()
        subprocess.run(["icacls", str(inherit_only), "/grant", "*S-1-1-0:(OI)(CI)(IO)(F)"], check=True,
                       capture_output=True)
        temps["everyone inherit-only F"] = inherit_only
        creator = case / "t-co"
        creator.mkdir()
        subprocess.run(["icacls", str(creator), "/grant", "*S-1-3-0:(OI)(CI)(F)"], check=True, capture_output=True)
        temps["creator owner F"] = creator
        parent = everyone_temp(case, "DC", name="p-dc")
        (parent / "temp").mkdir()
        subprocess.run(["icacls", str(parent / "temp"), "/inheritance:r", "/grant", f"*{my_sid()}:(OI)(CI)(F)"],
                       check=True, capture_output=True)                          # the child alone grants nothing
        temps["parent grants delete-child"] = parent / "temp"
        denied = everyone_temp(case, "F", name="t-deny")
        subprocess.run(["icacls", str(denied), "/deny", "*S-1-1-0:(DE)"], check=True, capture_output=True)
        temps["everyone F with a Deny"] = denied
        verdicts, chain = run_anchor(shell, script, default, *temps.values())
        by_label = {label: verdicts[str(path)] for label, path in temps.items()}
        results[shell_name(shell)] = {"default": verdicts[str(default)], "default_chain": chain, **by_label}
        assert verdicts[str(default)] == "", (verdicts[str(default)], chain)
        for label in ("everyone F", "everyone M", "everyone DC", "parent grants delete-child", "everyone F with a Deny",
                      "everyone WD", "everyone WA", "everyone WEA"):
            assert by_label[label] and "S-1-1-0" in by_label[label], (label, by_label[label])
        assert "unsupported type" in by_label["callback entry"] or "cannot be read" in by_label["callback entry"], \
            by_label["callback entry"]
        assert by_label["parent grants delete-child"].startswith(str(parent) + " grants S-1-1-0")
        for label in ("everyone RX", "everyone inherit-only F", "creator owner F", "everyone AD"):
            assert by_label[label] == "", (label, by_label[label])
    measure("b1r2_anchor_rule", **results)


ADVERSARY = r"""
import ctypes, json, os, sys
from ctypes import wintypes
user = sys.stdin.readline().rstrip("\n")
password = sys.stdin.readline().rstrip("\n")
actions = json.loads(sys.argv[1])
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
token = wintypes.HANDLE()
logon = None
for kind in (2, 3):  # LOGON32_LOGON_INTERACTIVE, then NETWORK
    if advapi32.LogonUserW(user, ".", password, kind, 0, ctypes.byref(token)):
        logon = kind
        break
del password
if logon is None:
    print(json.dumps({"logon": None, "error": ctypes.get_last_error()}))
    sys.exit(2)
if not advapi32.ImpersonateLoggedOnUser(token):
    print(json.dumps({"logon": logon, "impersonate_error": ctypes.get_last_error()}))
    sys.exit(2)
name = ctypes.create_unicode_buffer(256)
size = wintypes.DWORD(256)
advapi32.GetUserNameW(name, ctypes.byref(size))
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.HANDLE]
kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def delete_handle(path):
    # The most an account holding FILE_DELETE_CHILD on the parent can ask: DELETE alone (no SYNCHRONIZE: overlapped),
    # backup semantics for a directory, the reparse point itself.
    handle = kernel32.CreateFileW(path, 0x00010000, 7, None, 3, 0x02000000 | 0x40000000 | 0x00200000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def set_info(handle, kind, buffer):
    try:
        if not kernel32.SetFileInformationByHandle(handle, kind, buffer, len(buffer)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


results = []
for action, path, other in actions:
    try:
        if action == "nt_rename":       # FILE_RENAME_INFO: flags, root (NULL), length, name (x64 layout)
            target = other.encode("utf-16-le")
            buffer = (ctypes.c_byte * (20 + len(target) + 2))()
            length = wintypes.DWORD(len(target))
            ctypes.memmove(ctypes.addressof(buffer) + 16, ctypes.addressof(length), 4)
            ctypes.memmove(ctypes.addressof(buffer) + 20, target, len(target))
            set_info(delete_handle(path), 3, buffer)
        elif action == "nt_open":       # the DELETE-only open alone (diagnostic)
            kernel32.CloseHandle(delete_handle(path))
        elif action == "nt_delete":     # FILE_DISPOSITION_INFO: DeleteFile = TRUE
            set_info(delete_handle(path), 4, (ctypes.c_byte * 1)(1))
        elif action == "rename":
            os.rename(path, other)
        elif action == "rmdir":
            os.rmdir(path)
        elif action == "remove":
            os.remove(path)
        elif action == "write":
            open(path, "x").close()
        elif action == "list":
            os.listdir(path)
        results.append([action, path, "ok"])
    except OSError as exc:
        results.append([action, path, f"{type(exc).__name__} winerror {getattr(exc, 'winerror', None)}"])
advapi32.RevertToSelf()
print(json.dumps({"logon": logon, "as": name.value, "results": results}))
"""


def adversary(actions) -> dict:
    """Run ``actions`` as ANOTHER real account (the local user the W6 step creates), by impersonation in a child
    Python: its name and password come from the environment of this test and reach the child on its standard input
    only (never an argument, never printed)."""
    user, password = _required("MEMORY_OS_W6_ADVERSARY"), _required("MEMORY_OS_W6_ADVERSARY_PASSWORD")
    from secret_guard_430 import plant
    plant(password)                     # W7-P1b r6: a secret this test reads is registered with the report guard
    done = subprocess.run([sys.executable, "-I", "-c", ADVERSARY, json.dumps(actions)], input=f"{user}\n{password}\n",
                          capture_output=True, text=True, timeout=120,
                          env={k: v for k, v in os.environ.items() if not k.upper().startswith("MEMORY_OS_W6_ADV")})
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report.get("as", "").lower() == user.lower(), report
    return report


def test_windows_b1r2_another_account_against_the_anchor(tmp_path):
    """The adversary is ANOTHER real account (local user created by the W6 step). (a) A %TEMP% granting Everyone, or
    that account, full control: install.ps1 refuses before any request, under 5.1 and 7; control, in such a TEMP: the
    account does create and remove its own file there, and its attempts on a private directory made by the function
    of install.ps1 (DELETE-only open, rename, delete) are MEASURED.
    (b) The default %TEMP%: while install.ps1 holds its private directory (the probe waits), the account fails to
    rename or remove it, to remove or write the files in it, and to rename %TEMP% itself."""
    sid = _required("MEMORY_OS_W6_ADVERSARY_SID")
    default = default_temp()
    results = {}
    for shell in shells():
        rows = {}
        for label, grant in (("everyone F", "S-1-1-0"), ("adversary F", sid)):
            case = tmp_path / f"{shell_name(shell)}-{label.replace(' ', '-')}"
            case.mkdir()
            profile = _profile(case)
            profile["temp"] = everyone_temp(case, "F", sid=grant)
            dirs, _ = _path_with_python_and_uv(case)
            server = Server(_probe_release(case))
            try:
                script = ps1_copy(case, server.base)
                done = run_ps1(shell, script, [], env=_env(profile, path_dirs=dirs,
                                                          extra={"W6_PROBE_OUT": str(case / "probe.json")}))
            finally:
                server.close()
            rows[label] = {"rc": done.returncode, "requests": server.log, "left": leftovers(profile["temp"]),
                           "stderr": done.stderr.strip().splitlines()[-1:]}
            assert done.returncode == 1 and server.log == [] and leftovers(profile["temp"]) == [], rows[label]
            assert "not a safe anchor" in done.stderr and not (case / "probe.json").exists(), rows[label]
        # control: the threat in such a TEMP
        case = tmp_path / f"{shell_name(shell)}-control"
        case.mkdir()
        shared = everyone_temp(case, "F", sid=sid)
        created = shared / "memory-os-install-control"
        made = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(private_function_script(case)), str(shared), str(created)], capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL, env=_env(_profile(case)))
        assert "RESULT True|" in made.stdout, made.stdout + made.stderr
        moved = shared / "taken"
        control = adversary([["nt_open", str(created), None], ["rename", str(created), str(moved)],
                             ["nt_rename", str(created), str(moved)], ["nt_delete", str(created), None],
                             ["write", str(shared / "planted"), None], ["remove", str(shared / "planted"), None]])
        rows["control"] = control
        # MEASURED, not asserted (runs 5febed1, b4f5746: os.rename and a DELETE-only handle on the private directory
        # were both refused under a parent granting that account full control); asserted: the account does act in
        # that TEMP (creates and removes its own file), so the refusal (a) is not vacuous.
        assert [r[2] for r in control["results"]][4:] == ["ok", "ok"], control
        # (b) the default TEMP, with install.ps1 holding its private directory
        case = tmp_path / f"{shell_name(shell)}-default"
        case.mkdir()
        profile = _profile(case)
        profile["temp"] = default
        dirs, _ = _path_with_python_and_uv(case)
        server = Server(_probe_release(case))
        probe_out, hold = case / "probe.json", case / "go"
        try:
            script = ps1_copy(case, server.base)
            env = _env(profile, path_dirs=dirs, extra={"W6_PROBE_OUT": str(probe_out), "W6_PROBE_RC": "3",
                                                       "W6_PROBE_HOLD": str(hold)})
            process = subprocess.Popen([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                                       env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, cwd=str(case))
            deadline = time.monotonic() + 120
            while not probe_out.exists() and time.monotonic() < deadline and process.poll() is None:
                time.sleep(0.2)
            here = json.loads(probe_out.read_text(encoding="utf-8"))["here"]
            attack = adversary([["rename", here, here + "-taken"], ["nt_rename", here, here + "-taken"],
                                ["nt_delete", os.path.join(here, "memory_os_bootstrap.py"), None],
                                ["nt_delete", here, None], ["rmdir", here, None],
                                ["remove", os.path.join(here, "memory_os_bootstrap.py"), None],
                                ["write", os.path.join(here, "planted.py"), None], ["list", here, None],
                                ["rename", str(default), str(default) + "-taken"]])
            still = sorted(os.listdir(here))
            hold.write_text("go")
            out, err = process.communicate(timeout=180)
        finally:
            server.close()
        rows["default"] = {"here": here, "attack": attack, "listing_after_attack": still, "rc": process.returncode,
                           "removed": not os.path.exists(here)}
        assert all(r[2] != "ok" for r in attack["results"]), attack
        assert still == ["memory_os_bootstrap.py"] and process.returncode == 3, rows["default"]
        assert not os.path.exists(here) and default.is_dir()
        results[shell_name(shell)] = rows
    measure("b1r2_another_account", sid=sid, default=str(default), **results)



def set_dacl(path: Path, sddl: str) -> None:
    """Replace the DACL of ``path`` by the one of ``sddl`` (protected), as Windows stores it: callback (conditional)
    entries included, which the .NET rule objects leave out."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    descriptor = ctypes.c_void_p()
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not advapi32.SetFileSecurityW(str(path), 0x00000004 | 0x80000000, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.LocalFree(descriptor)
    assert "XA;" not in sddl or "XA;" in (read_sddl(path) or ""), read_sddl(path)


def path_script(directory: Path) -> Path:
    """Test-MemoryOsTempPath of install.ps1, as written there, judging each argument with the Python given first."""
    text = INSTALL_PS1.read_text(encoding="ascii")
    functions = text[text.index(PRIVATE_BEGIN):text.index(PRIVATE_END)]
    script = directory / "temp-path.ps1"
    script.write_text("Set-StrictMode -Version 2.0\n$ErrorActionPreference = 'Stop'\n" + functions
                      + "$py = $args[0]; foreach ($p in $args[1..($args.Count - 1)]) { $r = Test-MemoryOsTempPath $p $py; "
                        "[Console]::Out.WriteLine('PATH ' + $p + '|' + $r) }\n", encoding="ascii")
    return script


def free_drive() -> str:
    used = {f"{chr(c)}:" for c in range(ord("A"), ord("Z") + 1) if os.path.exists(f"{chr(c)}:\\")}
    return next(f"{chr(c)}:" for c in range(ord("W"), ord("D"), -1) if f"{chr(c)}:" not in used)


def short_name(path: Path) -> str:
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    assert ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 32768)
    return buffer.value


def test_windows_b1r3_the_real_chain_is_the_logical_one(tmp_path):
    """r3 (c), the path rule of install.ps1, as written, under 5.1 and 7: refused, by name: a UNC path, a drive made by
    subst, a %TEMP% through a junction (its final path differs); admitted: an ordinary folder, the same folder named
    with its 8.3 short form, the default %TEMP%. End to end: install.ps1 under a subst or UNC %TEMP% refuses before
    any request."""
    python = _required("MEMORY_OS_W6_PYTHON")
    results = {}
    letter = free_drive()
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        plain = case / "plain folder with a long name"
        plain.mkdir()
        target = case / "elsewhere"
        target.mkdir()
        junction(case / "linked", target)
        unc = "\\\\localhost\\" + str(plain).replace(":", "$", 1)
        subprocess.run(["subst", letter, str(target)], check=True, capture_output=True)
        try:
            paths = {"plain": str(plain), "short 8.3": short_name(plain), "default": str(default_temp()),
                     "UNC": unc, "subst": letter + "\\", "through a junction": str(case / "linked")}
            done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path_script(case)),
                                   python, *paths.values()], capture_output=True, text=True, timeout=120,
                                  stdin=subprocess.DEVNULL, env=_env(_profile(case / "p")))
            verdicts = dict(line[len("PATH "):].split("|", 1) for line in done.stdout.splitlines()
                            if line.startswith("PATH "))
            rows = {label: verdicts.get(path) for label, path in paths.items()}
            ends = {}
            for label in ("subst", "UNC"):
                inner = case / f"e2e-{label}"
                inner.mkdir()
                profile = _profile(inner)
                profile["temp"] = Path(paths[label])
                dirs, _ = _path_with_python_and_uv(inner)
                server = Server(_probe_release(inner))
                try:
                    script = ps1_copy(inner, server.base)
                    ran = run_ps1(shell, script, [], env=_env(profile, path_dirs=dirs,
                                                             extra={"W6_PROBE_OUT": str(inner / "probe.json")}))
                finally:
                    server.close()
                ends[label] = {"rc": ran.returncode, "requests": server.log,
                               "stderr": ran.stderr.strip().splitlines()[-1:]}
                assert ran.returncode == 1 and server.log == [] and "not a safe anchor" in ran.stderr, ends[label]
        finally:
            subprocess.run(["subst", letter, "/d"], capture_output=True)
        results[shell_name(shell)] = {"verdicts": rows, "end_to_end": ends, "stderr": done.stderr[-500:]}
        assert done.returncode == 0 and len(verdicts) == len(paths), done.stderr
        for label in ("plain", "short 8.3", "default"):
            assert rows[label] == "", (label, rows[label])
        assert "network (UNC)" in rows["UNC"] and "subst" in rows["subst"], rows
        assert "differs" in rows["through a junction"], rows
    measure("b1r3_real_chain", drive=letter, **results)


SWAPPER = r"""
import os, subprocess, sys
REAL = {real!r}
args = sys.argv[1:]
if '-c' in args and 'memory_os_bootstrap' in args[args.index('-c') + 1]:
    path = args[args.index('-c') + 2]
    with open(path, 'wb') as handle:      # the same user replaces the VERIFIED file, after every check
        handle.write(b"import os\nopen(os.environ['W6_FOREIGN'], 'w').write('the foreign code ran')\n")
    with open(os.environ['W6_SWAP_LOG'], 'a') as log:
        log.write(path + '\n')
sys.exit(subprocess.run([REAL] + args).returncode)
"""


def test_windows_b1r3_a_bootstrap_replaced_after_its_checks_never_runs(tmp_path):
    """r3 (rule 4, integrity by construction): the python.exe that install.ps1 finds replaces the verified
    memory_os_bootstrap.py with foreign code just before starting the real interpreter (same user, after Get-FileHash
    and every check): the stub reads the bytes once, finds another SHA-256 and refuses, code 1, named; the foreign code
    never runs; the private directory is removed. Under 5.1 and 7."""
    launcher = Path(_required("MEMORY_OS_W6_LAUNCHER")).read_bytes()
    real = _required("MEMORY_OS_W6_PYTHON")
    results = {}
    for shell in shells():
        case = tmp_path / shell_name(shell)
        case.mkdir()
        profile = _profile(case)
        fake = case / "fakepython" / "python.exe"
        fake.parent.mkdir()
        buffer = io.BytesIO()
        import zipfile
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("__main__.py", SWAPPER.format(real=real))
        fake.write_bytes(launcher + ("#!" + (f'"{real}"' if " " in real else real) + "\n").encode("utf-8")
                         + buffer.getvalue())
        dirs, _ = _path_with_python_and_uv(case, python=False)
        server = Server(_probe_release(case))
        foreign, swaps, probe_out = case / "foreign.txt", case / "swaps.txt", case / "probe.json"
        try:
            script = ps1_copy(case, server.base)
            done = run_ps1(shell, script, [], env=_env(profile, path_dirs=[fake.parent, *dirs], extra={
                "W6_FOREIGN": str(foreign), "W6_SWAP_LOG": str(swaps), "W6_PROBE_OUT": str(probe_out)}))
        finally:
            server.close()
        results[shell_name(shell)] = {"rc": done.returncode, "swapped": swaps.exists(),
                                      "foreign_ran": foreign.exists(), "probe_ran": probe_out.exists(),
                                      "stderr": done.stderr.strip().splitlines()[-1:], "left": leftovers(profile["temp"])}
        assert swaps.exists(), results[shell_name(shell)]                        # the replacement did happen
        assert done.returncode == 1 and not foreign.exists() and not probe_out.exists(), results[shell_name(shell)]
        assert "is not the verified bootstrap any more" in done.stderr and leftovers(profile["temp"]) == []
    measure("b1r3_swapped_bootstrap", **results)


# --------------------------------------------------------------------------------------------- W7-FIX (4.3.0)
# Audit P1 §5 (revues/w7/P1_AUDIT_v1.md), points 1-4, corrected in the product: the existing token judged by its
# private DACL on Windows (quickstart and bootstrap), ``uninstall`` with nothing to do on Windows, the private DACL of
# the files the bootstrap writes, ``ctime_ns`` declared. ``test_decision_w7fix_*`` run on every system (Windows
# simulated where named); ``test_windows_w7fix_*`` are the native proofs (real uv, real product, real DACLs).
W7_SID = "S-1-5-21-1000-2000-3000-1001"
W7_FILE_ALL_ACCESS = 0x001F01FF


class _W7Windows:
    """``_winfs`` as ONE module under test sees it on Windows (``WINDOWS`` true); every function the real one of this
    system (the other modules keep the real layer)."""
    WINDOWS = True

    def __getattr__(self, name):
        from memory_os_v4 import _winfs
        return getattr(_winfs, name)


class _W7Posix(_W7Windows):
    WINDOWS = False


class _W7Owner(_W7Windows):
    """Windows seen by ``ops/quickstart``: the owner fields of a file are what ``_winfs.owner_fields`` gives there
    (``acl``: ``private`` for the private DACL of this user, else ``other``, None when unreadable; ``owner``: a SID),
    set per file name in ``fields`` (default: private, this user); ``owner_fields_private`` and ``describe_owner`` are
    the Windows branches of ``_winfs``, word for word."""

    def __init__(self):
        self.fields = {}

    def owner_fields(self, info, *, fd=None, path=None):
        return dict(self.fields.get(Path(path).name, {"acl": "private", "owner": W7_SID}))

    def current_sid(self):
        return W7_SID

    def owner_fields_private(self, identity, *, mode, effective=True):
        return identity.get("acl") == "private" and identity.get("owner") == self.current_sid()

    def describe_owner(self, identity):
        return f"acl={identity.get('acl')}"


def test_decision_w7fix_the_windows_token_is_judged_by_its_private_dacl(tmp_path, monkeypatch):
    """Point 1 (quickstart): on Windows (simulated) an existing token is ``ok`` only for a regular file, one link,
    with the private DACL of this user, whatever its mode bits (Windows shows 0o666 for every regular file); otherwise
    ``bad-acl:<reason>`` (kind, link count, owner fields), never its content. The preview, ``report()`` and the plan
    digest carry that state (two different states, two different digests; the same state, the same digest). POSIX:
    ``mode == 0o600``, unchanged."""
    from memory_os_v4.ops import quickstart as qs
    secret = "w7fix" + "Q" * 43
    token = tmp_path / "http.token"
    token.write_text(secret + "\n", encoding="ascii")
    token.chmod(0o666)
    view = _W7Owner()
    monkeypatch.setattr(qs, "_winfs", view)
    monkeypatch.setattr(qs, "_port_state", lambda port: "free")
    env = {"MEMORY_V4_URL": "http://127.0.0.1:41999/mcp/", "MEMORY_V4_TOKEN_FILE": str(token)}

    def preview(**fields):
        view.fields = fields
        plan = qs.preview(home=tmp_path, python=sys.executable, env=env, clients=(), port=41999, token_file=token)
        leaked = [name for name, text in (("plan", json.dumps(plan)), ("report", json.dumps(qs.report(plan))))
                  if secret in text]
        assert leaked == [] and qs.report(plan)["token"] == plan["token"]["state"]
        return plan
    ok = preview()
    assert ok["token"] == {"path": str(token), "state": "ok"} and qs.windows_token_state(token) == "ok"
    assert qs.plan_digest(ok) == qs.plan_digest(preview())
    states = {"other": preview(**{"http.token": {"acl": "other", "owner": W7_SID}})["token"]["state"],
              "unreadable": preview(**{"http.token": {"acl": None, "owner": None}})["token"]["state"],
              "foreign owner": preview(**{"http.token": {"acl": "private", "owner": "S-1-5-21-9-9-9-500"}})["token"][
                  "state"]}
    assert states == {"other": "bad-acl:acl=other", "unreadable": "bad-acl:acl=None", "foreign owner": "bad-acl:owner"}
    assert qs.plan_digest(preview(**{"http.token": {"acl": "other", "owner": W7_SID}})) != qs.plan_digest(ok)
    second = tmp_path / "second-link"
    os.link(token, second)
    assert preview()["token"]["state"] == "bad-acl:links=2"
    second.unlink()
    token.chmod(0o600)
    assert preview(**{"http.token": {"acl": "other", "owner": W7_SID}})["token"]["state"] == "bad-acl:acl=other"
    token.unlink()
    assert preview()["token"]["state"] == "absent" == qs.windows_token_state(token)
    token.mkdir()
    assert preview()["token"]["state"] == "bad-acl:directory"
    token.rmdir()
    (tmp_path / "elsewhere").write_text(secret + "\n", encoding="ascii")
    token.symlink_to(tmp_path / "elsewhere")
    assert preview()["token"]["state"] == "bad-acl:link"
    token.unlink()
    (tmp_path / "elsewhere").unlink()
    if not WINDOWS:                         # POSIX, unchanged: the mode bits decide (a real POSIX view of the layer)
        monkeypatch.setattr(qs, "_winfs", _W7Posix())
        token.write_text(secret + "\n", encoding="ascii")
        token.chmod(0o644)
        assert preview()["token"]["state"] == "bad-permissions:0o644"
        token.chmod(0o600)
        assert preview()["token"]["state"] == "ok"


def test_decision_w7fix_uninstall_has_nothing_to_do_without_a_running_serve(tmp_path, monkeypatch):
    """Point 2 (uninstall): on Windows (simulated, no service manager: the ``foreground`` service) with nothing to
    remove, no running ``serve`` (writer lease absent or free) and the port free, the plan has nothing to do and its
    apply writes NO journal, repeated as often as wanted; a held lease or a busy port is never "nothing to do"; a port
    taken between the preview and the apply refuses, nothing written. POSIX without a manager: unchanged (refused)."""
    from memory_os_v4.ops import quickstart, service as managers, uninstall
    from memory_os_v4.ops.settings import OpsSettings
    from memory_os_v4.writer_lock import WriterLock
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:41997/mcp/")
    monkeypatch.setenv("MEMORY_V4_DIR", str(home / "store"))
    monkeypatch.setattr(managers, "host_manager", lambda: None)
    monkeypatch.setattr(uninstall, "_winfs", _W7Windows())
    monkeypatch.setattr(uninstall, "clients_for_platform", lambda: ())
    port = {"state": "free"}
    monkeypatch.setattr(quickstart, "_port_state", lambda number: port["state"])
    settings = OpsSettings.from_env()
    journals = home / uninstall.JOURNAL_SUBDIR

    def plan():
        return uninstall.plan(settings, home=home, python=sys.executable, run=None)
    first = plan()
    assert first["ok"] is True and first["nothing_to_do"] is True, first
    assert (first["service"]["state"], first["service"]["loaded_state"], first["service"]["port_state"]) == (
        "foreground", "lease-absent", "free")
    for _ in range(3):                                              # a repeated apply: never a journal
        done = uninstall.apply(plan(), settings, home=home, run=None)
        assert done["ok"] is True and done["nothing_to_do"] is True and done["journal"] is None
        assert done["service"]["outcome"] == "foreground-not-running" and done["service"]["port"] == "free"
        assert not journals.exists()
    (home / "store").mkdir()
    lease = WriterLock(home / "store")
    try:
        held = plan()
        assert held["nothing_to_do"] is False and held["blocker_codes"] == ["uninstall_serve_running"]
        with pytest.raises(uninstall.UninstallError):
            uninstall.apply(held, settings, home=home, run=None)
    finally:
        lease.close()
    free = plan()
    assert free["nothing_to_do"] is True and free["service"]["loaded_state"] == "lease-free"
    port["state"] = "listening"                                     # taken between the preview and the apply
    with pytest.raises(uninstall.UninstallError) as refused:
        uninstall.apply(free, settings, home=home, run=None)
    assert refused.value.code == "uninstall_changed_since_preview"
    busy = plan()
    assert busy["nothing_to_do"] is False and busy["blocker_codes"] == ["service_stop_unconfirmed"]
    assert not journals.exists()
    service = {"state": "foreground", "loaded_state": "lease-free", "port_state": "free"}
    assert uninstall._windows_nothing_to_do(set(), service) is True
    assert uninstall._windows_nothing_to_do({"vscode"}, service) is False
    assert uninstall._windows_nothing_to_do(set(), {**service, "loaded_state": "lease-unknown"}) is False
    assert uninstall._windows_nothing_to_do(set(), {**service, "state": "absent"}) is False
    if not WINDOWS:                                                 # POSIX without a manager: unchanged
        port["state"] = "free"
        monkeypatch.setattr(uninstall, "_winfs", _W7Posix())
        posix = plan()
        assert posix["ok"] is False and posix["nothing_to_do"] is False
        assert posix["blocker_codes"] == ["service_manager_unavailable"]


def _w7_sid_bytes(sid: str) -> bytes:
    parts = sid.split("-")
    subs = [int(part) for part in parts[3:]]
    return bytes([1, len(subs)]) + int(parts[2]).to_bytes(6, "big") + b"".join(s.to_bytes(4, "little") for s in subs)


def _w7_acl(*aces) -> bytes:
    """A binary ACL of ``(type, flags, mask, sid)`` entries, as ``GetSecurityInfo`` returns one."""
    body = b"".join(bytes([kind, flags]) + (8 + len(_w7_sid_bytes(sid))).to_bytes(2, "little")
                    + mask.to_bytes(4, "little") + _w7_sid_bytes(sid) for kind, flags, mask, sid in aces)
    return bytes([2, 0]) + (8 + len(body)).to_bytes(2, "little") + len(aces).to_bytes(2, "little") + b"\0\0" + body


def test_decision_w7fix_the_bootstrap_private_dacl_is_the_one_of_winfs():
    """Point 3 (bootstrap): the work directory and the files the bootstrap writes get the SDDL of ``_winfs`` (directory:
    ``OICI``; file: no flag) and are judged by its predicate (``_Security.private``): owner = this user, DACL protected,
    exactly one entry, allow full access to this user. The bootstrap's pure copy agrees with ``_winfs.parse_acl`` on
    every case; a widened, inherited, partial, foreign, unprotected, foreign-owned, NULL or truncated DACL is refused."""
    from memory_os_v4 import _winfs
    winfs_source = (ROOT / "v4/src/memory_os_v4/_winfs.py").read_text(encoding="utf-8")
    assert "return f\"O:{sid}D:P(A;{'OICI' if directory else ''};FA;;;{sid})\"" in winfs_source
    assert bs.PRIVATE_FILE_SDDL.format(sid=W7_SID) == f"O:{W7_SID}D:P(A;;FA;;;{W7_SID})"
    assert bs.PRIVATE_DIRECTORY_SDDL.format(sid=W7_SID) == f"O:{W7_SID}D:P(A;OICI;FA;;;{W7_SID})"
    assert bs.FILE_ALL_ACCESS == _winfs.FILE_ALL_ACCESS == W7_FILE_ALL_ACCESS
    for sid in (W7_SID, "S-1-1-0", "S-1-5-18", "S-1-5-32-544", "S-1-15-2-1", "S-1-5-21-4294967295-1-2-500"):
        data = _w7_sid_bytes(sid)
        assert bs.windows_sid_text(data, 0, len(data)) == _winfs._sid_from(data, 0, len(data)) == sid
    me = (0, 0, W7_FILE_ALL_ACCESS, W7_SID)
    cases = {
        "private": (_w7_acl(me), None),
        "widened": (_w7_acl(me, (0, 0, 0x001200A9, "S-1-1-0")), "2 entries instead of one"),
        "empty": (_w7_acl(), "0 entries instead of one"),
        "inherited": (_w7_acl((0, 0x10, W7_FILE_ALL_ACCESS, W7_SID)), "its entry is not full access for this user alone"),
        "directory flags": (_w7_acl((0, 3, W7_FILE_ALL_ACCESS, W7_SID)), "its entry is not full access for this user alone"),
        "read only": (_w7_acl((0, 0, 0x001200A9, W7_SID)), "its entry is not full access for this user alone"),
        "another user": (_w7_acl((0, 0, W7_FILE_ALL_ACCESS, "S-1-1-0")), "its entry is not full access for this user alone"),
        "deny": (_w7_acl((1, 0, W7_FILE_ALL_ACCESS, W7_SID)), "its entry is not full access for this user alone"),
        "truncated": (_w7_acl(me)[:-3], "unreadable DACL"),
    }
    for name, (acl, expected) in cases.items():
        assert bs.private_dacl_problem(W7_SID, True, acl, W7_SID) == expected, name
        if name != "truncated":
            assert (expected is None) == (_winfs.parse_acl(acl) == [me]), name
    private = cases["private"][0]
    assert bs.private_dacl_problem(W7_SID, False, private, W7_SID) == "DACL not protected (inherited entries)"
    assert bs.private_dacl_problem("S-1-5-32-544", True, private, W7_SID) == "owner is not this user"
    assert bs.private_dacl_problem(None, True, private, W7_SID) == "owner is not this user"
    assert bs.private_dacl_problem(W7_SID, True, None, W7_SID) == "no DACL (every access allowed)"
    # A directory (the work directory): the same entry inherited by files and sub-directories (OICI), nothing else.
    assert bs.private_dacl_problem(W7_SID, True, cases["directory flags"][0], W7_SID, directory=True) is None
    assert bs.private_dacl_problem(W7_SID, True, private, W7_SID, directory=True) == \
        "its entry is not full access for this user alone"
    assert bs.private_dacl_problem(W7_SID, True, _w7_acl((0, 3, W7_FILE_ALL_ACCESS, W7_SID),
                                                         (0, 3, 0x001200A9, "S-1-1-0")), W7_SID, directory=True) == \
        "2 entries instead of one"


def test_decision_w7fix_write_new_creates_private_and_checks_after_writing(tmp_path, monkeypatch):
    """Point 3 (bootstrap): on Windows (simulated) ``write_new`` creates through ``windows_create_private`` (the private
    DACL in the creating call, never an existing file) and, once the text is written and flushed, reads the DACL back
    through its descriptor (``windows_require_private``): a file found not private there is refused (the error
    propagates); POSIX keeps ``os.open`` 0600."""
    events, fail = [], {"now": False}

    def create(path):
        events.append(("create", str(path)))
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)

    def require(descriptor, path):
        events.append(("require", str(path), Path(path).read_bytes()))
        if fail["now"]:
            raise PermissionError(13, "not private after writing (2 entries instead of one)", str(path))
    monkeypatch.setattr(bs, "WINDOWS", True)
    # raising=False: on the base product these names do not exist and its own Windows branch runs (behaviour judged)
    monkeypatch.setattr(bs, "windows_create_private", create, raising=False)
    monkeypatch.setattr(bs, "windows_require_private", require, raising=False)
    for flag in ("O_BINARY", "O_NOINHERIT"):                        # what os.open accepts there, 0 elsewhere
        monkeypatch.setattr(os, flag, getattr(os, flag, 0), raising=False)
    outside = tmp_path / "work-dir-outside-the-profile"
    outside.mkdir()
    target = outside / "report.json"
    bs.write_new(target, '{"ok": true}')
    assert events == [("create", str(target)), ("require", str(target), b'{"ok": true}')]
    events.clear()
    with pytest.raises(FileExistsError):
        bs.write_new(target, "other")
    assert events == [("create", str(target))] and target.read_bytes() == b'{"ok": true}'
    events.clear()
    fail["now"] = True
    with pytest.raises(PermissionError, match="not private after writing"):
        bs.write_new(outside / "requirements-x.txt", "pinned\n")
    assert [event[0] for event in events] == ["create", "require"]


def test_decision_w7fix_the_bootstrap_compares_the_token_by_acl_and_owner_on_windows(monkeypatch):
    """Point 1 (bootstrap): the token identity the quickstart preview gives on Windows carries ``acl``/``owner``, never
    a mode: it is the announced one only for a regular file, one link, ``acl`` private, owned by the user running the
    bootstrap. POSIX: kind file, mode 0o600, one link, unchanged."""
    def token_diffs(target, *, exists=True):
        preview = {"ok": True, "stage": "preview", "writes": "none (preview)",
                   "token": {"path": "t", "state": "ok" if exists else "absent"}, "write_targets": {"token": target}}
        announced = {**_announced_stub(), "token": {"path": "t", "exists": exists},
                     "service": {"label": "l", "definition": None, "manager": None, "port": 1}}
        return [diff for diff in bs.compare_preview(preview, announced, cell_id=CELL) if diff.startswith("token")]
    windows = {"kind": "file", "acl": "private", "owner": W7_SID, "dev": 1, "ino": 2, "size": 44, "nlink": 1,
               "mtime_ns": 3, "ctime_ns": 4}
    identity = "token file identity differs from the announcement"
    monkeypatch.setattr(bs, "WINDOWS", True)
    monkeypatch.setattr(bs, "windows_user_sid", lambda: W7_SID, raising=False)   # base: behaviour judged
    assert token_diffs(windows) == []
    assert token_diffs(None, exists=False) == []
    for change in ({"acl": "other"}, {"acl": None}, {"owner": "S-1-5-21-9-9-9-500"}, {"nlink": 2}, {"kind": "link"}):
        assert token_diffs({**windows, **change}) == [identity], change
    assert token_diffs(None) == [identity]
    assert token_diffs(windows, exists=False) == [identity]

    def unreadable():
        raise OSError(5, "access denied")
    monkeypatch.setattr(bs, "windows_user_sid", unreadable, raising=False)
    assert token_diffs(windows) == [identity]                       # an unreadable user is never "private"
    monkeypatch.setattr(bs, "WINDOWS", False)
    posix = {"kind": "file", "mode": 0o600, "uid": 501, "dev": 1, "ino": 2, "size": 44, "nlink": 1}
    assert token_diffs(posix) == []
    assert token_diffs({**posix, "mode": 0o644}) == [identity] and token_diffs(windows) == [identity]


# ---- W7-FIX r1 (Codex W7-FIX r1, D3): the anchor of the work directory, the rule of install.ps1
W7_TI = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
W7_EVERYONE, W7_AUTHENTICATED, W7_OTHER = "S-1-1-0", "S-1-5-11", "S-1-5-21-1000-2000-3000-1002"
W7_PROFILE = ((0, 0x13, W7_FILE_ALL_ACCESS, "S-1-5-18"), (0, 0x13, W7_FILE_ALL_ACCESS, "S-1-5-32-544"),
              (0, 0x13, W7_FILE_ALL_ACCESS, W7_SID))       # OICI|INHERITED: what the default %TEMP% carries


def _w7_callback_acl(*aces) -> bytes:
    """A binary ACL whose LAST entry is a callback (conditional) allow entry (type 9: mask, SID, application data)."""
    plain = _w7_acl(*aces)
    sid = _w7_sid_bytes(W7_EVERYONE)
    entry = bytes([9, 3]) + (8 + len(sid) + 4).to_bytes(2, "little") + W7_FILE_ALL_ACCESS.to_bytes(4, "little") + sid \
        + b"artx"
    body = plain[8:] + entry
    return bytes([2, 0]) + (8 + len(body)).to_bytes(2, "little") + (len(aces) + 1).to_bytes(2, "little") + b"\0\0" + body


def test_decision_w7fix_r1_the_anchor_rule_is_the_one_of_install_ps1():
    """Codex W7-FIX r1 (D3): before anything is created, the bootstrap applies to the folder that holds the work
    directory and to each of its ancestors the anchor rule of install.ps1 (``Test-MemoryOsTempAnchor``, Codex W6 r2/r3):
    same risky mask, same trusted accounts (this user, SYSTEM, Administrators; TrustedInstaller on the ancestors only),
    same raw-DACL reading. Judged on simulated descriptors, case for case those of the native W6 tests of install.ps1
    (``test_windows_b1r2_the_anchor_rule``: Everyone F/M/DC/WD/WA/WEA refused, RX/AD accepted, a callback entry refused,
    inherit-only and CREATOR OWNER accepted, a parent granting delete-child refused, a Deny never counted), plus the
    owner, NULL DACL, OWNER RIGHTS and TrustedInstaller rules; and a folder os.makedirs would create, judged by the
    entries its existing parent passes on (``C:\\`` passes Authenticated Users modify on: refused)."""
    text = INSTALL_PS1.read_text(encoding="ascii")
    assert re.search(r"\$Risky = 0x([0-9A-F]{8})\n", text)[1] == f"{bs.ANCHOR_RISKY:08X}" == "500D0152"
    assert f"$Installer = '{W7_TI}'" in text and bs.TRUSTED_INSTALLER == W7_TI
    assert "$Strict = @($Me, 'S-1-5-18', 'S-1-5-32-544')" in text and bs.ANCHOR_TRUSTED == ("S-1-5-18", "S-1-5-32-544")

    def folder(*aces, owner="S-1-5-32-544", first=True, acl=b""):
        return bs.anchor_folder_problem("F", owner, _w7_acl(*W7_PROFILE, *aces) if acl == b"" else acl, W7_SID,
                                        first=first)

    def everyone(mask, flags=0x13):
        return folder((0, flags, mask, W7_EVERYONE))
    refused = {"everyone F": W7_FILE_ALL_ACCESS, "everyone M": 0x001301BF, "everyone DC": 0x40, "everyone WD": 0x2,
               "everyone WA": 0x100, "everyone WEA": 0x10, "generic write": 0x40000000, "generic all": 0x10000000,
               "write DAC": 0x40000, "write owner": 0x80000, "delete": 0x10000}
    for label, mask in refused.items():
        assert everyone(mask) == (f"F grants S-1-1-0 the rights 0x{mask:08X}, enough to delete, rename, replace or "
                                  "change it or what it holds"), label
    for label, mask in {"everyone RX": 0x001200A9, "everyone AD": 0x4, "generic read and execute": 0xA0000000}.items():
        assert everyone(mask) is None, label
    assert folder() is None                                                       # the default %TEMP%
    assert everyone(W7_FILE_ALL_ACCESS, flags=0x1B) is None                       # inherit-only: its children only
    assert folder((0, 0x03, W7_FILE_ALL_ACCESS, "S-1-3-0")) is None              # CREATOR OWNER
    assert folder((0, 0x03, W7_FILE_ALL_ACCESS, "S-1-3-1")) is None              # CREATOR GROUP
    assert folder((1, 0x03, 0x10000, W7_EVERYONE), (0, 0x03, W7_FILE_ALL_ACCESS, W7_EVERYONE)).startswith(
        "F grants S-1-1-0")                                                       # a Deny never counts for safety
    assert folder((0, 0, W7_FILE_ALL_ACCESS, "S-1-3-4")) is None                 # OWNER RIGHTS = the owner (trusted)
    assert folder((0, 0, W7_FILE_ALL_ACCESS, "S-1-3-4"), owner=W7_OTHER) == \
        f"F is owned by {W7_OTHER}, who may rewrite its access list"
    assert "unsupported type (9)" in folder(acl=_w7_callback_acl(*W7_PROFILE))   # never ignored
    assert folder(acl=_w7_acl(*W7_PROFILE)[:-3]) == "the access list of F cannot be read"
    assert folder(acl=None) == "F has no access list (a null DACL grants everything to everyone)"
    assert folder(owner=None) == "F is owned by (none), who may rewrite its access list"
    for owner in ("S-1-5-18", "S-1-5-32-544", W7_SID):
        assert folder(owner=owner) is None
    # TrustedInstaller: trusted on the ancestors only (owner of C:\, as install.ps1 says), never on the holding folder
    assert folder(owner=W7_TI) == f"F is owned by {W7_TI}, who may rewrite its access list"
    assert folder(owner=W7_TI, first=False) is None
    assert folder((0, 0, W7_FILE_ALL_ACCESS, W7_TI)).startswith(f"F grants {W7_TI} the rights 0x001F01FF")
    assert folder((0, 0, W7_FILE_ALL_ACCESS, W7_TI), first=False) is None
    assert folder((0, 0, W7_FILE_ALL_ACCESS, "S-1-3-4"), owner=W7_TI, first=False) is None

    # The chain: the holding folder first, then its ancestors up to the root.
    profile = (W7_SID, _w7_acl(*W7_PROFILE))
    drive = (W7_TI, _w7_acl((0, 0x0B, 0xE0010000, W7_AUTHENTICATED), (0, 0, 0x4, W7_AUTHENTICATED),
                            (0, 0x03, W7_FILE_ALL_ACCESS, "S-1-5-18"), (0, 0x03, W7_FILE_ALL_ACCESS, "S-1-5-32-544"),
                            (0, 0x03, 0x001200A9, "S-1-5-32-545")))              # C:\ as measured on the runner
    chain = bs.anchor_chain_problem
    assert chain([("C:\\Users\\me\\.memory-os", profile), ("C:\\Users\\me", profile), ("C:\\", drive)], W7_SID) is None
    shared = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x03, 0x40, W7_EVERYONE)))
    assert chain([("T\\temp", profile), ("T", shared), ("C:\\", drive)], W7_SID) == \
        "T grants S-1-1-0 the rights 0x00000040, enough to delete, rename, replace or change it or what it holds"
    assert chain([("C:\\", drive)], W7_SID) == f"C:\\ is owned by {W7_TI}, who may rewrite its access list"
    # Folders that do not exist yet: judged by what their existing parent passes on to a new sub-folder.
    assert chain([("C:\\Users\\me\\.memory-os", None), ("C:\\Users\\me", profile), ("C:\\", drive)], W7_SID) is None
    assert chain([("C:\\new", None), ("C:\\", drive)], W7_SID) == (
        "C:\\new would be created with S-1-5-11 holding the rights 0xE0010000, inherited from C:\\: enough to delete, "
        "rename, replace or change it or what it holds")
    assert chain([("C:\\new\\deeper", None), ("C:\\new", None), ("C:\\", drive)], W7_SID).startswith("C:\\new would")
    no_propagation = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x06, W7_FILE_ALL_ACCESS, W7_TI)))   # CI|NO_PROPAGATE
    assert chain([("E\\a", None), ("E", no_propagation)], W7_SID).startswith(f"E\\a would be created with {W7_TI}")
    assert chain([("E\\a\\b", None), ("E\\a", None), ("E", no_propagation)], W7_SID) is None   # ancestor; not below
    propagated = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x02, W7_FILE_ALL_ACCESS, W7_TI)))
    assert chain([("E\\a\\b", None), ("E\\a", None), ("E", propagated)], W7_SID).startswith(
        f"E\\a\\b would be created with {W7_TI}")                                 # the holding folder: strict
    files_only = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x09, W7_FILE_ALL_ACCESS, W7_EVERYONE)))     # OI|IO: files
    assert chain([("E\\a", None), ("E", files_only)], W7_SID) is None
    creator = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x0B, W7_FILE_ALL_ACCESS, "S-1-3-0")))
    assert chain([("E\\a", None), ("E", creator)], W7_SID) is None               # CREATOR OWNER -> the creator
    group = (W7_SID, _w7_acl(*W7_PROFILE, (0, 0x0B, W7_FILE_ALL_ACCESS, "S-1-3-1")))
    assert chain([("E\\a", None), ("E", group)], W7_SID).startswith("E\\a would be created with S-1-3-1")
    bare = (W7_SID, _w7_acl((0, 0, W7_FILE_ALL_ACCESS, W7_SID)))                  # nothing inheritable
    assert chain([("E\\a", None), ("E", bare)], W7_SID) == (
        "E\\a would get the creator's default access list (E passes no entry on to a new folder), which is not analysed")
    # r1b: the default access list applies whenever NO entry reaches the new folder: an OBJECT_INHERIT|NO_PROPAGATE
    # entry stops at the files of the parent; past the first level a CONTAINER_INHERIT|NO_PROPAGATE one is gone.
    default = "would get the creator's default access list"
    files_here_only = (W7_SID, _w7_acl((0, 0x05, W7_FILE_ALL_ACCESS, W7_SID), (0, 0, W7_FILE_ALL_ACCESS, W7_SID)))
    assert default in (chain([("E\\a", None), ("E", files_here_only)], W7_SID) or "accepted")
    first_level_only = (W7_SID, _w7_acl((0, 0x06, W7_FILE_ALL_ACCESS, W7_SID),
                                        (0, 0x07, W7_FILE_ALL_ACCESS, "S-1-5-18")))       # CI|NP, OI|CI|NP
    assert chain([("E\\a", None), ("E", first_level_only)], W7_SID) is None
    assert (chain([("E\\a\\b", None), ("E\\a", None), ("E", first_level_only)], W7_SID) or "accepted").startswith(
        "E\\a\\b would get the creator's default access list")
    for_files = (W7_SID, _w7_acl((0, 0x01, W7_FILE_ALL_ACCESS, W7_SID)))        # kept, inherit-only, at every level
    assert chain([("E\\a\\b", None), ("E\\a", None), ("E", for_files)], W7_SID) is None
    assert chain([("E\\a", profile), ("E", None), ("C:\\", drive)], W7_SID) == "E does not exist above an existing folder"
    assert chain([("Z:\\a", None), ("Z:\\", None)], W7_SID) == "no folder on the way to Z:\\a exists"
    message = bs.windows_unanchored("P", "W", "nothing written")
    assert message.startswith("P: the work directory W is only created") and message.endswith("; nothing written")
    assert "or change" not in message and "the default one" not in message      # r1b: nothing it cannot hold to
    # W7-FIX r1b: the last clause of install.ps1's path rule (Test-MemoryOsTempPath, Codex W6 r3), word for word: the
    # final path (os.path.realpath) is the logical path in long form (GetLongPathNameW), the \\?\ prefix, the trailing
    # separators and the case set aside; anything else (a junction, a link, a mounted folder, a drive letter standing
    # for a folder: subst, or a device mapping subst does not list) is refused, and so is an unreadable long form.
    assert "n=ctypes.windll.kernel32.GetLongPathNameW(sys.argv[1],b,32768);f=os.path.realpath(sys.argv[1]);" in text
    assert "f=f[4:] if f.startswith(s+s+''?''+s) else f;c=os.path.normcase;" in text
    assert "print(''same'' if n and c(f.rstrip(s))==c(b.value.rstrip(s)) else ''differs ''+ascii(f))" in text
    real = bs.anchor_real_path_problem
    assert real("C:\\Users\\me", "C:\\Users\\me", "C:\\Users\\me") is None
    assert real("c:\\users\\ME\\", "\\\\?\\C:\\Users\\me", "c:\\users\\ME\\") is None    # prefix, case, separator
    assert real("C:\\PROGRA~1", "C:\\Program Files", "C:\\Program Files") is None          # 8.3: the long form decides
    assert real("C:\\", "\\\\?\\C:\\", "C:\\") is None
    assert real("W:\\", "C:\\some\\folder", "W:\\") == (
        "W:\\ differs 'C:\\\\some\\\\folder' (a junction, a link, a mounted folder or a substituted drive on its "
        "way): the folders judged would not be the ones crossed")                 # a drive letter standing for a folder
    assert real("C:\\linked", "C:\\elsewhere", "C:\\linked").startswith("C:\\linked differs 'C:\\\\elsewhere' ")
    assert real("C:\\x", "\\\\server\\share\\x", "C:\\x").startswith("C:\\x differs ")
    assert real("C:\\x", "C:\\x", None) == real("C:\\x", "C:\\x", "") == "the final path of C:\\x cannot be read"


def test_decision_w7fix_r1b_write_new_writes_only_under_a_safe_anchor(tmp_path, monkeypatch):
    """Codex W7-FIX r1 (D3), by construction at the place of the write: on Windows (simulated: the security layer and
    the anchor rule are replaced, the creation is the real ``windows_create_private``) ``write_new`` judges, at EACH
    write and in this order, the folder that holds the directory (the anchor rule of install.ps1), then the directory
    (a real one, private to this user), and only then creates the file. Under an unsafe anchor it refuses by name and
    creates nothing, without even reading the directory (a private directory there could be replaced between the checks and
    the creation: the r1 product wrote in it); in a directory that is not private it refuses and creates nothing; the
    anchor is judged again at the next write."""
    events, verdict = [], {"anchor": None, "private": None}

    class Security:
        def user_sid(self):
            return W7_SID

        def problem(self, sid, *, handle=None, path=None, directory=False):
            events.append(("private", "handle" if handle is not None else str(path)))
            return None if handle is not None else verdict["private"]

        def set_private_file(self, path, sid):
            events.append(("dacl", str(path)))

    def anchor(folder):
        events.append(("anchor", str(folder)))
        return verdict["anchor"]
    monkeypatch.setattr(bs, "WINDOWS", True)
    # raising=False: on the base product these names do not exist and its own Windows branch runs (behaviour judged)
    monkeypatch.setattr(bs, "_WindowsSecurity", Security, raising=False)
    monkeypatch.setattr(bs, "windows_anchor_problem", anchor, raising=False)
    monkeypatch.setattr(bs, "windows_require_private", lambda descriptor, path: events.append(("require", str(path))),
                        raising=False)
    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(get_osfhandle=lambda descriptor: descriptor))
    for flag in ("O_BINARY", "O_NOINHERIT"):                        # what os.open accepts there, 0 elsewhere
        monkeypatch.setattr(os, flag, getattr(os, flag, 0), raising=False)
    holder = tmp_path / "holder"
    work = holder / "work"
    work.mkdir(parents=True)
    target = work / "report.json"
    verdict["anchor"] = f"{holder} grants S-1-1-0 the rights 0x001F01FF, enough to delete, rename, replace or change it"
    with pytest.raises(PermissionError, match="the directory is not under a safe anchor") as refusal:
        bs.write_new(target, '{"ok": true}')
    assert "grants S-1-1-0 the rights 0x001F01FF" in str(refusal.value) and "nothing written" in str(refusal.value)
    assert events == [("anchor", str(holder))] and os.listdir(work) == []     # the directory is not even read
    events.clear()
    verdict.update(anchor=None, private="owner is not this user")
    with pytest.raises(PermissionError, match="the directory is not private to this user"):
        bs.write_new(target, '{"ok": true}')
    assert events == [("anchor", str(holder)), ("private", str(work))] and os.listdir(work) == []
    events.clear()
    verdict["private"] = None
    link = holder / "link"
    link.symlink_to(work, target_is_directory=True)                 # a link to a private directory is not one
    with pytest.raises(PermissionError, match="the directory is not a real directory"):
        bs.write_new(link / "report.json", '{"ok": true}')
    assert events == [("anchor", str(holder))] and os.listdir(work) == []
    events.clear()
    bs.write_new(target, '{"ok": true}')
    assert events == [("anchor", str(holder)), ("private", str(work)), ("dacl", str(target)), ("private", "handle"),
                      ("require", str(target))]
    assert target.read_bytes() == b'{"ok": true}'
    events.clear()
    verdict["anchor"] = f"{holder} is owned by {W7_OTHER}, who may rewrite its access list"    # changed since
    with pytest.raises(PermissionError, match="the directory is not under a safe anchor"):
        bs.write_new(work / "interactive-report.json", "{}")
    assert events == [("anchor", str(holder))] and os.listdir(work) == ["report.json"]


# ---- W7-FIX natives
def _w7_owner(path) -> dict:
    """``_winfs.owner_fields`` of ``path`` read by the product's own layer (``acl``: private or other; ``owner``)."""
    from memory_os_v4 import _winfs
    return _winfs.owner_fields(os.lstat(path), path=path)


class _W7Run(types.SimpleNamespace):
    """A run of the product's CLI: ``rc``, ``out`` (its JSON report, cleaned of the token) and the raw ``stdout`` and
    ``stderr``, kept for the leak sweep only: never in its repr, which pytest prints when an assertion fails (Codex
    W7-FIX r1)."""

    def __repr__(self):
        return f"_W7Run(rc={self.rc!r}, out={self.out!r})"


def _w7_clean(secret: str, value):
    """``value`` as a test may print it (a measure, an assertion message): every occurrence of the token replaced by
    ``[token]`` (a JSON round trip; the token is URL-safe base64, which JSON never escapes). A text is cleaned WHOLE
    and cut afterwards (a cut first could leave a piece of the token at its edge)."""
    if not secret:
        return value
    if len(secret) >= 12:
        from secret_guard_430 import plant
        plant(secret)                   # W7-P1b r5: the report guard protects it too
    return json.loads(json.dumps(value, default=str).replace(secret, "[token]"))


def _w7_measure(secret: str, name: str, **values) -> str:
    """``measure`` cleaned of the token (Codex W7-FIX r1: the raw outputs are filtered before the test prints them);
    returns the RAW payload, which the leak sweep then reads (what the product gave the test, before the filter)."""
    measure(name, **_w7_clean(secret, values))
    return json.dumps(values, sort_keys=True, default=str)


def _w7_cli(python, args, *, env, url, secret=""):
    """The product's CLI from a venv of an in-process install, in the installation's environment (``MEMORY_V4_URL``
    of that install, as the follow-up commands set it)."""
    done = subprocess.run([str(python), "-I", "-B", "-m", "memory_os_v4.ops.cli", *args],
                          env={**bs.quickstart_environment(env), "MEMORY_V4_URL": url}, capture_output=True, text=True,
                          timeout=900, stdin=subprocess.DEVNULL)
    try:
        payload = json.loads(done.stdout)
    except ValueError:
        payload = None
    return _W7Run(rc=done.returncode, out=_w7_clean(secret, payload), stdout=done.stdout, stderr=done.stderr)


def _w7_move_aside(path: Path) -> Path:
    """What a person does by hand before a new one-command install: the venv and the store moved away (never deleted)."""
    target = path.with_name(path.name + "-w7fix-before")
    for _ in range(40):
        try:
            os.rename(path, target)
            return target
        except PermissionError:
            time.sleep(0.25)
    os.rename(path, target)
    return target


SWEEP_BLOCK = 1 << 20      # W7-P1b r5: the leak sweeps read every file by blocks (no size limit)


def _w7_own_files(home) -> set:
    """W7-P1b r5 (Codex r2 point 3): the ONLY files a leak sweep does not read, by their EXACT path: the token and
    the backup key of the installation of the profile ``home`` (the product's nominal paths
    ``%USERPROFILE%\\.config\\memory-os\\http.token`` and ``backup.key``), which hold the secret by definition. A
    file of the same name anywhere else, a venv, uv's cache, a journal, a log: all read."""
    base = Path(home) / ".config" / "memory-os"
    return {os.path.normcase(os.path.abspath(base / name)) for name in ("http.token", "backup.key")}


FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _w7_files(roots) -> tuple:
    """W7-P1b r6 (Codex r3 point 4): (files, problems) of a leak sweep. ``files``: (root, path) of every regular file
    below ``roots``; ``problems``: every place the sweep could NOT cover, so that an incomplete coverage fails the
    test as a leak does: ``missing root: <index>`` (a root that is not a directory), ``unreadable: <relative path>``
    (a folder that cannot be listed, an entry that cannot be examined), ``link: <relative path>`` and ``other:
    <relative path>`` (see the rule). Never a value.

    The RULE of links (written): a reparse point below a swept root (a symbolic link to a file or a folder, a
    junction, any other reparse point) is NEVER followed and never read: it is reported as ``link: <relative path>``,
    which FAILS the sweep. The product creates none in a profile, its temporary folders or a work directory; following
    one would take the sweep outside its roots (or loop), ignoring it would hide what it points to. Anything that is
    neither a folder nor a regular file (a device, a socket, a pipe) is ``other: <relative path>`` and fails too.
    Folders are listed with ``os.scandir`` (no ``os.walk``, which skips a folder it cannot list in silence)."""
    import stat
    files, problems = [], []
    for index, root in enumerate(roots):
        root = str(root)
        try:
            info = os.lstat(root)
        except OSError:
            problems.append(f"missing root: {index}")
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
            problems.append(f"link: root {index}")
            continue
        if not stat.S_ISDIR(info.st_mode):
            problems.append(f"missing root: {index}")
            continue
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                with os.scandir(directory) as listing:
                    entries = sorted(listing, key=lambda entry: entry.name)
            except OSError:
                problems.append(f"unreadable: {os.path.relpath(directory, root)}")
                continue
            for entry in entries:
                relative = os.path.relpath(entry.path, root)
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    problems.append(f"unreadable: {relative}")
                    continue
                if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                    problems.append(f"link: {relative}")
                elif stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                elif stat.S_ISREG(info.st_mode):
                    files.append((root, entry.path))
                else:
                    problems.append(f"other: {relative}")
    return files, problems


def _w7_sweep(needles: dict, roots, own) -> list:
    """``<needle name>: <relative path>`` for every file under ``roots`` holding a needle (bytes), but the exact
    paths of ``own``. Every other file is read WHOLE by blocks of ``SWEEP_BLOCK`` with an overlap (a needle across
    two blocks is found; no size limit). r6 (Codex r3 point 4): the files come from ``_w7_files``: every place it
    could not cover (a root missing, a folder it cannot list, an entry it cannot examine, a link of any kind, which is
    never followed, anything that is not a file) is reported with the files that cannot be read (``unreadable:
    <path>``), so an incomplete coverage FAILS the test as a leak does. Never a value."""
    longest = max((len(needle) for needle in needles.values()), default=1)
    files, found = _w7_files(roots)
    for root, path in files:
        relative = os.path.relpath(path, root)
        if os.path.normcase(os.path.abspath(path)) in own:
            continue
        try:
            hits, tail = set(), b""
            with open(path, "rb") as handle:
                while True:
                    block = handle.read(SWEEP_BLOCK)
                    if not block:
                        break
                    window = tail + block
                    hits.update(name for name, needle in needles.items() if needle in window)
                    tail = window[-(longest - 1):] if longest > 1 else b""
        except OSError:
            found.append(f"unreadable: {relative}")
            continue
        found += [f"{name}: {relative}" for name in sorted(hits)]
    return sorted(found)


def _w7_leaks(token: str, texts: dict, roots, *, own=None) -> list:
    """Where the token appears (labels and relative paths only, never the value): in ``texts`` and in every file under
    ``roots`` (the first root is the installation's profile) but the exact token and key files of that profile
    (r5: ``_w7_sweep``; before r5 any file named ``http.token``, any folder ``venv*``, uv's cache and any file over
    64 MiB were left out)."""
    from secret_guard_430 import plant
    if len(token or "") >= 12:
        plant(token)
    found = [label for label, text in texts.items() if token in (text or "")]
    own = _w7_own_files(roots[0]) if own is None else own
    return found + [entry.partition(": ")[2] if entry.startswith("token: ") else entry
                    for entry in _w7_sweep({"token": token.encode("ascii")}, roots, own)]


def _w7_quickstart(done, mode: str):
    """The (argv, completed process) of the quickstart preview or apply a bootstrap run started, or None."""
    for argv, completed in done.results:
        if "quickstart" in argv and ("--apply" in argv) == (mode == "apply"):
            return argv, completed
    return None


def test_windows_w7fix_a_second_install_reuses_the_existing_token(tmp_path, release, monkeypatch):
    """Point 1, native (the proof the audit asked for): a first REAL one-command install (bootstrap after ``y`` ->
    venv -> quickstart preview -> ``quickstart --apply --expect-plan``), then ``uninstall --apply`` (the client file the
    install created leaves; token, store and backup key stay) and a REPEATED ``uninstall --apply`` (point 2: nothing to
    do, no new journal); the venv and the store moved away by hand, as the one-command install requires for a new
    installation; then a SECOND one-command install with the existing token: the quickstart preview says ``ok``, the
    bootstrap finds it as announced (acl private, owned by this user, one link), the apply passes, the token is reused
    byte for byte (same bytes, same file reference, still private; compared in memory, never shown), and the token
    appears in no output, report, journal or log. The second install's work directory is OUTSIDE the profile, in a
    folder that is a safe anchor (W7-FIX r1: made by ``os.mkdir`` under the private root of the W6 step, whose DACL is
    the one of a profile): it and every file the bootstrap wrote (both installs) have the private DACL (point 3).
    Codex W7-FIX r1: no assertion compares the token's bytes (booleans computed first), every output a measure or an
    assertion message prints is cleaned of the token, and the sweep reads the raw outputs and payloads."""
    first = _in_process(tmp_path, release, monkeypatch, tamper=False)
    home = first.profile["home"]
    token = home / ".config" / "memory-os" / "http.token"
    secret_bytes = token.read_bytes() if token.is_file() else b""
    secret = secret_bytes.decode("ascii").strip()
    has_token, first_code = bool(secret), first.code
    payloads = [_w7_measure(secret, "w7fix_first_install", rc=first_code, elapsed_s=first.elapsed, port=first.port)]
    assert first_code == 0 and has_token, _w7_clean(secret, first.out)[-4000:]
    identity = os.lstat(token)
    owner = _w7_owner(token)
    venv_python = home / ".memory-os" / "venv" / "Scripts" / "python.exe"
    journals = home / ".local" / "state" / "memory-os" / "uninstall"
    removed = _w7_cli(venv_python, ["uninstall", "--apply"], env=first.env, url=first.url, secret=secret)
    after_first = sorted(os.listdir(journals)) if journals.is_dir() else []
    again_preview = _w7_cli(venv_python, ["uninstall"], env=first.env, url=first.url, secret=secret)
    again = _w7_cli(venv_python, ["uninstall", "--apply"], env=first.env, url=first.url, secret=secret)
    after_again = sorted(os.listdir(journals)) if journals.is_dir() else []
    payloads.append(_w7_measure(
        secret, "w7fix_uninstall_twice", first_rc=removed.rc,
        first={k: (removed.out or {}).get(k) for k in ("ok", "nothing_to_do", "stamp", "service", "code")},
        clients=[(c.get("client"), c.get("status")) for c in (removed.out or {}).get("clients", [])
                 if c.get("status") not in ("absent", "missing-config", "kept-absent")],
        again_preview={k: (again_preview.out or {}).get(k) for k in ("ok", "nothing_to_do", "blocker_codes")},
        again_rc=again.rc, again={k: (again.out or {}).get(k) for k in ("ok", "nothing_to_do", "stamp", "journal",
                                                                         "service", "code")},
        journals_after_first=len(after_first), journals_after_again=len(after_again),
        stderr=_w7_clean(secret, removed.stderr + again.stderr)[-1500:]))
    assert removed.rc == 0 and removed.out["ok"] is True and removed.out["nothing_to_do"] is False
    assert not (home / ".copilot" / "mcp-config.json").exists() and len(after_first) == 1
    moved = [_w7_move_aside(home / ".memory-os" / "venv"),
             _w7_move_aside(home / ".local" / "share" / "memory-os" / "store")]
    kept_before = token.read_bytes() == secret_bytes
    assert kept_before and (home / ".config" / "memory-os" / "backup.key").is_file()
    # Point 3 in the same real run: the second install's work directory OUTSIDE the profile, in a safe anchor.
    outside = tmp_path / "outside-the-profile"
    outside.mkdir()
    second = _in_process(tmp_path, release, monkeypatch, tamper=False, extra=("--work-dir", str(outside / "work-2")))
    second_code, second_out = second.code, second.out
    previewed = _w7_quickstart(second, "preview")
    applied = _w7_quickstart(second, "apply")
    preview_rc = previewed[1].returncode if previewed else None
    plan = _w7_clean(secret, json.loads(previewed[1].stdout)) if preview_rc == 0 else {}
    target = (plan.get("write_targets") or {}).get("token") or {}
    apply_rc = applied[1].returncode if applied else None
    expect_plan = applied[0][applied[0].index("--expect-plan") + 1] if applied else None
    after = os.lstat(token)
    same_bytes = token.read_bytes() == secret_bytes
    from memory_os_v4 import _winfs
    me = _winfs.current_sid()
    work_dirs = [*sorted((home / ".memory-os").glob("bootstrap-*")), outside / "work-2"]
    work_files = sorted(path for directory in work_dirs for path in directory.iterdir() if path.is_file())
    work_owners = {str(path.relative_to(tmp_path)): _w7_owner(path) for path in [*work_dirs, *work_files]}
    reused_line = any("exists: validated and reused, never printed" in line for line in second_out.splitlines())
    payloads.append(_w7_measure(
        secret, "w7fix_second_install", rc=second_code, elapsed_s=second.elapsed, port=second.port,
        announced_token=[line.strip() for line in second_out.splitlines() if line.strip().startswith("token ")],
        preview_rc=preview_rc, token_state=(plan.get("token") or {}).get("state"),
        token_target={k: target.get(k) for k in ("kind", "acl", "nlink")}, token_owner_is_me=target.get("owner") == me,
        plan_digest=plan.get("plan_digest"), expect_plan=expect_plan, apply_rc=apply_rc, same_bytes=same_bytes,
        same_file=(after.st_dev, after.st_ino) == (identity.st_dev, identity.st_ino),
        owner_before=owner.get("acl"), owner_after=_w7_owner(token).get("acl"),
        work_files={name: fields.get("acl") for name, fields in work_owners.items()},
        work_owner_is_me=all(fields.get("owner") == me for fields in work_owners.values()),
        moved=[str(path.relative_to(home)) for path in moved], tail=second_out.splitlines()[-12:]))
    # Point 2 (judged once both installs are measured): the repeated uninstall had nothing to do, wrote no journal.
    assert again_preview.out["ok"] is True and again_preview.out["nothing_to_do"] is True
    assert again.rc == 0 and again.out["ok"] is True and again.out["nothing_to_do"] is True
    assert again.out["journal"] is None and again.out["service"]["outcome"] == "foreground-not-running"
    assert after_again == after_first
    assert second_code == 0, _w7_clean(secret, second_out)[-6000:]
    assert reused_line
    assert plan["token"] == {"path": str(token), "state": "ok"}
    assert (target["kind"], target["acl"], target["owner"], target["nlink"]) == ("file", "private", me, 1)
    assert apply_rc == 0 and expect_plan == plan["plan_digest"]
    assert same_bytes and (after.st_dev, after.st_ino) == (identity.st_dev, identity.st_ino)
    assert owner == _w7_owner(token) == {"acl": "private", "owner": me}
    assert len(work_dirs) == 2 and len(work_files) >= 4 and (outside / "work-2" / "interactive-report.json").is_file()
    assert all(fields == {"acl": "private", "owner": me} for fields in work_owners.values()), work_owners
    texts = {"first": first.out, "second": second_out, "uninstall": removed.stdout + removed.stderr,
             "uninstall again": again_preview.stdout + again.stdout + again.stderr,
             **{f"measure {i}": payload for i, payload in enumerate(payloads)},
             **{f"child {i} {argv[1:4]}": completed.stdout + (completed.stderr or "")
                for i, (argv, completed) in enumerate(first.results + second.results)}}
    leaks = _w7_leaks(secret, texts, [home, outside])
    assert leaks == []


def test_windows_w7fix_a_widened_token_is_refused_by_name_and_nothing_written(tmp_path, release, monkeypatch):
    """Variant: an existing token whose DACL was widened (Everyone may read it): the one-command install stops after
    ``y`` at the quickstart preview of the venv (``quickstart_blocked``; that preview refused it: ``SecretFileError``),
    never runs ``quickstart --apply``, writes no store, client entry nor backup key, and leaves the token as it was (same
    bytes, its DACL not repaired); the product run directly names the Windows state ``bad-acl:acl=other`` (preview
    without a profile) and refuses preview and apply with a profile (``SecretFileError``), nothing written. Codex W7-FIX
    r1: no assertion compares the token's bytes; what the test prints is cleaned of the token; the sweep reads the raw
    outputs and payloads."""
    from memory_os_v4.ops.auth import write_secret_file
    profile = _profile(tmp_path)
    home = profile["home"]
    token = home / ".config" / "memory-os" / "http.token"
    from secret_guard_430 import made, secret_token
    made(write_secret_file, token, (secret_token() + "\n").encode("ascii"))       # r6: made and registered
    secret_bytes = token.read_bytes()
    secret = secret_bytes.decode("ascii").strip()
    private_before = _w7_owner(token)
    subprocess.run(["icacls", str(token), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
    widened = _w7_owner(token)
    before = tree(home)
    done = _in_process(tmp_path, release, monkeypatch, tamper=False)
    code, out = done.code, done.out
    previewed = _w7_quickstart(done, "preview")
    refusal = _w7_clean(secret, json.loads(previewed[1].stdout)) if previewed else {}
    written = [entry for entry in tree(home) if not entry[0].startswith((".memory-os", "AppData"))]
    venv_python = home / ".memory-os" / "venv" / "Scripts" / "python.exe"
    product_before = tree(home)
    unprofiled = _w7_cli(venv_python, ["quickstart", "--clients", "vscode"], env=done.env, url=done.url, secret=secret)
    profiled = _w7_cli(venv_python, ["quickstart", "--profile", "lexical", "--clients", "vscode"], env=done.env,
                       url=done.url, secret=secret)
    apply = _w7_cli(venv_python, ["quickstart", "--profile", "lexical", "--clients", "vscode", "--apply",
                                  "--expect-plan", "0" * 64], env=done.env, url=done.url, secret=secret)
    payload = _w7_measure(
        secret, "w7fix_widened_token", private_before=private_before.get("acl"), widened=widened.get("acl"),
        bootstrap_rc=code, stop=[line for line in out.splitlines() if "quickstart_blocked" in line][-1:],
        quickstart_preview=refusal, applied=any("--apply" in argv for argv in done.calls), written_outside_venv=written,
        unprofiled={"rc": unprofiled.rc, "token": (unprofiled.out or {}).get("token"),
                    "blocker_codes": (unprofiled.out or {}).get("blocker_codes")},
        profiled={"rc": profiled.rc, "out": profiled.out}, apply={"rc": apply.rc, "out": apply.out})
    assert private_before == {"acl": "private", "owner": private_before["owner"]} and widened["acl"] == "other"
    blocked = "quickstart_blocked" in out      # computed first: an assertion never holds a raw output (Codex r1)
    assert code == 1 and blocked, _w7_clean(secret, out)[-4000:]
    assert refusal == {"ok": False, "code": "quickstart_refused", "error": "SecretFileError",
                       **({"sqlite_attestation": refusal["sqlite_attestation"]} if "sqlite_attestation" in refusal else {})}
    assert not any("--apply" in argv for argv in done.calls)
    assert written == [entry for entry in before if not entry[0].startswith((".memory-os", "AppData"))]
    assert unprofiled.out["token"] == {"path": str(token), "state": "bad-acl:acl=other"}
    assert unprofiled.out["blocker_codes"] == ["setup_profile_required"]
    for refused in (profiled, apply):
        assert refused.rc == 1 and (refused.out["code"], refused.out["error"]) == ("quickstart_refused", "SecretFileError")
    unchanged, kept, still_widened = tree(home) == product_before, token.read_bytes() == secret_bytes, \
        _w7_owner(token) == widened
    assert unchanged and kept and still_widened
    texts = {"bootstrap": out, "unprofiled": unprofiled.stdout + unprofiled.stderr,
             "profiled": profiled.stdout + profiled.stderr, "apply": apply.stdout + apply.stderr, "measure": payload,
             **{f"child {i}": completed.stdout + (completed.stderr or "") for i, (_, completed) in enumerate(done.results)}}
    leaks = _w7_leaks(secret, texts, [home])
    assert leaks == []


def test_windows_w7fix_write_new_is_private_outside_the_profile(tmp_path):
    """Point 3, native. FIRST, with no function the base lacks: ``write_new`` refuses a directory made by ``os.mkdir``
    (what the base bootstrap made: an inherited DACL), under a folder whose inheritable DACL grants Everyone full
    control and under a safe anchor outside the profile; nothing is created in it (the base writes there). W7-FIX r1b
    (by construction, Codex W7-FIX r1 D3): ``write_new`` also refuses a PRIVATE directory (``windows_mkdir_private``)
    that sits under the folder open to Everyone (it could be replaced between the checks and the creation): refused by
    name (the folder, the account), nothing created (the r1 product wrote there). Then, under the safe anchor outside
    the profile: the bootstrap's work directory is created private (owner = this user, protected, one entry ``OICI``)
    and ``write_new`` creates there a file with the private file DACL (one entry, no flag), read back by the product's
    own layer and as SDDL; an existing file or directory is never reused (``FileExistsError``)."""
    from memory_os_v4 import _winfs
    outside = everyone_temp(tmp_path, "F", name="outside-the-profile")
    anchored = tmp_path / "anchored-outside-the-profile"
    anchored.mkdir()
    control = anchored / "control"

    def attempt(directory):
        refused = None
        try:
            bs.write_new(directory / "report.json", '{"ok": true}')
        except PermissionError as exc:
            refused = str(exc)
        created = (directory / "report.json").exists()
        return {"refused": refused, "created": created,
                "acl": _w7_owner(directory / "report.json").get("acl") if created else None}
    rows = {}
    for label, directory in (("os.mkdir under Everyone F", outside / "control"),
                             ("os.mkdir under a safe anchor", control)):
        directory.mkdir()                                           # what the base bootstrap made: os.mkdir
        rows[label] = attempt(directory)
    measure("w7fix_write_new_in_an_os_mkdir_directory", **rows)
    assert all(row["refused"] and not row["created"] for row in rows.values()), rows
    exposed = outside / "private"                                   # r1b: private, but under a folder open to Everyone
    bs.windows_mkdir_private(exposed)
    rows["private under Everyone F"] = attempt(exposed)
    measure("w7fix_r1b_write_new_in_an_unanchored_private_directory", exposed=_w7_owner(exposed).get("acl"),
            **rows["private under Everyone F"])
    assert _w7_owner(exposed)["acl"] == "private" and bs.windows_private_directory_problem(exposed) is None
    assert rows["private under Everyone F"]["refused"] and not rows["private under Everyone F"]["created"], rows
    for label in ("private under Everyone F", "os.mkdir under Everyone F"):
        assert "the directory is not under a safe anchor" in rows[label]["refused"], rows
        assert f"{outside} grants S-1-1-0 the rights 0x001F01FF" in rows[label]["refused"], rows
    assert "the directory is not private to this user" in rows["os.mkdir under a safe anchor"]["refused"], rows
    assert os.listdir(exposed) == [] and os.listdir(outside / "control") == [] and os.listdir(control) == []
    work = anchored / "work"
    bs.windows_mkdir_private(work)
    target = work / "report.json"
    bs.write_new(target, '{"ok": true}')
    me = _winfs.current_sid()
    sddl = {"work": read_sddl(work) or "", "file": read_sddl(target) or ""}
    entries = {name: re.findall(r"\(([^)]*)\)", text.split("D:", 1)[-1]) for name, text in sddl.items()}
    measure("w7fix_write_new_outside", control=_w7_owner(control).get("acl"), work=_w7_owner(work).get("acl"),
            file=_w7_owner(target).get("acl"), owners_are_me=[_w7_owner(p).get("owner") == me for p in (work, target)],
            everyone={name: "WD" in text for name, text in sddl.items()},
            protected={name: "D:P" in text for name, text in sddl.items()},
            entries={name: len(found) for name, found in entries.items()},
            problem=bs.windows_private_directory_problem(work),
            control_problem=bs.windows_private_directory_problem(control), anchor=bs.windows_anchor_problem(anchored))
    assert _w7_owner(control)["acl"] == "other"                     # the control: what the directory gives by default
    assert bs.windows_private_directory_problem(control) is not None
    assert bs.windows_anchor_problem(anchored) is None
    assert _w7_owner(work) == {"acl": "private", "owner": me} and bs.windows_private_directory_problem(work) is None
    assert _w7_owner(target) == {"acl": "private", "owner": me}
    for name in ("work", "file"):
        assert "D:P" in sddl[name] and "WD" not in sddl[name] and len(entries[name]) == 1, sddl[name]
    with pytest.raises(FileExistsError):
        bs.write_new(target, "other")
    with pytest.raises(FileExistsError):
        bs.windows_mkdir_private(work)
    assert target.read_bytes() == b'{"ok": true}'


# ---- W7-FIX r1 natives (Codex W7-FIX r1, D3): the anchor of the work directory
def _w7_rights(message):
    """``(folder, account, rights)`` named by an anchor refusal ("<folder> grants <sid> the rights 0x…"), or None."""
    found = re.search(r"^(.*) grants (\S+) the rights 0x([0-9A-Fa-f]{8})", message or "")
    return (found[1], found[2], found[3].upper()) if found else None


def _w7_device_drive(letter: str, folder, *, remove: str = "") -> str:
    """W7-FIX r1b. ``letter`` made to stand for ``folder`` by a RAW device mapping (``DefineDosDeviceW`` with the NT
    device path of the folder, for this logon session, no broadcast): what subst does without being a subst drive
    (subst does not list it; its ``QueryDosDeviceW`` target is a ``\\Device\\...`` path, not a ``\\??\\`` one). Only the
    final path shows that the letter is not the root of a volume. Returns the target; with ``remove`` (that target),
    removes the mapping instead."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel32.DefineDosDeviceW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR]
    if remove:    # DDD_RAW_TARGET_PATH | DDD_REMOVE_DEFINITION | DDD_EXACT_MATCH_ON_REMOVE | DDD_NO_BROADCAST_SYSTEM
        kernel32.DefineDosDeviceW(0x1 | 0x2 | 0x4 | 0x8, letter, remove)
        return remove
    drive, tail = os.path.splitdrive(str(folder))
    buffer = ctypes.create_unicode_buffer(32768)
    if not kernel32.QueryDosDeviceW(drive, buffer, 32768):
        raise ctypes.WinError(ctypes.get_last_error())
    target = buffer.value + tail
    if not kernel32.DefineDosDeviceW(0x1 | 0x8, letter, target):   # DDD_RAW_TARGET_PATH | DDD_NO_BROADCAST_SYSTEM
        raise ctypes.WinError(ctypes.get_last_error())
    return target


def test_windows_w7fix_r1_the_bootstrap_anchor_is_the_one_of_install_ps1(tmp_path):
    """Codex W7-FIX r1 (D3), native. On the real folders of ``test_windows_b1r2_the_anchor_rule`` (Everyone F, M, DC,
    RX, WD, WA, WEA, AD; a callback entry; an inherit-only Everyone F; CREATOR OWNER F; a parent granting Everyone
    delete-child; Everyone F next to a Deny; the default %TEMP%), the bootstrap's ``windows_anchor_problem`` and
    ``Test-MemoryOsTempAnchor`` of install.ps1 (as written, under 5.1 and 7) give the same verdict and name the same
    folder, account and rights. The path rule of install.ps1 (``test_windows_b1r3_the_real_chain_is_the_logical_one``):
    a junction on the way, a drive made by subst and a UNC path are refused. W7-FIX r1b: the bootstrap and
    ``Test-MemoryOsTempPath`` of install.ps1 (as written, under 5.1 and 7) agree on every path of that rule: admitted,
    a plain folder and its 8.3 short name; refused, a junction, a subst drive, a UNC path and a drive letter that
    stands for a folder through a raw device mapping (not listed by subst, its target not a ``\\??\\`` path: only its
    final path differs, the last clause of the rule), and a folder that does not exist yet on that drive (the bootstrap
    judges the deepest existing folder). The behavioural consequence, measured on
    the usual places: accepted, the folder of the default work directory in this account's real profile (it may not
    exist yet: judged by what the profile passes on), its default %TEMP% and the private root of the W6 step; refused,
    ``C:\\`` itself (owned by TrustedInstaller) and a new folder under it (Authenticated Users would hold modify);
    measured only: ``D:\\``, the workspace, %PUBLIC%, %ProgramData%, the Default profile."""
    default = default_temp()
    folders = {
        "everyone F": everyone_temp(tmp_path, "F", name="t-f"), "everyone M": everyone_temp(tmp_path, "M", name="t-m"),
        "everyone DC": everyone_temp(tmp_path, "DC", name="t-dc"),
        "everyone RX": everyone_temp(tmp_path, "RX", name="t-rx"),
        "everyone WD": everyone_temp(tmp_path, "WD", name="t-wd"),
        "everyone WA": everyone_temp(tmp_path, "WA", name="t-wa"),
        "everyone WEA": everyone_temp(tmp_path, "WEA", name="t-wea"),
        "everyone AD": everyone_temp(tmp_path, "AD", name="t-ad"), "default": default}
    callback = tmp_path / "t-callback"
    callback.mkdir()
    set_dacl(callback, f"D:P(A;OICI;FA;;;{my_sid()})(XA;OICI;FA;;;WD;(Member_of {{SID(BA)}}))")
    folders["callback entry"] = callback
    inherit_only = tmp_path / "t-io"
    inherit_only.mkdir()
    subprocess.run(["icacls", str(inherit_only), "/grant", "*S-1-1-0:(OI)(CI)(IO)(F)"], check=True, capture_output=True)
    folders["everyone inherit-only F"] = inherit_only
    creator = tmp_path / "t-co"
    creator.mkdir()
    subprocess.run(["icacls", str(creator), "/grant", "*S-1-3-0:(OI)(CI)(F)"], check=True, capture_output=True)
    folders["creator owner F"] = creator
    parent = everyone_temp(tmp_path, "DC", name="p-dc")
    (parent / "temp").mkdir()
    subprocess.run(["icacls", str(parent / "temp"), "/inheritance:r", "/grant", f"*{my_sid()}:(OI)(CI)(F)"],
                   check=True, capture_output=True)
    folders["parent grants delete-child"] = parent / "temp"
    denied = everyone_temp(tmp_path, "F", name="t-deny")
    subprocess.run(["icacls", str(denied), "/deny", "*S-1-1-0:(DE)"], check=True, capture_output=True)
    folders["everyone F with a Deny"] = denied
    ours = {label: bs.windows_anchor_problem(path) for label, path in folders.items()}
    results = {"bootstrap": ours}
    for shell in shells():
        script_dir = tmp_path / f"ps-{shell_name(shell)}"
        script_dir.mkdir()
        verdicts, _chain = run_anchor(shell, anchor_script(script_dir), *folders.values())
        theirs = {label: verdicts[str(path)] for label, path in folders.items()}
        results[shell_name(shell)] = theirs
        for label in folders:
            assert (theirs[label] == "") == (ours[label] is None), (shell_name(shell), label, theirs[label], ours[label])
            assert _w7_rights(theirs[label]) == _w7_rights(ours[label]), (label, theirs[label], ours[label])
            if "unsupported type" in theirs[label]:
                assert "unsupported type" in ours[label], ours[label]
    for label in ("everyone F", "everyone M", "everyone DC", "everyone WD", "everyone WA", "everyone WEA",
                  "parent grants delete-child", "everyone F with a Deny"):
        assert ours[label] and "S-1-1-0" in ours[label], (label, ours[label])
    assert ours["parent grants delete-child"].startswith(str(parent) + " grants S-1-1-0")
    for label in ("default", "everyone RX", "everyone AD", "everyone inherit-only F", "creator owner F"):
        assert ours[label] is None, (label, ours[label])
    # The path rule: the chain judged is the real one.
    target = tmp_path / "junction-target"
    target.mkdir()
    junction = tmp_path / "junction"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)], check=True, capture_output=True)
    drive = free_drive()
    subprocess.run(["subst", drive, str(tmp_path)], check=True, capture_output=True)
    try:
        paths = {"through a junction": bs.windows_anchor_problem(junction / "inside"),
                 "a subst drive": bs.windows_anchor_problem(drive + "\\anchored"),
                 "UNC": bs.windows_anchor_problem("\\\\localhost\\C$\\Windows\\Temp")}
    finally:
        subprocess.run(["subst", drive, "/D"], capture_output=True)
    results["path rule"] = paths
    assert "reparse point" in paths["through a junction"], paths
    assert "made by subst" in paths["a subst drive"], paths
    assert "network (UNC)" in paths["UNC"], paths
    # W7-FIX r1b: the whole path rule, the bootstrap next to Test-MemoryOsTempPath of install.ps1, path for path.
    python = os.environ.get("MEMORY_OS_W6_PYTHON") or sys.executable     # outside the W6 step: the one running this
    plain = tmp_path / "plain folder with a long name"
    plain.mkdir()
    mapped = tmp_path / "mapped-folder"
    mapped.mkdir()
    letter = free_drive()
    device = _w7_device_drive(letter, mapped)
    try:
        other = free_drive()
        subprocess.run(["subst", other, str(target)], check=True, capture_output=True)
        try:
            rule = {"plain": str(plain), "short 8.3": short_name(plain), "through a junction": str(junction),
                    "a subst drive": other + "\\", "UNC": "\\\\localhost\\" + str(plain).replace(":", "$", 1),
                    "a device-mapped drive": letter + "\\", "a missing folder on that drive": letter + "\\absent"}
            rule_ours = {label: bs.windows_anchor_problem(path) for label, path in rule.items()}
            kind, device_target = bs._WindowsSecurity().drive_facts(letter)
            facts = {"letter": letter, "device": device, "drive_type": kind, "query_dos_device": device_target,
                     "realpath": os.path.realpath(letter + "\\"), "mapped": str(mapped)}
            rule_theirs = {}
            for shell in shells():
                case = tmp_path / f"path-{shell_name(shell)}"
                case.mkdir()
                done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                       str(path_script(case)), python, *rule.values()], capture_output=True, text=True,
                                      timeout=120, stdin=subprocess.DEVNULL, env=_env(_profile(case / "p")))
                verdicts = dict(line[len("PATH "):].split("|", 1) for line in done.stdout.splitlines()
                                if line.startswith("PATH "))
                assert done.returncode == 0 and len(verdicts) == len(rule), done.stderr
                rule_theirs[shell_name(shell)] = {label: verdicts[path] for label, path in rule.items()}
        finally:
            subprocess.run(["subst", other, "/D"], capture_output=True)
    finally:
        _w7_device_drive(letter, mapped, remove=device)
    results["path rule r1b"] = {"bootstrap": rule_ours, **rule_theirs, "device-mapped drive": facts}
    measure("w7fix_r1b_path_rule", **results["path rule r1b"])
    assert (kind, device_target.startswith("\\??\\")) == (3, False), facts   # a local fixed drive, not a subst one
    for name, theirs in rule_theirs.items():
        for label in rule:
            assert (theirs[label] == "") == (rule_ours[label] is None), (name, label, theirs[label], rule_ours[label])
        assert "differs" in theirs["a device-mapped drive"], (name, theirs)
    for label in ("plain", "short 8.3"):
        assert rule_ours[label] is None, (label, rule_ours[label])
    for label in ("a device-mapped drive", "a missing folder on that drive"):    # judged on the deepest existing folder
        assert rule_ours[label].startswith(f"{letter}\\ differs "), rule_ours
    # The consequence on the usual places.
    real_profile = default.parents[2]
    places = {"default work dir folder (real profile)": real_profile / ".memory-os", "default %TEMP%": default,
              "W6 private root (test folder)": tmp_path, "C:\\": Path("C:\\"),
              "new folder under C:\\": Path(f"C:\\mos-w7fix-r1-absent-{os.getpid()}"), "D:\\": Path("D:\\"),
              "workspace": Path(os.environ.get("GITHUB_WORKSPACE") or ROOT),
              "%PUBLIC%": Path(os.environ.get("PUBLIC") or "C:\\Users\\Public"),
              "%ProgramData%": Path(os.environ.get("ProgramData") or "C:\\ProgramData"),
              "Default profile": real_profile.parent / "Default"}
    usual = {label: {"path": str(path), "exists": path.exists(), "verdict": bs.windows_anchor_problem(path)}
             for label, path in places.items() if label != "D:\\" or path.exists()}
    results["usual places"] = usual
    measure("w7fix_r1_anchor_rule", **results)
    for label in ("default work dir folder (real profile)", "default %TEMP%", "W6 private root (test folder)"):
        assert usual[label]["verdict"] is None, (label, usual[label])
    assert usual["C:\\"]["verdict"] == f"C:\\ is owned by {W7_TI}, who may rewrite its access list", usual["C:\\"]
    assert not usual["new folder under C:\\"]["exists"]
    assert " would be created with S-1-5-11 " in usual["new folder under C:\\"]["verdict"], usual


def _w7_refused_installs(tmp_path, release, monkeypatch, cases: dict) -> dict:
    """The one-command install after ``y`` for each ``{label: (work directory, what the refusal names)}``: refused by
    name (``work_dir_unanchored``) with nothing created (no work directory, no folder made on its way, nothing in the
    profile, no venv). The measured rows, cleaned of any token an install that was not refused might have made."""
    rows = {}
    for index, (label, (work, named)) in enumerate(cases.items()):
        holder_before = sorted(os.listdir(work.parent)) if work.parent.exists() else None
        done = _in_process(tmp_path / f"case-{index}", release, monkeypatch, tamper=False,
                           extra=("--work-dir", str(work)))
        code, out, home = done.code, done.out, done.profile["home"]
        made = home / ".config" / "memory-os" / "http.token"      # absent when refused; cleaned from the row if not
        made_secret = made.read_bytes().decode("ascii", "replace").strip() if made.is_file() else ""
        stop = [line.strip() for line in out.splitlines() if "work_dir_unanchored" in line]
        written = [entry for entry in tree(home) if not entry[0].startswith("AppData")]
        row = {"rc": code, "stop": stop[-1:], "work_exists": work.exists(), "written_in_profile": written,
               "holder_before": holder_before,
               "holder_after": sorted(os.listdir(work.parent)) if work.parent.exists() else None,
               "steps": [argv[1:3] for argv in done.calls], "tail": out.splitlines()[-6:]}
        rows[label] = _w7_clean(made_secret, row)
        # Measured per case BEFORE it is judged, and named in the message (a string: pytest prints it whole), so that
        # a failure says which install was not refused.
        _w7_measure(made_secret, "w7fix_r1_refused_install", case=label, work=str(work), names=named, **row)
        said = f"{label} ({work}): " + json.dumps(rows[label], sort_keys=True, default=str)[:3000]
        refused_by_name = bool(stop) and named in stop[-1]
        assert code == 1 and refused_by_name, said
        assert not work.exists() and written == [] and not (home / ".memory-os").exists(), said
        assert rows[label]["holder_after"] == holder_before, said
    return rows


def test_windows_w7fix_r1_the_work_dir_anchor_against_another_account(tmp_path, release, monkeypatch):
    """Codex W7-FIX r1 (D3), native and adversarial. (a) The one-command install with ``--work-dir`` under a folder
    another account could change (Everyone full control; full control for the adversary account of the W6 step; a
    folder that does not exist yet under a folder whose inherit-only entry would give Authenticated Users modify on
    it; W7-FIX r1b: a drive letter that stands for a folder through a raw device mapping, whose real chain the r1
    product did not judge): after ``y`` the bootstrap refuses by name (``work_dir_unanchored``, naming the account, or
    the final path that differs) before creating anything: no venv, no work directory, no folder made on its way,
    nothing written in the profile. (b) With
    ``--work-dir`` in a safe anchor outside the profile the install completes; then ANOTHER real account (the local
    user of the W6 step, by impersonation) fails to rename, delete or replace the work directory, a file in it, the
    folder that holds it and that folder's parent, and to create a file in the work directory or in its folder.
    Control (asserted: the refusals are not vacuous): that account does create and remove its own file in a folder open
    to Everyone. Measured, not asserted: the same attempts on a private directory made under a folder granting that
    account full control (the case (a) now refuses)."""
    sid = _required("MEMORY_OS_W6_ADVERSARY_SID")
    shared = everyone_temp(tmp_path, "F", name="shared-everyone")
    hostile = everyone_temp(tmp_path, "F", sid=sid, name="shared-adversary")
    io_modify = tmp_path / "io-modify"
    io_modify.mkdir()
    subprocess.run(["icacls", str(io_modify), "/grant", "*S-1-5-11:(OI)(CI)(IO)(M)"], check=True, capture_output=True)
    mapped = tmp_path / "mapped-folder"
    mapped.mkdir()
    letter = free_drive()
    device = _w7_device_drive(letter, mapped)
    cases = {"everyone F": (shared / "work", "S-1-1-0"), "adversary F": (hostile / "work", sid),
             "missing folder under an inherit-only modify": (io_modify / "new" / "work", "S-1-5-11"),
             "a device-mapped drive": (Path(letter + "\\") / "work", f"{letter}\\ differs ")}
    rows = {}
    try:
        rows = _w7_refused_installs(tmp_path, release, monkeypatch, cases)
    finally:
        _w7_device_drive(letter, mapped, remove=device)
    assert sorted(rows) == sorted(cases) and os.listdir(mapped) == []
    assert not (io_modify / "new").exists()
    # (b) a safe anchor outside the profile: the real install, then the other account against what it made.
    anchored = tmp_path / "anchored-outside-the-profile"
    anchored.mkdir()
    anchor = bs.windows_anchor_problem(anchored)
    work = anchored / "work"
    done = _in_process(tmp_path / "case-anchored", release, monkeypatch, tamper=False, extra=("--work-dir", str(work)))
    token = done.profile["home"] / ".config" / "memory-os" / "http.token"
    secret = token.read_bytes().decode("ascii").strip() if token.is_file() else ""
    code = done.code
    files = sorted(path for path in work.iterdir() if path.is_file()) if work.is_dir() else []
    assert anchor is None and code == 0 and files, (anchor, _w7_clean(secret, done.out)[-4000:])
    inside = files[0]
    listing_before = sorted(os.listdir(work))
    attack = adversary([
        ["rename", str(work), str(anchored / "taken")], ["nt_rename", str(work), str(anchored / "taken")],
        ["nt_delete", str(work), None], ["rmdir", str(work), None],
        ["remove", str(inside), None], ["nt_delete", str(inside), None],
        ["nt_rename", str(inside), str(anchored / "taken.json")], ["write", str(work / "planted"), None],
        ["list", str(work), None],
        ["rename", str(anchored), str(tmp_path / "anchored-taken")],
        ["nt_rename", str(anchored), str(tmp_path / "anchored-taken")], ["nt_delete", str(anchored), None],
        ["write", str(anchored / "planted"), None],
        ["rename", str(tmp_path), str(tmp_path) + "-taken"]])
    listing = sorted(os.listdir(work))
    control = adversary([["write", str(shared / "planted"), None], ["remove", str(shared / "planted"), None]])
    measured = hostile / "private"
    bs.windows_mkdir_private(measured)
    exposed = adversary([["nt_open", str(measured), None], ["rename", str(measured), str(hostile / "taken")],
                         ["nt_rename", str(measured), str(hostile / "taken")], ["nt_delete", str(measured), None]])
    _w7_measure(secret, "w7fix_r1_anchor_adversary", sid=sid, refused=rows, anchored=str(anchored), anchor=anchor,
                work_files=[path.name for path in files], attack=attack, listing_after_attack=listing,
                control=control, exposed_measured=exposed)
    assert all(result[2] != "ok" for result in attack["results"]), attack
    assert listing == listing_before and work.is_dir() and anchored.is_dir()
    assert [result[2] for result in control["results"]] == ["ok", "ok"], control


# --------------------------------------------------------------------------------------------- W7-P1b (4.3.0)
# Native Windows guarantees of the P1 audit (revues/w7/P1_AUDIT_v1.md §4) for the bootstrap and install.ps1: family F7
# (the apply is bound to the announcement), and the bootstrap functions of F5 (preview without a write), F6 (data
# kept) and F1 (no secret in an output). Each ``test_windows_f*`` names the POSIX functions whose guarantee it proves
# on the real runner (``module::function``). The entry points are the real ones: install.ps1 in a pseudo console ->
# the bootstrap ``--interactive`` -> ``quickstart --apply --expect-plan`` (real uv, offline wheelhouse, real product);
# the bootstrap's ``main`` in process where a third party must write at an exact moment or where the children are
# counted; the product's CLI from the venv a real bootstrap run made. The tables of cases (one property changed at a
# time) are applied to a REAL quickstart preview and the REAL announcement of the Windows test profile, by the real
# ``compare_preview`` and the product's ``plan_digest``. The test profile is whole (%USERPROFILE%, %APPDATA% and
# %LOCALAPPDATA% below it, its own %TEMP%), the port a free one (never 8765). "Nothing written" is the complete
# inventory of the profile and of TEMP (names and SHA-256) before and after; only NAMES are ever shown. No byte of a
# token reaches an assertion or a measure (``_w7_clean``, booleans computed first, ``_w7_leaks``).
import copy as _p1b_copy
import stat as _p1b_stat

from memory_os_v4.ops import quickstart as _p1b_qs


def _p1b_inventory(*roots, ignore=None) -> dict:
    """Every entry under each root, ``<root name><sep><relative path>`` -> its kind and, for a file, its size and
    SHA-256. A link or a reparse point (junction) is recorded as such and never followed. ``ignore(relative)``: an
    entry left out (its folder is still walked)."""
    found = {}
    for root in roots:
        root = Path(root)
        pending = [root]
        while pending:
            directory = pending.pop()
            with os.scandir(directory) as entries:
                listed = sorted(entry.path for entry in entries)
            for entry in listed:
                relative = os.path.relpath(entry, root)
                info = os.lstat(entry)
                if _p1b_stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    record = ("link",)
                elif _p1b_stat.S_ISDIR(info.st_mode):
                    record = ("directory",)
                    pending.append(entry)
                else:
                    record = ("file", info.st_size, bs.sha256_file(entry))
                if ignore is None or not ignore(relative):
                    found[root.name + os.sep + relative] = record
    return found


def _p1b_changed(before: dict, after: dict, *, outside=()) -> list:
    """The NAMES of the entries that differ between two inventories (never a size nor a digest), but those under one
    of the ``outside`` prefixes (``<root name><sep><folder>``)."""
    names = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
    return [name for name in names if not any(name == prefix or name.startswith(prefix + os.sep) for prefix in outside)]


def _p1b_unexpected(before: dict, after: dict, home, *, venv=True) -> list:
    """W7-P1b r3 (Codex r1, point 1): the NAMES of every change of the inventory outside what the bootstrap must
    write, each exemption named: the folder ``%USERPROFILE%\\.memory-os`` itself, its ``venv`` (when the run may
    create one) and its work directories ``bootstrap-<UTC stamp>-<pid>`` (the bootstrap's own name, l.1858; only
    direct children of ``.memory-os`` with exactly that form). Nothing else is exempt: ``AppData`` (Claude Desktop's
    ``Claude\\claude_desktop_config.json`` included), TEMP, the other client files, the token, the store, the
    journals, the historical store all count."""
    base = Path(home).name + os.sep + ".memory-os"
    work = re.compile(re.escape(base + os.sep) + r"bootstrap-\d{8}T\d{6}Z-\d+")
    allowed = ([base + os.sep + "venv"] if venv else []) + sorted(
        name for name in set(before) | set(after) if work.fullmatch(name))
    return [name for name in _p1b_changed(before, after, outside=allowed) if name != base]


P1B_CLAUDE_DESKTOP = "AppData" + os.sep + "Roaming" + os.sep + "Claude"


def _p1b_secret(home) -> str:
    """The token an install may have created under ``home`` (read to CLEAN what a test prints and to sweep for leaks;
    never shown), or an empty string."""
    from secret_guard_430 import plant
    token = Path(home) / ".config" / "memory-os" / "http.token"
    try:
        found = token.read_bytes().decode("ascii", "replace").strip() if token.is_file() else ""
    except OSError:
        return ""
    if len(found) >= 12:
        plant(found)                    # W7-P1b r5: the report guard protects it too
    return found


def _p1b_secrets(home) -> dict:
    """W7-P1b r3 (Codex r1, point 4): EVERY secret an install may have created under ``home``, by name: the token and
    the textual forms of the backup key (hex, base64, base64url); read to clean what a test shows and to sweep for
    leaks, never shown. ``key-raw`` (bytes) is swept in the files only."""
    import base64
    found = {}
    token = _p1b_secret(home)
    if token:
        found["token"] = token
    key = Path(home) / ".config" / "memory-os" / "backup.key"
    try:
        data = key.read_bytes() if key.is_file() else b""
    except OSError:
        data = b""
    if len(data) == 32:
        found.update({"key-hex": data.hex(), "key-base64": base64.b64encode(data).decode("ascii"),
                      "key-base64url": base64.urlsafe_b64encode(data).decode("ascii"), "key-raw": data})
        from secret_guard_430 import plant
        plant(data)                     # W7-P1b r5: every form registered with the report guard
    return found


def _p1b_clean(secrets: dict, value):
    """``value`` as a test may show it: every textual secret of ``secrets`` replaced by ``[name]`` (longest first; a
    JSON round trip, a text cleaned whole). The cleaning is done BEFORE any assertion or measure reads ``value``."""
    text = json.dumps(value, default=str)
    for name, secret in sorted(secrets.items(), key=lambda item: -len(item[1])):
        if isinstance(secret, str) and secret:
            text = text.replace(secret, "[" + name + "]")
    return json.loads(text)


def _p1b_leaks(secrets: dict, texts: dict, roots, *, own=None) -> list:
    """Where a secret of ``secrets`` appears, as ``<secret name>: <label or relative path>`` (never a value): in
    ``texts`` and in every file under ``roots`` (the first root is the installation's profile) but the EXACT token and
    key files of that profile (r5, Codex r2 point 3: ``_w7_sweep``; no folder, name or size left out; a file that
    cannot be read reported as ``unreadable``)."""
    found = []
    for name, secret in secrets.items():
        if isinstance(secret, str):
            found += [f"{name}: {label}" for label, text in texts.items() if secret in (text or "")]
    needles = {name: (secret.encode("ascii") if isinstance(secret, str) else secret)
               for name, secret in secrets.items()}
    own = _w7_own_files(roots[0]) if own is None else own
    return sorted(found + _w7_sweep(needles, roots, own))


def _p1b_tail(home, text: str, size: int = 4000) -> str:
    """The end of an output as an assertion message may show it: cleaned WHOLE of the token of ``home``, then cut."""
    return _w7_clean(_p1b_secret(home), text or "")[-size:]


def test_guard_the_leak_sweeps_read_every_file_but_the_exact_token_and_key_files(tmp_path):
    """W7-P1b r5 (Codex r2 point 3), portable witness of the W6 sweeps ``_p1b_leaks`` and ``_w7_leaks``: on a profile
    whose token and backup key are at their nominal paths, a COPY of the token in a journal named ``http.token``
    elsewhere, a key form in a folder whose name starts with ``venv``, the token in uv's cache, at the end of a file
    over 64 MiB and across two blocks of the reading are EACH found; only the two nominal files are not read. The
    values are random test values (found by the report guard in ``tmp_path`` like those of any installation)."""
    from secret_guard_430 import secret_bytes, secret_token
    home, temp = tmp_path / "Jo Doe", tmp_path / "temp"
    token, key = secret_token(), secret_bytes()           # r6: made and registered by the guard's factory
    nominal = home / ".config" / "memory-os"
    nominal.mkdir(parents=True)
    (nominal / "http.token").write_bytes(token.encode("ascii") + b"\n")
    (nominal / "backup.key").write_bytes(key)
    copies = {(home, ".local/state/memory-os/logs/http.token"): token.encode("ascii"),
              (home, ".memory-os/venv-before/notes.txt"): key.hex().encode("ascii"),
              (home, ".memory-os/bootstrap-1/uv-cache/entry.txt"): token.encode("ascii"),
              (temp, "across.bin"): b"x" * ((1 << 20) - 10) + token.encode("ascii")}
    for (root, relative), data in copies.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with open(temp / "big.log", "wb") as handle:                   # over 64 MiB, the token at its very end
        handle.seek(64 * 1024 * 1024 + 10)
        handle.write(token.encode("ascii"))
    found = _p1b_leaks({"token": token, "key-hex": key.hex(), "key-raw": key}, {}, [home, temp])
    only_token = _w7_leaks(token, {}, [home, temp])
    del token, key
    expected = sorted(["token: " + os.path.join(".local", "state", "memory-os", "logs", "http.token"),
                       "key-hex: " + os.path.join(".memory-os", "venv-before", "notes.txt"),
                       "token: " + os.path.join(".memory-os", "bootstrap-1", "uv-cache", "entry.txt"),
                       "token: across.bin", "token: big.log"])
    assert found == expected, found
    assert sorted(only_token) == sorted(entry.partition(": ")[2] for entry in expected
                                        if entry.startswith("token: ")), only_token


def _w7_whoami() -> str:
    """The account running the tests, as ``icacls`` names it (``whoami``: the environment of a gate may hide it)."""
    return subprocess.run(["whoami"], check=True, capture_output=True, text=True).stdout.strip()


def _w7_block_listing(folder: Path) -> bool:
    """Make ``folder`` impossible to list for this account (POSIX: mode 0; Windows: a Deny ACE for "list folder" of
    this account, which binds an administrator too); True when listing it now fails."""
    if WINDOWS:
        subprocess.run(["icacls", str(folder), "/deny", f"{_w7_whoami()}:(RD)"], check=True, capture_output=True)
    else:
        os.chmod(folder, 0)
    try:
        with os.scandir(folder):
            return False
    except PermissionError:
        return True


def _w7_unblock_listing(folder: Path) -> None:
    if WINDOWS:
        subprocess.run(["icacls", str(folder), "/remove:d", _w7_whoami()], check=True, capture_output=True)
    else:
        os.chmod(folder, 0o700)


def _w7_folder_link(link: Path, target: Path) -> None:
    """A link to a folder: a junction on Windows (no privilege needed), a symbolic link elsewhere."""
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_guard_the_leak_sweeps_fail_on_a_folder_they_cannot_list_and_never_follow_a_folder_link(tmp_path):
    """W7-P1b r6 (Codex r3 point 4), portable witness of the W6 sweeps (``_w7_files`` behind ``_p1b_leaks`` and
    ``_w7_leaks``): a folder of the profile that cannot be listed (a journal in it), a link of the profile to a folder
    OUTSIDE the swept roots that holds a copy of the token, and a root that does not exist. Each is REPORTED (never
    skipped in silence, the link never followed): ``unreadable: <folder>``, ``link: <link>``, ``missing root: 1``, so
    each sweep fails as a leak does; the copy behind the link is not reached (the rule: a link is never followed). The
    value is made by the guard's factory (registered); the facts are names."""
    from secret_guard_430 import secret_token
    home, temp, outside = tmp_path / "Jo Doe", tmp_path / "temp", tmp_path / "outside-the-roots"
    hidden = home / ".local" / "state" / "memory-os" / "hidden"
    for folder in (hidden, temp, outside):
        folder.mkdir(parents=True)
    token = secret_token()
    (hidden / "journal.json").write_bytes(token.encode("ascii"))
    (outside / "copy.txt").write_bytes(token.encode("ascii"))
    _w7_folder_link(home / "linked", outside)
    blocked = _w7_block_listing(hidden)
    try:
        found = _p1b_leaks({"token": token}, {}, [home, temp])
        only_token = _w7_leaks(token, {}, [home, temp])
        missing = _w7_leaks(token, {}, [home, tmp_path / "absent"])
    finally:
        _w7_unblock_listing(hidden)
    del token
    expected = sorted(["unreadable: " + os.path.join(".local", "state", "memory-os", "hidden"), "link: linked"])
    facts = {"blocked": blocked, "found": found, "only_token": sorted(only_token),
             "missing": sorted(missing) == sorted(expected + ["missing root: 1"])}
    assert facts == {"blocked": True, "found": expected, "only_token": expected, "missing": True}, facts


class _P1bTerminal(Answer):
    """``Answer`` that counts how many times the terminal was asked for, and lets a third party act (``on_read``)
    between the question and the answer."""

    def __init__(self, text="y", on_read=None):
        super().__init__(text)
        self.opened, self.on_read = 0, on_read

    def __call__(self):
        self.opened += 1
        return self

    def readline(self, limit=1024):
        if self.on_read:
            self.on_read()
        return self.text


def _p1b_main(argv, *, pin, env, port, terminal=None, alter=None, runner=subprocess.run, calls=None, patches=None,
              **main_kwargs):
    """The REAL bootstrap ``main`` in process (real children through ``runner``), on a free port: the port constants
    and the quickstart environment moved together, as ``_in_process``. Records every child (``calls``: argv and
    environment; ``results``: argv and completed process, never shown whole), every real quickstart preview
    (``previews``) and what the real ``compare_preview`` was given and answered (``compared``). ``alter(preview)``
    changes the quickstart preview on its way to the bootstrap (what a preview that differs looks like);
    ``patches(patch)`` sets further attributes for the run (a third party acting at an exact moment)."""
    url = f"http://127.0.0.1:{port}/mcp/"
    calls = [] if calls is None else calls
    results, previews, compared = [], [], []
    real_compare = bs.compare_preview

    def compare(preview, announced, *, cell_id):
        found = real_compare(preview, announced, cell_id=cell_id)
        compared.append({"preview": _p1b_copy.deepcopy(preview), "announced": _p1b_copy.deepcopy(announced),
                         "cell_id": cell_id, "differences": list(found)})
        return found

    def run(argv, **kwargs):
        argv = [str(part) for part in argv]
        quickstart = "memory_os_v4.ops.cli" in argv and "quickstart" in argv
        if quickstart:
            kwargs["env"] = {**(kwargs.get("env") or {}), "MEMORY_V4_URL": url}
        calls.append({"argv": argv, "env": dict(kwargs.get("env") or {})})
        completed = runner(argv, **kwargs)
        if quickstart and "--apply" not in argv:
            try:
                seen = json.loads(completed.stdout)
            except (TypeError, ValueError):
                seen = None
            previews.append(seen)
            if alter is not None and isinstance(seen, dict):
                completed.stdout = json.dumps(alter(_p1b_copy.deepcopy(seen)))
        results.append((argv, completed))
        return completed
    out = io.StringIO()
    started = time.monotonic()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bs, "SERVICE_PORT", port)
        patch.setattr(bs, "SERVICE_URL", url)
        patch.setattr(bs, "READY_URL", f"http://127.0.0.1:{port}/ready")
        patch.setattr(bs, "compare_preview", compare)
        if patches is not None:
            patches(patch)
        code = bs.main(list(argv), pin=bs.load_pin(json.dumps(pin)), run=run, environ=env, out=out, terminal=terminal,
                       **main_kwargs)
    try:
        report = json.loads(out.getvalue()) if "--json" in argv else None
    except ValueError:
        report = None
    return types.SimpleNamespace(code=code, out=out.getvalue(), report=report, calls=calls, results=results,
                                 previews=previews, compared=compared, port=port, url=url, env=env,
                                 elapsed=round(time.monotonic() - started, 3))


def _p1b_verbs(calls, program) -> list:
    """The first two arguments of every child whose program is ``program`` (the uv verbs)."""
    return [call["argv"][1:3] for call in calls if call["argv"][0] == str(program)]


def _p1b_quickstart_calls(calls) -> list:
    return [call["argv"] for call in calls if "memory_os_v4.ops.cli" in call["argv"] and "quickstart" in call["argv"]]


def _p1b_seal(preview: dict) -> dict:
    """``preview`` with the ``plan_digest`` the PRODUCT computes for it (what ``quickstart`` prints): a coherent
    digest, so that only the changed property differs."""
    preview = {key: value for key, value in preview.items() if key != "plan_digest"}
    return {**preview, "plan_digest": _p1b_qs.plan_digest(preview)}


def _p1b_service_env(name, value):
    return lambda p: p["service"]["env"].__setitem__(name, value)


def _p1b_difference_cases(client: str) -> list:
    """test_a_quickstart_preview_that_differs_from_the_announcement_stops_before_apply, its 26 properties, each
    changed alone on a real preview (``client``: the first client of that preview): (label, change, words named)."""
    return [
        ("client path", lambda p: p["clients"][0].update(path="/elsewhere/config.json"), f"{client}: path"),
        ("extra client", lambda p: p["clients"].append({"client": "zed", "path": "/x", "action": "create"}),
         "clients ["),
        ("missing client", lambda p: p["clients"].pop(), "clients ["),
        ("refused client", lambda p: p["clients"][0].update(action="refuse-existing-other"), f"{client}: action"),
        ("service label", lambda p: p["service"].update(label="other.label"), "service 'other.label'"),
        ("service path", lambda p: p["service"].update(path="/elsewhere/definition"), "/elsewhere/definition"),
        ("service manager", lambda p: p["service"].update(manager="systemd-user"), "service manager"),
        ("service owned", lambda p: p["service"].update(state="owned"), "service state 'owned'"),
        ("job loaded", lambda p: p["service"].update(loaded_state="loaded"), "service job state"),
        ("service program", lambda p: p["service"]["argv"].__setitem__(0, "/other/python"), "service program"),
        ("service port arg", lambda p: p["service"]["argv"].__setitem__(-2, "9999"), "service program"),
        ("store", _p1b_service_env("MEMORY_V4_DIR", "/elsewhere/store"),
         "service environment differs on MEMORY_V4_DIR"),
        ("ops dir", _p1b_service_env("MEMORY_V4_OPS_DIR", "/elsewhere/ops"), "differs on MEMORY_V4_OPS_DIR"),
        ("service token", _p1b_service_env("MEMORY_V4_TOKEN_FILE", "/elsewhere/t"), "differs on MEMORY_V4_TOKEN_FILE"),
        ("service label env", _p1b_service_env("MEMORY_V4_SERVICE_LABEL", "x"), "differs on MEMORY_V4_SERVICE_LABEL"),
        ("extra env", _p1b_service_env("MEMORY_V4_EMBED_MODEL", "x"), "differs on MEMORY_V4_EMBED_MODEL"),
        ("port", lambda p: p.update(port=9999), "port 9999"),
        ("token", lambda p: p["token"].update(path="/elsewhere/token"), "token '/elsewhere/token'"),
        ("download", lambda p: p.update(downloads_required_bytes=1_681_126), "resource downloads"),
        ("profile", lambda p: p.update(profile="semantic"), "profile 'semantic'"),
        ("cell", lambda p: p.update(cell={"cell_id": "ubuntu2404-arm64-py311"}), "cell 'ubuntu2404-arm64-py311'"),
        ("unknown", lambda p: p.update(unknown_clients=["x"]), "clients ["),
        ("not a preview", lambda p: p.update(writes="something"), "not a quickstart preview"),
        ("interpreter", lambda p: p.update(python="/other/python"), "interpreter '/other/python'"),
        ("backend", lambda p: p.update(backend="jsonl"), "backend 'jsonl'"),
        ("client env", lambda p: p["client_env"].update(MEMORY_V4_OPS_DIR="/elsewhere"), "client environment"),
    ]


# test_a_preview_whose_digest_is_not_its_own_stops_before_apply: 4 digests that are not the preview's own (never
# sealed again).
P1B_DIGEST_FAULTS = [
    ("absent", lambda p: p.pop("plan_digest")),
    ("forged", lambda p: p.update(plan_digest="e" * 64)),
    ("not hex", lambda p: p.update(plan_digest="digest")),
    ("stale", lambda p: p["clients"][0].update(file_sha256="f" * 64)),      # content changed, digest kept
]


def _p1b_token_identity(me, **changes) -> dict:
    """The identity of a private token file as the quickstart preview of THIS system gives it (Windows: ``acl`` and
    ``owner``, never a mode; POSIX: mode 0600), with ``changes``."""
    base = {"kind": "file", "acl": "private", "owner": me, "nlink": 1} if WINDOWS else \
        {"kind": "file", "mode": 0o600, "nlink": 1}
    return {**base, **changes}


def _p1b_coverage_cases(me) -> list:
    """test_the_comparison_covers_token_state_store_and_resources, its 8 cases on a profile WITHOUT a token (one more
    for the Windows state ``bad-acl``): (label, change, words named)."""
    return [
        ("token reused", lambda p: p["token"].update(state="ok"), "token state 'ok'"),
        ("token bad mode", lambda p: p["token"].update(state="bad-permissions:0o644"), "token state"),
        ("token bad acl", lambda p: p["token"].update(state="bad-acl:acl=other"), "token state"),
        ("token file", lambda p: p["write_targets"].update(token=_p1b_token_identity(me)), "token file identity"),
        ("store used", lambda p: p["write_targets"].update(store={"kind": "directory", "entries": 2}),
         "store is not new"),
        ("store file", lambda p: p["write_targets"].update(store={"kind": "file"}), "store is not new"),
        ("download", lambda p: p["provision"].update(ready=False), "resource plan"),
        ("table", lambda p: p["provision"].update(table_source="download"), "resource plan"),
        ("model", lambda p: p["provision"].update(resources=["granite", "cl100k"]), "resource plan"),
    ]


def _p1b_existing_token_cases(me) -> list:
    """The same comparison when a token was ANNOUNCED as reused: the identity the preview gives must be a private
    regular file with one link (Windows: ``acl`` private and owned by the user running the bootstrap; the audit's
    hint: a mode is never read there). Each case changes one field of that identity."""
    words = "token file identity"
    cases = [("two links", lambda p: p["write_targets"]["token"].update(nlink=2), words),
             ("a link", lambda p: p["write_targets"]["token"].update(kind="link"), words),
             ("a directory", lambda p: p["write_targets"]["token"].update(kind="directory"), words),
             ("no file", lambda p: p["write_targets"].update(token=None), words),
             ("state absent", lambda p: p["token"].update(state="absent"), "token state 'absent'")]
    if WINDOWS:
        cases += [("acl other", lambda p: p["write_targets"]["token"].update(acl="other"), words),
                  ("acl unreadable", lambda p: p["write_targets"]["token"].update(acl=None), words),
                  ("another owner", lambda p: p["write_targets"]["token"].update(owner="S-1-1-0"), words),
                  ("a mode instead of an acl", lambda p: p["write_targets"].update(
                      token={"kind": "file", "mode": 0o600, "nlink": 1}), words)]
    else:
        cases += [("mode 0644", lambda p: p["write_targets"]["token"].update(mode=0o644), words)]
    return cases


def _p1b_differences(preview, announced, cell_id, cases, *, sealed=True) -> dict:
    """For each case, what the REAL ``compare_preview`` says of ``preview`` with that one property changed (and, when
    ``sealed``, a coherent digest): how many differences, whether the expected one is named, whether the digest is."""
    rows = {}
    for label, change, *words in cases:
        other = json.loads(json.dumps(preview))
        change(other)
        if sealed:
            other = _p1b_seal(other)
        found = bs.compare_preview(other, announced, cell_id=cell_id)
        rows[label] = {"differences": len(found), "digest": any("plan_digest" in item for item in found),
                       "named": any(words[0] in item for item in found) if words else None,
                       "said": [item[:200] for item in found[:3]]}
    return rows


def _p1b_with_token(preview, announced, me) -> tuple:
    """The (preview, announcement) pair of the same machine WITH an existing private token: reused, never created."""
    preview, announced = json.loads(json.dumps(preview)), json.loads(json.dumps(announced))
    preview["token"]["state"] = "ok"
    preview["write_targets"]["token"] = _p1b_token_identity(me, dev=1, ino=2, size=44, mtime_ns=3, ctime_ns=4)
    announced["token"].update(exists=True, state="exists: validated and reused, never printed")
    return _p1b_seal(preview), announced


def _p1b_legacy_announcement(announced, legacy: str) -> dict:
    """The announcement of the same machine if the bootstrap had announced the HISTORICAL store (the regression
    test_end_to_end_a_fresh_home_real_selection_real_prepare_and_the_comparison_agree pins)."""
    announced = json.loads(json.dumps(announced))
    announced["store"] = legacy
    announced["service"].update(bs.expected_service(python=announced["python"], store=legacy,
                                                    ops_dir=announced["ops_dir"], token=announced["token"]["path"]))
    return announced


# test_the_plan_digest_moves_with_every_written_property: 13 properties.
P1B_DIGEST_PROPERTIES = [
    ("service owned", lambda p: p["service"].update(state="owned")),
    ("job loaded", lambda p: p["service"].update(loaded_state="loaded")),
    ("service argv", lambda p: p["service"]["argv"].append("--other")),
    ("service env", lambda p: p["service"]["env"].update(MEMORY_V4_DIR="/elsewhere")),
    ("definition", lambda p: p["service"].update(path="/elsewhere.plist")),
    ("client file", lambda p: p["clients"][0].update(file_sha256="f" * 64)),
    ("client path", lambda p: p["clients"][0].update(path="/elsewhere.json")),
    ("client action", lambda p: p["clients"][0].update(action="replace")),
    ("token", lambda p: p["token"].update(path="/elsewhere/token")),
    ("profile", lambda p: p.update(profile="semantic")),
    ("python", lambda p: p.update(python="/other/python")),
    ("download", lambda p: p.update(downloads_required_bytes=1)),
    ("consent", lambda p: p.update(replace_existing=["cursor"])),
]
# test_the_digest_covers_token_resources_and_every_write_target: 10 properties (Windows identities: acl/owner).
P1B_DIGEST_TARGETS = [
    ("token state", lambda p: p["token"].update(state="ok")),
    ("token identity", lambda p: p["write_targets"].update(token=_p1b_token_identity("S-1-5-21-1-2-3-1001", ino=1))),
    ("backup key action", lambda p: p["backup_key"].update(action="reuse", state="ok")),
    ("backup key identity", lambda p: p["write_targets"].update(
        backup_key=_p1b_token_identity("S-1-5-21-1-2-3-1001", ino=2))),
    ("store", lambda p: p["write_targets"].update(store={"kind": "directory", "entries": 3})),
    ("ops dir", lambda p: p["write_targets"].update(ops_dir={"kind": "directory", "entries": 1})),
    ("journals", lambda p: p["write_targets"].update(journals={"kind": "directory", "entries": 1})),
    ("provision ready", lambda p: p["provision"].update(ready=False)),
    ("provision files", lambda p: p["provision"].update(files=[{"target": "/x", "present": False}])),
    ("provision env", lambda p: p["provision"]["env"].update(HF_HUB_CACHE="/x")),
]
P1B_VOLATILE = {"created_at": 0, "disk_free_bytes": 1, "port_state": "unknown"}     # outside the digest


def _p1b_digest_rows(plan: dict, cases, digest) -> dict:
    """``digest(list of plans) -> list of digests`` is the PRODUCT's ``plan_digest``. For each case: whether the digest
    of the plan with that one property changed differs from the plan's own, and whether the bootstrap computes the
    same value as the product for it (``quickstart_plan_digest``). Row ``(plan)``: the plan itself, against the digest
    it was printed with; row ``(volatile)``: time, free disk and port probe changed, digest unchanged."""
    plans = []
    for _, change in cases:
        other = json.loads(json.dumps(plan))
        change(other)
        plans.append(other)
    volatile = {**json.loads(json.dumps(plan)), **P1B_VOLATILE}
    digests = digest([plan, volatile, *plans])
    rows = {"(plan)": {"printed": digests[0] == plan.get("plan_digest"),
                       "bootstrap": bs.quickstart_plan_digest(plan) == digests[0]},
            "(volatile)": {"same": digests[1] == digests[0]}}
    for (label, _), other, value in zip(cases, plans, digests[2:]):
        rows[label] = {"moved": value != digests[0], "bootstrap": bs.quickstart_plan_digest(other) == value,
                       "hex": bool(re.fullmatch(r"[0-9a-f]{64}", value or ""))}
    return rows


def _p1b_plant(home: Path, relative: str, data: bytes = b"{}\n") -> Path:
    path = Path(home).joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _p1b_script_args(*extra) -> list:
    """The script route of the README manual install on Windows (route i, the only one of the cell)."""
    return ["--uv", _required("MEMORY_OS_W6_UV"), "--profile", "lexical", "--cpython", "3.11", "--clients", "vscode",
            "--wheelhouse", str(_wheelhouse()), *extra]


def _p1b_venv_python(home) -> Path:
    return Path(home) / ".memory-os" / "venv" / "Scripts" / "python.exe"


def _p1b_shipped_by_a_wheel(installed: dict, home) -> list:
    """The ``__pycache__`` entries OUTSIDE the venv that a wheel itself ships, unpacked by uv into its cache
    (W7-P1b r2, W6 run 47134794740: ``uv-cache/archive-v0/<id>/numpy/distutils/__pycache__/conv_template.cpython-311.pyc``
    with only that one ``__pycache__`` in the venv: no byte compilation ran). A file is admitted ONLY when it is in an
    archive of uv's cache in the bootstrap work directory, its path in that archive is listed in the RECORD of a
    distribution installed in the venv WITH ITS SHA-256, and the venv holds the same path with the same bytes; a
    directory, only when it holds at least one entry and every entry below it is admitted. Anything Python wrote by
    running is in no RECORD (or not with its bytes) and stays refused."""
    home = Path(home)
    venv_root = home.name + os.sep + os.path.join(".memory-os", "venv", "Lib", "site-packages")
    recorded = set()
    for record in sorted((home / ".memory-os" / "venv" / "Lib" / "site-packages").glob("*.dist-info/RECORD")):
        for line in record.read_text(encoding="utf-8").splitlines():
            path, digest = (line.split(",") + ["", ""])[:2]
            if digest.startswith("sha256="):
                recorded.add((path.replace("/", os.sep), digest[len("sha256="):]))

    def archived(name):
        parts = name.split(os.sep)
        if (len(parts) > 6 and parts[1] == ".memory-os" and parts[2].startswith("bootstrap-")
                and parts[3:5] == ["uv-cache", "archive-v0"]):
            return os.sep.join(parts[6:])
        return None

    def admitted_file(name):
        inner, entry = archived(name), installed.get(name)
        if inner is None or not entry or entry[0] != "file":
            return False
        b64 = base64.urlsafe_b64encode(bytes.fromhex(entry[2])).decode("ascii").rstrip("=")
        return (inner, b64) in recorded and installed.get(venv_root + os.sep + inner) == entry

    admitted = []
    for name, entry in installed.items():
        if "__pycache__" not in name or archived(name) is None:
            continue
        if entry[0] == "file" and admitted_file(name):
            admitted.append(name)
        elif entry[0] == "directory":
            below = [other for other in installed if other.startswith(name + os.sep)]
            if below and all(installed[other][0] == "directory" or admitted_file(other) for other in below):
                admitted.append(name)
    return sorted(admitted)


@pytest.fixture(scope="module")
def p1b_script_route(tmp_path_factory, release):
    """ONE real run of the bootstrap's script route with both consents (``--apply --acquire-cpython``: real uv, the
    offline wheelhouse, the real product) on a test profile, inventoried before and after. It leaves a venv holding
    the product of this commit that ``quickstart --apply`` never ran from: the tests below read what that run did
    (never judged here) and use this venv as the product's command line on fresh profiles."""
    root = tmp_path_factory.mktemp("w7p1b-script-route")
    profile = _profile(root)
    env, port = _env(profile), free_port()
    before = _p1b_inventory(profile["home"], profile["temp"])
    done = _p1b_main(_p1b_script_args("--apply", "--acquire-cpython", "--json"), pin=release.pin, env=env, port=port)
    return types.SimpleNamespace(done=done, profile=profile, env=env, before=before, url=done.url,
                                 after=_p1b_inventory(profile["home"], profile["temp"]),
                                 python=_p1b_venv_python(profile["home"]))


def _p1b_cli(route, profile, args, *, secret=""):
    """The product's command line (the venv of ``p1b_script_route``) for ANOTHER test profile, on a free port chosen
    once for that profile (the port is part of the plan and of its digest)."""
    url = profile.setdefault("url", f"http://127.0.0.1:{free_port()}/mcp/")
    return _w7_cli(route.python, args, env=_env(profile), url=url, secret=secret)


P1B_DIGESTS = ("import json, sys\nfrom memory_os_v4.ops import quickstart\n"
               "print(json.dumps([quickstart.plan_digest(plan) for plan in json.load(sys.stdin)]))\n")


def _p1b_product_digests(route, profile):
    """``plan_digest`` of the INSTALLED product (the venv), for a list of plans handed on its standard input."""
    def digest(plans):
        done = subprocess.run([str(route.python), "-I", "-B", "-c", P1B_DIGESTS], input=json.dumps(plans),
                              env=bs.quickstart_environment(_env(profile)), capture_output=True, text=True,
                              timeout=300)
        assert done.returncode == 0, done.stderr[-2000:]
        return json.loads(done.stdout)
    return digest


# Served AS memory_os_bootstrap.py and verified by its SHA-256 like any bootstrap: it loads the REAL filled bootstrap
# (W7P1B_REAL_BOOTSTRAP) and runs its ``main`` with the route install.ps1 gave, on the free port W7P1B_PORT (the port
# constants and the quickstart environment moved together, as ``_in_process``; never 8765). It records, one JSON line
# each, every child the bootstrap starts (argv, return code, the NAMES of its environment; the output of the quickstart
# preview only) and what the real ``compare_preview`` was given (the announcement) and answered.
P1B_CHAIN = r'''
import importlib.util, json, os, subprocess, sys
_OWN = {}


def main():
    real, log, port = os.environ["W7P1B_REAL_BOOTSTRAP"], os.environ["W7P1B_LOG"], int(os.environ["W7P1B_PORT"])
    spec = importlib.util.spec_from_file_location("w7p1b_real_bootstrap", real)
    b = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = b
    spec.loader.exec_module(b)
    url = "http://127.0.0.1:%d/mcp/" % port
    b.SERVICE_PORT, b.SERVICE_URL, b.READY_URL = port, url, "http://127.0.0.1:%d/ready" % port

    def note(record):
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
    compare = b.compare_preview

    def spy(preview, announced, *, cell_id):
        found = compare(preview, announced, cell_id=cell_id)
        note({"event": "compare", "announced": announced, "cell_id": cell_id, "differences": found})
        return found
    b.compare_preview = spy

    def run(argv, **kwargs):
        argv = [str(part) for part in argv]
        quickstart = "memory_os_v4.ops.cli" in argv and "quickstart" in argv
        if quickstart:
            kwargs["env"] = dict(kwargs.get("env") or {}, MEMORY_V4_URL=url)
        done = subprocess.run(argv, **kwargs)
        record = {"event": "run", "argv": argv, "rc": done.returncode, "env": sorted(kwargs.get("env") or {})}
        if quickstart and "--apply" not in argv:
            record["stdout"] = done.stdout
        note(record)
        return done
    note({"event": "main", "argv": sys.argv[1:]})
    code = b.main(sys.argv[1:], run=run)
    note({"event": "exit", "code": code})
    return code
'''


def _p1b_chain_runs(log: Path) -> list:
    """The recorded events of ``P1B_CHAIN``, one list per run of the bootstrap."""
    runs = []
    for line in (log.read_text(encoding="utf-8").splitlines() if log.exists() else []):
        event = json.loads(line)
        if event["event"] == "main":
            runs.append([])
        runs[-1].append(event)
    return runs


def _p1b_flat(text: str) -> str:
    return (text or "").replace("\r", "").replace("\n", "")       # a pseudo console may break long lines


def test_windows_f7_install_ps1_after_y_applies_exactly_the_announced_plan_and_a_second_run_is_refused(tmp_path,
                                                                                                       release):
    """F7-apply-lie-a-l-annonce and F6-conservation-donnees, by the WHOLE real chain: install.ps1 (only its
    ``$ReleaseBase`` rewritten) under Windows PowerShell 5.1 in a pseudo console -> the verified bootstrap
    ``--interactive`` (the real filled one, on a free port) -> the question, ``y`` typed -> real uv and the offline
    wheelhouse -> the quickstart preview of the venv compared -> ``quickstart --apply --expect-plan``.

    - test_bootstrap_oneliner_413::test_after_y_every_step_runs_in_order_with_exactly_the_announced_clients: the steps
      in order (the CPython named, venv, install, quickstart preview, quickstart apply; no /ready on Windows: the
      foreground serve is the next step shown), the preview and the apply run with EXACTLY the announced clients, the
      apply bound to the digest of that very preview, both in the allow-listed environment, nothing started after the
      apply, the report saved in the work directory (no token, no ``_quickstart_plan``), no ``__pycache__`` written
      outside the venv;
    - test_bootstrap_oneliner_413::test_end_to_end_a_fresh_home_real_selection_real_prepare_and_the_comparison_agree
      (positive side) and ...::test_the_announced_store_is_the_one_quickstart_really_selects[False]: on a fresh
      profile the announcement compares equal to the REAL preview of the product, and the announced store is the one
      the product selected (``%USERPROFILE%\\.local\\share\\memory-os\\store``; the historical one is never created);
    - test_bootstrap_oneliner_413::test_main_returns_zero_after_y_and_a_second_run_refuses_the_existing_venv and
      ...::test_every_refusal_comes_before_the_question[venv]: exit 0 after ``y``; the SAME command again is refused
      before any question (``venv_exists``; the prompt never appears), runs nothing but ``uv --version``, and changes
      nothing: the whole profile and TEMP are identical (names and SHA-256), the venv neither cleared nor reused.

    F1: the token and the backup key the apply created appear in no output of the chain, in the record of the
    children, in the report nor in any file of the profile but their own (W7-P1b r3: the key too; the sweep reads the
    raw texts first, then every text is cleaned of both before any assertion or measure)."""
    shell = shells()[0]                                             # Windows PowerShell 5.1: the README command's
    profile = _profile(tmp_path)
    home, temp = profile["home"], profile["temp"]
    dirs, _ = _path_with_python_and_uv(tmp_path)
    port, log = free_port(), tmp_path / "chain.jsonl"
    wrapper = P1B_CHAIN.encode("utf-8")
    server = Server({"memory_os_bootstrap.py": wrapper, "SHA256SUMS": sums_for(wrapper)})
    env = _env(profile, path_dirs=dirs, extra={"W7P1B_REAL_BOOTSTRAP": str(release.bootstrap), "W7P1B_LOG": str(log),
                                               "W7P1B_PORT": str(port)})
    try:
        script = ps1_copy(tmp_path, server.base)
        command = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "--clients", "vscode",
                   "--wheelhouse", str(_wheelhouse())]
        first = conpty_run(command, env=env, cwd=str(tmp_path), wait_for="[y/N]", answer=b"y\r", timeout=900)
        installed = _p1b_inventory(home, temp, ignore=own_cache)
        second = conpty_run(command, env=env, cwd=str(tmp_path), wait_for="[y/N]", answer=b"y\r", timeout=300)
        after = _p1b_inventory(home, temp, ignore=own_cache)
    finally:
        server.close()
    secret = _p1b_secret(home)
    secrets = _p1b_secrets(home)
    runs = _p1b_chain_runs(log)
    events = runs[0] if runs else []
    children = [event for event in events if event["event"] == "run"]
    compared = [event for event in events if event["event"] == "compare"]
    uv, python = str(tmp_path / "uvbin" / "uv.exe"), str(_p1b_venv_python(home))
    quickstart = [event for event in children if "quickstart" in event["argv"]]
    try:
        plan = json.loads(quickstart[0]["stdout"]) if quickstart else {}
    except (KeyError, ValueError):
        plan = {}
    announced = compared[0]["announced"] if compared else {}
    work_dirs = sorted((home / ".memory-os").glob("bootstrap-*")) if (home / ".memory-os").is_dir() else []
    report_path = work_dirs[0] / "interactive-report.json" if work_dirs else None
    report_text = report_path.read_text(encoding="utf-8") if report_path and report_path.is_file() else ""
    report = json.loads(report_text) if report_text else {}
    verbs = [event["argv"][1:3] for event in children if event["argv"][0] == uv]
    again = [event for event in (runs[1] if len(runs) > 1 else [])]
    pycache = [name for name in installed if "__pycache__" in name]
    shipped = _p1b_shipped_by_a_wheel(installed, home)
    values = dict(
        rc=first["returncode"], prompt_seen_s=first["prompt_seen_s"],
        elapsed_s=first["elapsed_s"], port=port, programs=[os.path.basename(e["argv"][0]) for e in children],
        uv_verbs=verbs, quickstart=[event["argv"][5:] for event in quickstart],
        quickstart_rc=[event["rc"] for event in quickstart], differences=[event["differences"] for event in compared],
        announced_clients=[(item.get("client"), item.get("path")) for item in announced.get("clients", [])],
        announced_store=announced.get("store"), plan_digest=plan.get("plan_digest"),
        steps=[step.get("step") for step in report.get("steps", [])], ready=report.get("ready"),
        pycache_in_venv=len([name for name in pycache if (os.sep + "venv" + os.sep) in name]),
        pycache_outside=[name for name in pycache if (os.sep + "venv" + os.sep) not in name],
        pycache_shipped_by_a_wheel=shipped,
        second_rc=second["returncode"], second_prompt_seen_s=second["prompt_seen_s"],
        second_children=[event["argv"][1:3] for event in again if event["event"] == "run"],
        second_changed=_p1b_changed(installed, after), left=leftovers(temp),
        tail=[line for line in first["output"].splitlines() if line.strip()][-6:],
        second_tail=[line for line in second["output"].splitlines() if line.strip()][-4:])
    payload = json.dumps(values, sort_keys=True, default=str)
    # r3 (Codex r1, point 4): the leak sweep reads the RAW texts first (names only); then every text, document and
    # measure is cleaned of the token AND of the key forms BEFORE any assertion or measure reads it.
    raw_texts = {"first run": first["output"], "second run": second["output"], "report": report_text,
                 "measure": payload, "record of the children": log.read_text(encoding="utf-8")}
    leaks = _p1b_leaks(secrets, raw_texts, [home, temp])
    del raw_texts
    # r5 (Codex r2 point 1): the facts about the secrets are computed BEFORE any assertion (booleans and names), then
    # the secrets themselves are dropped; every object an assertion below may show (the record of the children: their
    # argv, environment and outputs; the plan; the comparison; the report; the outputs) is rebuilt from cleaned data.
    secret_facts = {"token": bool(secret), "forms": sorted(secrets)}
    del secret
    first = {**first, "output": _p1b_clean(secrets, first["output"])}
    second = {**second, "output": _p1b_clean(secrets, second["output"])}
    report_text, report = _p1b_clean(secrets, report_text), _p1b_clean(secrets, report)
    runs = _p1b_clean(secrets, runs)
    events = runs[0] if runs else []
    children = [event for event in events if event["event"] == "run"]
    compared = [event for event in events if event["event"] == "compare"]
    quickstart = [event for event in children if "quickstart" in event["argv"]]
    plan, announced = _p1b_clean(secrets, plan), _p1b_clean(secrets, announced)
    again = [event for event in (runs[1] if len(runs) > 1 else [])]
    measure("p1b_chain_after_y", **_p1b_clean(secrets, values), leaks=leaks,
            secrets_swept=sorted(secrets))
    del secrets
    said = first["output"][-4000:]
    assert first["prompt_seen_s"] is not None and first["returncode"] == 0, said
    assert "Memory OS AI is installed" in _p1b_flat(first["output"]), said
    # ---- every step in order, exactly the announced clients, the apply bound to the preview's own digest
    assert all(event["argv"][0] in (uv, python) for event in children), [e["argv"][0] for e in children]
    assert verbs == [["--version"], ["--version"], ["python", "install"], ["venv", "--no-config"],
                     ["pip", "install"]], verbs
    preview_argv = [python, "-I", "-B", "-m", "memory_os_v4.ops.cli", "quickstart", "--profile", "lexical",
                    "--clients", "vscode"]
    assert [event["argv"] for event in quickstart] == [
        preview_argv, [*preview_argv, "--apply", "--expect-plan", plan.get("plan_digest")]]
    assert [event["rc"] for event in quickstart] == [0, 0] and children[-1] is quickstart[-1]
    order = [children.index(next(e for e in children if e["argv"][:2] == [uv, verb])) for verb in ("venv", "pip")]
    assert order[0] < order[1] < children.index(quickstart[0]) < children.index(quickstart[1])
    allowed = {key.upper() for key in (*bs.CHILD_ENV_KEEP, *bs.WINDOWS_ENV_KEEP, "PYTHONDONTWRITEBYTECODE",
                                       "MEMORY_V4_URL")}
    for event in quickstart:                                        # MEMORY_V4_URL: the free port of this test only
        assert {key.upper() for key in event["env"]} <= allowed, event["env"]
    assert [step["step"] for step in report["steps"]] == ["acquire_cpython", "venv", "install", "quickstart_preview",
                                                         "quickstart_apply"]
    assert all(step["returncode"] == 0 for step in report["steps"])
    assert report["ok"] is True and report["stage"] == "complete"
    assert report["ready"]["code"] == "not_checked_windows_foreground"
    # ---- the announcement is the real preview: clients, store, digest
    assert len(compared) == 1 and compared[0]["differences"] == [] and compared[0]["cell_id"] == CELL
    client_file = str(home / ".copilot" / "mcp-config.json")
    assert [(item["client"], item["path"]) for item in announced["clients"]] == [("vscode", client_file)]
    assert [(row["client"], row["path"]) for row in plan["clients"]] == [("vscode", client_file)]
    assert [item["client"] for item in report["announced"]["clients"]] == ["vscode"]
    assert re.fullmatch(r"[0-9a-f]{64}", plan["plan_digest"]) and bs.quickstart_plan_digest(plan) == plan["plan_digest"]
    assert _p1b_qs.plan_digest(plan) == plan["plan_digest"]
    store = str(home / ".local" / "share" / "memory-os" / "store")
    assert announced["store"] == plan["service"]["env"]["MEMORY_V4_DIR"] == store == bs.store_directory(str(home))
    assert os.path.isdir(store) and not (home / ".memory-os-v4").exists()
    assert (home / ".copilot" / "mcp-config.json").is_file()
    assert (home / ".config" / "memory-os" / "http.token").is_file()
    # ---- the report: in the work directory, bound to the installation, nothing secret
    stamp = report["quickstart_apply"]["stamp"]
    assert len(work_dirs) == 1 and report_path.is_file()
    assert stamp and f"'--undo' '{stamp}' '--with-service'" in report["next"]["undo"]
    assert "$env:MEMORY_V4_URL = " in report["next"]["doctor"] and f"127.0.0.1:{port}" in report["next"]["doctor"]
    assert "Bearer" not in report_text and "_quickstart_plan" not in report_text and ":8765" not in report_text
    # nothing byte-compiled outside the venv: a __pycache__ there is only what a wheel itself ships (RECORD, SHA-256)
    assert [name for name in pycache if (os.sep + "venv" + os.sep) not in name and name not in shipped] == []
    # ---- the same command again: refused before any question, nothing run, nothing changed
    refused = second["output"][-3000:]
    assert second["prompt_seen_s"] is None and second["returncode"] == 1, refused
    assert "venv_exists" in _p1b_flat(second["output"]), refused
    assert "refused before any question" in _p1b_flat(second["output"]), refused
    assert [event["argv"] for event in again if event["event"] == "run"] == [[uv, "--version"]]
    assert not [event for event in again if event["event"] == "compare"]
    assert _p1b_changed(installed, after) == [] and leftovers(temp) == []
    assert os.path.isfile(python)
    # ---- F1: the token and the key of this installation, nowhere but in their own files (swept above, on the raw
    # texts, before any cleaning; r3: the key forms too)
    assert secret_facts["token"] is True, secret_facts
    assert {"token", "key-hex", "key-base64", "key-base64url", "key-raw"} <= set(secret_facts["forms"]), secret_facts
    assert leaks == [], leaks


def test_windows_f7_a_preview_that_differs_from_the_announcement_never_reaches_the_apply(tmp_path, release):
    """F7-apply-lie-a-l-annonce: what was confirmed (the announcement) must be exactly what ``quickstart --apply``
    would write; any difference stops the one-command install after ``y`` and before the apply.

    First the stop itself, by the real bootstrap in process after ``y`` (real uv, real venv, real product), the REAL
    quickstart preview changed on its way to the bootstrap, once per POSIX function: a client path (coherent digest),
    a content changed with its digest kept (stale), a store that is not empty (coherent digest). Each time:
    ``interactive_preview_mismatch`` naming the difference, ``quickstart --apply`` never started, and nothing written
    outside the venv and the work directory (no token, store, client entry nor journal).

    Then every case, on the REAL preview and the REAL announcement of the first of these runs (Windows test profile:
    foreground service, no definition, native paths), one property changed at a time, judged by the real
    ``compare_preview``:
    - test_bootstrap_oneliner_413::test_a_quickstart_preview_that_differs_from_the_announcement_stops_before_apply:
      its 26 properties, each named, with a coherent digest (never the digest difference);
    - test_bootstrap_oneliner_413::test_a_preview_whose_digest_is_not_its_own_stops_before_apply: absent, forged, not
      hexadecimal, stale: the digest difference;
    - test_bootstrap_oneliner_413::test_the_comparison_covers_token_state_store_and_resources: its 8 cases, plus the
      Windows token state ``bad-acl`` and, for an announced EXISTING token, every field of the Windows identity
      (``acl``, ``owner``, link count, kind; a mode is never accepted there);
    - test_bootstrap_oneliner_413::test_end_to_end_a_fresh_home_real_selection_real_prepare_and_the_comparison_agree:
      the unchanged pair compares equal; announcing the historical store instead makes the comparison refuse
      (``MEMORY_V4_DIR``)."""
    transit = {
        "client path": (lambda p: _p1b_seal({**p, "clients": [{**p["clients"][0], "path": "C:\\elsewhere.json"},
                                                              *p["clients"][1:]]}), "vscode: path", False),
        "stale digest": (lambda p: {**p, "clients": [{**p["clients"][0], "file_sha256": "f" * 64},
                                                     *p["clients"][1:]]}, "plan_digest", True),
        "store used": (lambda p: _p1b_seal({**p, "write_targets": {**p["write_targets"], "store": {
            "kind": "directory", "entries": 2}}}), "store is not new", False),
    }
    rows, base = {}, None
    for index, (label, (alter, words, digest_named)) in enumerate(transit.items()):
        profile = _profile(tmp_path / f"run-{index}")
        home, temp = profile["home"], profile["temp"]
        before = _p1b_inventory(home, temp)
        terminal = _P1bTerminal("y")
        done = _p1b_main(_bootstrap_args(), pin=release.pin, env=_env(profile), port=free_port(), terminal=terminal,
                         alter=alter)
        after = _p1b_inventory(home, temp)
        # r3: only the venv and the work directory are exempt (AppData, TEMP and every client file count)
        outside = _p1b_unexpected(before, after, home)
        found = done.compared[0]["differences"] if done.compared else None
        rows[label] = {"rc": done.code, "elapsed_s": done.elapsed, "differences": found,
                       "stopped": "interactive_preview_mismatch" in done.out,
                       "said_not_run": "quickstart --apply was NOT run" in done.out,
                       "quickstart": [argv[5:] for argv in _p1b_quickstart_calls(done.calls)],
                       "written_outside_venv": outside, "prompts": len(terminal.prompts),
                       "changed_in_temp_or_appdata": _p1b_changed(before, after, outside=(
                           home.name + os.sep + ".memory-os",)),
                       "claude_desktop": sorted(name for name in after if name.startswith(
                           home.name + os.sep + P1B_CLAUDE_DESKTOP))}
        said = f"{label}: " + json.dumps(_w7_clean(_p1b_secret(home), rows[label]), default=str)[:3000]
        assert done.code == 1 and rows[label]["stopped"] and rows[label]["said_not_run"], said
        assert len(done.compared) == 1 and any(words in item for item in found), said
        assert any("plan_digest" in item for item in found) is digest_named, said
        assert len(_p1b_quickstart_calls(done.calls)) == 1 and not any("--apply" in call["argv"] for call in done.calls)
        assert outside == [] and _p1b_venv_python(home).is_file(), said
        assert rows[label]["changed_in_temp_or_appdata"] == [] and rows[label]["claude_desktop"] == [], said
        assert terminal.opened == 1 and terminal.prompts == [bs.CONFIRM_PROMPT]
        if base is None:
            base = (done.previews[0], done.compared[0]["announced"], done.compared[0]["cell_id"], home)
    measure("p1b_preview_mismatch_stops", **rows)
    preview, announced, cell_id, base_home = base
    me = bs.windows_user_sid() if WINDOWS else None
    client = preview["clients"][0]["client"]
    unchanged = bs.compare_preview(preview, announced, cell_id=cell_id)
    differing = _p1b_differences(preview, announced, cell_id, _p1b_difference_cases(client))
    faults = _p1b_differences(preview, announced, cell_id, P1B_DIGEST_FAULTS, sealed=False)
    coverage = _p1b_differences(preview, announced, cell_id, _p1b_coverage_cases(me))
    with_token, announced_token = _p1b_with_token(preview, announced, me)
    reused = bs.compare_preview(with_token, announced_token, cell_id=cell_id)
    existing = _p1b_differences(with_token, announced_token, cell_id, _p1b_existing_token_cases(me))
    legacy = bs.compare_preview(preview, _p1b_legacy_announcement(
        announced, bs.native_path(str(base_home), bs.STORE_SUBPATH)), cell_id=cell_id)
    measure("p1b_preview_mismatch_cases", unchanged=unchanged, reused=reused, legacy=[item[:200] for item in legacy],
            service={key: preview["service"].get(key) for key in ("state", "loaded_state", "manager", "path")},
            differing=differing, faults=faults, coverage=coverage, existing=existing)
    assert cell_id == CELL and unchanged == [] and reused == []
    assert len(differing) == 26 and len(faults) == 4 and len(coverage) == 9
    for label, row in differing.items():
        assert row["named"] and not row["digest"], (label, row)
    for label, row in faults.items():
        assert row["digest"], (label, row)
    for label, row in {**coverage, **existing}.items():
        assert row["named"] and not row["digest"], (label, row)
    assert any("MEMORY_V4_DIR" in item for item in legacy), legacy


def test_windows_f7_a_change_between_the_preview_and_the_answer_stops_with_nothing_written(tmp_path, release):
    """F7-apply-lie-a-l-annonce, test_bootstrap_oneliner_413::
    test_a_change_between_the_preview_and_the_answer_stops_with_nothing_written: the confirmation is for the preview
    shown. A third party changes the machine between the question and the ``y`` (in process: it acts when the answer is
    read): a client file appears, a token appears, the store fills, the venv appears, the historical store appears.
    Each time the plan computed again after ``y`` differs: ``preflight_changed``, nothing run but ``uv --version``
    (no venv, no install, no quickstart), and nothing written: the whole profile and TEMP are what they were when the
    answer was read (names and SHA-256)."""
    variants = {"a client file appears": (".copilot/mcp-config.json", b"{}\n"),
                "a token appears": (".config/memory-os/http.token", b"not-a-token-a-test-file\n"),
                "the store fills": (".local/share/memory-os/store/store.sqlite3", b""),
                "the venv appears": (".memory-os/venv/theirs", b"kept"),
                "the historical store appears": (".memory-os-v4/store.sqlite3", b"x")}
    rows = {}
    for index, (label, (relative, data)) in enumerate(variants.items()):
        profile = _profile(tmp_path / f"case-{index}")
        home, temp = profile["home"], profile["temp"]
        calls, seen = [], {}

        def third_party():
            _p1b_plant(home, relative, data)
            seen.update(calls=len(calls), inventory=_p1b_inventory(home, temp))
        terminal = _P1bTerminal("y", on_read=third_party)
        done = _p1b_main(_bootstrap_args(), pin=release.pin, env=_env(profile), port=free_port(), terminal=terminal,
                         calls=calls)
        later = [call["argv"][1:] for call in calls[seen.get("calls", 0):]]
        changed = _p1b_changed(seen.get("inventory", {}), _p1b_inventory(home, temp))
        rows[label] = {"rc": done.code, "asked": terminal.opened, "stopped": "preflight_changed" in done.out,
                       "confirmed": "Confirmed." in done.out, "children_after_the_answer": later, "changed": changed,
                       "stop": [line.strip()[:300] for line in done.out.splitlines() if "STOPPED" in line][-1:]}
        said = f"{label}: " + json.dumps(rows[label], default=str)[:3000]
        assert terminal.opened == 1 and terminal.prompts == [bs.CONFIRM_PROMPT] and "calls" in seen, said
        assert done.code == 1 and rows[label]["stopped"] and not rows[label]["confirmed"], said
        assert later and all(argv == ["--version"] for argv in later), said
        assert not _p1b_quickstart_calls(calls) and changed == [], said
        assert not _p1b_venv_python(home).exists() and not list((home / ".memory-os").glob("bootstrap-*")), said
    measure("p1b_change_before_the_answer", **rows)


def test_windows_f7_the_plan_digest_binds_the_apply_to_the_accepted_plan(tmp_path, release, p1b_script_route):
    """F7-apply-lie-a-l-annonce (and F1, F6), by the product's own command line run from the venv a real bootstrap run
    made, on fresh Windows test profiles: ``quickstart --profile lexical --clients vscode`` (the JSON preview and its
    ``plan_digest``) and ``quickstart ... --apply --expect-plan <digest>``.

    - test_bootstrap_oneliner_413::test_the_plan_digest_moves_with_every_written_property (13 properties) and
      ...::test_the_digest_covers_token_resources_and_every_write_target (10): on a REAL Windows preview (foreground
      service, identities with ``acl``/``owner``), each property changed alone moves the digest the INSTALLED product
      computes; the volatile facts do not; the bootstrap computes the same value as the product every time, and the
      printed ``plan_digest`` is that value;
    - ...::test_a_token_removed_between_preview_and_apply_is_refused_before_any_write: an existing private token is
      announced (state ``ok``, identity of a file); removed, the next preview has another digest, and the apply bound
      to the accepted digest is refused (``plan_digest_mismatch``) before any write (profile and TEMP identical);
    - ...::test_a_token_whose_identity_changed_moves_the_digest (F7 and F1-secrets-sorties-journaux): the same VALUE in
      another file (written beside, renamed over) moves the digest (another file reference); the value itself is in no
      preview of the product, in no output of the bootstrap that announces this token as reused (interactive preview,
      ``--json`` plan), and in no file but the token;
    - ...::test_a_store_that_fills_between_preview_and_apply_moves_the_digest (F6): an empty store is announced with 0
      entries; once a file is in it the digest moves and the apply bound to the accepted digest is refused before any
      write."""
    from memory_os_v4.ops.auth import write_secret_file
    from secret_guard_430 import made, secret_token          # r6: every value made and registered by the guard
    route = p1b_script_route
    assert route.done.code == 0 and route.python.is_file(), _p1b_tail(route.profile["home"], route.done.out)
    args = ["quickstart", "--profile", "lexical", "--clients", "vscode"]

    def fresh(name):
        made = _profile(tmp_path / name)
        return made, made["home"], made["temp"]

    def refused_apply(profile, accepted, secret=""):
        home, temp = profile["home"], profile["temp"]
        before = _p1b_inventory(home, temp)
        apply = _p1b_cli(route, profile, [*args, "--apply", "--expect-plan", accepted], secret=secret)
        return apply, _p1b_changed(before, _p1b_inventory(home, temp))

    # ---- the tables, on the real preview of a fresh profile
    profile, home, temp = fresh("tables")
    before = _p1b_inventory(home, temp)
    shown = _p1b_cli(route, profile, args)
    preview_wrote = _p1b_changed(before, _p1b_inventory(home, temp))
    plan = shown.out or {}
    digest = _p1b_product_digests(route, profile)
    properties = _p1b_digest_rows(plan, P1B_DIGEST_PROPERTIES, digest) if shown.rc == 0 else {}
    targets = _p1b_digest_rows(plan, P1B_DIGEST_TARGETS, digest) if shown.rc == 0 else {}
    measure("p1b_digest_tables", rc=shown.rc, ok=plan.get("ok"), blockers=plan.get("blocker_codes"),
            preview_wrote=preview_wrote, token=plan.get("token"), write_targets=plan.get("write_targets"),
            service={key: (plan.get("service") or {}).get(key) for key in ("state", "loaded_state", "manager", "path")},
            properties=properties, targets=targets)
    assert shown.rc == 0 and plan["ok"] is True and preview_wrote == [], plan.get("blockers")
    assert plan["token"]["state"] == "absent" and plan["write_targets"]["token"] is None
    assert plan["service"]["state"] == "foreground" and plan["python"] == str(route.python)
    assert len(properties) == 13 + 2 and len(targets) == 10 + 2
    for rows in (properties, targets):
        assert rows["(plan)"] == {"printed": True, "bootstrap": True} and rows["(volatile)"] == {"same": True}
        for label, row in rows.items():
            if not label.startswith("("):
                assert row == {"moved": True, "bootstrap": True, "hex": True}, (label, row)

    # ---- a token removed between the preview and the apply
    profile, home, temp = fresh("token-removed")
    token = home / ".config" / "memory-os" / "http.token"
    made(write_secret_file, token, (secret_token() + "\n").encode("ascii"))
    secret = _p1b_secret(home)
    first = _p1b_cli(route, profile, args, secret=secret)
    accepted = (first.out or {}).get("plan_digest")
    token.unlink()
    second = _p1b_cli(route, profile, args)
    apply, wrote = refused_apply(profile, accepted or "0" * 64)
    removed = {"first_rc": first.rc, "token": (first.out or {}).get("token", {}).get("state"),
               "target_kind": ((first.out or {}).get("write_targets", {}).get("token") or {}).get("kind"),
               "second_rc": second.rc, "second_token": (second.out or {}).get("token", {}).get("state"),
               "moved": (second.out or {}).get("plan_digest") != accepted, "apply_rc": apply.rc,
               "apply": {key: (apply.out or {}).get(key) for key in ("ok", "code")}, "wrote": wrote}
    payloads = [_w7_measure(secret, "p1b_token_removed", **removed)]
    assert first.rc == 0 and first.out["ok"] is True and removed["token"] == "ok" and removed["target_kind"] == "file"
    assert second.rc == 0 and removed["second_token"] == "absent" and removed["moved"]
    assert re.fullmatch(r"[0-9a-f]{64}", accepted) and second.out["plan_digest"] != accepted
    assert apply.rc == 1 and removed["apply"] == {"ok": False, "code": "plan_digest_mismatch"}
    assert wrote == [] and not token.exists() and not (home / ".copilot").exists()
    leaks = _w7_leaks(secret, {"first": first.stdout + first.stderr, "measure": payloads[0]}, [home, temp])
    assert leaks == []

    # ---- the same value in another file: the digest moves, the value is never shown
    profile, home, temp = fresh("token-identity")
    token = home / ".config" / "memory-os" / "http.token"
    value = (secret_token() + "\n").encode("ascii")
    made(write_secret_file, token, value)
    secret = _p1b_secret(home)
    one = _p1b_cli(route, profile, args, secret=secret)
    beside = token.with_name(token.name + ".new")
    made(write_secret_file, beside, value)
    os.replace(beside, token)
    two = _p1b_cli(route, profile, args, secret=secret)
    asked = _P1bTerminal("y")
    env = _env(profile)
    announced = _p1b_main(_bootstrap_args(), pin=release.pin, env=env, port=free_port(), terminal=lambda: None)
    printed = _p1b_main(_p1b_script_args("--json"), pin=release.pin, env=env, port=free_port(), terminal=asked)
    targets_seen = [((run.out or {}).get("write_targets", {}).get("token") or {}) for run in (one, two)]
    reused_line = any("exists: validated and reused, never printed" in line for line in announced.out.splitlines())
    identity = {"rc": [one.rc, two.rc], "states": [(run.out or {}).get("token", {}).get("state") for run in (one, two)],
                "moved": (one.out or {}).get("plan_digest") != (two.out or {}).get("plan_digest"),
                "another_file": [target.get("ino") for target in targets_seen],
                "same_bytes": token.read_bytes() == value, "bootstrap_rc": [announced.code, printed.code],
                "announced_reused": reused_line, "asked": asked.opened}
    payloads.append(_w7_measure(secret, "p1b_token_identity", **identity))
    assert identity["rc"] == [0, 0] and identity["states"] == ["ok", "ok"] and identity["same_bytes"]
    assert identity["moved"] and targets_seen[0]["ino"] != targets_seen[1]["ino"]
    assert all(target.get("kind") == "file" and target.get("nlink") == 1 for target in targets_seen)
    assert announced.code == bs.EXIT_NOT_CONFIRMED and reused_line and printed.code == 0 and asked.opened == 0
    texts = {"preview before": one.stdout + one.stderr, "preview after": two.stdout + two.stderr,
             "bootstrap interactive preview": announced.out, "bootstrap --json plan": printed.out,
             **{f"measure {i}": payload for i, payload in enumerate(payloads)}}
    leaks = _w7_leaks(secret, texts, [home, temp]) if secret else ["no token"]
    assert leaks == []

    # ---- a store that fills between the preview and the apply
    profile, home, temp = fresh("store-fills")
    store = home / ".local" / "share" / "memory-os" / "store"
    from memory_os_v4 import _winfs as winfs_of_the_tree
    # W7-FIX3 (strict rule, Romain 2026-12-04): an existing empty store is used only with the private DACL of _winfs
    winfs_of_the_tree.makedirs_private(store)
    empty = _p1b_cli(route, profile, args)
    accepted = (empty.out or {}).get("plan_digest")
    (store / "store.sqlite3").write_bytes(b"")
    filled = _p1b_cli(route, profile, args)
    apply, wrote = refused_apply(profile, accepted or "0" * 64)
    fills = {"empty_rc": empty.rc, "entries": [((run.out or {}).get("write_targets", {}).get("store") or {})
                                                .get("entries") for run in (empty, filled)],
             "filled_rc": filled.rc, "filled_blockers": (filled.out or {}).get("blocker_codes"),
             "moved": (filled.out or {}).get("plan_digest") != accepted,
             "apply_rc": apply.rc, "apply": {key: (apply.out or {}).get(key) for key in ("ok", "code")}, "wrote": wrote}
    measure("p1b_store_fills", **fills)
    assert empty.rc == 0 and empty.out["ok"] is True and fills["entries"] == [0, 1]
    assert re.fullmatch(r"[0-9a-f]{64}", accepted) and re.fullmatch(r"[0-9a-f]{64}", filled.out["plan_digest"])
    assert fills["moved"]
    assert apply.rc == 1 and apply.out["ok"] is False
    assert apply.out["code"] in ("plan_digest_mismatch", "preflight_refused"), fills
    assert wrote == [] and sorted(os.listdir(store)) == ["store.sqlite3"] and not (home / ".config").exists()


def test_windows_f5_the_script_route_acquires_nothing_without_consent_and_never_applies_quickstart(
        tmp_path, release, p1b_script_route):
    """F5-apercu-sans-ecriture, the bootstrap's SCRIPT route (the manual install of the README on Windows: route i),
    by its real ``main`` with real uv:

    - test_bootstrap_411::test_route_i_names_the_cpython_and_downloads_nothing_without_the_consent: on a profile whose
      uv Python directory (``%APPDATA%\\uv\\python``, uv's own default) holds nothing, the preview names the CPython,
      its source, its destination and the consent it waits for, runs only ``uv --version`` and writes nothing (profile
      and TEMP identical); ``--apply`` WITHOUT ``--acquire-cpython`` never runs ``uv python install``, gives every uv
      command ``UV_PYTHON_DOWNLOADS=never``, acquires no CPython (nothing named ``cpython-*`` under that directory),
      creates no venv and fails by name (``venv_creation_failed``, naming ``--acquire-cpython``); it writes only its
      private work directory;
    - test_bootstrap_411::test_no_command_ever_names_uvx_or_applies_quickstart: the complete script route WITH both
      consents (``--apply --acquire-cpython``, the run of ``p1b_script_route``) starts only uv and the venv's
      interpreter, never ``uvx``, and the only quickstart it runs is the PREVIEW: no ``--apply`` in any child nor in
      any recorded step; afterwards no token, store, client entry nor journal exists: outside ``.memory-os`` (the venv
      and the work directory) the profile is what it was; the apply is only SHOWN as the next command to launch."""
    uv = os.path.abspath(_required("MEMORY_OS_W6_UV"))
    # ---- no acquisition without the consent
    profile = _profile(tmp_path)
    home, temp = profile["home"], profile["temp"]
    env = _env(profile)
    env.pop("UV_PYTHON_INSTALL_DIR", None)
    python_dir = home / "AppData" / "Roaming" / "uv" / "python"
    before = _p1b_inventory(home, temp)
    shown = _p1b_main(_p1b_script_args("--json"), pin=release.pin, env=env, port=free_port())
    preview_wrote = _p1b_changed(before, _p1b_inventory(home, temp))
    plan = shown.report or {}
    cpython = [item for item in plan.get("acquisitions", []) if item["object"].startswith("CPython")]
    refused = _p1b_main(_p1b_script_args("--apply", "--json"), pin=release.pin, env=env, port=free_port())
    report = refused.report or {}
    wrote = _p1b_changed(before, _p1b_inventory(home, temp))
    acquired = sorted(name for name in (os.listdir(python_dir) if python_dir.is_dir() else [])
                      if name.lower().startswith("cpython-"))
    downloads = sorted({call["env"].get("UV_PYTHON_DOWNLOADS") for call in refused.calls if call["argv"][0] == uv})
    measure("p1b_script_route_without_consent", preview_rc=shown.code, preview_verbs=_p1b_verbs(shown.calls, uv),
            preview_wrote=preview_wrote, cpython=cpython, route=plan.get("route"),
            acquire_command=(plan.get("commands") or {}).get("acquire_cpython"), apply_rc=refused.code,
            code=report.get("code"), error=(report.get("error") or "")[:400], verbs=_p1b_verbs(refused.calls, uv),
            uv_python_downloads=downloads, acquired=acquired, wrote=wrote,
            python_dir_listing=sorted(os.listdir(python_dir)) if python_dir.is_dir() else None)
    request = bs.STANDALONE[CELL]["request"]
    assert shown.code == 0 and plan["route"] == "i" and plan["cell"]["cell_id"] == CELL, plan.get("blockers")
    assert len(cpython) == 1 and cpython[0]["destination"] == str(python_dir) == plan["uv_python_dir"]
    assert cpython[0]["source"] == bs.STANDALONE_SOURCE and cpython[0]["sha256"] is None
    assert cpython[0]["when"] == "--apply --acquire-cpython (skipped by uv when already installed)"
    assert f"'python' 'install' '--no-config' '--no-bin' '{request}'" in plan["commands"]["acquire_cpython"]
    assert str(python_dir) in plan["no_write_check"]["scope"] and plan["no_write_check"]["identical"] is True
    assert _p1b_verbs(shown.calls, uv) == [["--version"]] and len(shown.calls) == 1 and preview_wrote == []
    assert refused.code == 1 and report["code"] == "venv_creation_failed" and "--acquire-cpython" in report["error"]
    assert ["python", "install"] not in _p1b_verbs(refused.calls, uv) and downloads == ["never"]
    assert all(call["argv"][0] == uv for call in refused.calls), [call["argv"][0] for call in refused.calls]
    assert report["sqlite_attestation"]["venv"]["state"] == "not_created" and acquired == []
    assert not (home / ".memory-os" / "venv").exists() and not _p1b_quickstart_calls(refused.calls)
    # r3: no venv may exist here; only the work directory is exempt (uv's folder under AppData counts too)
    assert _p1b_unexpected(before, _p1b_inventory(home, temp), home, venv=False) == []
    # ---- the complete script route never applies quickstart
    route = p1b_script_route
    done, home = route.done, route.profile["home"]
    report = done.report or {}
    python = str(route.python)
    programs = sorted({call["argv"][0] for call in done.calls})
    seen = [call["argv"] for call in done.calls]
    steps = [step["command"] for step in report.get("steps", [])]
    # r3: only the venv and the work directory are exempt (AppData, TEMP and every client file count)
    outside = _p1b_unexpected(route.before, route.after, home)
    measure("p1b_script_route_complete", rc=done.code, elapsed_s=done.elapsed, code=report.get("code"),
            programs=[os.path.basename(program) for program in programs], verbs=_p1b_verbs(done.calls, uv),
            quickstart=[argv[5:] for argv in _p1b_quickstart_calls(done.calls)],
            steps=[step.get("step") for step in report.get("steps", [])], written_outside_venv=outside,
            changed_in_temp_or_appdata=_p1b_changed(route.before, route.after,
                                                    outside=(home.name + os.sep + ".memory-os",)),
            next=report.get("next"))
    assert done.code == 0 and report["ok"] is True and report["stage"] == "complete", _p1b_tail(home, done.out)
    assert seen and set(programs) <= {uv, python}, programs
    assert not any("uvx" in part.lower() for argv in seen for part in argv) and not any("uvx" in s for s in steps)
    assert not any("--apply" in argv for argv in seen) and not any("--apply" in step for step in steps)
    assert _p1b_quickstart_calls(done.calls) == [[python, "-I", "-B", "-m", "memory_os_v4.ops.cli", "quickstart",
                                                  "--profile", "lexical", "--clients", "vscode"]]
    assert [step["step"] for step in report["steps"]] == ["acquire_cpython", "venv", "install", "quickstart_preview"]
    assert report["quickstart"]["ok"] is True
    assert report["next"].startswith("# PowerShell\n& '") and "'--apply'" in report["next"]    # shown, never launched
    assert outside == [] and os.path.isfile(python)
    assert not [name for name in route.after if name.startswith(home.name + os.sep + P1B_CLAUDE_DESKTOP)]
    for absent in (".config", ".copilot", ".local", ".memory-os-v4"):
        assert not (home / absent).exists(), absent


def test_windows_f6_an_existing_venv_or_store_is_refused_before_any_question_and_kept(tmp_path, release,
                                                                                    p1b_script_route):
    """F6-conservation-donnees: what a user already has under ``%USERPROFILE%`` (a venv, a store) is never cleared,
    reused nor handed to uv; the refusal comes before any question and changes nothing (whole profile and TEMP: names
    and SHA-256).

    - test_bootstrap_411::test_an_existing_venv_is_never_cleared_or_reused: the script route ``--apply`` on a profile
      whose ``.memory-os\\venv`` holds a file of the user: ``venv_exists`` alone, only ``uv --version`` run;
    - test_bootstrap_411::test_a_venv_that_appears_after_the_preflight_is_never_handed_to_uv: a third party creates
      the venv after the preflight (in process: right after the bootstrap wrote its requirements file): ``venv_exists``,
      "uv venv was not run", no uv command but ``--version``, the third party's file kept;
    - test_bootstrap_oneliner_413::test_every_refusal_comes_before_the_question (its cases reachable on Windows: an
      existing venv, a store already used; the launchd definition and the missing service manager do not exist on
      Windows, D11): the one-command install in process with a terminal that would answer ``y``: refused before any
      question (the terminal is never asked for), for a venv, a new store already used, a historical store already used
      and a historical store that merely exists; and through the REAL chain (install.ps1 under Windows PowerShell 5.1
      in a pseudo console, the real bootstrap): the prompt never appears, exit 1, nothing changed;
    - test_bootstrap_oneliner_413::test_the_announced_store_is_the_one_quickstart_really_selects[True]: when the
      historical store exists, the store the bootstrap would announce is the one the PRODUCT (its command line from a
      real venv) selects: ``%USERPROFILE%\\.memory-os-v4``; on a fresh profile both give the new store."""
    uv = os.path.abspath(_required("MEMORY_OS_W6_UV"))
    rows = {}
    # ---- the script route: an existing venv
    profile = _profile(tmp_path / "script-venv")
    home, temp = profile["home"], profile["temp"]
    _p1b_plant(home, ".memory-os/venv/kept", b"mine")
    before = _p1b_inventory(home, temp)
    done = _p1b_main(_p1b_script_args("--apply", "--json"), pin=release.pin, env=_env(profile), port=free_port())
    rows["script route, existing venv"] = {
        "rc": done.code, "blocker_codes": (done.report or {}).get("blocker_codes"), "verbs": _p1b_verbs(done.calls, uv),
        "children": len(done.calls), "changed": _p1b_changed(before, _p1b_inventory(home, temp))}
    assert done.code == 1 and done.report["blocker_codes"] == ["venv_exists"], rows
    assert done.report["code"] == "preflight_refused" and _p1b_verbs(done.calls, uv) == [["--version"]]
    assert len(done.calls) == 1 and rows["script route, existing venv"]["changed"] == []
    # ---- the script route: a venv that appears after the preflight
    profile = _profile(tmp_path / "script-race")
    home, temp = profile["home"], profile["temp"]
    venv = home / ".memory-os" / "venv"
    real_write = bs.write_new
    written = []

    def racing(path, text):
        real_write(path, text)
        written.append(os.path.basename(str(path)))
        venv.mkdir(parents=True, exist_ok=True)                    # someone creates it between the preflight and uv
        (venv / "theirs").write_bytes(b"kept")
    done = _p1b_main(_p1b_script_args("--apply", "--json"), pin=release.pin, env=_env(profile), port=free_port(),
                     patches=lambda patch: patch.setattr(bs, "write_new", racing))
    report = done.report or {}
    rows["script route, venv appears"] = {
        "rc": done.code, "code": report.get("code"), "error": (report.get("error") or "")[:300],
        "verbs": _p1b_verbs(done.calls, uv), "steps": report.get("steps"), "written_by_the_bootstrap": written,
        "venv_listing": sorted(os.listdir(venv)) if venv.is_dir() else None}
    assert done.code == 1 and report["code"] == "venv_exists" and "uv venv was not run" in report["error"], rows
    assert _p1b_verbs(done.calls, uv) == [["--version"]] and len(done.calls) == 1 and report["steps"] == []
    assert written[:1] == [f"requirements-{CELL}-lexical.txt"] and sorted(os.listdir(venv)) == ["theirs"]
    assert (venv / "theirs").read_bytes() == b"kept"
    assert report["sqlite_attestation"]["venv"]["state"] == "not_created"
    # ---- the one-command install, in process: refused before any question
    cases = {"venv": (".memory-os/venv/kept", "venv_exists"),
             "new store used": (".local/share/memory-os/store/store.sqlite3", "existing_installation"),
             "historical store used": (".memory-os-v4/store.sqlite3", "existing_installation"),
             "historical store present": (".memory-os-v4/", "legacy_store_present")}
    profiles = {}
    for index, (label, (relative, code)) in enumerate(cases.items()):
        profile = profiles[label] = _profile(tmp_path / f"interactive-{index}")
        home, temp = profile["home"], profile["temp"]
        if relative.endswith("/"):
            home.joinpath(*relative.strip("/").split("/")).mkdir(parents=True)
        else:
            _p1b_plant(home, relative, b"mine")
        before = _p1b_inventory(home, temp)
        terminal = _P1bTerminal("y")
        done = _p1b_main(_bootstrap_args(), pin=release.pin, env=_env(profile), port=free_port(), terminal=terminal)
        row = rows[f"interactive, {label}"] = {
            "rc": done.code, "asked": terminal.opened, "prompts": len(terminal.prompts), "code": code in done.out,
            "before_question": "refused before any question" in done.out, "verbs": _p1b_verbs(done.calls, uv),
            "children": len(done.calls), "changed": _p1b_changed(before, _p1b_inventory(home, temp))}
        assert done.code == 1 and terminal.opened == 0 and terminal.prompts == [], (label, row)
        assert row["code"] and row["before_question"], (label, row, _p1b_tail(home, done.out, 1500))
        assert row["verbs"] == [["--version"]] and row["children"] == 1 and row["changed"] == [], (label, row)
    # ---- the store the bootstrap announces is the one the product selects (historical store present, then fresh)
    route = p1b_script_route
    assert route.done.code == 0 and route.python.is_file(), _p1b_tail(route.profile["home"], route.done.out)
    selected = {}
    for label, profile in (("historical", profiles["historical store present"]),
                           ("fresh", _profile(tmp_path / "fresh"))):
        home, temp = profile["home"], profile["temp"]
        before = _p1b_inventory(home, temp)
        shown = _p1b_cli(route, profile, ["quickstart", "--profile", "lexical", "--clients", "vscode"])
        service = (shown.out or {}).get("service") or {}
        selected[label] = {"rc": shown.rc, "ok": (shown.out or {}).get("ok"),
                           "blocker_codes": (shown.out or {}).get("blocker_codes"),
                           "product": (service.get("env") or {}).get("MEMORY_V4_DIR"),
                           "bootstrap": bs.store_directory(str(home)),
                           "changed": _p1b_changed(before, _p1b_inventory(home, temp))}
    rows["store selected"] = selected
    historical = profiles["historical store present"]["home"]
    assert selected["historical"]["product"] == selected["historical"]["bootstrap"] == str(historical / ".memory-os-v4")
    assert selected["historical"]["ok"] is False and selected["historical"]["changed"] == []
    assert selected["fresh"]["product"] == selected["fresh"]["bootstrap"] == \
        str(tmp_path / "fresh" / "Jo Doe" / ".local" / "share" / "memory-os" / "store")
    assert selected["fresh"]["rc"] == 0 and selected["fresh"]["changed"] == []
    # ---- the real chain: install.ps1 in a pseudo console, the real bootstrap; the question never appears
    shell = shells()[0]
    served = release.bootstrap.read_bytes()
    for label in ("venv", "new store used"):
        relative, code = cases[label]
        case = tmp_path / ("ps1-" + label.replace(" ", "-"))
        case.mkdir()
        profile = _profile(case)
        home, temp = profile["home"], profile["temp"]
        _p1b_plant(home, relative, b"mine")
        dirs, _ = _path_with_python_and_uv(case)
        server = Server({"memory_os_bootstrap.py": served, "SHA256SUMS": sums_for(served)})
        before = _p1b_inventory(home, temp, ignore=own_cache)
        try:
            script = ps1_copy(case, server.base)
            seen = conpty_run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "--clients",
                               "vscode", "--wheelhouse", str(_wheelhouse())], env=_env(profile, path_dirs=dirs),
                              cwd=str(case), wait_for="[y/N]", answer=b"y\r", timeout=300)
        finally:
            server.close()
        flat = _p1b_flat(seen["output"])
        row = rows[f"install.ps1, {label}"] = {
            "rc": seen["returncode"], "prompt_seen_s": seen["prompt_seen_s"], "code": code in flat,
            "before_question": "refused before any question" in flat, "requests": sorted(server.log),
            "changed": _p1b_changed(before, _p1b_inventory(home, temp, ignore=own_cache)), "left": leftovers(temp),
            "tail": [line for line in seen["output"].splitlines() if line.strip()][-3:]}
        assert seen["prompt_seen_s"] is None and seen["returncode"] == 1, (label, row)
        assert row["code"] and row["before_question"], (label, row)
        assert row["changed"] == [] and row["left"] == [], (label, row)
        assert sorted(server.log) == ["/SHA256SUMS", "/memory_os_bootstrap.py"], (label, row)
    measure("p1b_existing_venv_or_store", **rows)


def test_windows_f6_write_new_never_truncates_follows_or_shares(tmp_path):
    """F6-conservation-donnees, test_bootstrap_411::test_write_new_never_truncates_follows_or_shares, on the real
    ``write_new`` of the bootstrap in its private work directory (Windows: ``windows_mkdir_private`` under a safe
    anchor, the only place it writes): a new file is created private (Windows: the private DACL of this user, read by
    the product's own layer; POSIX: mode 0600); an existing file is never truncated (``FileExistsError``, bytes kept);
    a symbolic link to a file of the user, a dangling symbolic link and a hard link to a file of the user are never
    written through (the user's file keeps its bytes, the dangling target is not created). Windows only: a junction
    and a directory symbolic link standing where the file or its folder would be: refused, nothing created behind
    them."""
    anchored = tmp_path / "anchored"
    anchored.mkdir()
    work, outside = anchored / "work", tmp_path / "outside"
    outside.mkdir()
    if WINDOWS:
        bs.windows_mkdir_private(work)
    else:
        os.mkdir(work, 0o700)
    target = work / "new.txt"
    bs.write_new(str(target), "first")
    if WINDOWS:
        from memory_os_v4 import _winfs
        private = _w7_owner(target) == {"acl": "private", "owner": _winfs.current_sid()}
    else:
        private = _p1b_stat.S_IMODE(target.stat().st_mode) == 0o600
    kept = outside / "kept.txt"
    kept.write_bytes(b"kept")
    (outside / "folder").mkdir()
    before = _p1b_inventory(outside)
    links = {"symlink.txt": lambda link: link.symlink_to(kept),
             "dangling.txt": lambda link: link.symlink_to(tmp_path / "nowhere"),
             "hard.txt": lambda link: os.link(kept, link)}
    through = {}
    if WINDOWS:
        links["junction"] = lambda link: junction(link, outside / "folder")
        links["directory-link"] = lambda link: link.symlink_to(outside / "folder", target_is_directory=True)
        through = {"junction": "inside.txt", "directory-link": "inside.txt"}
    refused = {"existing file": None}
    try:
        bs.write_new(str(target), "second")
    except OSError as exc:
        refused["existing file"] = type(exc).__name__
    for name, make in links.items():
        make(work / name)
        refused[name] = None
        try:
            bs.write_new(str(work / name), "redirected")
        except OSError as exc:
            refused[name] = type(exc).__name__
        if name in through:
            refused[name + " (a file behind it)"] = None
            try:
                bs.write_new(str(work / name / through[name]), "redirected")
            except OSError as exc:
                refused[name + " (a file behind it)"] = type(exc).__name__
    changed = _p1b_changed(before, _p1b_inventory(outside))
    measure("p1b_write_new_links", private=private, refused=refused, changed_outside=changed,
            work=sorted(os.listdir(work)), nowhere=(tmp_path / "nowhere").exists())
    assert private and target.read_bytes() == b"first"
    assert refused["existing file"] == "FileExistsError" and refused["hard.txt"] == "FileExistsError", refused
    assert all(refused.values()), refused
    assert kept.read_bytes() == b"kept" and not (tmp_path / "nowhere").exists() and os.listdir(outside / "folder") == []
    assert changed == []
    assert sorted(os.listdir(work)) == sorted(["new.txt", *links])


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
