#!/usr/bin/env python3
"""Memory OS AI bootstrap (4.1.1, contract section 4): ONE script, standard library only.

A pinned copy never travels inside the wheel (it pins the SHA-256 of that wheel) and is identified
by its own SHA-256, which every report states. It never imports ``memory_os_ai`` or
``memory_os_v4``: nothing is installed yet.

    python3 memory_os_bootstrap.py --uv /path/to/uv --profile lexical            # PREVIEW (default)
    python3 memory_os_bootstrap.py --uv /path/to/uv --profile lexical --apply    # named option

PREVIEW (first pass): the bootstrap itself writes nothing and opens no connection; it starts two
processes only (``uv --version`` and the target interpreter, isolated with ``-I -S``). What it
can claim is limited: no write DETECTED on the inventoried destinations (a difference refuses the
preview); the absence of network use is NOT proven here (gate P3, lot L6). It reports the system,
the architecture, the Python and the SQLite it loads (read back by EXECUTING the target
interpreter), the service manager, the
version of ``uv`` (``uv --version`` of the binary given by an explicit path; minimum 0.13.9), the
platform cell and its PROOF STATE, the chosen lock, and the complete list of acquisitions (object,
source, version, size, destination). The proof state never comes from the network: it is read in
a LOCAL P9 manifest given with ``--p9-manifest``; ``PASS``/``FAIL`` is announced only if that
manifest carries the exact digest of the pinned wheel, the detected cell and the digest of its
lock; otherwise ``non testé``. Declared limit: the manifest is not signed.

APPLY (``--apply``): drives ``uv`` (NEVER ``uvx``) to create a DURABLE venv (default
``~/.memory-os/venv``), binary wheels only, under the exact hashed constraints of the cell, with
interpreter downloads disabled, except the one consented step ``--acquire-cpython`` that installs
the standalone CPython named for the cell. It then reads back the venv interpreter (a standalone
CPython whose build 20261110 is not PROVEN is refused), checks the installed artifact against the
pinned digest and runs ``quickstart`` (preview only) FROM that venv, in an environment rebuilt
from an allow-list (no ``MEMORY_V4_*`` variable is inherited). It never runs ``quickstart
--apply``, never starts a service, never deletes or overwrites anything: every file it writes is
created exclusively inside a private work directory that it creates itself (refused if it
exists), which also holds the uv cache; symbolic links on the destinations are refused.

ONE-COMMAND INSTALL (``--interactive``, 4.1.3, decision of Romain 2026-11-26; what ``install.sh`` runs): the same
preview, plus what the install as a whole would write: the MCP clients DETECTED on this machine (their user-level
configuration file, or their command-line tool, at the per-OS paths of ``ops/clients.py``; a relocating variable or
an unsafe path excludes a client, never guessed), the service (label, port, manager, definition), the token, the
store. Profile ``lexical`` by default (``semantic`` is refused here: its model download would not be announced).
Every refusal of the preview happens BEFORE any question; what can only be attested once acquired (route (i): the
SQLite and the build of the downloaded standalone CPython, read back from the created venv; the installed artifact;
the quickstart preview of the venv) is checked after the answer, before anything else is installed or written. Then
ONE question, read from ``/dev/tty`` (``[y/N]``, default No; anything but y/yes is No; without a terminal: preview
only). The bootstrap writes nothing before the answer: nothing in HOME, the store or any client configuration, and no
service (``install.sh``, when it launches it, has only written the two verified files of its private temporary
directory, and the xcrun cache that Apple's ``/usr/bin/python3`` launcher may create there, removed at exit). After ``y``: the plan is recomputed and must be the announced one; the venv is created
as by ``--apply``; the quickstart preview run from the venv must match the announcement (profile, cell, interpreter,
clients and paths, service argv/environment/definition/state, store, ops directory, token, no download, no blocker),
otherwise it stops fail-closed; its ``plan_digest`` is recomputed here and handed to ``quickstart --apply
--expect-plan``, which refuses before any write a plan that is not that one; then an authenticated ``/ready`` (token
read from its file, never printed). The confirmation is also the consent to the standalone CPython download of route
(i) that the preview lists with its source and size. Follow-up commands name the installation explicitly (env).

WINDOWS (4.3.0, W6; what ``install.ps1`` runs): the venv interpreter is ``Scripts\\python.exe`` (never ``bin/python``);
the HOME of the installation is ``%USERPROFILE%`` (what the product's ``Path.home()`` reads there, never ``HOME``);
paths are native; every child (uv, probes, quickstart) is started from the same allow-lists plus the Windows variables
it cannot run without (``WINDOWS_ENV_KEEP``: ``SYSTEMROOT``, ``USERPROFILE``, ``APPDATA``, ``LOCALAPPDATA``, ``TEMP``,
``PATHEXT``, ``COMSPEC``), nothing else. The question (E4, D15) is asked only when the standard input handle IS a
console (``GetFileType`` = ``FILE_TYPE_CHAR`` AND ``GetConsoleMode`` succeeds) and is read through that very handle
(``ReadConsoleW``); ``CONIN$`` is never opened. Otherwise: preview only, as without ``/dev/tty``. There is no service
manager on Windows (D11, W4): the service is the foreground ``memory-os-admin serve``; ``quickstart --apply`` proves the
installation with a temporary foreground server and stops it, so no ``/ready`` check follows here and the next step
printed is ``serve``. Commands to run by hand (``commands``, ``next``, follow-ups) are shown for a NAMED shell,
PowerShell (``& 'program' 'argument'``), only when every value is within ``SAFE_ARGUMENT_CHARS`` (the W5 rule of
``ops/clients.py``); otherwise only the values are shown (JSON), never a command.

RELEASE PIN: the block below is rewritten by the release tooling (``fill_pin``) once the wheel is
built and the locks are frozen. The repository copy is a TEMPLATE: it previews, and refuses to
apply (``release_pin_unfilled``). Format (JSON, ``schema_version`` 1):

    {"schema_version": 1, "state": "release" | "test" | "template",
     "package": "memory-os-ai", "version": "4.1.1",
     "wheel": {"filename": "...whl", "sha256": "<64 hex>", "size": <bytes>,
               "content_sha256": "<64 hex, wheel_content_fingerprint()>", "source": "<url>"},
     "cells": {"<cell id>": {"<profile>": {
         "constraints": ["name==version", ...],              # exact, no marker: WHAT to install
         "artifacts": [{"name": "...", "version": "...", "filename": "...whl", "url": "https://...",
                        "sha256": "<64 hex>", "size": <bytes>}, ...],   # WHAT was proven
         "lock_sha256": "<lock_fingerprint(), optional but checked when present>",
         "interpreter": {"sys_version": "<exact sys.version, optional>"}}}}}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import sysconfig
import time
import urllib.error
import urllib.request
import zipfile

BOOTSTRAP_FORMAT = 1
PIN_BEGIN = "# --- BEGIN RELEASE PIN (written by the release tooling: fill_pin; never edited by hand) ---"
PIN_END = "# --- END RELEASE PIN ---"
# --- BEGIN RELEASE PIN (written by the release tooling: fill_pin; never edited by hand) ---
RELEASE_PIN = r"""
{
 "schema_version": 1,
 "state": "template",
 "package": "memory-os-ai",
 "version": null,
 "wheel": null,
 "cells": {}
}
"""
# --- END RELEASE PIN ---

PACKAGE = "memory-os-ai"
MODULE = "memory_os_v4"
PROFILES = ("lexical", "semantic")
EXTRAS = {"lexical": "ops,brief", "semantic": "ops,brief,semantic"}
# The six retained cells: exact facts, the architecture included, compared one by one (same tables
# as ops/cell.py: ARCH_MACHINES and _CELL_FACTS). 4.3.0 (W3): windows-x86_64-py311 (sys.platform win32).
ARCH_MACHINES = {"arm64": frozenset({"arm64", "aarch64"}), "x86_64": frozenset({"x86_64", "amd64"})}
CELLS = {
    "macos-arm64-py311": {"os": "darwin", "arch": "arm64", "python": (3, 11)},
    "macos-arm64-py312": {"os": "darwin", "arch": "arm64", "python": (3, 12)},
    "macos-arm64-py313": {"os": "darwin", "arch": "arm64", "python": (3, 13)},
    "ubuntu2404-arm64-py311": {"os": "linux", "arch": "arm64", "distribution_id": "ubuntu", "version_id": "24.04",
                               "python": (3, 11)},
    "ubuntu2404-x86_64-py311": {"os": "linux", "arch": "x86_64", "distribution_id": "ubuntu", "version_id": "24.04",
                                "python": (3, 11)},
    "windows-x86_64-py311": {"os": "windows", "arch": "x86_64", "python": (3, 11)},
}
SEMANTIC_CELLS = ("macos-arm64-py311",)
# 4.3.0 W3 r1 (B2): on Windows the architecture fact is read natively (IsWow64Process2, sysconfig platform, pointer
# width), never from platform.machine() / PROCESSOR_ARCHITECTURE: same rule and constants as ops/cell.py.
WINDOWS_MACHINE_NAMES = {0x014C: "I386", 0x01C4: "ARMNT", 0x8664: "AMD64", 0xAA64: "ARM64"}
WINDOWS_NATIVE_ARCH = {"AMD64": "x86_64", "ARM64": "arm64"}
WINDOWS_INTERPRETER_MACHINES = {"win-amd64": "AMD64", "win-arm64": "ARM64", "win32": "I386", "win-arm32": "ARMNT"}
MIN_SQLITE = (3, 51, 3)
UV_MINIMUM = (0, 13, 9)  # older uv releases only offer CPython builds carrying SQLite 3.50.4
STANDALONE_BUILD = "20261110"
STANDALONE_SOURCE = ("python-build-standalone " + STANDALONE_BUILD
                     + " (github.com/astral-sh/python-build-standalone), via uv")
STANDALONE_SQLITE_DECLARED = "3.53.1"
# Route (i): the complete uv key per cell. uv has no request syntax for a BUILD: the build is
# named here and checked after installation (BUILD file of the managed installation, sys.version).
# megabytes: the install_only.tar.gz asset of the build on its GitHub release, decimal MB (ops/sqlite_runtime.py);
# Windows x86_64: the install_only_stripped asset uv downloads there (25,470,122 bytes).
STANDALONE = {
    "macos-arm64-py312": {"python": "3.12.16", "megabytes": 25.4, "request": "cpython-3.12.16-macos-aarch64-none"},
    "macos-arm64-py313": {"python": "3.13.18", "megabytes": 25.6, "request": "cpython-3.13.18-macos-aarch64-none"},
    "ubuntu2404-arm64-py311": {"python": "3.11.18", "megabytes": 49.5,
                               "request": "cpython-3.11.18-linux-aarch64-gnu"},
    "ubuntu2404-x86_64-py311": {"python": "3.11.18", "megabytes": 49.2,
                                "request": "cpython-3.11.18-linux-x86_64-gnu"},
    "windows-x86_64-py311": {"python": "3.11.18", "megabytes": 25.5,
                             "request": "cpython-3.11.18-windows-x86_64-none"},
}
# E1 (4.3.0, W3): cells where route (i) is the only route (same list as ops/sqlite_runtime.py): --python is
# refused there, whatever the SQLite of the interpreter (the python.org CPython of Windows above all).
STANDALONE_ONLY_CELLS = ("windows-x86_64-py311",)
# E1 (4.3.0 W3 r1, B1): the binaries that IDENTIFY the named build (same constant as ops/sqlite_runtime.py, test
# test_decision_e1_the_pinned_binaries_and_their_provenance): hashed by THIS script under the venv's pyvenv.cfg home, which
# must be the reported base_prefix; a BUILD file or a pinned sys.version never replaces them.
STANDALONE_BINARIES = {
    "windows-x86_64-py311": {
        "distribution": "cpython-3.11.18+20261110-x86_64-pc-windows-msvc",
        "archive": "cpython-3.11.18+20261110-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "archive_sha256": "f31751f4a8483f5ac7cd77ad83f8dfb80d9f2a7245bff1585e27516c777fb46f",
        "launcher": "Lib/venv/scripts/nt/python.exe",
        "files": {
            "DLLs/_sqlite3.pyd": "e89edfb4aa7f35af43233a75709528594552323ff3302205e97312d18009ad76",
            "DLLs/sqlite3.dll": "58784ea24420e100a6a7079f096d598979cd97053dd88c38f3ffb10db82ec25c",
            "Lib/venv/scripts/nt/python.exe": "5f30bb77bd52857b933c7140f5ecc853491626a8710e7ce52ced8575073e5697",
            "python.exe": "b9320a58fbdfcd88365dee9648aeee290fa5654919c7f7717578be3e479af809",
            "python311.dll": "e96245f1ad6b7d33b297844280165c617f4399215b7d30ac7af78c5833df8196",
            "vcruntime140.dll": "d5e4d9a3e835fa679450145d6a7d94e36573a509317111904d9b3712c30d9066",
            "vcruntime140_1.dll": "1f2d41c4aa5db0bc33ebf7b66d72943a817d7ce6cbe880502a9403823633093f",
        },
    },
}
STANDALONE_BINARY_MAX_BYTES = 64 * 1024 * 1024
VENV_CONFIG = "pyvenv.cfg"
DEFAULT_VENV = "~/.memory-os/venv"
EPHEMERAL_MARKERS = ("/cache/uv/", "/.cache/uv/", "/Caches/uv/", "pip-build-env", "uvx")
NOT_TESTED, UNSIGNED = "non testé", ("unsigned manifest (manifeste non signé): the preview reports what the local "
                                     "file declares, nothing more")
P9_KIND, P9_MAX_BYTES = "memory-os-ai-p9-manifest", 5_000_000
OS_RELEASE_PATHS = ("/etc/os-release", "/usr/lib/os-release")
KERNEL_RELEASE_PATH = "/proc/sys/kernel/osrelease"
# Files an installer writes or rewrites itself: outside the artifact fingerprint.
INSTALLER_FILES = ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json")
HEX64 = re.compile(r"[0-9a-f]{64}")
CONSTRAINT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9.!+_-]*)")
# Environment handed to uv: rebuilt from this list, nothing else is inherited (no UV_*, PIP_*,
# PYTHON*, VIRTUAL_ENV or MEMORY_V4_* variable can steer the installation).
UV_ENV_KEEP = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
               "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
# Environment of every interpreter the bootstrap starts (probes, installed-artifact check and the
# quickstart preview run from the venv): rebuilt from this list. No MEMORY_V4_*, PYTHON*, XDG data
# or configuration variable, nor any client-relocating variable (CLAUDE_CONFIG_DIR, CODEX_HOME,
# GEMINI_CLI_HOME, GROK_HOME and, on Linux, COPILOT_HOME), is inherited. Relocating client variables are detected by the
# bootstrap itself and reported consistently with ``client_env_override`` without being forwarded.
# 4.1.3 (lifts the 4.1.1 L5 limit): the quickstart preview ALONE also receives XDG_CONFIG_HOME, see
# ``quickstart_environment``; quickstart validates it itself (client_xdg_invalid, client_xdg_outside_home).
# xcrun_db: where Apple's /usr/bin/python3 launcher (an xcrun shim) writes its lookup cache; install.sh points it into
# its private temporary directory, so that probing --python /usr/bin/python3 writes nothing elsewhere before y.
CHILD_ENV_KEEP = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "XDG_RUNTIME_DIR",
                  "xcrun_db")
# 4.3.0, W6: this script on Windows (sys.platform win32). The Windows variables a child cannot run without (contract
# 4.2.0, Lot 2 W6), added to both allow-lists above on Windows only: SYSTEMROOT (DLLs, sockets, random), USERPROFILE
# (the HOME of the product there), APPDATA and LOCALAPPDATA (the documented client folders, W5), TEMP, PATHEXT
# (resolution of claude.cmd) and COMSPEC (batch files). Nothing else is inherited.
WINDOWS = sys.platform == "win32"
WINDOWS_ENV_KEEP = ("SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "PATHEXT", "COMSPEC")
DEFAULT_CLIENTS = ("claude-code", "codex")
CLIENT_OVERRIDE_ENV = {
    "claude-code": ("CLAUDE_CONFIG_DIR",),
    "codex": ("CODEX_HOME",),
    "gemini-cli": ("GEMINI_CLI_HOME",),
    "grok": ("GROK_HOME",),
}
# 4.1.3 (1af4619, Codex review of Lot 3 point 6): VS Code on Linux is the Copilot user configuration, relocated by
# COPILOT_HOME (present, even empty, refuses it) on Linux ONLY; macOS keeps its own path and ignores the variable.
LINUX_CLIENT_OVERRIDE_ENV = {"vscode": ("COPILOT_HOME",)}
# The known clients, as ``ops/clients.py`` CLIENTS (same keys, names, per-OS paths relative to HOME, relocating
# variables and Zed's XDG subpath; a test compares them field by field). ``cli``: the command-line tool whose presence
# on PATH also detects the client (claude-code is configured ONLY through it: ``claude mcp add --scope user``).
CLIENT_TABLE = {
    "claude-code": {"name": "Claude Code", "darwin": ".claude.json", "linux": ".claude.json",
                    "override": ("CLAUDE_CONFIG_DIR",), "cli": "claude"},
    "claude-desktop": {"name": "Claude Desktop", "darwin": "Library/Application Support/Claude/claude_desktop_config.json",
                       "linux": None},
    "codex": {"name": "Codex (CLI/app)", "darwin": ".codex/config.toml", "linux": ".codex/config.toml",
              "override": ("CODEX_HOME",), "cli": "codex"},
    "vscode": {"name": "VS Code / GitHub Copilot", "darwin": "Library/Application Support/Code/User/mcp.json",
               "linux": ".copilot/mcp-config.json", "linux_override": ("COPILOT_HOME",)},
    "cursor": {"name": "Cursor", "darwin": ".cursor/mcp.json", "linux": ".cursor/mcp.json"},
    "antigravity": {"name": "Antigravity", "darwin": ".gemini/config/mcp_config.json",
                    "linux": ".gemini/config/mcp_config.json"},
    "gemini-cli": {"name": "Gemini CLI", "darwin": ".gemini/settings.json", "linux": ".gemini/settings.json",
                   "override": ("GEMINI_CLI_HOME",), "cli": "gemini"},
    "grok": {"name": "Grok CLI", "darwin": ".grok/config.toml", "linux": ".grok/config.toml",
             "override": ("GROK_HOME",), "cli": "grok"},
    "zed": {"name": "Zed", "darwin": ".config/zed/settings.json", "linux": ".config/zed/settings.json",
            "xdg": "zed/settings.json"},
    "devin": {"name": "Devin Desktop", "darwin": ".config/devin/mcp_config.json", "linux": ".config/devin/mcp_config.json"},
    "windsurf": {"name": "Windsurf", "darwin": ".codeium/windsurf/mcp_config.json", "linux": None},
}
# 4.3.0, W5: the column ``windows_path`` of ``ops/clients.py`` (WINDOWS_PATHS: documented folder, path below it; a test
# compares them), its Windows formats and relocating variables, and the named refusals of the other clients (D14).
WINDOWS_CLIENT_TABLE = {
    "claude-code": ("USERPROFILE", ".claude.json"),
    "claude-desktop": ("APPDATA", "Claude\\claude_desktop_config.json"),
    "vscode": ("USERPROFILE", ".copilot\\mcp-config.json"),
    "gemini-cli": ("USERPROFILE", ".gemini\\settings.json"),
}
WINDOWS_CLIENT_OVERRIDE_ENV = {"vscode": ("COPILOT_HOME",)}
CLAUDE_DESKTOP_PACKAGE_PREFIX = "claude_"
CLAUDE_DESKTOP_EDIT_HINT = ("open Claude Desktop, Settings > Developer > Edit Config, and paste the memory-os-ai "
                            "entry of manual_snippet into mcpServers")
_WINDOWS_UNDOCUMENTED = ("{name} ({key}) is not configured automatically on Windows in 4.3.0: its documentation "
                         "gives {where}, no Windows location (contract D14: a path that is not documented is never "
                         "written); no path guessed, nothing written: {action}")
_WINDOWS_REFUSED = ("{name} ({key}) is not supported on Windows in 4.3.0 (no Windows documentation; contract D14); "
                    "no path guessed, nothing written: paste the memory-os-ai entry of manual_snippet by hand")
WINDOWS_UNSUPPORTED_REASONS = {
    "codex": _WINDOWS_UNDOCUMENTED.format(name="Codex (CLI/app)", key="codex", where="only ~/.codex/config.toml",
                                          action="run the codex mcp add command of manual_snippet"),
    "cursor": _WINDOWS_UNDOCUMENTED.format(name="Cursor", key="cursor", where="only ~/.cursor/mcp.json",
                                           action="paste the memory-os-ai entry of manual_snippet by hand"),
    "zed": _WINDOWS_UNDOCUMENTED.format(name="Zed", key="zed", where="no settings.json location",
                                        action="paste the memory-os-ai entry of manual_snippet by hand"),
    "antigravity": _WINDOWS_REFUSED.format(name="Antigravity", key="antigravity"),
    "grok": _WINDOWS_REFUSED.format(name="Grok CLI", key="grok"),
    "devin": _WINDOWS_REFUSED.format(name="Devin Desktop", key="devin"),
    "windsurf": _WINDOWS_REFUSED.format(name="Windsurf", key="windsurf"),
}
# Same text as ``ops/clients.py`` LINUX_UNSUPPORTED_REASONS.
LINUX_UNSUPPORTED_REASONS = {
    "windsurf": ("Windsurf is not supported on Linux in 4.3.0 (official documentation cites conflicting user-level "
                 "paths; re-evaluated in 4.1.3, still refused); no path guessed, nothing written"),
    "claude-desktop": ("Claude Desktop is not supported on Linux in 4.3.0 (official Linux version is in beta; "
                       "re-evaluated in 4.1.3, still refused); no path guessed, nothing written"),
}
# What a quickstart run from the venv uses when no MEMORY_V4_* variable reaches it (OpsSettings.from_env defaults).
SERVICE_LABEL, SERVICE_PORT = "local.memory-os-v4", 8765
SERVICE_URL = f"http://127.0.0.1:{SERVICE_PORT}/mcp/"
READY_URL = f"http://127.0.0.1:{SERVICE_PORT}/ready"
TOKEN_SUBPATH, STORE_SUBPATH, OPS_SUBPATH = ".config/memory-os/http.token", ".memory-os-v4", ".local/state/memory-os"
BACKUP_KEY_SUBPATH = ".config/memory-os/backup.key"   # 4.2.0 (D4): created by quickstart --apply after y
# quickstart.settings_for_install: a NEW SQLite install without MEMORY_V4_DIR, without a service definition and
# without the legacy directory gets this store instead of the legacy ``STORE_SUBPATH`` (the quickstart run from the
# venv never receives MEMORY_V4_DIR; an existing definition is refused here as an existing installation).
NEW_STORE_SUBPATH = ".local/share/memory-os/store"
JOURNAL_SUBPATH = ".local/state/memory-os/quickstart"
# Actions of the quickstart preview that write a client entry as announced ("unchanged" writes nothing).
WRITING_ACTIONS = ("create", "replace", "unchanged")
CONFIRM_PROMPT = "Install Memory OS AI with exactly this plan? [y/N] "
# Same digest as ``ops/quickstart.plan_digest`` (a test compares them on a real plan).
PLAN_DIGEST_VERSION = 4   # 4 (4.2.0, D4): the backup key is part of the plan, as in ops/quickstart.py
PLAN_DIGEST_CLIENT_KEYS = ("client", "path", "file_sha256", "action", "desired_sha256", "current_class", "ownership")
PLAN_DIGEST_SERVICE_KEYS = ("label", "path", "argv", "env", "state", "sha256", "manager", "plist", "unit",
                            "loaded_state")
WRITES_BEFORE_ANSWER = ("nothing is written in HOME, in the store or in any client configuration, and no service is "
                        "installed, before your y: this bootstrap writes nothing before it (when install.sh launched "
                        "it, its only writes are the two verified files, this bootstrap and SHA256SUMS, and the xcrun "
                        "cache that Apple's python3 launcher may create, all in a private temporary directory, the "
                        "only thing created in TMPDIR, removed at exit)")
CHECKED_BEFORE = ("cell, release pin and lock, uv, the interpreter of route (a) and its SQLite (read back by executing "
                  "it), destinations, clients and their paths, service manager and definition, existing installation")
CHECKED_AFTER = ("only once acquired, after y and before anything else is installed: route (i) the SQLite and the "
                 "build of the downloaded standalone CPython (read back from the created venv), then the digest of "
                 "the installed artifact, then the quickstart preview of the venv (compared with this announcement "
                 "and bound to quickstart --apply by its plan digest)")
EXIT_NOT_CONFIRMED = 3  # nothing written: no terminal, or an answer other than y/yes
# 4.3.0, W6: Windows texts of the one-command install (no service manager, D11; the question on a PROVEN console, D15).
WINDOWS_FOREGROUND_NOTICE = ("Windows: no service manager (D11): no background service is installed. quickstart --apply "
                             "proves this installation with a TEMPORARY foreground server (/ready, doctor, a relay "
                             "connection, then a stop), so this bootstrap runs no /ready check of its own; afterwards "
                             "start the service yourself, in the foreground, with the serve command printed at the end "
                             "(Ctrl+C stops it)")
WINDOWS_NO_CONSOLE = ("  No console to ask the question (the standard input is not a console: GetFileType and "
                      "GetConsoleMode; CONIN$ is never opened): this was the preview only; the bootstrap wrote nothing "
                      "(nothing in HOME, the store or any client configuration; no service).")
WINDOWS_ASK_AGAIN = "  Run the same command from a PowerShell console (not redirected) to answer it."
WINDOWS_AFTER_Y = ("  after y          : the plan is computed again and must not change; the venv is created; the "
                   "quickstart preview run from it must match this announcement exactly (any blocker or difference "
                   "stops before quickstart --apply); then quickstart --apply --expect-plan <its digest>, which proves "
                   "the installation with a temporary foreground server (no /ready check by this bootstrap on Windows)")
ENTRY_SCAN_MAX_BYTES = 16_000_000
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43,256}")
PREVIEW_WRITES = "none detected on the inventoried destinations (preview)"
PREVIEW_NETWORK = "none opened by the bootstrap; absence of network use not proven here (gate P3, lot L6)"
PROBE_TIMEOUT, UV_TIMEOUT, QUICKSTART_TIMEOUT = 30, 1800, 300
QUICKSTART_APPLY_TIMEOUT, READY_TIMEOUT, READY_ATTEMPTS, READY_PAUSE = 900, 5, 3, 2.0

# Run BY another interpreter: what it says of itself and of the SQLite it loads (in memory only).
PROBE_SCRIPT = r"""
import json, os, platform, sys, sysconfig
out = {"executable": sys.executable, "prefix": sys.prefix, "base_prefix": sys.base_prefix,
       "python": list(sys.version_info[:3]), "implementation": platform.python_implementation().lower(),
       "sys_version": sys.version, "standalone": bool(sysconfig.get_config_var("PYTHON_BUILD_STANDALONE")),
       "build": None, "sqlite": None, "json1": False, "wal_compiled": False, "loaded": False}
try:
    with open(os.path.join(sys.base_prefix, "BUILD"), encoding="utf-8") as handle:
        out["build"] = handle.read(64).strip() or None
except OSError:
    pass
try:
    import sqlite3
    connection = sqlite3.connect(":memory:")
    out["loaded"] = True
    out["sqlite"] = list(sqlite3.sqlite_version_info[:3])
    try:
        out["json1"] = connection.execute("SELECT json_extract(?, '$.a')", ('{"a": 7}',)).fetchone()[0] == 7
    except Exception:
        pass
    try:
        options = {str(row[0]).upper() for row in connection.execute("PRAGMA compile_options")}
        out["wal_compiled"] = "OMIT_WAL" not in options
    except Exception:
        pass
    connection.close()
except Exception:
    pass
print(json.dumps(out))
"""

# 4.3.0 W3 r2: run BY the venv interpreter once the pinned wheel is installed and attested, on a standalone-only cell:
# the PRODUCT's E1 check (ops/sqlite_runtime: the interpreter executed, its installation hashed under a root held by
# handle). Its verdict is the only admission of the bootstrap there; one JSON line.
# D9B-0 (Codex W3 r3): ONE check, the one ``attestation()`` runs and returns in ``standalone`` (no second
# ``standalone_check``); ``code`` is its effective cause: the check's own code when it refuses, else the attestation's
# (e.g. the SQLite of the interpreter), never a generic one.
PRODUCT_E1_SCRIPT = r"""
import json, sys
from memory_os_v4.ops import sqlite_runtime
cell_id = sys.argv[1]
report = sqlite_runtime.probe_target(sys.executable)
attested = sqlite_runtime.attestation(report, python=sys.executable, cell_id=cell_id)
check = attested.get("standalone") or {}
installation = check.get("installation") or {}
ok = check.get("ok") is True and attested.get("ok") is True and attested.get("route") == "i"
print(json.dumps({"ok": ok, "code": None if ok else check.get("code") or attested.get("code") or "standalone_unattested",
                  "route": attested.get("route"), "attestation_code": attested.get("code"),
                  "python": check.get("python"), "build": check.get("build"), "root": installation.get("root"),
                  "mismatches": installation.get("mismatches"), "unreadable": installation.get("unreadable")}))
"""

# Run BY the venv interpreter after installation: the installed distribution, hashed file by file.
INSTALLED_SCRIPT = r"""
import hashlib, importlib.metadata, importlib.util, json, sys
name, module, skipped = sys.argv[1], sys.argv[2], set(sys.argv[3].split(","))
out = {"version": None, "content_sha256": None, "files": 0, "origin": None, "prefix": sys.prefix, "error": None}
try:
    dist = importlib.metadata.distribution(name)
    out["version"] = dist.version
    lines = []
    for item in dist.files or []:
        text = item.as_posix()
        if text.startswith("../") or text.endswith(".pyc") or "/__pycache__/" in "/" + text:
            continue
        if ".dist-info/" in text and text.rsplit("/", 1)[-1] in skipped:
            continue
        with open(dist.locate_file(item), "rb") as handle:
            lines.append(text + "\t" + hashlib.sha256(handle.read()).hexdigest())
    out["files"] = len(lines)
    out["content_sha256"] = hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()
    spec = importlib.util.find_spec(module)
    out["origin"] = spec.origin if spec else None
except Exception as exc:
    out["error"] = type(exc).__name__
print(json.dumps(out))
"""


def _dotted(version) -> str:
    return ".".join(str(part) for part in version)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def quote(argv) -> str:
    """One command, quoted for a POSIX shell: a path with spaces can be pasted as is."""
    return " ".join(shlex.quote(str(part)) for part in argv)


# ---- 4.3.0, W6 (report of W5): a command to run by hand on Windows, with the discipline of the W5 command to paste
# (``ops/clients.py``: SAFE_ARGUMENT_CHARS, argument_problem, windows_quote and windows_paste, copied here word for word
# since the bootstrap is standard library only; a test compares them): for a NAMED shell, PowerShell, only when every
# value is within SAFE_ARGUMENT_CHARS; otherwise the values only (JSON), never a command.
SAFE_ARGUMENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.:\\/=~")
PASTE_SHELL = "PowerShell"


def argument_problem(arguments) -> str | None:
    """Why these arguments cannot be put in a shell command (``SAFE_ARGUMENT_CHARS``), or None."""
    for argument in arguments:
        text = str(argument)
        if not text:
            return "an empty argument"
        for ch in text:
            if ch not in SAFE_ARGUMENT_CHARS:
                return f"the character {ch!r} (U+{ord(ch):04X})"
        if text.endswith("\\"):
            return "a final backslash (Windows PowerShell 5.1 would quote it into an escaped quote)"
    return None


def windows_quote(argument: str) -> str:
    """One argument as a PowerShell single-quoted string (literal: no expansion; ``'`` doubled)."""
    return "'" + str(argument).replace("'", "''") + "'"


def windows_paste(program: str, arguments) -> str:
    """W5 r2: what a person runs by hand on Windows, for a NAMED shell (PowerShell), safe by construction.

    When every argument is within ``SAFE_ARGUMENT_CHARS``: the first line names the shell (``# PowerShell``), the
    second is ``& 'program' 'arg' …`` (call operator, single-quoted literal strings). The arguments then hold nothing
    that PowerShell expands, nor anything ``cmd.exe`` interprets when ``program`` is a batch file (``claude.cmd``:
    PowerShell runs it through ``cmd.exe``). Otherwise NO command is shown, only the values (JSON, which no shell
    runs as a command), with the reason: the person types them into the program themselves."""
    arguments = [str(a) for a in arguments]
    problem = argument_problem([program, *arguments])
    if problem is None:
        return f"# {PASTE_SHELL}\n& " + " ".join(windows_quote(a) for a in [program, *arguments])
    return (f"# not a command: an argument holds {problem}, which a shell may interpret; no command is shown. Run "
            f"{program} yourself with exactly these arguments:\n"
            + json.dumps({"program": program, "arguments": arguments}, indent=1, ensure_ascii=True))


def windows_command(argv) -> str:
    """``quote`` on Windows: ``windows_paste`` of ``argv`` (program, then its arguments)."""
    argv = [str(part) for part in argv]
    return windows_paste(argv[0], argv[1:]) if argv else ""


def windows_follow_up(environment: dict, argv) -> str:
    """``follow_up`` on Windows: PowerShell has no ``env NAME=value command``; the variables that name the
    installation are set first (``$env:NAME = 'value'``, for this PowerShell session), then the command
    (``windows_paste`` form). Every name, value and argument must be within ``SAFE_ARGUMENT_CHARS``; otherwise no
    command is shown, only the values (JSON)."""
    argv = [str(part) for part in argv]
    problem = argument_problem([*environment, *environment.values(), *argv])
    if problem is None:
        return "\n".join([f"# {PASTE_SHELL} (the $env: lines set these variables for this PowerShell session)",
                          *[f"$env:{name} = {windows_quote(value)}" for name, value in environment.items()],
                          "& " + " ".join(windows_quote(a) for a in argv)])
    return (f"# not a command: a value holds {problem}, which a shell may interpret; no command is shown. Set these "
            "variables and run the program yourself with exactly these arguments:\n"
            + json.dumps({"environment": environment, "program": argv[0] if argv else None, "arguments": argv[1:]},
                         indent=1, ensure_ascii=True))


def user_home(environ) -> str:
    """W6: the HOME of an installation on Windows: ``%USERPROFILE%``, what the product's ``Path.home()`` reads there
    (``HOME``, which Git Bash or MSYS may set, is never used on Windows)."""
    return environ.get("USERPROFILE") or os.path.expanduser("~")


def native_path(home, subpath: str) -> str:
    """W6: ``home`` joined with a ``/``-separated relative path, with this system's separator (``~/.config/…`` of
    ``OpsSettings`` as the product expands it on Windows: ``%USERPROFILE%\\.config\\…``)."""
    return os.path.join(str(home), *subpath.split("/"))


def is_ephemeral(path) -> bool:
    return any(marker in str(path) for marker in EPHEMERAL_MARKERS)


# ---------------------------------------------------------------- release pin

def lock_fingerprint(cell_id: str, profile: str, lock: dict) -> str:
    """Digest of one lock: the cell, the profile, the exact constraints and every hashed artifact."""
    body = {"cell_id": cell_id, "profile": profile, "constraints": sorted(lock["constraints"]),
            "artifacts": sorted([item["filename"], item["sha256"]] for item in lock["artifacts"])}
    return _sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _lock_problem(cell_id: str, profile: str, lock) -> str | None:
    if cell_id not in CELLS or profile not in PROFILES:
        return f"{cell_id}/{profile} is not a retained cell and profile"
    if profile == "semantic" and cell_id not in SEMANTIC_CELLS:
        return f"the semantic profile is not available on {cell_id}"
    if not isinstance(lock, dict) or not isinstance(lock.get("constraints"), list) \
            or not isinstance(lock.get("artifacts"), list) or not lock["constraints"]:
        return f"{cell_id}/{profile}: constraints and artifacts lists are required"
    pinned = {}
    for line in lock["constraints"]:
        match = CONSTRAINT.fullmatch(line) if isinstance(line, str) else None
        if not match or canonical_name(match[1]) in pinned or canonical_name(match[1]) == PACKAGE:
            return f"{cell_id}/{profile}: constraint {line!r} is not one exact, unique 'name==version' pin"
        pinned[canonical_name(match[1])] = match[2]
    covered = set()
    for item in lock["artifacts"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in
                                                 ("name", "version", "filename", "url", "sha256")):
            return f"{cell_id}/{profile}: an artifact lacks name, version, filename, url or sha256"
        name = canonical_name(item["name"])
        if pinned.get(name) != item["version"]:
            return f"{cell_id}/{profile}: artifact {item['filename']} matches no constraint"
        if not item["filename"].endswith(".whl") or "/" in item["filename"]:
            return f"{cell_id}/{profile}: {item['filename']} is not a binary wheel"
        if not HEX64.fullmatch(item["sha256"]) or not item["url"].startswith("https://") \
                or not isinstance(item.get("size"), int) or item["size"] <= 0:
            return f"{cell_id}/{profile}: {item['filename']} needs an https url, a sha256 and a size"
        covered.add(name)
    if covered != set(pinned):
        return f"{cell_id}/{profile}: no hashed artifact for " + ", ".join(sorted(set(pinned) - covered))
    declared = lock.get("lock_sha256")
    if declared is not None and declared != lock_fingerprint(cell_id, profile, lock):
        return f"{cell_id}/{profile}: lock_sha256 does not match the constraints and artifacts"
    return None


def load_pin(text: str | None = None) -> dict:
    """The embedded release pin, validated. ``ok`` only for a filled, coherent pin."""
    result = {"ok": False, "code": "release_pin_invalid", "message": None, "state": None, "version": None,
              "wheel": None, "cells": {}}
    try:
        pin = json.loads(RELEASE_PIN if text is None else text)
        state = pin["state"]
        if pin["schema_version"] != 1 or pin.get("package") != PACKAGE or state not in ("template", "test", "release"):
            raise ValueError("schema_version 1, package memory-os-ai and a known state are required")
        result["state"] = state
        if state == "template":
            result.update(code="release_pin_unfilled", message="release_pin_unfilled: this copy of the bootstrap "
                          "is a template; it pins no wheel and no lock: the preview stays possible, --apply is refused. To "
                          "install, use the two pip commands of the README, with a Python whose loaded SQLite "
                          "is >= 3.51.3; nothing written")
            return result
        wheel, version = pin["wheel"], pin["version"]
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(\.[0-9]+)*([a-z]+[0-9]+|\.dev[0-9]+)?", version):
            raise ValueError("version is not an exact release version")
        if not (isinstance(wheel.get("filename"), str) and wheel["filename"].endswith(".whl")
                and "/" not in wheel["filename"] and f"-{version}-" in wheel["filename"]
                and HEX64.fullmatch(wheel.get("sha256") or "") and HEX64.fullmatch(wheel.get("content_sha256") or "")
                and isinstance(wheel.get("size"), int) and wheel["size"] > 0):
            raise ValueError("wheel needs filename (of this version), sha256, content_sha256 and size")
        cells = pin["cells"]
        for cell_id, profiles in cells.items():
            for profile, lock in profiles.items():
                problem = _lock_problem(cell_id, profile, lock)
                if problem:
                    raise ValueError(problem)
        result.update(ok=True, code=None, version=version, wheel=wheel, cells=cells)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else "unreadable"
        result["message"] = f"release_pin_invalid: the embedded release pin is not usable ({detail}); nothing written"
    return result


def render_pin_block(pin: dict) -> str:
    """The pin block as it is embedded in this script (release tooling; pure)."""
    text = json.dumps(pin, indent=1, sort_keys=True, ensure_ascii=True)
    if '"""' in text:
        raise ValueError("the pin cannot be embedded")
    return f'{PIN_BEGIN}\nRELEASE_PIN = r"""\n{text}\n"""\n{PIN_END}'


def fill_pin(source: str, pin: dict) -> str:
    """``source`` (the text of this script) with its pin block replaced by ``pin``. Pure.

    The release tooling calls it once the wheel is built and the locks are frozen; the result is
    identified by its SHA-256. A pin that does not validate is refused: nothing half-filled.
    """
    block = render_pin_block(pin)
    checked = load_pin(json.dumps(pin))
    if not checked["ok"]:
        raise ValueError(checked["message"])
    start, end = source.find(PIN_BEGIN + "\nRELEASE_PIN"), source.find("\n" + PIN_END + "\n")
    if start < 0 or end < start or source.count(PIN_BEGIN + "\nRELEASE_PIN") != 1:
        raise ValueError("pin block markers not found exactly once")
    return source[:start] + block + source[end + len(PIN_END) + 1:]


def wheel_content_fingerprint(path) -> str:
    """Digest of what a wheel puts under ``site-packages`` (``wheel.content_sha256`` of the pin).

    Sorted ``path<TAB>sha256`` lines of every archive member outside ``*.data/``, except the files
    an installer writes itself. The same digest is recomputed from the INSTALLED files after
    ``uv pip install``. Declared limit: data files and console scripts are outside this digest
    (they are covered by the wheel SHA-256 that uv enforces at installation).
    """
    lines = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.endswith("/") or ".data/" in name.split("/", 1)[0] + "/":
                continue
            if ".dist-info/" in name and name.rsplit("/", 1)[-1] in INSTALLER_FILES:
                continue
            lines.append(name + "\t" + _sha256_bytes(archive.read(name)))
    return _sha256_bytes("\n".join(sorted(lines)).encode("utf-8"))


# ---------------------------------------------------------------- detection (read-only)

def parse_os_release(text) -> dict:
    values, conflicts = {}, set()
    for line in (text or "").splitlines():
        match = re.fullmatch(r"\s*([A-Z0-9_]+)=(.*)", line)
        if not match:
            continue
        value = match[2].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if values.setdefault(match[1], value) != value:
            conflicts.add(match[1])
    found = {key: None if key in conflicts else (values.get(key) or None) for key in ("ID", "VERSION_ID")}
    return {"id": found["ID"], "version_id": found["VERSION_ID"],
            "conflicts": sorted(conflicts & {"ID", "VERSION_ID"})}


def _read_first(paths):
    for path in paths:
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return None


_READ = object()


def architecture(machine):
    """The architecture fact of a ``platform.machine()`` value: exact spelling, lowercased; else None."""
    lowered = (machine or "").lower()
    return next((name for name, spellings in ARCH_MACHINES.items() if lowered in spellings), None)


def windows_machine_facts() -> dict:
    """The Windows architecture facts of THIS process (B2; ops/cell.windows_machine_facts, stdlib ``ctypes`` copy):
    ``IsWow64Process2(GetCurrentProcess())`` (``process``/``native`` ``None`` with ``error`` when not exported or
    failing), ``sysconfig.get_platform()`` and the pointer width. Nothing from the environment."""
    facts = {"process": None, "native": None, "platform": sysconfig.get_platform(),
             "pointer_bits": struct.calcsize("P") * 8, "error": None}
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        function = kernel32.IsWow64Process2
        function.restype = wintypes.BOOL
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
        current = kernel32.GetCurrentProcess
        current.restype, current.argtypes = wintypes.HANDLE, []
        process, native = wintypes.USHORT(0xFFFF), wintypes.USHORT(0xFFFF)
        if not function(current(), ctypes.byref(process), ctypes.byref(native)):
            raise OSError(ctypes.get_last_error(), "IsWow64Process2 failed")
        facts["process"], facts["native"] = process.value, native.value
    except (OSError, ImportError, AttributeError) as exc:
        facts["error"] = f"{type(exc).__name__}: {exc}"
    return facts


def windows_architecture(facts) -> dict:
    """Same rule as ``ops/cell.windows_architecture`` (B2): see there."""
    process, native = facts.get("process"), facts.get("native")
    interpreter, bits = facts.get("platform"), facts.get("pointer_bits")
    result = {"arch": None, "machine": "unknown", "code": None, "refusal": None, "native": None, "process": None,
              "platform": interpreter, "pointer_bits": bits}
    if type(process) is not int or type(native) is not int:
        result.update(code="windows_architecture_unattested", refusal=(
            "windows_architecture_unattested: the native architecture of Windows could not be read (IsWow64Process2: "
            f"{facts.get('error') or 'no value'}); PROCESSOR_ARCHITECTURE and platform.machine() are not evidence"))
        return result

    def name(machine):
        return WINDOWS_MACHINE_NAMES.get(machine, f"0x{machine:04X}")
    result.update(native=name(native), machine=name(native), process="native" if process == 0 else name(process))
    if process != 0:
        result.update(code="windows_architecture_mismatch", refusal=(
            f"windows_architecture_mismatch: native machine {name(native)}, but this interpreter runs as a WOW64 "
            f"{name(process)} process ({interpreter}, {bits}-bit pointers)"))
    elif WINDOWS_INTERPRETER_MACHINES.get(interpreter) != name(native) or bits != 64:
        result.update(code="windows_architecture_mismatch", refusal=(
            f"windows_architecture_mismatch: native machine {name(native)}, but the interpreter is built for "
            f"{interpreter} ({WINDOWS_INTERPRETER_MACHINES.get(interpreter, 'unknown machine')}, {bits}-bit pointers)"))
    else:
        result["arch"] = WINDOWS_NATIVE_ARCH.get(name(native))
    return result


def detect_host(*, sys_platform=None, machine=None, os_release=_READ, kernel_release=_READ, environ=None,
                which=None, exists=None, windows_facts=_READ) -> dict:
    """System, architecture, distribution, WSL and service manager (presence only). Starts nothing.

    On Windows the architecture is ``windows_architecture`` over ``windows_facts`` (measured unless injected):
    ``machine`` and ``platform.machine()`` are not read there; the decision is kept in ``windows_architecture``."""
    raw_platform = sys.platform if sys_platform is None else sys_platform
    environ = os.environ if environ is None else environ
    which = shutil.which if which is None else which
    exists = os.path.exists if exists is None else exists
    system = ("darwin" if raw_platform == "darwin" else "linux" if raw_platform.startswith("linux")
              else "windows" if raw_platform == "win32" else "other")
    windows = None
    if system == "windows":
        windows = windows_architecture(windows_machine_facts() if windows_facts is _READ else windows_facts)
        raw_machine = windows["machine"]
        arch = windows["arch"] or {"windows_architecture_unattested": "unattested",
                                   "windows_architecture_mismatch": "inconsistent"}.get(windows["code"]) \
            or raw_machine.lower()
    else:
        raw_machine = platform.machine() if machine is None else machine
        arch = architecture(raw_machine) or raw_machine.lower() or "unknown"  # display: an unknown machine as read
    distribution, wsl = None, False
    manager = {"kind": None, "available": False, "attestation": "presence only"}
    if system == "linux":
        distribution = parse_os_release(_read_first(OS_RELEASE_PATHS) if os_release is _READ else os_release)
        if kernel_release is _READ:
            kernel_release = _read_first((KERNEL_RELEASE_PATH,)) or platform.release()
        wsl = ("microsoft" in (kernel_release or "").lower()
               or bool(environ.get("WSL_DISTRO_NAME")) or bool(environ.get("WSL_INTEROP")))
        getuid = getattr(os, "getuid", None)  # 4.3.0 (W3): absent on a Windows host simulating a Linux
        runtime = environ.get("XDG_RUNTIME_DIR") or (f"/run/user/{getuid()}" if getuid else None)
        manager = {"kind": "systemd-user", "attestation": "presence only",
                   "available": bool(which("systemctl")) and bool(exists("/run/systemd/system"))
                   and bool(runtime) and bool(exists(os.path.join(runtime, "systemd")))}
    elif system == "darwin":
        manager = {"kind": "launchd", "available": bool(exists("/bin/launchctl")), "attestation": "presence only"}
    return {"os": system, "sys_platform": raw_platform, "arch": arch, "machine": raw_machine,
            "windows_architecture": windows, "distribution": distribution, "wsl": wsl, "service_manager": manager}


def match_cell(host: dict, python_version, implementation: str = "cpython") -> dict:
    """The retained cell of (host, Python), by exact comparison; never a normalized label lookup."""
    version = tuple(python_version)
    distribution = host.get("distribution") or {}
    conflicts = distribution.get("conflicts") or []
    # The architecture fact is recomputed from the machine read, never taken from the display ``arch``; on Windows it
    # is the native decision kept by detect_host (B2): a Windows host without it has no architecture fact.
    windows = host.get("windows_architecture") or {} if host["os"] == "windows" else None
    arch = (windows.get("arch") if windows.get("code") is None else None) if windows is not None else \
        architecture(host.get("machine"))
    facts = {"os": host["os"], "arch": arch, "python": version[:2]}
    if host["os"] == "linux":
        facts.update(distribution_id=distribution.get("id"), version_id=distribution.get("version_id"))
    matched = None
    if not conflicts:
        matched = next((name for name, wanted in CELLS.items() if wanted == facts), None)
    if matched:
        label = matched
    else:
        if host["os"] == "darwin":
            base = "macos"
        elif host["os"] == "windows":
            base = "windows"
        elif host["os"] == "linux":
            base = "-".join(re.sub(r"[^0-9A-Za-z._]", "", part) or "unknown" for part in
                            (distribution.get("id") or "linux", distribution.get("version_id")) if part is not None)
        else:
            base = re.sub(r"[^0-9a-z]", "", host["sys_platform"].lower()) or "unknown"
        label = f"{base}-{host['arch']}-py{version[0]}{version[1]}"
    refusal = None
    if conflicts:
        refusal = (f"{label}: os-release repeats {', '.join(conflicts)} with different values; "
                   "the distribution cannot be attested")
    elif windows is not None and windows.get("code"):
        refusal = f"{label}: {windows.get('refusal')}"
    elif windows is not None and not windows:
        refusal = f"{label}: windows_architecture_unattested: no native architecture decision for this host"
    elif matched is None:
        refusal = f"{label} is not one of the retained cells"
    elif implementation != "cpython":
        refusal = f"Python implementation {implementation} is not CPython"
    elif host.get("wsl"):
        refusal = "WSL is not a retained platform (WSL2 is postponed)"
    return {"cell_id": None if refusal else matched, "label": label, "retained": refusal is None,
            "refusal": refusal, "retained_cells": list(CELLS)}


def standalone_minors(host: dict) -> list:
    """Python minors for which a standalone CPython is named on this host (route (i))."""
    found = []
    for cell_id in STANDALONE:
        minor = CELLS[cell_id]["python"]
        if match_cell(host, minor)["cell_id"] == cell_id:
            found.append(_dotted(minor))
    return found


# ---------------------------------------------------------------- processes (uv, interpreters)

def _run(run, argv, *, env, timeout):
    """(return code, stdout); None when the command could not be run or timed out."""
    try:
        result = run([str(part) for part in argv], capture_output=True, text=True, timeout=timeout, env=env,
                     stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return result.returncode, result.stdout or ""


def uv_environment(environ, *, python_downloads: str = "never", offline: bool = False, cache_dir=None,
                   python_dir=None) -> dict:
    """The whole environment of a uv command: an allow-list plus explicit switches.

    The cache and the managed Python directory are never left to uv's defaults at ``--apply``:
    both are named, listed in the preview and inventoried.
    """
    env = {key: environ[key] for key in UV_ENV_KEEP if environ.get(key)}
    if WINDOWS:
        env.update({key: environ[key] for key in WINDOWS_ENV_KEEP if environ.get(key)})
    env.update(UV_NO_CONFIG="1", UV_PYTHON_DOWNLOADS=python_downloads, UV_NO_PROGRESS="1")
    if offline:
        env["UV_OFFLINE"] = "1"
    if cache_dir:
        env["UV_CACHE_DIR"] = cache_dir
    if python_dir:
        env["UV_PYTHON_INSTALL_DIR"] = python_dir
    return env


def child_environment(environ) -> dict:
    """The whole environment of an interpreter started by the bootstrap (allow-list)."""
    env = {key: environ[key] for key in CHILD_ENV_KEEP if environ.get(key)}
    if WINDOWS:
        env.update({key: environ[key] for key in WINDOWS_ENV_KEEP if environ.get(key)})
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def quickstart_environment(environ) -> dict:
    """Environment of the quickstart preview only: the child allow-list plus ``XDG_CONFIG_HOME`` when set.

    The value is forwarded verbatim and validated by quickstart itself, with the same rules as a direct
    ``memory-os-admin quickstart`` (absolute, under HOME, no ``..``, no symbolic link): the preview then
    resolves Zed and the systemd unit exactly where a direct run would. Probes never receive it."""
    env = child_environment(environ)
    if environ.get("XDG_CONFIG_HOME"):
        env["XDG_CONFIG_HOME"] = environ["XDG_CONFIG_HOME"]
    return env


def parse_clients_arg(value, default=DEFAULT_CLIENTS):
    """Copy of ``memory_os_v4.ops.quickstart.parse_clients_arg`` (the bootstrap is stdlib only).

    Absent or empty -> ``default``; otherwise an exact ``split(",")``, nothing stripped or case-folded.
    """
    return tuple(value.split(",")) if value else default


def normalize_os(value=None) -> str:
    """``darwin``, ``linux`` or the raw value (same rule as ``ops/clients.normalize_platform``)."""
    raw = sys.platform if value is None else str(value)
    return "darwin" if raw == "darwin" else "linux" if raw.startswith("linux") else raw


def client_override_env(os_kind=None) -> dict:
    """Relocating variables per client on ``os_kind``: COPILOT_HOME (vscode) is a Linux variable only."""
    table = {key: tuple(variables) for key, variables in CLIENT_OVERRIDE_ENV.items()}
    if normalize_os(os_kind) == "win32":   # 4.3.0, W5: COPILOT_HOME relocates VS Code on Windows too (D18)
        for key, variables in WINDOWS_CLIENT_OVERRIDE_ENV.items():
            table[key] = table.get(key, ()) + tuple(variables)
    if normalize_os(os_kind) == "linux":
        for key, variables in LINUX_CLIENT_OVERRIDE_ENV.items():
            table[key] = table.get(key, ()) + tuple(variables)
    return table


def detect_client_env_overrides(environ, clients_arg=None, *, os_kind=None) -> list:
    """Detect relocating client env vars by presence (empty values included), without forwarding them.

    A client is ``selected`` only when its exact name is in the parsed ``--clients`` tuple. ``os_kind``
    (default: this system) decides the per-OS variables: COPILOT_HOME counts for vscode on Linux only.
    """
    selected = parse_clients_arg(clients_arg)
    found = []
    for client_key, variables in client_override_env(os_kind).items():
        for var in variables:
            if var in environ:
                found.append({
                    "client": client_key,
                    "variable": var,
                    "selected": client_key in selected,
                    "code": "client_env_override",
                    "message": (
                        f"{client_key} config location is overridden by {var}; automatic configuration "
                        f"is refused without guessing a path (unset {var} or configure {client_key} manually)"
                    ),
                })
    return found


def path_problem(path, home) -> str | None:
    """Why ``path`` is not a safe destination, or None. Nothing is created or followed.

    Every EXISTING component below HOME (below the root for a path outside HOME) must be a real
    directory: a symbolic link anywhere on the way could redirect a write.
    """
    path, home = os.path.abspath(path), os.path.abspath(home)
    anchor = home if path == home or path.startswith(home.rstrip(os.sep) + os.sep) else (
        os.path.splitdrive(path)[0] + os.sep if WINDOWS else os.sep)
    current = anchor
    for part in [item for item in os.path.relpath(path, anchor).split(os.sep) if item not in ("", ".")]:
        current = os.path.join(current, part)
        try:
            status = os.lstat(current)
        except OSError:
            return None  # the rest does not exist yet
        if os.path.islink(current):
            return f"{current} is a symbolic link"
        if WINDOWS and getattr(status, "st_file_attributes", 0) & 0x400:
            return f"{current} is a reparse point (a junction or a link)"
        if current != path and not os.path.isdir(current):
            return f"{current} is not a directory"
        if not os.path.isdir(current) and status.st_nlink > 1:
            return f"{current} has several hard links"
    return None


def write_new(path, text: str) -> None:
    """Create ``path`` (0600) and write it; never truncates, follows or shares an existing file."""
    if WINDOWS:  # W6: binary (no CRT newline translation under Python's own) and not inherited (E2); W7-FIX: in a
        descriptor = windows_create_private(path)    # private directory only, given the private DACL of _winfs
    else:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        status = os.fstat(handle.fileno())
        if status.st_nlink != 1 or not os.path.isfile(path) or os.path.islink(path):
            raise OSError("destination is not a private regular file")
        handle.write(text)
        if WINDOWS:  # W7-FIX: the DACL read back through the descriptor once written: still the private one
            handle.flush()
            windows_require_private(handle.fileno(), path)


# ---- 4.3.0 W7-FIX: the private DACL of ``_winfs`` for what the bootstrap creates on Windows (its work directory and
# every file ``write_new`` writes there), and the user it reads (the token check of ``compare_preview``). ``_winfs``
# cannot be imported before the install: its SDDL and its predicate are copied here with the standard library
# (``ctypes``), as ``windows_machine_facts`` copies ops/cell. The file-opening function of the Windows API is never
# looked up here (E4, ``test_guard_conin_is_never_opened_nor_createfile_looked_up``): the work directory is created
# with its private DACL in the creating call (``CreateDirectoryW``, as ``_winfs.mkdir_private``), so a file created
# in it can be opened by nobody else from its birth; ``write_new`` refuses any other directory (and, W7-FIX r1b, a
# private one that is not under a safe anchor: see the anchor rule below), gives the file the explicit private DACL
# before its first byte, and reads it back through its descriptor before and after writing.
PRIVATE_FILE_SDDL = "O:{sid}D:P(A;;FA;;;{sid})"             # _winfs._sddl(sid, directory=False), word for word
PRIVATE_DIRECTORY_SDDL = "O:{sid}D:P(A;OICI;FA;;;{sid})"    # _winfs._sddl(sid, directory=True), word for word
FILE_ALL_ACCESS = 0x001F01FF


def windows_sid_text(data: bytes, offset: int, end: int) -> str:
    """Copy of ``_winfs._sid_from``: the string form of the binary SID at ``offset`` (``ConvertSidToStringSidW``)."""
    if offset + 8 > end:
        raise ValueError("truncated SID")
    revision, count = data[offset], data[offset + 1]
    if revision != 1 or count > 15 or offset + 8 + 4 * count > end:
        raise ValueError("invalid SID")
    authority = int.from_bytes(data[offset + 2:offset + 8], "big")
    subs = struct.unpack_from(f"<{count}I", data, offset + 8)
    text = str(authority) if authority < 1 << 32 else f"0x{authority:012X}"
    return "-".join(["S", "1", text, *map(str, subs)])


def private_dacl_problem(owner, protected: bool, acl, sid: str, *, directory: bool = False):
    """Why a security descriptor (owner SID, DACL protected or not, binary DACL or None for a NULL DACL) is not the
    private one of ``_winfs`` (``_Security.private``: owner = ``sid``, protected, exactly one ACE that allows full
    access to ``sid``, flags ``OICI`` for a directory and none for a file), or None. Pure: tested on every system."""
    if owner != sid:
        return "owner is not this user"
    if not protected:
        return "DACL not protected (inherited entries)"
    if acl is None:
        return "no DACL (every access allowed)"
    try:
        _revision, _sbz1, size, count, _sbz2 = struct.unpack_from("<BBHHH", acl, 0)
        if count != 1:
            return f"{count} entries instead of one"
        kind, flags, ace_size, mask = struct.unpack_from("<BBHI", acl, 8)
        if size > len(acl) or ace_size < 16 or 8 + ace_size > size:
            raise ValueError("invalid ACE size")
        who = windows_sid_text(acl, 16, 8 + ace_size)
    except (struct.error, ValueError):
        return "unreadable DACL"
    if (kind, flags, mask, who) != (0, 3 if directory else 0, FILE_ALL_ACCESS, sid):
        return "its entry is not full access for this user alone"
    return None


class _WindowsSecurity:
    """``kernel32`` and ``advapi32`` with the security functions typed (``ctypes``, standard library)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                        ("bInheritHandle", wintypes.BOOL)]
        self.ctypes, self.wintypes, self.SECURITY_ATTRIBUTES = ctypes, wintypes, SECURITY_ATTRIBUTES
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        def typed(dll, name, restype, *argtypes):
            function = getattr(dll, name)
            function.restype, function.argtypes = restype, list(argtypes)
            return function
        pointer, void = ctypes.POINTER, ctypes.c_void_p
        self.CreateDirectoryW = typed(kernel32, "CreateDirectoryW", wintypes.BOOL, wintypes.LPCWSTR, void)
        self.CloseHandle = typed(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
        self.GetCurrentProcess = typed(kernel32, "GetCurrentProcess", wintypes.HANDLE)
        self.LocalFree = typed(kernel32, "LocalFree", void, void)
        self.OpenProcessToken = typed(advapi32, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
                                      pointer(wintypes.HANDLE))
        self.GetTokenInformation = typed(advapi32, "GetTokenInformation", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                                         void, wintypes.DWORD, pointer(wintypes.DWORD))
        self.ConvertSidToStringSidW = typed(advapi32, "ConvertSidToStringSidW", wintypes.BOOL, void,
                                            pointer(wintypes.LPWSTR))
        self.ConvertSddl = typed(advapi32, "ConvertStringSecurityDescriptorToSecurityDescriptorW", wintypes.BOOL,
                                 wintypes.LPCWSTR, wintypes.DWORD, pointer(void), pointer(wintypes.ULONG))
        self.GetSecurityInfo = typed(advapi32, "GetSecurityInfo", wintypes.DWORD, wintypes.HANDLE, ctypes.c_int,
                                     wintypes.DWORD, *[pointer(void)] * 5)
        self.GetNamedSecurityInfoW = typed(advapi32, "GetNamedSecurityInfoW", wintypes.DWORD, wintypes.LPCWSTR,
                                           ctypes.c_int, wintypes.DWORD, *[pointer(void)] * 5)
        self.SetFileSecurityW = typed(advapi32, "SetFileSecurityW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.DWORD,
                                      void)
        self.GetSecurityDescriptorControl = typed(advapi32, "GetSecurityDescriptorControl", wintypes.BOOL, void,
                                                  pointer(wintypes.WORD), pointer(wintypes.DWORD))
        self.GetDriveTypeW = typed(kernel32, "GetDriveTypeW", wintypes.UINT, wintypes.LPCWSTR)
        self.QueryDosDeviceW = typed(kernel32, "QueryDosDeviceW", wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR,
                                     wintypes.DWORD)
        self.GetLongPathNameW = typed(kernel32, "GetLongPathNameW", wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR,
                                      wintypes.DWORD)

    def error(self, path=None):
        code = self.ctypes.get_last_error()
        return OSError(0, self.ctypes.FormatError(code).strip(), None if path is None else str(path), code)

    def sid_string(self, sid_pointer) -> str:
        text = self.wintypes.LPWSTR()
        if not self.ConvertSidToStringSidW(sid_pointer, self.ctypes.byref(text)):
            raise self.error()
        try:
            return text.value
        finally:
            self.LocalFree(self.ctypes.cast(text, self.ctypes.c_void_p))

    def user_sid(self) -> str:
        """``_winfs.current_sid``: the SID of this process's user (``TokenUser``)."""
        ctypes, wintypes = self.ctypes, self.wintypes
        token = wintypes.HANDLE()
        if not self.OpenProcessToken(self.GetCurrentProcess(), 0x8, ctypes.byref(token)):      # TOKEN_QUERY
            raise self.error()
        try:
            size = wintypes.DWORD()
            self.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))                   # TokenUser
            buffer = ctypes.create_string_buffer(size.value)
            if not self.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
                raise self.error()
            return self.sid_string(ctypes.c_void_p.from_buffer(buffer).value)
        finally:
            self.CloseHandle(token)

    def descriptor(self, sddl: str, path=None):
        """A self-relative security descriptor built from ``sddl`` (to be freed with ``LocalFree``)."""
        pointer = self.ctypes.c_void_p()
        if not self.ConvertSddl(sddl, 1, self.ctypes.byref(pointer), None):
            raise self.error(path)
        return pointer

    def mkdir_private(self, path, sid: str) -> None:
        """``CreateDirectoryW`` with ``PRIVATE_DIRECTORY_SDDL`` in the call (``_winfs.mkdir_private``)."""
        ctypes = self.ctypes
        descriptor = self.descriptor(PRIVATE_DIRECTORY_SDDL.format(sid=sid), path)
        try:
            attributes = self.SECURITY_ATTRIBUTES(ctypes.sizeof(self.SECURITY_ATTRIBUTES), descriptor.value, False)
            if not self.CreateDirectoryW(os.fspath(path), ctypes.byref(attributes)):
                raise self.error(path)
        finally:
            self.LocalFree(descriptor)

    def set_private_file(self, path, sid: str) -> None:
        """Owner and protected DACL of ``PRIVATE_FILE_SDDL`` set on ``path`` (inherited entries removed)."""
        descriptor = self.descriptor(PRIVATE_FILE_SDDL.format(sid=sid), path)
        try:      # OWNER | DACL | PROTECTED_DACL_SECURITY_INFORMATION
            if not self.SetFileSecurityW(os.fspath(path), 0x1 | 0x4 | 0x80000000, descriptor):
                raise self.error(path)
        finally:
            self.LocalFree(descriptor)

    def problem(self, sid: str, *, handle=None, path=None, directory=False):
        """``private_dacl_problem`` of the security read through ``handle`` (``GetSecurityInfo``) or, without one, by
        the name ``path`` (``GetNamedSecurityInfoW``)."""
        ctypes, wintypes = self.ctypes, self.wintypes
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        where = (ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        code = (self.GetSecurityInfo(handle, 1, 0x1 | 0x4, *where) if handle is not None else
                self.GetNamedSecurityInfoW(os.fspath(path), 1, 0x1 | 0x4, *where))    # SE_FILE_OBJECT; OWNER, DACL
        if code:
            return f"security unreadable (error {code})"
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            if not self.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                return "security unreadable"
            acl = None
            if dacl.value:
                size = struct.unpack_from("<H", ctypes.string_at(dacl.value, 4), 2)[0]
                acl = ctypes.string_at(dacl.value, size)
            return private_dacl_problem(self.sid_string(owner) if owner.value else None,
                                        bool(control.value & 0x1000), acl, sid, directory=directory)
        finally:
            self.LocalFree(descriptor)

    def owner_and_dacl(self, path) -> tuple:
        """W7-FIX r1: the owner (SID text, None without one) and the WHOLE binary DACL (None for a NULL DACL) of the
        folder ``path``, read by name (``GetNamedSecurityInfoW``); ``OSError`` when they cannot be read."""
        ctypes = self.ctypes
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        code = self.GetNamedSecurityInfoW(os.fspath(path), 1, 0x1 | 0x4, ctypes.byref(owner), None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if code:
            raise OSError(0, f"security unreadable (error {code})", os.fspath(path), code)
        try:
            acl = None
            if dacl.value:
                size = struct.unpack_from("<H", ctypes.string_at(dacl.value, 4), 2)[0]
                acl = ctypes.string_at(dacl.value, size)
            return (self.sid_string(owner) if owner.value else None), acl
        finally:
            self.LocalFree(descriptor)

    def drive_facts(self, drive: str) -> tuple:
        """W7-FIX r1: ``(GetDriveTypeW of "<drive>\\", QueryDosDeviceW of "<drive>")``: 3 is a local fixed drive; a
        target starting with ``\\??\\`` is a drive made by subst."""
        target = self.ctypes.create_unicode_buffer(32768)
        found = self.QueryDosDeviceW(drive, target, 32768)
        return self.GetDriveTypeW(drive + "\\"), (target.value if found else None)

    def long_path(self, path):
        """W7-FIX r1b: the logical path ``path`` in long form (``GetLongPathNameW``: 8.3 names expanded, nothing
        resolved), or None when it cannot be read."""
        buffer = self.ctypes.create_unicode_buffer(32768)
        found = self.GetLongPathNameW(os.fspath(path), buffer, 32768)
        return buffer.value if 0 < found < 32768 else None


def windows_user_sid() -> str:
    """The SID of the user running the bootstrap (Windows)."""
    return _WindowsSecurity().user_sid()


def windows_identity_private(identity: dict) -> bool:
    """``_winfs.owner_fields_private`` on Windows, for an identity of the quickstart preview: the private DACL
    (``acl`` = ``"private"``) owned by the user running the bootstrap (an unreadable user is never private)."""
    try:
        me = windows_user_sid()
    except OSError:
        return False
    return identity.get("acl") == "private" and identity.get("owner") == me


def windows_mkdir_private(path) -> None:
    """The work directory on Windows: created exclusively (an existing one raises ``FileExistsError``) with the private
    DACL of ``_winfs`` given in the creating call (``windows_private_directory_problem`` reads it back)."""
    api = _WindowsSecurity()
    api.mkdir_private(path, api.user_sid())


def windows_private_directory_problem(path):
    """Why the directory ``path`` does not have the private DACL of this user, or None (a volume without ACLs, FAT or
    exFAT, cannot hold it; an unreadable security is a problem)."""
    try:
        api = _WindowsSecurity()
        return api.problem(api.user_sid(), path=path, directory=True)
    except OSError as exc:
        return f"security unreadable ({type(exc).__name__})"


# ---- 4.3.0 W7-FIX r1 (Codex W7-FIX r1, D3; rule 4, by construction): the ANCHOR of the work directory. A private
# directory is only as stable as the folders above it: an account that may delete, rename or replace the folder that
# holds it or one of that folder's ancestors (DELETE, FILE_DELETE_CHILD, WRITE_DAC, WRITE_OWNER, write rights) could
# take the work directory away after any check and put another one in its place, or hold a handle on it that no later
# DACL revokes. Before anything is created (the work directory and the folders os.makedirs makes for it included),
# the bootstrap applies the anchor rule of install.ps1 (Test-MemoryOsTempAnchor, Codex W6 r2/r3), rule for rule, to
# the folder that holds the work directory (judged as install.ps1 judges %TEMP%: this user, SYSTEM, the
# Administrators) and to each of its ancestors up to the root (TrustedInstaller also trusted there); a folder that
# does not exist yet is judged by the DACL plain inheritance will give it (the entries its existing parent passes on
# to a new sub-folder), and judged again as it really is once made, before the work directory. As install.ps1's path
# rule (Codex W6 r3, Test-MemoryOsTempPath), the chain judged must be the real one: a network path, a drive that is
# not a local fixed one, a drive made by subst, a reparse point on the way and (W7-FIX r1b) a final path that is not
# the logical one (a
# drive letter standing for a folder through a device mapping that subst does not list) are refused. Then, as long as
# those access lists stay as judged, nobody but those accounts can remove, rename or replace the work directory,
# created with its private DACL in the creating call, nor what it holds.
ANCHOR_RISKY = 0x500D0152            # install.ps1 $Risky: GENERIC_WRITE, GENERIC_ALL, WRITE_OWNER, WRITE_DAC, DELETE,
                                     # FILE_WRITE_ATTRIBUTES, FILE_DELETE_CHILD, FILE_WRITE_EA, FILE_WRITE_DATA
ANCHOR_TRUSTED = ("S-1-5-18", "S-1-5-32-544")                      # SYSTEM, the Administrators (with this user)
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"    # on the ancestors only


def windows_acl_entries(acl: bytes) -> list:
    """Every entry of a binary ACL, in order, as ``(type, flags, mask, sid)``; ``mask`` and ``sid`` are None for an
    entry that is not a plain allow (type 0) or deny (type 1) one. ``ValueError`` for a malformed ACL."""
    try:
        _revision, _sbz1, size, count, _sbz2 = struct.unpack_from("<BBHHH", acl, 0)
        if size > len(acl):
            raise ValueError("ACL larger than its buffer")
        entries, offset = [], 8
        for _ in range(count):
            kind, flags, ace_size = struct.unpack_from("<BBH", acl, offset)
            if ace_size < 4 or offset + ace_size > size or (kind in (0, 1) and ace_size < 16):
                raise ValueError("invalid ACE size")
            if kind in (0, 1):
                mask = struct.unpack_from("<I", acl, offset + 4)[0]
                entries.append((kind, flags, mask, windows_sid_text(acl, offset + 8, offset + ace_size)))
            else:
                entries.append((kind, flags, None, None))
            offset += ace_size
    except struct.error as exc:
        raise ValueError("truncated ACL") from exc
    return entries


def anchor_folder_problem(path, owner, acl, me: str, *, first: bool):
    """``Test-MemoryOsTempAnchor`` of install.ps1 for ONE existing folder, rule for rule: the owner must be trusted
    (``me``, SYSTEM, the Administrators; TrustedInstaller too unless ``first``); a NULL DACL (``acl`` None) is refused;
    every entry of the RAW DACL is read and one that is not a plain allow or deny is refused, never ignored; a deny never
    counts for safety; an inherit-only entry applies to the children, not to the folder; CREATOR OWNER and CREATOR GROUP
    are templates for children; OWNER RIGHTS stands for the owner; an allow entry giving an untrusted account one of the
    ``ANCHOR_RISKY`` rights is refused. Returns the reason (the folder, the account, the rights) or None. Pure."""
    trusted = {me, *ANCHOR_TRUSTED} | (set() if first else {TRUSTED_INSTALLER})
    if owner not in trusted:
        return f"{path} is owned by {owner or '(none)'}, who may rewrite its access list"
    if acl is None:
        return f"{path} has no access list (a null DACL grants everything to everyone)"
    try:
        entries = windows_acl_entries(acl)
    except ValueError:
        return f"the access list of {path} cannot be read"
    for kind, flags, mask, sid in entries:
        if kind not in (0, 1):
            return f"{path} holds an access entry of an unsupported type ({kind}); it is not analysed"
        if kind != 0 or flags & 0x08:                # a deny; INHERIT_ONLY_ACE: for its children only
            continue
        if sid in ("S-1-3-0", "S-1-3-1"):            # CREATOR OWNER / CREATOR GROUP: templates for children
            continue
        sid = owner if sid == "S-1-3-4" else sid     # OWNER RIGHTS: the owner itself
        if sid not in trusted and mask & ANCHOR_RISKY:
            return (f"{path} grants {sid} the rights 0x{mask:08X}, enough to delete, rename, replace or change it or "
                    "what it holds")
    return None


def anchor_created_problem(path, parent, acl, me: str, *, first: bool, depth: int):
    """The anchor rule for a folder that does not exist yet and that ``os.makedirs`` would create ``depth`` levels
    below the existing folder ``parent`` (raw DACL ``acl``, judged already). Its DACL will be the entries of ``parent``
    a new sub-folder inherits (CONTAINER_INHERIT; past the first level, not NO_PROPAGATE_INHERIT), each applying to it
    (an inherit-only one included); CREATOR OWNER and OWNER RIGHTS become its owner, the creator (re-checked once it
    exists); CREATOR GROUP becomes the creator's primary group, which is not trusted. When NO entry of ``parent``
    reaches it (a CONTAINER_INHERIT one, not NO_PROPAGATE past the first level; or an OBJECT_INHERIT one without
    NO_PROPAGATE, kept there for its files) the creator's default access list would apply, which is not analysed:
    refused. The prediction is what plain inheritance gives; the folder is judged again as it really is once made
    (an interpreter that gives ``mode=0o700`` its own access list on Windows makes the last one differ: only the real
    one counts then).
    The reason or None. Pure."""
    trusted = {me, *ANCHOR_TRUSTED} | (set() if first else {TRUSTED_INSTALLER})
    try:
        entries = windows_acl_entries(acl) if acl is not None else None
    except ValueError:
        entries = None
    if entries is None:
        return f"the access list of {parent} cannot be read"
    if not any((flags & 0x02 and (depth == 1 or not flags & 0x04)) or (flags & 0x03 == 0x01 and not flags & 0x04)
               for _kind, flags, _mask, _sid in entries):
        return (f"{path} would get the creator's default access list ({parent} passes no entry on to a new folder), "
                "which is not analysed")
    for kind, flags, mask, sid in entries:
        if kind != 0 or not flags & 0x02 or (depth > 1 and flags & 0x04):
            continue
        if sid in ("S-1-3-0", "S-1-3-4"):            # CREATOR OWNER, OWNER RIGHTS: the new folder's owner
            continue
        if sid not in trusted and mask & ANCHOR_RISKY:
            return (f"{path} would be created with {sid} holding the rights 0x{mask:08X}, inherited from {parent}: "
                    "enough to delete, rename, replace or change it or what it holds")
    return None


def anchor_chain_problem(chain, me: str):
    """The anchor rule along ``chain``: ``[(folder, security)]`` from the folder that will hold the work directory up
    to the root, ``security`` being ``(owner, raw DACL)`` for an existing folder and None for one that does not exist
    yet (those come first: ``os.makedirs`` makes them). The holding folder is judged as install.ps1 judges %TEMP%
    (``first``), the others as its ancestors. The first problem met going up, or None. Pure."""
    missing, seen = [], False
    for index, (folder, security) in enumerate(chain):
        if security is None:
            if seen:
                return f"{folder} does not exist above an existing folder"
            missing.append((index, folder))
            continue
        seen = True
        owner, acl = security
        problem = anchor_folder_problem(folder, owner, acl, me, first=index == 0)
        if problem:
            return problem
        for depth, (position, created) in enumerate(reversed(missing), start=1):
            problem = anchor_created_problem(created, folder, acl, me, first=position == 0, depth=depth)
            if problem:
                return problem
        missing = []
    if missing or not chain:
        return f"no folder on the way to {chain[0][0] if chain else '(nothing)'} exists"
    return None


def anchor_real_path_problem(folder, final, long):
    """W7-FIX r1b: the last clause of ``Test-MemoryOsTempPath`` of install.ps1 (Codex W6 r3) for the EXISTING folder
    ``folder``: its final path (``final``: ``os.path.realpath``, the folder the system reaches) must be its logical
    path in long form (``long``: ``GetLongPathNameW``; an 8.3 name is not a difference), compared as install.ps1
    compares them (the ``\\\\?\\`` prefix of the final path, the trailing separators and the case set aside). A
    difference is a junction, a link, a mounted folder or a drive letter that stands for a folder (subst, or a device
    mapping that names one): the folders judged by name would not be the ones crossed. The reason, or None. Pure."""
    import ntpath
    final = final[4:] if final.startswith("\\\\?\\") else final
    if not long:
        return f"the final path of {folder} cannot be read"
    if ntpath.normcase(final.rstrip("\\")) != ntpath.normcase(long.rstrip("\\")):
        return (f"{folder} differs {ascii(final)} (a junction, a link, a mounted folder or a substituted drive on its "
                "way): the folders judged would not be the ones crossed")
    return None


def windows_anchor_problem(folder):
    """Why the folder ``folder`` (where the work directory is created, existing or not) is not a safe anchor on
    Windows, or None: the path rule of install.ps1 (``Test-MemoryOsTempPath``: no network path; a local fixed drive,
    not made by subst; the final path of the deepest existing folder is its logical one, ``anchor_real_path_problem``;
    and no reparse point on the way), then ``anchor_chain_problem`` on the owner and raw DACL of each existing folder up
    to the root (read by name, ``GetNamedSecurityInfoW``; nothing created). A drive, a folder or an access list that
    cannot be read is a problem; the final path is read as install.ps1 reads it (``os.path.realpath``, which gives the
    logical path back when it cannot resolve it: reparse points are refused folder by folder above)."""
    folder = os.path.abspath(folder)
    drive = os.path.splitdrive(folder)[0]
    if folder.startswith("\\\\") or len(drive) != 2 or drive[1] != ":":
        return f"{folder} is a network (UNC) or device path; the access lists on its way are not analysed"
    try:
        api = _WindowsSecurity()
        me = api.user_sid()
        kind, target = api.drive_facts(drive.upper())
    except OSError as exc:
        return f"the drive of {folder} cannot be read ({type(exc).__name__})"
    if kind != 3:
        return f"{folder} is on a drive of type {kind}, not a local fixed one"
    if not target or target.startswith("\\??\\"):
        return f"{drive} is a drive made by subst ({target}) or its device cannot be read"
    chain, cursor = [], folder
    while True:
        try:
            status = os.lstat(cursor)
        except FileNotFoundError:
            chain.append((cursor, None))
        except OSError as exc:
            return f"{cursor} cannot be read ({type(exc).__name__})"
        else:
            if getattr(status, "st_file_attributes", 0) & 0x400:
                return f"{cursor} is a junction, a link or another reparse point: the folders judged would not be ours"
            if not stat.S_ISDIR(status.st_mode):
                return f"{cursor} is not a folder"
            try:
                chain.append((cursor, api.owner_and_dacl(cursor)))
            except OSError:
                return f"the access list of {cursor} cannot be read"
        parent = os.path.dirname(cursor)
        if parent == cursor:
            break
        cursor = parent
    existing = next((item for item, security in chain if security is not None), None)
    if existing is not None:  # W7-FIX r1b: the final path, as install.ps1 reads it (what is not made yet hides nothing)
        try:
            final = os.path.realpath(existing)
        except (OSError, ValueError):
            return f"the final path of {existing} cannot be read"
        problem = anchor_real_path_problem(existing, final, api.long_path(existing))
        if problem:
            return problem
    return anchor_chain_problem(chain, me)


def windows_unanchored(problem: str, work_dir, written: str) -> str:
    """The message of the ``work_dir_unanchored`` refusal."""
    return (f"{problem}: the work directory {work_dir} is only created under folders that no account but you, SYSTEM "
            "and the Administrators (and the Windows installer above the last folder) may remove, rename or replace: "
            f"give a --work-dir under such folders, for example in your own profile; {written}")


def windows_create_private(path) -> int:
    """``write_new``'s creation on Windows: only in a directory whose DACL is the private one of this user (the work
    directory ``windows_mkdir_private`` created), so nobody else can open the new file at any moment, and (W7-FIX r1b,
    by construction, judged again at EACH write and before that directory is read) only when the folder holding that
    directory is a safe anchor (``windows_anchor_problem``, the rule of install.ps1): a private directory under a
    folder another account may change could be replaced between this check and the creation; the directory itself
    must be a real one (no link, no reparse point: its access list is then read by name); created exclusively
    (``O_EXCL``, never an existing file; ``O_BINARY | O_NOINHERIT``, E2); then given the explicit private DACL of
    ``_winfs`` (``PRIVATE_FILE_SDDL``, protected) before its first byte, read back through its descriptor.

    W7-FIX2 (#154): the exclusive creation of Windows FOLLOWS a symbolic link standing at the name (no ``O_NOFOLLOW``)
    and creates its target, even outside this directory. So any existing name (``lstat``: a dangling link, a link, a
    junction or any reparse point included) is refused BEFORE the creation (``FileExistsError``, as the exclusive
    creation of POSIX refuses a link); and once created, the file of the descriptor must be the regular file now at
    the name (``fstat`` = ``lstat``: volume and file index; no link, no reparse point), checked before anything is
    done by name and before its first byte, else it is closed and refused, nothing written. The remaining window
    (between the ``lstat`` and the creation) is open only to an account that may write in this private directory."""
    import msvcrt
    api = _WindowsSecurity()
    sid = api.user_sid()
    parent = os.path.dirname(os.path.abspath(path))
    problem = windows_anchor_problem(os.path.dirname(parent))
    if problem:
        raise PermissionError(13, f"the directory is not under a safe anchor ({problem}); nothing written", parent)
    status = os.lstat(parent)
    if not stat.S_ISDIR(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
        raise PermissionError(13, "the directory is not a real directory (a link or a reparse point); nothing written",
                              parent)
    problem = api.problem(sid, path=parent, directory=True)
    if problem:
        raise PermissionError(13, f"the directory is not private to this user ({problem}); nothing written", parent)
    if os.path.lexists(path):
        raise FileExistsError(17, "the name exists (a file, a link even dangling, or a reparse point); nothing written",
                              str(path))
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY | os.O_NOINHERIT, 0o600)
    try:
        opened, named = os.fstat(descriptor), os.lstat(path)
        if (not stat.S_ISREG(named.st_mode) or getattr(named, "st_file_attributes", 0) & 0x400
                or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)):
            raise PermissionError(13, "the created file is not the regular file at the name (a link or a reparse "
                                  "point stood there); nothing written", str(path))
        api.set_private_file(path, sid)
        problem = api.problem(sid, handle=msvcrt.get_osfhandle(descriptor))
        if problem:
            raise PermissionError(13, f"the private DACL was not applied ({problem})", str(path))
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def windows_require_private(descriptor: int, path) -> None:
    """``PermissionError`` unless the file of ``descriptor`` still has the private DACL of this user (Windows)."""
    import msvcrt
    api = _WindowsSecurity()
    problem = api.problem(api.user_sid(), handle=msvcrt.get_osfhandle(descriptor))
    if problem:
        raise PermissionError(13, f"not private after writing ({problem})", str(path))


def check_uv(path, *, run, environ) -> dict:
    """``uv --version`` of the binary given by an explicit path. Nothing else of uv runs in a preview."""
    report = {"path": None, "version": None, "minimum": _dotted(UV_MINIMUM), "ok": False, "code": None,
              "message": None, "size": None, "sha256": None}
    minimum = report["minimum"]
    hint = (f"give the uv binary by an explicit path: --uv /path/to/uv (uv >= {minimum}, from the astral-sh/uv "
            "release, compared with its published SHA-256); the bootstrap downloads nothing by itself and never "
            "looks uv up on PATH; nothing written")

    def refuse(code, message):
        report.update(code=code, message=f"{code}: {message}")
        return report
    if not path:
        return refuse("uv_missing", "no uv binary was given; " + hint)
    resolved = os.path.abspath(os.path.expanduser(str(path)))
    report["path"] = resolved
    if os.path.basename(resolved).lower().startswith("uvx"):
        return refuse("uvx_refused", "uvx is never used (ephemeral environments, downloads before any consent); " + hint)
    if not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
        return refuse("uv_not_executable", f"{resolved} is not an executable file; " + hint)
    report["size"], report["sha256"] = os.path.getsize(resolved), sha256_file(resolved)
    code, out = _run(run, [resolved, "--version"], env=uv_environment(environ, offline=True), timeout=PROBE_TIMEOUT)
    match = re.match(r"\s*uv\s+([0-9]+)\.([0-9]+)\.([0-9]+)(?![0-9.]*[a-zA-Z-])", out or "") if code == 0 else None
    if not match:
        return refuse("uv_unreadable", f"{resolved} --version gave no readable release version; " + hint)
    version = tuple(int(part) for part in match.groups())
    report["version"] = _dotted(version)
    if version < UV_MINIMUM:
        return refuse("uv_too_old", f"uv {report['version']} is older than the minimum {minimum} (older releases "
                      "only offer standalone CPython builds carrying SQLite 3.50.4); install uv "
                      f"{minimum} or later in a dedicated directory and pass it with --uv; nothing written")
    report["ok"] = True
    return report


def probe_python(python, *, run, environ) -> dict:
    """Execute ``python`` so that IT reads back its version, its build and the SQLite it loads."""
    report = {"ok": False, "code": "python_unprobed", "probed": str(python), "python": None, "implementation": None,
              "sqlite": None, "sqlite_ok": False, "sqlite_code": "sqlite_runtime_unattested", "standalone": None,
              "build": None, "sys_version": None, "executable": None, "prefix": None, "base_prefix": None}
    # -I -S: no PYTHON* variable, no user site, and ``site`` is not imported at all, so no .pth
    # file and no sitecustomize of the target runs; sqlite3, sysconfig and BUILD need none of them.
    code, out = _run(run, [python, "-I", "-S", "-B", "-c", PROBE_SCRIPT], env=child_environment(environ),
                     timeout=PROBE_TIMEOUT)
    try:
        if code != 0:
            raise ValueError
        seen = json.loads(out.strip().splitlines()[-1])
        version = tuple(int(part) for part in seen["python"])
        sqlite = None if seen["sqlite"] is None else tuple(int(part) for part in seen["sqlite"])
        if len(version) != 3 or (sqlite is not None and len(sqlite) != 3):
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return report
    checks = (("loaded", "sqlite_runtime_unavailable", seen.get("loaded") is True),
              ("version", "sqlite_runtime_too_old", sqlite is not None and sqlite >= MIN_SQLITE),
              ("json1", "sqlite_json_missing", seen.get("json1") is True),
              ("wal", "sqlite_wal_unavailable", seen.get("wal_compiled") is True))
    sqlite_code = next((failed for _, failed, passed in checks if not passed), None)
    report.update(ok=True, code=None, python=_dotted(version), implementation=seen.get("implementation"),
                  sqlite=_dotted(sqlite) if sqlite else None, sqlite_ok=sqlite_code is None, sqlite_code=sqlite_code,
                  standalone=seen.get("standalone") is True, build=seen.get("build"),
                  sys_version=seen.get("sys_version"), executable=seen.get("executable"),
                  prefix=seen.get("prefix"), base_prefix=seen.get("base_prefix"))
    return report


# ------------------------------------------------- E1: the installation is the named build (4.3.0 W3 r1, B1)

def _unfollowed_entry(path) -> bool:
    """``lstat`` of ``path``: it exists and is no symbolic link and no Windows reparse point (junctions included)."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    return not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400


def _read_unfollowed(path, *, max_bytes=STANDALONE_BINARY_MAX_BYTES):
    """The bytes of the regular file ``path`` without following a link (standard library): ``lstat`` (no link, no
    reparse point, a regular file), ``os.open`` (``O_NOFOLLOW`` where it exists, ``O_BINARY``/``O_NOINHERIT`` on
    Windows), then ``fstat`` of the descriptor must be that very file (device and file index); else ``None``."""
    try:
        before = os.lstat(path)
    except (OSError, ValueError):
        return None
    if stat.S_ISLNK(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400 \
            or not stat.S_ISREG(before.st_mode):
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, "rb") as handle:
            after = os.fstat(handle.fileno())
            if (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(after.st_mode):
                return None
            data = handle.read(max_bytes + 1)
    except OSError:
        return None
    return data if len(data) <= max_bytes else None


def plain_final_path(path):
    """One spelling per final path (ops/sqlite_runtime.plain_final_path, 4.3.0 W3 r2): ``\\\\?\\UNC\\…`` becomes
    ``\\\\…`` and ``\\\\?\\C:\\…`` becomes ``C:\\…`` (``realpath`` keeps the prefix it was given); else unchanged."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _final_directory(path):
    """Final path of the directory ``path`` (``realpath``: ``GetFinalPathNameByHandleW`` on Windows), plain spelling."""
    try:
        final = plain_final_path(os.path.realpath(path))
    except (OSError, ValueError):
        return None
    return final if os.path.isdir(final) else None


def _read_installed(root, relative, *, max_bytes=STANDALONE_BINARY_MAX_BYTES):
    """``relative`` (``/``-separated) below ``root``: no link on any component from the root down, read unfollowed."""
    parts = relative.split("/")
    if not all(parts) or ".." in parts or "." in parts:
        return None
    current = root
    for part in parts:
        current = os.path.join(current, part)
        if not _unfollowed_entry(current):
            return None
    return _read_unfollowed(current, max_bytes=max_bytes)


def venv_home(python) -> dict:
    """``home`` of the venv's ``pyvenv.cfg`` (next to the executable, else one directory up, as CPython looks for it),
    read by this script without following a link; exactly one ``home`` line (ops/sqlite_runtime.venv_home)."""
    executable = Path(str(python))
    for directory in (executable.parent, executable.parent.parent):
        config = directory / VENV_CONFIG
        if not os.path.lexists(config):
            continue
        data = _read_unfollowed(config, max_bytes=65536)
        try:
            text = data.decode("utf-8") if data is not None else None
        except UnicodeDecodeError:
            text = None
        homes = [] if text is None else [value.strip() for key, equal, value in
                                         (line.partition("=") for line in text.splitlines())
                                         if equal and key.strip().lower() == "home"]
        if len(homes) != 1 or not homes[0]:
            return {"config": str(config), "home": None, "problem": "unreadable, a link, or not exactly one home line"}
        return {"config": str(config), "home": homes[0], "problem": None}
    return {"config": None, "home": None, "problem": f"no {VENV_CONFIG} next to {executable} or one directory up"}


def standalone_installation(python, base_prefix, cell_id) -> dict:
    """Same rule as ``ops/sqlite_runtime.standalone_installation`` (B1), standard library only: the ``home`` of the
    venv's ``pyvenv.cfg`` must be (final paths) the ``base_prefix`` reported by the executed interpreter; below it every
    pinned binary, and the venv's own executable as the build's venv launcher, are hashed by THIS script; ``BUILD``
    is read there too. Codes: ``standalone_home_unattested``, ``standalone_home_mismatch``,
    ``standalone_binaries_unattested``, ``standalone_binaries_mismatch``. Declared limit: an interpreter
    deliberately modified to lie about its ``base_prefix`` is outside the threat model.

    4.3.0 W3 r2 (Codex W3 r2): this check only REFUSES EARLY, before anything is installed; it never admits. Its
    reads are path-based (no handle held on the root: a race can make it pass), so on a standalone-only cell the
    admission belongs to the PRODUCT's check (``PRODUCT_E1_SCRIPT``, run by the venv interpreter once the pinned wheel
    is installed and attested, before anything is activated), which holds the root by handle."""
    pinned = STANDALONE_BINARIES.get(cell_id)
    result = {"ok": False, "code": None, "cell_id": cell_id, "distribution": (pinned or {}).get("distribution"),
              "python": str(python), "config": None, "home": None, "base_prefix": base_prefix, "root": None,
              "build": None, "files": {}, "mismatches": [], "unreadable": []}
    if pinned is None:
        result["code"] = "standalone_not_named"
        return result
    home = venv_home(python)
    result.update(config=home["config"], home=home["home"])
    if home["home"] is None or not base_prefix:
        result.update(code="standalone_home_unattested", problem=home["problem"] or "no base_prefix reported")
        return result
    root, reported = _final_directory(home["home"]), _final_directory(base_prefix)
    if root is None or reported is None:
        result.update(code="standalone_home_unattested", problem="home or base_prefix is not a readable directory")
        return result
    if os.path.normcase(root) != os.path.normcase(reported):
        result.update(code="standalone_home_mismatch", root=root, base_prefix_final=reported,
                      problem=f"home {home['home']} is not the base_prefix {base_prefix} of the executed interpreter")
        return result
    result["root"] = root
    build = _read_installed(root, "BUILD", max_bytes=64)
    try:
        result["build"] = build.decode("utf-8").strip() or None if build is not None else None
    except UnicodeDecodeError:
        result["build"] = None
    entries = [(relative, _read_installed(root, relative), expected) for relative, expected in pinned["files"].items()]
    entries.append(("<venv launcher> " + str(python), _read_unfollowed(python), pinned["files"][pinned["launcher"]]))
    for name, data, expected in entries:
        found = None if data is None else hashlib.sha256(data).hexdigest()
        result["files"][name] = {"expected": expected, "found": found}
        if found is None:
            result["unreadable"].append(name)
        elif found != expected:
            result["mismatches"].append(name)
    result["code"] = ("standalone_binaries_mismatch" if result["mismatches"] else
                      "standalone_binaries_unattested" if result["unreadable"] else None)
    result["ok"] = result["code"] is None
    return result


# ---------------------------------------------------------------- proof state (local P9 manifest)

def proof_state(manifest_path, *, pin: dict, cell_id, profile) -> dict:
    """``PASS``/``FAIL`` only from a LOCAL manifest naming this very artifact, cell and lock."""
    result = {"state": NOT_TESTED, "reason": "manifest_not_provided", "means": None, "limit": UNSIGNED,
              "manifest": None, "source": "local file only; the preview never fetches a proof"}

    def said(reason, **facts):
        result.update(reason=reason, **facts)
        return result
    if not manifest_path:
        return result
    path = os.path.abspath(os.path.expanduser(str(manifest_path)))
    result["manifest"] = {"path": path, "sha256": None}
    try:
        if os.path.getsize(path) > P9_MAX_BYTES:
            return said("manifest_unreadable")
        data = Path(path).read_bytes()
        result["manifest"]["sha256"] = _sha256_bytes(data)
        document = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return said("manifest_unreadable")
    # Any JSON is accepted as INPUT; only the exact expected shape is read. A wrong type anywhere
    # is "malformed" and proves nothing: never an exception, never a guess.
    if not isinstance(document, dict) or isinstance(document.get("schema_version"), bool) \
            or document.get("schema_version") != 1 or document.get("kind") != P9_KIND:
        return said("manifest_unreadable")
    artifact, entries = document.get("artifact"), document.get("cells")
    artifact = artifact.get("sha256") if isinstance(artifact, dict) else None
    if not isinstance(artifact, str) or not isinstance(entries, list) \
            or not all(isinstance(entry, dict) and isinstance(entry.get("cell_id"), str)
                       and isinstance(entry.get("state"), str)
                       and isinstance(entry.get("lock_sha256", ""), str)
                       and isinstance(entry.get("means", ""), (str, type(None))) for entry in entries):
        return said("manifest_malformed")
    if not pin.get("ok"):
        return said("release_pin_unfilled")
    if artifact != pin["wheel"]["sha256"]:
        return said("artifact_mismatch")
    lock = (pin["cells"].get(cell_id) or {}).get(profile) if cell_id else None
    if not cell_id or lock is None:
        return said("cell_or_lock_absent_from_pin")
    wanted = lock_fingerprint(cell_id, profile, lock)
    named = [entry for entry in entries if entry["cell_id"] == cell_id]
    if not named:
        return said("cell_absent_from_manifest")
    exact = [entry for entry in named if entry.get("lock_sha256") == wanted]
    if not exact:
        return said("lock_mismatch")
    states = {entry.get("state") for entry in exact}
    if len(states) != 1 or not states <= {"PASS", "FAIL"}:
        return said("state_not_proven" if len(states) == 1 else "manifest_ambiguous")
    return said("manifest_matches_artifact_cell_and_lock", state=states.pop(), means=exact[0].get("means"))


# ---------------------------------------------------------------- plan (preview)

def _inventory(paths) -> list:
    """What the destinations look like (no content read): used before and after a preview."""
    seen = []
    for path in paths:
        try:
            status = os.lstat(path)
            names = sorted(os.listdir(path)) if os.path.isdir(path) else None
            seen.append([str(path), status.st_mode, status.st_size, status.st_mtime_ns, names])
        except OSError:
            seen.append([str(path), None, None, None, None])
    return seen


def requirements_text(pin: dict, cell_id: str, profile: str) -> str:
    """The hashed requirements handed to ``uv pip install --require-hashes``: wheel + whole lock."""
    lock, wheel = pin["cells"][cell_id][profile], pin["wheel"]
    lines = [f"# memory-os-ai {pin['version']} | cell {cell_id} | profile {profile} | lock "
             f"{lock_fingerprint(cell_id, profile, lock)}",
             f"{PACKAGE}[{EXTRAS[profile]}]=={pin['version']} --hash=sha256:{wheel['sha256']}"]
    hashes = {}
    for item in lock["artifacts"]:
        hashes.setdefault(canonical_name(item["name"]), []).append(item["sha256"])
    for line in sorted(lock["constraints"], key=str.lower):
        name = canonical_name(line.split("==", 1)[0])
        lines.append(line + "".join(f" --hash=sha256:{digest}" for digest in sorted(hashes[name])))
    return "\n".join(lines) + "\n"


def uv_commands(*, uv, venv, route, base_python, cell_id, requirements, wheelhouse) -> dict:
    """Every uv command of the application, as argument lists (no shell, ``~`` already expanded)."""
    python = os.path.join(venv, "Scripts", "python.exe") if WINDOWS else os.path.join(venv, "bin", "python")
    request = STANDALONE[cell_id]["request"] if route == "i" else base_python
    commands = {}
    if route == "i":
        # The ONLY step allowed to download an interpreter, and only with --acquire-cpython.
        # --no-bin: no executable is added to a directory on PATH; only the managed directory is written.
        commands["acquire_cpython"] = [uv, "python", "install", "--no-config", "--no-bin", request]
    commands["venv"] = [uv, "venv", "--no-config", "--no-project", "--offline", "--no-python-downloads",
                        *(["--managed-python"] if route == "i" else []), "--python", request, venv]
    # --link-mode copy: the durable venv shares no hard link with the cache of the work directory.
    install = [uv, "pip", "install", "--no-config", "--no-python-downloads", "--python", python,
               "--require-hashes", "--only-binary", ":all:", "--link-mode", "copy", "-r", requirements]
    if wheelhouse:
        install += ["--offline", "--no-index", "--find-links", wheelhouse]
    commands["install"] = install
    return commands


def quickstart_command(venv, profile, clients, *, apply=False, download_approved=True, expect_plan=None) -> list:
    argv = [os.path.join(venv, "Scripts", "python.exe") if WINDOWS else os.path.join(venv, "bin", "python"), "-I",
            "-B", "-m", MODULE + ".ops.cli", "quickstart", "--profile", profile]
    if clients:
        argv += ["--clients", clients]
    if not apply:
        return argv
    return argv + ["--apply"] + (["--download-approved"] if download_approved else []) + (
        ["--expect-plan", expect_plan] if expect_plan else [])


def build_plan(options, *, pin=None, run=subprocess.run, environ=None, host=None, clock=time.time) -> dict:
    """PREVIEW: reads only; the bootstrap writes nothing and opens no connection. Returns the report.

    Limits, stated in the report: writes are checked on the inventoried destinations only, and the
    absence of network use by the two child processes is not proven here (gate P3).
    """
    environ = os.environ if environ is None else environ
    pin = load_pin() if pin is None else pin
    host = detect_host(environ=environ) if host is None else host
    blockers, codes, notices = [], [], []

    def block(code, message):
        codes.append(code)
        blockers.append(message if message.startswith(code) else f"{code}: {message}")
    home = user_home(environ) if WINDOWS else environ.get("HOME") or os.path.expanduser("~")

    def expand(path):
        text = str(path)
        if text == "~" or text.startswith("~/"):
            text = home + text[1:]
        if WINDOWS and text.startswith("~\\"):
            text = home + text[1:]
        return os.path.abspath(text)
    venv = expand(options.venv or DEFAULT_VENV)
    # A PRIVATE work directory per run, created exclusively at --apply (never an existing one).
    work_dir = expand(options.work_dir) if options.work_dir else os.path.join(
        os.path.dirname(venv), time.strftime("bootstrap-%Y%m%dT%H%M%SZ", time.gmtime(clock())) + f"-{os.getpid()}")
    uv_cache = os.path.join(work_dir, "uv-cache")
    # The managed Python directory is named explicitly (uv's own default location), only for route (i).
    uv_python_dir = None
    if options.cpython:
        uv_python_dir = expand(environ.get("UV_PYTHON_INSTALL_DIR") or (os.path.join(  # W6: uv's own Windows default
            environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"), "uv", "python") if WINDOWS else
            os.path.join(environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share"), "uv", "python")))
    destinations = [venv, os.path.dirname(venv), work_dir, os.path.dirname(work_dir), uv_cache]
    if uv_python_dir:
        destinations += [uv_python_dir, os.path.dirname(uv_python_dir)]
    destinations = list(dict.fromkeys(destinations))
    before = _inventory(destinations)
    profile = options.profile
    if profile is None:
        block("profile_required", "choose --profile lexical or --profile semantic; no default is chosen; nothing written")

    uv = check_uv(options.uv, run=run, environ=environ)
    if not uv["ok"]:
        block(uv["code"], uv["message"])

    # ---- target interpreter and route
    minors = standalone_minors(host)
    offer = (" or use the standalone CPython named for this system: --cpython " + " | --cpython ".join(minors)
             + " (a download, launched only with --apply --acquire-cpython)") if minors else ""
    standalone = interpreter = None
    if options.cpython and options.python:
        block("python_choice_conflict", "--python (route a) and --cpython (route i) exclude each other; nothing written")
    if options.cpython:
        route = "i"
        match = re.fullmatch(r"([0-9]+)\.([0-9]+)", options.cpython)
        target = match_cell(host, (int(match[1]), int(match[2])) if match else (0, 0))
        standalone = STANDALONE.get(target["cell_id"])
        if standalone is None:
            block("standalone_not_named", f"no standalone CPython is named for {target['label']}"
                  + (f"; named here: --cpython {' | --cpython '.join(minors)}" if minors else
                     "; this system has no route (i)") + "; nothing written")
        base_python = None
        interpreter = {"route": "i", "state": "installed or reused through uv at --apply", "probed": None,
                       "python": standalone and standalone["python"], "sqlite": None,
                       "sqlite_declared": STANDALONE_SQLITE_DECLARED if standalone else None, "sqlite_ok": None,
                       "build": STANDALONE_BUILD if standalone else None,
                       "request": standalone and standalone["request"]}
    else:
        route = "a"
        base_python = expand(options.python) if options.python else os.path.abspath(sys.executable)
        probe = probe_python(base_python, run=run, environ=environ)
        interpreter = {"route": "a", "state": "existing interpreter, read back by executing it", **probe}
        version = tuple(int(part) for part in probe["python"].split(".")) if probe["ok"] else (0, 0)
        target = match_cell(host, version, probe["implementation"] or "cpython") if probe["ok"] else \
            {"cell_id": None, "label": "unknown", "retained": False, "refusal": None, "retained_cells": list(CELLS)}
        if is_ephemeral(base_python):
            block("python_ephemeral", f"{base_python} is a throwaway interpreter (uv cache, uvx, build environment); "
                  "a durable interpreter is required: --python /path/to/python" + offer + "; nothing written")
        elif not probe["ok"]:
            block("python_unprobed", f"{base_python} could not be executed to read back its version and its SQLite; "
                  "give a durable CPython with --python /path/to/python" + offer + "; nothing written")
        elif target["cell_id"] in STANDALONE_ONLY_CELLS:
            # E1: before the SQLite verdict: on this cell route (a) does not exist, whatever the library.
            block("standalone_required", f"cell {target['cell_id']} admits only the standalone CPython "
                  f"{STANDALONE[target['cell_id']]['python']} build {STANDALONE_BUILD} obtained through uv (route i); "
                  f"{base_python} (Python {probe['python']}, SQLite {probe['sqlite']}) is refused whatever its SQLite"
                  + offer + "; nothing written")
        elif not probe["sqlite_ok"]:
            block(probe["sqlite_code"], f"SQLite loaded by {base_python} is unfit (version {probe['sqlite']}, minimum "
                  f"{_dotted(MIN_SQLITE)}); no other journal mode and no implicit download. Route (a): give any "
                  "durable Python of a retained cell whose loaded SQLite meets the minimum (--python /path/to/python)"
                  + offer + "; nothing written")
    if (route == "i" and standalone is None) or (route == "a" and not interpreter["ok"]):
        pass  # already refused above: the cell cannot be named
    elif not target["retained"]:
        block("cell_not_retained", f"{target['refusal']}; retained cells: {', '.join(CELLS)}; give a Python of a "
              "retained cell with --python /path/to/python" + offer + "; other platforms remain manual; "
              "nothing written")
    cell_id = target["cell_id"]

    # ---- pin, lock, proof
    lock = None
    if not pin["ok"]:
        block(pin["code"], pin["message"])
    elif cell_id and profile:
        if profile == "semantic" and cell_id not in SEMANTIC_CELLS:
            block("profile_not_qualified_on_cell", f"the semantic profile is available only on "
                  f"{', '.join(SEMANTIC_CELLS)}; cell {cell_id} accepts --profile lexical only; nothing written")
        else:
            lock = (pin["cells"].get(cell_id) or {}).get(profile)
            if lock is None:
                block("cell_lock_missing", f"this release pins no lock for cell {cell_id} (profile {profile}); it "
                      "cannot be installed on this cell; nothing written")
    lock_report = None if lock is None else {
        "cell_id": cell_id, "profile": profile, "sha256": lock_fingerprint(cell_id, profile, lock),
        "constraints": len(lock["constraints"]), "artifacts": len(lock["artifacts"]),
        "bytes": sum(item["size"] for item in lock["artifacts"])}
    proof = proof_state(options.p9_manifest, pin=pin, cell_id=cell_id, profile=profile)

    # ---- destinations
    if os.path.lexists(venv):
        block("venv_exists", f"{venv} already exists; it is never cleared or reused: choose another --venv or remove "
              "it yourself; nothing written")
    if os.path.lexists(work_dir):
        block("work_dir_exists", f"{work_dir} already exists; the work directory is created by the bootstrap itself "
              "and never reused: choose another --work-dir; nothing written")
    for destination in dict.fromkeys([venv, work_dir, *([uv_python_dir] if uv_python_dir else [])]):
        problem = path_problem(os.path.dirname(destination), home) or (
            path_problem(destination, home) if destination == uv_python_dir else None)
        if problem:
            block("destination_unsafe", f"{problem}: a destination or one of its parents is a link, so a write "
                  f"could be redirected ({destination}); give real directories; nothing written")
    if is_ephemeral(venv):
        block("venv_ephemeral", f"{venv} is inside a cache or throwaway location; a durable venv is required")
    wheelhouse = expand(options.wheelhouse) if options.wheelhouse else None
    wheel_local = None
    if wheelhouse and pin["ok"]:
        candidate = os.path.join(wheelhouse, pin["wheel"]["filename"])
        if not os.path.isfile(candidate):
            block("wheel_missing", f"{candidate} is absent from the wheelhouse; nothing written")
        else:
            wheel_local = {"path": candidate, "sha256": sha256_file(candidate)}
            if wheel_local["sha256"] != pin["wheel"]["sha256"]:
                block("wheel_mismatch", f"{candidate} has SHA-256 {wheel_local['sha256']}, the bootstrap pins "
                      f"{pin['wheel']['sha256']}; nothing written")

    # ---- acquisitions: everything named, nothing implicit
    acquisitions = [{"object": "bootstrap (this script)", "source": "this script (its own SHA-256 is reported)",
                     "version": f"format {BOOTSTRAP_FORMAT}", "size": _own("size"), "destination": _own("path"),
                     "sha256": _own("sha256"), "when": "already acquired"}]
    acquisitions.append({"object": "uv", "source": "given by --uv (astral-sh/uv release or equivalent); never "
                         "downloaded by the bootstrap", "version": uv["version"], "size": uv["size"],
                         "destination": uv["path"], "sha256": uv["sha256"], "when": "already acquired"})
    if proof["manifest"]:
        acquisitions.append({"object": "P9 manifest",
                             "source": "a local file given with --p9-manifest (not fetched, not signed)",
                             "version": None, "size": None, "destination": proof["manifest"]["path"],
                             "sha256": proof["manifest"]["sha256"], "when": "already acquired"})
    if route == "i" and standalone:
        acquisitions.append({"object": "CPython " + standalone["python"], "source": STANDALONE_SOURCE,
                             "version": standalone["python"] + "+" + STANDALONE_BUILD,
                             "size": int(standalone["megabytes"] * 1_000_000),
                             "destination": uv_python_dir, "sha256": None,
                             "when": "--apply --acquire-cpython (skipped by uv when already installed)"})
    if pin["ok"]:
        wheel = pin["wheel"]
        origin = f"wheelhouse {wheelhouse} (offline)" if wheelhouse else "pypi.org / files.pythonhosted.org"
        acquisitions.append({"object": "wheel " + wheel["filename"], "source": wheel.get("source") or origin,
                             "version": pin["version"], "size": wheel["size"], "destination": venv,
                             "sha256": wheel["sha256"], "when": "--apply"})
        for item in sorted(lock["artifacts"], key=lambda entry: entry["filename"]) if lock else []:
            acquisitions.append({"object": "wheel " + item["filename"], "source": origin if wheelhouse else item["url"],
                                 "version": item["version"], "size": item["size"], "destination": venv,
                                 "sha256": item["sha256"], "when": "--apply"})
    acquisitions.append({"object": "uv cache", "source": "written by uv pip install (copies of the wheels above); "
                         "kept, never reused by another run", "version": None, "size": None, "destination": uv_cache,
                         "sha256": None, "when": "--apply (no additional download)"})
    # 4.1.3 (D3): the cl100k_base table ships inside the pinned wheel; it is no acquisition any more.
    if profile == "semantic":
        acquisitions.append({"object": "semantic model", "source": "named, with its size, by the quickstart preview "
                             "run from the venv", "version": None, "size": None,
                             "destination": "resource directory named by quickstart", "sha256": None,
                             "when": "later, quickstart (never the bootstrap)"})

    requirements = os.path.join(work_dir, f"requirements-{cell_id}-{profile}.txt")
    commands = {}
    if uv["path"] and cell_id and profile and (route == "a" or standalone):
        commands = uv_commands(uv=uv["path"], venv=venv, route=route, base_python=base_python, cell_id=cell_id,
                               requirements=requirements, wheelhouse=wheelhouse)
        commands["quickstart_preview"] = quickstart_command(venv, profile, options.clients)
    if route == "i" and standalone:
        notices.append("route (i): the standalone CPython is installed only with --apply --acquire-cpython; without "
                       "that option the venv is created only if uv already manages " + standalone["request"])
        notices.append(f"SQLite {STANDALONE_SQLITE_DECLARED} is DECLARED by the build, not attested: it is read back "
                       "from the venv before anything is installed")
    # W6: the client tables name Windows "win32" (sys.platform, as ops/clients.py), the host "windows".
    client_env_overrides = detect_client_env_overrides(environ, options.clients,
                                                       os_kind="win32" if WINDOWS else host["os"])
    for override in client_env_overrides:
        if override["selected"]:
            block("client_env_override", override["message"])
        else:
            notices.append(f"client_env_override (non-selected client {override['client']}): {override['message']}")

    after = _inventory(destinations)
    writes = PREVIEW_WRITES
    if before != after:
        changed = ", ".join(a[0] for a, b in zip(after, before) if a != b)
        block("preview_destination_changed", "an inventoried destination changed during the preview ("
              + changed + "); the preview is not valid")
        writes = "CHANGE DETECTED on inventoried destinations during the preview: " + changed
    return {
        "schema_version": 1, "tool": "memory-os-bootstrap", "bootstrap": {"format": BOOTSTRAP_FORMAT,
                                                                           "sha256": _own("sha256"), "path": _own("path")},
        "stage": "preview", "ok": not blockers, "writes": writes, "network": PREVIEW_NETWORK,
        "blockers": blockers, "blocker_codes": codes, "notices": notices,
        "client_env_overrides": client_env_overrides,
        "system": {"os": host["os"], "arch": host["arch"], "machine": host["machine"],
                   "distribution": host["distribution"], "wsl": host["wsl"]},
        "service_manager": host["service_manager"], "uv": uv, "route": route, "interpreter": interpreter,
        "cell": {**target, "proof": proof}, "profile": profile,
        "release": {"state": pin["state"], "version": pin["version"], "wheel": pin["wheel"]},
        "lock": lock_report, "wheel_local": wheel_local,
        "sqlite_attestation": _attestation(interpreter, venv_probe=None),
        "venv": venv, "work_dir": work_dir, "uv_cache": uv_cache, "uv_python_dir": uv_python_dir,
        "requirements": requirements, "acquisitions": acquisitions,
        # What --apply may fetch from the network: nothing for the wheels when a wheelhouse is given.
        "download_bytes": sum(item["size"] or 0 for item in acquisitions if item["when"].startswith("--apply")
                              and not (wheelhouse and item["object"].startswith("wheel "))),
        "commands": {name: windows_command(argv) if WINDOWS else quote(argv) for name, argv in commands.items()},
        "_argv": commands,
        "no_write_check": {"scope": destinations, "identical": before == after,
                           "limit": "only these destinations are compared before and after (type, size, date, "
                                    "listing); a write elsewhere is not detected here: the proof is the inventory "
                                    "of HOME and the confinement of gate P3 (lot L6)"},
        "next": ((windows_command if WINDOWS else quote)([sys.executable, _own("path") or "memory_os_bootstrap.py",
                                                         *options.replay, "--apply"])
                 if not blockers else None),
    }


def _attestation(interpreter, *, venv_probe) -> dict:
    """Both SQLite read-back values (venv, server), in EVERY report, failures included."""
    base = interpreter or {}
    if venv_probe is not None:
        venv = {"state": "attested" if venv_probe["sqlite_ok"] else "refused", "version": venv_probe["sqlite"],
                "ok": venv_probe["sqlite_ok"], "code": venv_probe["sqlite_code"], "python": venv_probe["python"],
                "read_by": "venv interpreter"}
    else:
        venv = {"state": "not_created", "version": None, "ok": None, "code": None, "python": None, "read_by": None}
    return {"minimum": _dotted(MIN_SQLITE), "journal_modes": "WAL only (no DELETE fallback)", "venv": venv,
            "base_interpreter": {"version": base.get("sqlite"), "ok": base.get("sqlite_ok"),
                                 "declared": base.get("sqlite_declared"), "python": base.get("python"),
                                 "read_by": "base interpreter" if base.get("probed") else None},
            "server": {"version": None, "ok": None, "state": "not_running", "code": None}}


_OWN = {}


def _own(key):
    """Path, size and SHA-256 of this very script (read once, never written)."""
    if not _OWN:
        try:
            path = os.path.abspath(__file__)
            _OWN.update(path=path, size=os.path.getsize(path), sha256=sha256_file(path))
        except (OSError, NameError):
            _OWN.update(path=None, size=None, sha256=None)
    return _OWN[key]


# ---------------------------------------------------------------- application (named option)

def apply_plan(plan: dict, options, *, pin=None, run=subprocess.run, environ=None, clock=time.time) -> dict:
    """APPLY: drive uv, read back the venv, check the installed artifact, preview quickstart from it."""
    environ = os.environ if environ is None else environ
    pin = load_pin() if pin is None else pin
    report = {key: value for key, value in plan.items() if key not in ("next", "no_write_check")}
    report.update(stage="apply", ok=False, code=None, error=None, steps=[], writes=[],
                  network="used by uv only (index or wheelhouse); not confined here",
                  venv_kept=None, installed=None, quickstart=None)
    if not plan["ok"]:
        report.update(code="preflight_refused", error="preflight refused: " + "; ".join(plan["blockers"]),
                      writes="none by the bootstrap (refused before any write)",
                      network="none opened by the bootstrap (refused before any uv command)")
        return report
    selected_overrides = [item for item in detect_client_env_overrides(environ, options.clients,
                                                                        os_kind="win32" if WINDOWS else
                                                                        plan["system"]["os"])
                          if item["selected"]]
    if selected_overrides:
        report.update(code="client_env_override",
                      error="client_env_override: " + "; ".join(item["message"] for item in selected_overrides),
                      writes="none by the bootstrap (refused before any write)",
                      network="none opened by the bootstrap (refused before any uv command)")
        return report
    argv, venv, work_dir, route = plan["_argv"], plan["venv"], plan["work_dir"], plan["route"]
    home = user_home(environ) if WINDOWS else environ.get("HOME") or os.path.expanduser("~")
    cache_dir, python_dir = plan["uv_cache"], plan["uv_python_dir"]
    child_env = child_environment(environ)
    python = os.path.join(venv, "Scripts", "python.exe") if WINDOWS else os.path.join(venv, "bin", "python")
    cell_id, profile = plan["cell"]["cell_id"], plan["profile"]

    class Refused(Exception):
        def __init__(self, code, message):
            super().__init__(message)
            self.code = code

    def step(name, command, *, env, timeout=UV_TIMEOUT):
        started = clock()
        code, out = _run(run, command, env=env, timeout=timeout)
        report["steps"].append({"step": name, "command": quote(command), "returncode": code,
                                "elapsed_s": round(clock() - started, 3)})
        return code, out
    def safe(path, *, parents_only=False):
        problem = path_problem(os.path.dirname(path) if parents_only else path, home)
        if problem:
            raise Refused("destination_unsafe", f"{problem}; nothing is written through a link ({path})")
    created = False
    try:
        # The private work directory: parents made if needed, the directory itself created
        # EXCLUSIVELY (an existing one is refused), then checked: ours, a real directory, 0700.
        if WINDOWS:  # W7-FIX r1 (Codex D3): the anchor rule of install.ps1, before anything is created
            problem = windows_anchor_problem(os.path.dirname(work_dir))
            if problem:
                raise Refused("work_dir_unanchored", windows_unanchored(problem, work_dir, "nothing written"))
        safe(work_dir, parents_only=True)
        os.makedirs(os.path.dirname(work_dir), mode=0o700, exist_ok=True)
        safe(work_dir, parents_only=True)
        if WINDOWS:  # the folders os.makedirs made, judged again as they are, before the work directory
            problem = windows_anchor_problem(os.path.dirname(work_dir))
            if problem:
                raise Refused("work_dir_unanchored", windows_unanchored(problem, work_dir, "the work directory was "
                                                                        "not created; folders made on its way, if any, "
                                                                        "are left empty"))
        try:
            if WINDOWS:  # W7-FIX: the private DACL of _winfs given in the creating call, wherever --work-dir is
                windows_mkdir_private(work_dir)
            else:
                os.mkdir(work_dir, 0o700)
        except FileExistsError:
            raise Refused("work_dir_exists", f"{work_dir} appeared since the preflight; it is never reused or "
                          "overwritten; nothing written") from None
        created = True
        status = os.lstat(work_dir)
        if WINDOWS:
            # W6: no uid nor mode bits on Windows; a real directory (no reparse point) created by this very call.
            # W7-FIX: its DACL is read back and must be the private one of this user (owner, protected, one entry),
            # even outside %USERPROFILE%; the files write_new puts there get the private file DACL.
            if not stat.S_ISDIR(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
                raise Refused("destination_unsafe", f"{work_dir} is not a real directory (reparse point or other)")
            problem = windows_private_directory_problem(work_dir)
            if problem:
                raise Refused("destination_unsafe", f"{work_dir} is not a private directory of this user ({problem})")
        elif os.path.islink(work_dir) or not os.path.isdir(work_dir) or status.st_uid != os.getuid() \
                or status.st_mode & 0o077:
            raise Refused("destination_unsafe", f"{work_dir} is not a private directory of this user")
        report["writes"].append(work_dir)
        requirements = plan["requirements"]
        write_new(requirements, requirements_text(pin, cell_id, profile))
        report["writes"].append(requirements)
        os.mkdir(cache_dir, 0o700)
        report["writes"].append(cache_dir)
        uv_env = dict(cache_dir=cache_dir, python_dir=python_dir)
        if route == "i":
            safe(python_dir)
        if route == "i" and options.acquire_cpython:
            # The one consented interpreter download: explicit request, explicit option.
            code, _ = step("acquire_cpython", argv["acquire_cpython"],
                           env=uv_environment(environ, python_downloads="manual", **uv_env))
            if code != 0:
                raise Refused("cpython_acquisition_failed", f"uv could not install {STANDALONE[cell_id]['request']} "
                              "(see the uv output by running the command yourself); nothing else was attempted")
            report["writes"].append(python_dir)
        # Checked again HERE, not only at the preflight: an existing venv is never handed to uv.
        safe(venv, parents_only=True)
        if os.path.lexists(venv):
            raise Refused("venv_exists", f"{venv} exists (it appeared since the preflight); it is never cleared or "
                          "reused; uv venv was not run")
        code, _ = step("venv", argv["venv"], env=uv_environment(environ, offline=True, **uv_env))
        report["venv_kept"] = os.path.lexists(venv)
        if code != 0:
            hint = ("; the standalone CPython is not installed: re-run with --apply --acquire-cpython (a download of "
                    f"about {STANDALONE[cell_id]['megabytes']} MB)") if route == "i" and not options.acquire_cpython else ""
            raise Refused("venv_creation_failed", f"uv could not create {venv} without downloading an interpreter" + hint)
        report["writes"].append(venv)
        # Reservation (c): the TARGET interpreter is executed and speaks for itself, before any install.
        probe = probe_python(python, run=run, environ=environ)
        report["venv_interpreter"] = probe
        report["sqlite_attestation"] = _attestation(plan["interpreter"], venv_probe=probe) if probe["ok"] else \
            {**report["sqlite_attestation"], "venv": {"state": "unattested", "version": None, "ok": False,
                                                      "code": "sqlite_runtime_unattested", "python": None,
                                                      "read_by": None}}
        if not probe["ok"]:
            raise Refused("python_unprobed", f"{python} could not be executed to read back its SQLite; nothing installed")
        seen = match_cell(detect_host(environ=environ) if options.host is None else options.host,
                          tuple(int(part) for part in probe["python"].split(".")), probe["implementation"])
        if seen["cell_id"] != cell_id:
            raise Refused("venv_cell_mismatch", f"the venv interpreter is {seen['label']}, the plan was for {cell_id}; "
                          "nothing installed")
        if not probe["sqlite_ok"]:
            raise Refused(probe["sqlite_code"], f"SQLite read back by the venv interpreter is unfit (version "
                          f"{probe['sqlite']}, minimum {_dotted(MIN_SQLITE)}); the cell stays {NOT_TESTED}; nothing "
                          "installed and no other acquisition is attempted")
        if route == "i":
            expected = STANDALONE[cell_id]
            pinned_version = ((pin["cells"][cell_id][profile].get("interpreter") or {}).get("sys_version"))
            build_state = ("unattested" if not probe["build"] else
                           "attested" if probe["build"] == STANDALONE_BUILD else "mismatch")
            if pinned_version is not None:
                build_state = "attested" if probe["sys_version"] == pinned_version and build_state != "mismatch" \
                    else "mismatch"
            # E1 (4.3.0 W3 r1, B1), same rule as ops/sqlite_runtime.standalone_check: on a cell whose binaries are
            # pinned, BUILD is read by THIS script under the venv's home (= the reported base_prefix) and the
            # installation must be the named build byte for byte; a pinned sys.version never settles it there.
            # W3 r2: on a standalone-only cell this check only REFUSES EARLY; the admission is the product's check
            # (PRODUCT_E1_SCRIPT) once the pinned wheel is installed, below, before anything is activated.
            installation = None
            if cell_id in STANDALONE_BINARIES:
                installation = standalone_installation(python, probe["base_prefix"], cell_id)
                build_state = ("unattested" if not installation["build"] else
                               "attested" if installation["build"] == STANDALONE_BUILD else "mismatch")
                if pinned_version is not None and probe["sys_version"] != pinned_version:
                    build_state = "mismatch"            # a pinned sys.version may still refuse, never prove
            proven = build_state == "attested" and (installation is None or installation["ok"])
            report["standalone"] = {"python": probe["python"], "expected_python": expected["python"],
                                    "standalone": probe["standalone"], "build": probe["build"],
                                    "expected_build": STANDALONE_BUILD, "build_state": build_state,
                                    "installation": installation,
                                    "rule": "the build must be PROVEN: by the BUILD file uv writes in a managed "
                                            "installation, or by the exact sys.version pinned in the release; "
                                            "an exact Python version alone does not identify a build; where its "
                                            "binaries are pinned, only the installation itself, byte for byte, "
                                            "with its BUILD file"}
            # Windows (4.3.0, W3 r1): no PYTHON_BUILD_STANDALONE in a Windows sysconfig; the installation identical to
            # the named build is the standalone fact there (ops/sqlite_runtime.standalone_check).
            standalone_fact = probe["standalone"] or (installation is not None and installation["ok"])
            if probe["python"] == expected["python"] and installation is not None and installation["code"]:
                named = ", ".join(installation["mismatches"] + installation["unreadable"]) or installation.get("problem")
                raise Refused(installation["code"], f"the venv interpreter is not the named standalone CPython "
                              f"{expected['python']} build {STANDALONE_BUILD} ({installation['distribution']}): "
                              f"{installation['code']} ({named}); nothing installed")
            if probe["python"] != expected["python"] or not standalone_fact or build_state == "mismatch":
                raise Refused("standalone_mismatch", f"the venv interpreter is not the named standalone CPython "
                              f"{expected['python']} build {STANDALONE_BUILD} (found {probe['python']}, build "
                              f"{probe['build']}); nothing installed")
            if not proven:
                raise Refused("standalone_build_unattested", f"the build {STANDALONE_BUILD} of the venv interpreter "
                              "is not proven (no BUILD file in the managed installation and no sys.version pinned "
                              f"by the release); the cell stays {NOT_TESTED}; nothing installed")
        elif probe["python"] != plan["interpreter"]["python"]:
            raise Refused("venv_python_mismatch", "the venv interpreter is not the probed base interpreter; nothing installed")
        code, _ = step("install", argv["install"],
                       env=uv_environment(environ, offline=bool(options.wheelhouse), **uv_env))
        if code != 0:
            raise Refused("install_failed", "uv pip install refused the hashed, binary-only requirements "
                          f"({requirements}); the venv is kept as it is for inspection")
        # The installed artifact against the pinned digest (the same value the P9 manifest must carry).
        # Declared limit: this check needs ``site`` (importlib.metadata over site-packages), so the
        # .pth files of the hashed, just-installed distributions are processed; nothing else is.
        code, out = _run(run, [python, "-I", "-B", "-c", INSTALLED_SCRIPT, PACKAGE, MODULE, ",".join(INSTALLER_FILES)],
                         env=child_env, timeout=PROBE_TIMEOUT * 4)
        try:
            installed = json.loads(out.strip().splitlines()[-1]) if code == 0 else {}
        except (ValueError, IndexError):
            installed = {}
        wheel = pin["wheel"]
        inside = bool(installed.get("origin")) and os.path.realpath(installed["origin"]).startswith(
            os.path.realpath(venv) + os.sep)
        report["installed"] = {"version": installed.get("version"), "content_sha256": installed.get("content_sha256"),
                               "expected_content_sha256": wheel["content_sha256"], "wheel_sha256": wheel["sha256"],
                               "files": installed.get("files"), "module_origin": installed.get("origin"),
                               "inside_venv": inside,
                               "ok": installed.get("version") == pin["version"] and inside
                               and installed.get("content_sha256") == wheel["content_sha256"]}
        if not report["installed"]["ok"]:
            raise Refused("artifact_mismatch", "the installed memory-os-ai is not the pinned artifact (version, "
                          "location or content digest differ); quickstart is not run")
        if route == "i" and cell_id in STANDALONE_ONLY_CELLS:
            # E1 (4.3.0 W3 r2): the ONE admission on this cell is the product's own check, run by the venv
            # interpreter now that the pinned wheel is installed and attested, before anything is activated (no
            # quickstart, no token, service or client). A refusal leaves only what is listed in the message.
            code, out = _run(run, [python, "-I", "-B", "-c", PRODUCT_E1_SCRIPT, cell_id], env=child_env,
                             timeout=PROBE_TIMEOUT * 4)
            try:
                verdict = json.loads(out.strip().splitlines()[-1]) if code == 0 else None
            except (ValueError, IndexError, AttributeError):
                verdict = None
            report["standalone"]["product_check"] = verdict
            if not isinstance(verdict, dict) or verdict.get("ok") is not True:
                product_code = (verdict if isinstance(verdict, dict) else {}).get("code") or "standalone_unattested"
                detail = verdict if isinstance(verdict, dict) else {}
                raise Refused(product_code, f"the product's E1 check, run by the venv interpreter, does not admit it "
                              f"({product_code}; mismatches {detail.get('mismatches')}, unreadable "
                              f"{detail.get('unreadable')}); nothing activated: no quickstart, token, service or client "
                              f"entry; on disk remain the venv {venv} with the pinned packages installed, the private "
                              f"work directory {work_dir} and the uv-managed CPython of {python_dir}")
        # Allow-listed environment: no MEMORY_V4_* (nor any other product variable) reaches the child.
        code, out = step("quickstart_preview", argv["quickstart_preview"], env=quickstart_environment(environ),
                         timeout=QUICKSTART_TIMEOUT)
        try:
            preview = json.loads(out)
        except ValueError:
            preview = None
        if not isinstance(preview, dict):
            raise Refused("quickstart_unreadable", "quickstart (preview) run from the venv gave no readable report")
        report["_quickstart_plan"] = preview  # the whole preview, compared by --interactive (never saved)
        report["quickstart"] = {"returncode": code, "ok": preview.get("ok"), "stage": preview.get("stage"),
                                "writes": preview.get("writes"), "blockers": preview.get("blockers", []),
                                "blocker_codes": preview.get("blocker_codes", []),
                                "sqlite_attestation": preview.get("sqlite_attestation"),
                                "cell_id": (preview.get("cell") or {}).get("cell_id"),
                                "downloads_required_bytes": preview.get("downloads_required_bytes")}
        if preview.get("ok") is not True:
            raise Refused("quickstart_blocked", "the venv is installed and attested, but the quickstart preview "
                          "reports blockers: " + "; ".join(str(item) for item in preview.get("blockers", [])))
        if code != 0:
            raise Refused("quickstart_returncode", f"the quickstart preview says ok but its process returned {code}; "
                          "it is not trusted")
        report.update(ok=True, stage="complete",
                      next=(windows_command if WINDOWS else quote)(quickstart_command(venv, profile, options.clients,
                                                                                     apply=True)))
    except Refused as refusal:
        report.update(code=refusal.code, error=f"{refusal.code}: {refusal}")
    except OSError as exc:
        report.update(code="bootstrap_write_failed", error="bootstrap_write_failed: " + type(exc).__name__)
    if report["venv_kept"] is None:
        report["venv_kept"] = os.path.lexists(venv)
    report["report_path"] = None
    if created:  # kept in OUR private directory only, failures included; nothing is ever removed
        try:
            target = os.path.join(work_dir, "report.json")
            report["report_path"] = target
            write_new(target, json.dumps(_public(report), indent=1, ensure_ascii=False))
        except OSError:
            report["report_path"] = None
    return report


def _public(report: dict) -> dict:
    return {key: value for key, value in report.items() if not key.startswith("_")}


# ---------------------------------------------------------------- one-command install (--interactive)

def _under(path: PurePosixPath, base: PurePosixPath) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True


def client_path(key: str, home, *, os_kind, environ) -> tuple:
    """``(path, None, None)`` or ``(None, code, message)``: ``ops/clients.Client.config_path``, rule for rule.

    Order and texts are those of the product: unsupported on the OS, then a relocating variable (present, even
    empty), then, for Zed on Linux only, ``XDG_CONFIG_HOME`` (absolute, under HOME, no ``..``, no symbolic link).
    Nothing is created; a refused client is never given a guessed path.
    """
    record, os_kind = CLIENT_TABLE[key], normalize_os(os_kind)
    name = record["name"]
    if os_kind == "darwin":
        relative = record["darwin"]
    elif os_kind == "linux":
        relative = record["linux"]
        if relative is None:
            return None, "client_unsupported_on_os", LINUX_UNSUPPORTED_REASONS.get(
                key, f"{name} ({key}) is not supported on Linux in 4.3.0; no path guessed, nothing written")
    elif os_kind == "win32":
        return windows_client_path(key, home, environ=environ)
    else:
        return None, "client_unsupported_on_os", (f"{name} ({key}) has no established user-level config path on "
                                                  f"platform {os_kind!r}; no path guessed, nothing written")
    for var in client_override_env(os_kind).get(key, ()):
        if var in environ:
            return None, "client_env_override", (
                f"{name} ({key}) config location is overridden by {var}; automatic configuration is refused without "
                f"guessing a path (unset {var} or configure {name} manually)")
    xdg = environ.get("XDG_CONFIG_HOME") if os_kind == "linux" and record.get("xdg") else None
    if xdg:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in xdg):
            return None, "client_xdg_invalid", (f"{name} ({key}): XDG_CONFIG_HOME contains control characters; "
                                                "refusing to guess or write")
        if not os.path.isabs(xdg):
            return None, "client_xdg_invalid", (
                f"{name} ({key}): XDG_CONFIG_HOME must be an absolute path under HOME (relative XDG_CONFIG_HOME is "
                "refused); unset XDG_CONFIG_HOME or set an absolute path under HOME")
        if ".." in PurePosixPath(xdg).parts:
            return None, "client_xdg_outside_home", (f"{name} ({key}): XDG_CONFIG_HOME contains parent traversal "
                                                     "('..'); refusing to write outside HOME")
        norm_home = PurePosixPath(os.path.normpath(os.path.abspath(str(home))))
        norm_xdg = PurePosixPath(os.path.normpath(xdg))
        if not _under(norm_xdg, norm_home):
            return None, "client_xdg_outside_home", (
                f"{name} ({key}): XDG_CONFIG_HOME is outside the selected HOME (XDG_CONFIG_HOME outside HOME is not "
                "supported, consistent with _safe_path and L4 systemd unit rules); move XDG_CONFIG_HOME under HOME "
                "or configure Zed manually")
        cursor = norm_home
        for part in norm_xdg.relative_to(norm_home).parts:
            cursor = cursor / part
            if os.path.islink(str(cursor)):
                return None, "client_xdg_outside_home", (f"{name} ({key}): XDG_CONFIG_HOME traverses a symbolic "
                                                         "link under HOME; refusing to write")
        return str(norm_xdg / record["xdg"]), None, None
    return str(PurePosixPath(str(home)) / relative), None, None


class _WindowsRefusal(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# ---- W5 r3 (rule 4, Codex W5 r2): the Windows folder and MSIX decisions, SHARED WORD FOR WORD between
# ``memory_os_v4/ops/clients.py`` and ``scripts/memory_os_bootstrap.py`` (a structural test compares their AST).
# Each object is observed ONCE (``install_observation_kind``); the decision (``desktop_install_kind``) is pure and
# reads only those observations; any error or ambiguous result is "unknown", never "classic".
def install_observation_kind(path) -> str:
    """ONE ``lstat`` of ``path``, normalized: ``directory``, ``absent`` (``FileNotFoundError`` only), ``reparse`` (a
    symbolic link, or on Windows any reparse point, junctions included), ``other``, or ``error`` (any other failure)."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "absent"
    except (OSError, ValueError):
        return "error"
    attributes = getattr(info, "st_file_attributes", 0)      # absent off Windows; always an int from a real lstat
    if not isinstance(attributes, int):
        return "error"
    if stat.S_ISLNK(info.st_mode) or attributes & 0x400:
        return "reparse"
    return "directory" if stat.S_ISDIR(info.st_mode) else "other"


def windows_folder_decision(variable, home, environ, *, who, invalid="client_folder_invalid",
                            outside="client_folder_outside_home", observe=True) -> tuple:
    """``(folder, base, parts, None, None)`` or ``(None, None, None, code, message)`` for the documented folder
    ``%variable%`` (APPDATA, LOCALAPPDATA): read from the environment, never guessed; set, absolute, without control
    characters nor ``..``, under the selected HOME (compared case-insensitively). With ``observe``, each component
    from HOME to it is observed once: absent stops the walk (created later); a link or junction refuses
    (``outside``); anything else that is not a directory, or an observation that fails, refuses (``invalid``)."""
    value = environ.get(variable)
    if not value:
        return None, None, None, invalid, f"{who}: %{variable}% is not set; no path guessed, nothing written"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None, None, None, invalid, f"{who}: %{variable}% contains control characters; refusing to guess or write"
    if not os.path.isabs(value):
        return None, None, None, invalid, (f"{who}: %{variable}% must be an absolute path under the user profile; "
                                           "refusing to guess or write")
    if ".." in value.replace("/", "\\").split("\\"):
        return None, None, None, outside, (f"{who}: %{variable}% contains parent traversal ('..'); refusing to write "
                                           "outside HOME")
    folder = os.path.normpath(value)
    base = os.path.normpath(os.path.abspath(str(home)))
    folder_key, base_key = Path(os.path.normcase(folder)).parts, Path(os.path.normcase(base)).parts
    if folder_key[:len(base_key)] != base_key:
        return None, None, None, outside, (f"{who}: %{variable}% is outside the selected HOME (the user profile); no "
                                           "path guessed, nothing written")
    parts = list(Path(folder).parts[len(base_key):])
    cursor = base
    for part in parts if observe else ():
        cursor = os.path.join(cursor, part)
        kind = install_observation_kind(cursor)
        if kind == "absent":
            break
        if kind == "reparse":
            return None, None, None, outside, (f"{who}: %{variable}% traverses a link or a junction under HOME; "
                                               "refusing to write")
        if kind != "directory":
            return None, None, None, invalid, (f"{who}: %{variable}% has a component under HOME that is not an "
                                               f"observable directory ({part}: {kind}); refusing to write")
    return folder, base, parts, None, None


def desktop_observations(base, parts) -> tuple:
    """``(steps, listing)``: one observation of each component from HOME (excluded) to ``Packages`` (included), in
    order, stopping at the first that is not a directory; then, only when all were directories, ONE listing of
    ``Packages`` (its entry names, sorted) or ``"error"``. Nothing is observed twice; nothing in it is opened."""
    steps, cursor = [], base
    for part in [*parts, "Packages"]:
        cursor = os.path.join(cursor, part)
        kind = install_observation_kind(cursor)
        steps.append((part, kind))
        if kind != "directory":
            return steps, None
    try:
        with os.scandir(cursor) as entries:
            return steps, sorted(entry.name for entry in entries)
    except (OSError, ValueError):
        return steps, "error"


def desktop_install_kind(steps, listing) -> tuple:
    """PURE decision on the observations of ``desktop_observations``: ``("classic", detail)``, ``("msix",
    package)`` or ``("unknown", detail)``. Classic only when (a) the walk stopped on an ``absent`` component, the
    last step, with no listing, or (b) every component was a directory, the last one ``Packages``, and its listing
    holds no ``Claude_*`` name. A link, a junction, a non-directory, a failed observation, a failed or missing
    listing, any inconsistent sequence: unknown."""
    for index, (name, kind) in enumerate(steps):
        if kind == "directory":
            continue
        if kind == "absent":
            if index == len(steps) - 1 and listing is None:
                return "classic", f"{name} does not exist"
            return "unknown", "inconsistent observations"
        if kind == "reparse":
            return "unknown", f"{name} is a link or a junction"
        if kind == "other":
            return "unknown", f"{name} is not a directory"
        return "unknown", f"{name} cannot be observed"
    if not steps or steps[-1][0] != "Packages" or not isinstance(listing, list):
        return "unknown", "Packages cannot be listed"
    found = sorted(name for name in listing if isinstance(name, str)
                   and name.casefold().startswith(CLAUDE_DESKTOP_PACKAGE_PREFIX))
    if found:
        return "msix", found[0]
    return "classic", "no Claude_* package"


def desktop_decision(home, environ, *, who) -> tuple | None:
    """None when Claude Desktop is a classic install; else ``(code, message)``: ``client_desktop_msix`` or
    ``client_desktop_install_unknown`` (Q8, decision of Claude, contract §8; existence of entries only)."""
    _, base, parts, code, message = windows_folder_decision(
        "LOCALAPPDATA", home, environ, who=who, invalid="client_desktop_install_unknown",
        outside="client_desktop_install_unknown", observe=False)
    if code:
        return code, message
    kind, detail = desktop_install_kind(*desktop_observations(base, parts))
    if kind == "classic":
        return None
    if kind == "msix":
        return "client_desktop_msix", (f"{who} is installed as an MSIX package ({detail}): Windows virtualizes its "
                                       "%APPDATA%\\Claude folder, so a file written there may never be the one the "
                                       "app reads; automatic configuration refused, nothing written: "
                                       + CLAUDE_DESKTOP_EDIT_HINT)
    return "client_desktop_install_unknown", (f"{who}: %LOCALAPPDATA%\\Packages cannot be trusted ({detail}), so an "
                                              "MSIX install of Claude Desktop cannot be excluded; automatic "
                                              "configuration refused, nothing written: " + CLAUDE_DESKTOP_EDIT_HINT)
# ---- end of the shared block (W5 r3)


def windows_folder(variable, home, environ, *, who, invalid="client_folder_invalid",
                   outside="client_folder_outside_home") -> str:
    """``ops/clients.windows_folder``: the shared ``windows_folder_decision`` (W5 r3), refusal raised."""
    folder, _, _, code, message = windows_folder_decision(variable, home, environ, who=who, invalid=invalid,
                                                          outside=outside)
    if code:
        raise _WindowsRefusal(code, message)
    return folder


def windows_desktop_package(home, environ, *, who) -> None:
    """``ops/clients.desktop_package`` (Q8): the shared ``desktop_decision`` (W5 r3), refusal raised."""
    refusal = desktop_decision(home, environ, who=who)
    if refusal is not None:
        raise _WindowsRefusal(refusal[0], refusal[1])


def windows_client_path(key, home, *, environ) -> tuple:
    """``ops/clients.Client._windows_config_path``: refused clients, then a relocating variable, then the documented
    folder, then (Claude Desktop) the MSIX check. ``(path, None, None)`` or ``(None, code, message)``."""
    name = CLIENT_TABLE[key]["name"]
    if key not in WINDOWS_CLIENT_TABLE:
        return None, "client_unsupported_on_os", WINDOWS_UNSUPPORTED_REASONS.get(
            key, f"{name} ({key}) has no established user-level config path on Windows; no path guessed, nothing "
            "written")
    for var in client_override_env("win32").get(key, ()):
        if var in environ:
            return None, "client_env_override", (
                f"{name} ({key}) config location is overridden by {var}; automatic configuration is refused without "
                f"guessing a path (unset {var} or configure {name} manually)")
    folder, relative = WINDOWS_CLIENT_TABLE[key]
    who = f"{name} ({key})"
    try:
        base = str(Path(str(home))) if folder == "USERPROFILE" else windows_folder(folder, home, environ, who=who)
        if key == "claude-desktop":
            windows_desktop_package(home, environ, who=who)
    except _WindowsRefusal as exc:
        return None, exc.code, str(exc)
    return os.path.join(base, *relative.split("\\")), None, None


def windows_config_file_problem(path, home) -> str | None:
    """W6: ``config_file_problem`` on Windows (native paths, compared case-insensitively): under HOME, no component
    from HOME down that is a link or a reparse point (junctions included), a regular file with one link. The owner is
    not read here (standard library): the quickstart preview run from the venv checks it (``_safe_path``) and must
    match the announcement before anything is written."""
    target, base = os.path.abspath(str(path)), os.path.abspath(str(home))
    try:
        under = os.path.normcase(os.path.commonpath([target, base])) == os.path.normcase(base)
    except ValueError:  # another drive
        under = False
    if not under or os.path.normcase(target) == os.path.normcase(base):
        return f"{target} is outside the selected HOME"
    current = base
    for part in os.path.relpath(target, base).split(os.sep):
        current = os.path.join(current, part)
        try:
            status = os.lstat(current)
        except FileNotFoundError:
            return None
        except OSError:
            return f"{current} cannot be inspected"
        if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
            return f"{current} is a symbolic link or a reparse point (manual setup required)"
    if not stat.S_ISREG(status.st_mode):
        return f"{target} is not a regular file"
    if status.st_nlink != 1:
        return f"{target} must have one link"
    return None


def config_file_problem(path, home) -> str | None:
    """Why quickstart's ``_safe_path`` would refuse ``path``, or None (read-only, nothing followed)."""
    if WINDOWS:
        return windows_config_file_problem(path, home)
    target, base = PurePosixPath(os.path.abspath(str(path))), PurePosixPath(os.path.abspath(str(home)))
    if not _under(target, base):
        return f"{target} is outside the selected HOME"
    for candidate in [target, *target.parents]:
        if candidate == base.parent:
            break
        if os.path.islink(str(candidate)):
            return f"{candidate} is a symbolic link (manual setup required)"
    try:
        status = os.stat(str(target))
    except FileNotFoundError:
        return None
    except OSError:
        return f"{target} cannot be inspected"
    if not os.path.isfile(str(target)):
        return f"{target} is not a regular file"
    if status.st_nlink != 1 or status.st_uid != os.getuid():
        return f"{target} must be owned by this user with one link"
    return None


def mentions_server(path) -> bool | None:
    """Whether the file already names ``memory-os-ai`` (bytes only, nothing parsed or kept); None when unknown."""
    try:
        if os.path.getsize(path) > ENTRY_SCAN_MAX_BYTES:
            return None
        with open(path, "rb") as handle:
            return b"memory-os-ai" in handle.read(ENTRY_SCAN_MAX_BYTES + 1)
    except FileNotFoundError:
        return False
    except OSError:
        return None


def detect_clients(home, *, os_kind, environ, which, explicit=None) -> dict:
    """The clients the one-command install would configure (read-only).

    Without ``explicit`` (``--clients``): a client is DETECTED by its user-level configuration file at the per-OS
    path, or by its command-line tool on PATH. A relocated, unsupported or unsafe client, a Claude Code without its
    ``claude`` CLI, or a file that already names ``memory-os-ai`` is listed as excluded, with its reason, and never
    configured. With ``explicit``, each named client must be configurable: any such reason is a blocker.
    """
    os_kind = normalize_os(os_kind)
    selected, excluded, blockers = [], [], []
    path_env = environ.get("PATH") or ""

    def refuse(key, code, message, **facts):
        if explicit is not None:
            blockers.append((code, message if message.startswith(code) else f"{code}: {message}"))
        else:
            excluded.append({"client": key, "code": code, "reason": message, **facts})
    for key in (explicit if explicit is not None else tuple(CLIENT_TABLE)):
        if key not in CLIENT_TABLE:
            blockers.append(("client_unknown", f"client_unknown: {key!r} is not a known client (known: "
                             f"{', '.join(CLIENT_TABLE)}); nothing written"))
            continue
        path, code, message = client_path(key, home, os_kind=os_kind, environ=environ)
        if code:
            refuse(key, code, message)
            continue
        cli = CLIENT_TABLE[key].get("cli")
        cli_path = which(cli, path=path_env) if cli and path_env else None
        cli_path = cli_path if cli_path and os.path.isabs(cli_path) else None  # never a command of the current dir
        evidence = (["configuration file present"] if os.path.lexists(path) else []) + (
            [f"{cli} command on PATH ({cli_path})"] if cli_path else [])
        if explicit is None and not evidence:
            continue  # not present on this machine
        if key == "claude-code" and not cli_path:
            refuse(key, "client_cli_missing", "client_cli_missing: Claude Code is configured only through "
                   "`claude mcp add --scope user` and the claude CLI is not on PATH; nothing written", path=path)
            continue
        problem = config_file_problem(path, home)
        if problem:
            refuse(key, "client_path_unsafe", f"client_path_unsafe: {problem}; nothing written", path=path)
            continue
        if mentions_server(path) is not False:
            refuse(key, "client_entry_present", f"client_entry_present: {path} already names memory-os-ai (or "
                   "cannot be read); the one-command install never touches an existing entry: configure this "
                   f"client afterwards with quickstart --clients {key} (it decides, with --replace-existing for a "
                   "named consent); nothing written", path=path)
            continue
        selected.append({"client": key, "name": CLIENT_TABLE[key]["name"], "path": path,
                         "evidence": evidence or ["named with --clients"],
                         "written_by": ("claude mcp add --scope user (claude CLI)" if key == "claude-code"
                                        else "quickstart (backup and journal, undoable)")})
    return {"selected": selected, "excluded": excluded, "blockers": blockers,
            "mode": "named with --clients" if explicit is not None else "detected"}


def service_definition(home, *, manager_kind, environ) -> tuple:
    """(definition path, problem): ``service.Launchd`` / ``SystemdUser.definition_path`` for the default label."""
    home_path = PurePosixPath(str(home))
    if manager_kind == "launchd":
        path = home_path / "Library/LaunchAgents" / (SERVICE_LABEL + ".plist")
    elif manager_kind == "systemd-user":
        base = environ.get("XDG_CONFIG_HOME") or ""
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in base) or ".." in PurePosixPath(base).parts:
            return None, "XDG_CONFIG_HOME holds control characters or '..'; the unit path is not attested"
        root = PurePosixPath(base) if os.path.isabs(base) else home_path / ".config"
        path = root / "systemd/user" / (SERVICE_LABEL + ".service")
    else:
        return None, "no service manager is available on this system"
    if not _under(path, home_path):
        return None, (f"the service definition {path} is outside the selected HOME (XDG_CONFIG_HOME outside HOME is "
                      "not supported)")
    return str(path), None


def store_directory(home) -> str:
    """The store quickstart selects for a new install run from the venv (``settings_for_install``, same rule)."""
    if WINDOWS:
        legacy = native_path(home, STORE_SUBPATH)
        return legacy if os.path.exists(legacy) else native_path(home, NEW_STORE_SUBPATH)
    legacy = str(PurePosixPath(str(home)) / STORE_SUBPATH)
    return legacy if os.path.exists(legacy) else str(PurePosixPath(str(home)) / NEW_STORE_SUBPATH)


def interactive_extras(options, *, host, environ, which) -> dict:
    """Everything the one-command install writes beyond the venv, and its own refusals (read-only)."""
    home = user_home(environ) if WINDOWS else environ.get("HOME") or os.path.expanduser("~")
    home = os.path.abspath(home)
    explicit = parse_clients_arg(options.clients, None)
    clients = detect_clients(home, os_kind="win32" if WINDOWS else host["os"], environ=environ, which=which,
                             explicit=explicit)
    blockers, notices = list(clients["blockers"]), []
    if options.profile != "lexical":
        blockers.append(("interactive_profile_lexical_only", "interactive_profile_lexical_only: the one-command "
                         "install is the lexical profile (no resource download); for the semantic profile follow "
                         "the 'Semantic profile (recommended)' commands of the README manual install (or --apply, "
                         "then the quickstart preview and apply yourself); nothing written"))
    if not clients["selected"] and explicit is None:
        blockers.append(("no_client_detected", "no_client_detected: no MCP client was found on this machine "
                         "(user-level configuration file or command-line tool); name them with --clients a,b; "
                         "nothing written"))
    manager = host.get("service_manager") or {}
    if WINDOWS:  # W4 (D11): no service manager on Windows by design; the service is the foreground serve
        definition, problem = None, None
    else:
        definition, problem = service_definition(home, manager_kind=manager.get("kind"), environ=environ)
    if problem:
        blockers.append(("service_definition_unavailable", f"service_definition_unavailable: {problem}; nothing "
                         "written"))
    elif WINDOWS:
        notices.append(WINDOWS_FOREGROUND_NOTICE)
    elif not manager.get("available"):
        blockers.append(("service_manager_unavailable", f"service_manager_unavailable: {manager.get('kind')} is not "
                         "usable here (presence check); the service cannot be installed; nothing written"))
    else:
        unsafe = config_file_problem(definition, home)
        if unsafe:
            blockers.append(("service_definition_unavailable", f"service_definition_unavailable: {unsafe}; nothing "
                             "written"))
    store = store_directory(home)
    token = native_path(home, TOKEN_SUBPATH) if WINDOWS else str(PurePosixPath(home) / TOKEN_SUBPATH)
    backup_key = native_path(home, BACKUP_KEY_SUBPATH) if WINDOWS else str(PurePosixPath(home) / BACKUP_KEY_SUBPATH)

    def used(path):
        try:
            return os.path.islink(path) or (os.path.isdir(path) and bool(os.listdir(path))) or (
                os.path.lexists(path) and not os.path.isdir(path))
        except OSError:
            return True
    existing = [f"{path} (store already used)" for path in dict.fromkeys(
        [store, native_path(home, STORE_SUBPATH), native_path(home, NEW_STORE_SUBPATH)] if WINDOWS else
        [store, str(PurePosixPath(home) / STORE_SUBPATH), str(PurePosixPath(home) / NEW_STORE_SUBPATH)]) if used(path)]
    if definition and os.path.lexists(definition):
        existing.append(f"{definition} (service definition)")
    legacy = native_path(home, STORE_SUBPATH) if WINDOWS else str(PurePosixPath(home) / STORE_SUBPATH)
    if os.path.lexists(legacy):
        # quickstart would select it, and the SQLite engine refuses it even empty (validate_sqlite_target): never
        # touched, never used, refused here before any question instead of after the venv.
        blockers.append(("legacy_store_present", f"legacy_store_present: {legacy} exists (even empty); quickstart "
                         "would select it and the SQLite store is never created there, so the one-command install "
                         "refuses it: leave it untouched and use the upgrade runbook, or install by hand with "
                         "MEMORY_V4_DIR set to a fresh directory; nothing written"))
    else:
        resolved = os.path.realpath(store)
        for protected in (legacy, native_path(home, "Memory-os-ai") if WINDOWS else str(PurePosixPath(home)
                                                                                        / "Memory-os-ai")):
            protected = os.path.realpath(protected)
            if resolved == protected or resolved.startswith(protected.rstrip(os.sep) + os.sep):
                blockers.append(("store_path_forbidden", f"store_path_forbidden: {store} resolves to {resolved}, "
                                 f"inside {protected}, where the SQLite store is never created; nothing written"))
    if existing:
        blockers.append(("existing_installation", "existing_installation: " + ", ".join(existing) + " already "
                         "exist; the one-command install is for a new installation only (use quickstart from the "
                         "existing venv, or the upgrade runbook); nothing written"))
    if any(key.startswith("MEMORY_V4_") for key in environ):
        notices.append("MEMORY_V4_* variables of this shell are not passed on: the install uses the default "
                       "locations shown here")
    if any(item["client"] == "claude-desktop" for item in clients["selected"]):
        notices.append("Claude Desktop: quit the app before answering y (quickstart refuses while it runs, "
                       "client_app_running, and the install would stop after the venv)")
    if {"claude-code", "grok"} <= {item["client"] for item in clients["selected"]}:
        notices.append("Grok also reads ~/.claude.json: configuring both claude-code and grok can expose duplicate "
                       "memory-os-ai entries in Grok (disable compatibility import in ~/.grok/config.toml with "
                       "[compat.claude] mcps = false)")
    announced = {
        "profile": options.profile, "mode": clients["mode"],
        "clients": clients["selected"], "excluded_clients": clients["excluded"],
        "service": {"label": SERVICE_LABEL, "port": SERVICE_PORT, "url": SERVICE_URL, "manager": manager.get("kind"),
                    "definition": definition, "listens": "127.0.0.1 only"},
        "token": {"path": token, "exists": os.path.lexists(token),
                  "state": "exists: validated and reused, never printed" if os.path.lexists(token)
                  else "created (0600), never printed"},
        "backup_key": {"path": backup_key, "exists": os.path.lexists(backup_key),
                       "state": "exists: validated and reused, never printed" if os.path.lexists(backup_key)
                       else "created (0600), never printed: copy it off this machine; memory-os-admin backup-key create "
                       "shows its key id"},
        "store": store, "ops_dir": native_path(home, OPS_SUBPATH) if WINDOWS else str(PurePosixPath(home) / OPS_SUBPATH),
        "resource_downloads_bytes": 0, "backend": "sqlite", "python": None,
    }
    announced["client_env"] = {"MEMORY_V4_URL": SERVICE_URL, "MEMORY_V4_TOKEN_FILE": token,
                               "MEMORY_V4_OPS_DIR": announced["ops_dir"]}
    if WINDOWS:
        announced["service"]["state"] = "foreground (no service manager on Windows: memory-os-admin serve)"
    return {"announced": announced, "blockers": blockers, "notices": notices,
            "clients_arg": ",".join(item["client"] for item in clients["selected"])}


def quickstart_plan_digest(plan) -> str | None:
    """``ops/quickstart.plan_digest`` of a printed preview (same fields, same canonical JSON); None if unusable."""
    if not isinstance(plan, dict):
        return None
    service = plan.get("service") if isinstance(plan.get("service"), dict) else {}
    clients = plan.get("clients") if isinstance(plan.get("clients"), list) else []
    if not all(isinstance(client, dict) for client in clients):
        return None
    body = {"version": PLAN_DIGEST_VERSION, "profile": plan.get("profile"), "backend": plan.get("backend"),
            "python": plan.get("python"), "port": plan.get("port"), "token": plan.get("token"),
            "backup_key": plan.get("backup_key"),
            "provision": plan.get("provision"), "write_targets": plan.get("write_targets"),
            "client_env": plan.get("client_env"),
            "cell_id": (plan.get("cell") or {}).get("cell_id") if isinstance(plan.get("cell"), dict) else None,
            "identity": plan.get("identity"), "downloads_required_bytes": plan.get("downloads_required_bytes"),
            "replace_existing": plan.get("replace_existing"),
            "clients": [{key: client.get(key) for key in PLAN_DIGEST_CLIENT_KEYS} for client in clients],
            "service": {key: service.get(key) for key in PLAN_DIGEST_SERVICE_KEYS}}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def expected_service(*, python, store, ops_dir, token) -> dict:
    """The service quickstart defines for a new lexical SQLite install from ``python`` (``_service_plan``)."""
    argv = [python, "-m", "memory_os_v4.server", "--transport", "http", "--host", "127.0.0.1", "--port",
            str(SERVICE_PORT), "--warm"]
    env = {"MEMORY_V4_DIR": store, "MEMORY_V4_TOKEN_FILE": token, "MEMORY_V4_URL": SERVICE_URL,
           "MEMORY_V4_SERVICE_LABEL": SERVICE_LABEL, "MEMORY_V4_STORE_BACKEND": "sqlite_s1",
           "MEMORY_V4_WORK_STATE": "true", "MEMORY_V4_MAINTENANCE_MODE": "disabled",
           "MEMORY_V4_BM25_PROFILE": "scoped_literal", "MEMORY_V4_LEXICAL_GUARD_K": "3",
           "TOKENIZERS_PARALLELISM": "false", "MEMORY_V4_OPS_DIR": ops_dir, "HF_HUB_OFFLINE": "1",
           "TRANSFORMERS_OFFLINE": "1", "MEMORY_V4_RETRIEVAL_PROFILE": "lexical"}
    return {"argv": argv, "env": env}


def installation_env(announced) -> list:
    """``NAME=value`` words naming the announced installation, so that no inherited variable selects another."""
    return [f"MEMORY_V4_SERVICE_LABEL={announced['service']['label']}", f"MEMORY_V4_URL={announced['service']['url']}",
            f"MEMORY_V4_DIR={announced['store']}", f"MEMORY_V4_TOKEN_FILE={announced['token']['path']}",
            f"MEMORY_V4_OPS_DIR={announced['ops_dir']}"]


def follow_up(announced, argv) -> str:
    """A follow-up command (doctor, undo, uninstall, quickstart) bound to the announced installation."""
    if WINDOWS:
        return windows_follow_up(dict(word.split("=", 1) for word in installation_env(announced)), argv)
    return quote(["env", *installation_env(announced), *argv])


def compare_preview(preview, announced, *, cell_id) -> list:
    """Every difference between the quickstart preview run from the venv and what was announced (empty: same)."""
    if not isinstance(preview, dict):
        return ["the quickstart preview is not a report"]
    diffs = []
    if preview.get("ok") is not True or preview.get("blockers"):
        diffs.append("blockers: " + "; ".join(str(item) for item in preview.get("blockers") or ["(not ok)"]))
    if preview.get("stage") != "preview" or preview.get("writes") != "none (preview)":
        diffs.append("the report is not a quickstart preview")
    if preview.get("profile") != announced["profile"]:
        diffs.append(f"profile {preview.get('profile')!r} instead of {announced['profile']!r}")
    if (preview.get("cell") or {}).get("cell_id") != cell_id:
        diffs.append(f"cell {(preview.get('cell') or {}).get('cell_id')!r} instead of {cell_id!r}")
    rows = preview.get("clients")
    rows = rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else []
    seen = {row.get("client"): row for row in rows}
    wanted = {item["client"]: item for item in announced["clients"]}
    if len(seen) != len(rows) or set(seen) != set(wanted) or preview.get("unknown_clients"):
        diffs.append(f"clients {sorted(str(key) for key in seen)} instead of {sorted(wanted)}")
    for key in sorted(set(seen) & set(wanted)):
        if seen[key].get("path") != wanted[key]["path"]:
            diffs.append(f"{key}: path {seen[key].get('path')!r} instead of {wanted[key]['path']!r}")
        if seen[key].get("action") not in WRITING_ACTIONS:
            diffs.append(f"{key}: action {seen[key].get('action')!r}")
    service, expected = preview.get("service") or {}, announced["service"]
    if not isinstance(service, dict):
        service = {}
    if service.get("label") != expected["label"] or service.get("path") != expected["definition"]:
        diffs.append(f"service {service.get('label')!r} at {service.get('path')!r} instead of {expected['label']!r} "
                     f"at {expected['definition']!r}")
    if (service.get("manager") if WINDOWS else (service.get("manager") or "launchd")) != expected["manager"]:
        diffs.append(f"service manager {service.get('manager') or 'launchd'!r} instead of {expected['manager']!r}")
    if service.get("state") != ("foreground" if WINDOWS else "absent"):
        diffs.append(f"service state {service.get('state')!r} (a new service was announced)")
    if preview.get("port") != expected["port"]:
        diffs.append(f"port {preview.get('port')!r} instead of {expected['port']}")
    if (preview.get("token") or {}).get("path") != announced["token"]["path"]:
        diffs.append(f"token {(preview.get('token') or {}).get('path')!r} instead of {announced['token']['path']!r}")
    if preview.get("downloads_required_bytes") != announced["resource_downloads_bytes"]:
        diffs.append(f"resource downloads {preview.get('downloads_required_bytes')!r} bytes, announced "
                     f"{announced['resource_downloads_bytes']}")
    if preview.get("python") != announced["python"]:
        diffs.append(f"interpreter {preview.get('python')!r} instead of {announced['python']!r}")
    if preview.get("backend") != announced["backend"]:
        diffs.append(f"backend {preview.get('backend')!r} instead of {announced['backend']!r}")
    if preview.get("client_env") != announced["client_env"]:
        diffs.append("client environment differs from the announced one (URL, token file, ops directory)")
    if service.get("argv") != expected.get("argv"):
        diffs.append(f"service program {service.get('argv')!r} instead of {expected.get('argv')!r}")
    if service.get("env") != expected.get("env"):
        wanted_env = expected.get("env") or {}
        seen_env = service.get("env") if isinstance(service.get("env"), dict) else {}
        keys = sorted(key for key in set(wanted_env) | set(seen_env) if wanted_env.get(key) != seen_env.get(key))
        diffs.append("service environment differs on " + ", ".join(keys))
    if service.get("loaded_state") != ("foreground" if WINDOWS else "absent"):
        diffs.append(f"service job state {service.get('loaded_state')!r} (no job was announced)")
    token_state = (preview.get("token") or {}).get("state") if isinstance(preview.get("token"), dict) else None
    if token_state != ("ok" if announced["token"]["exists"] else "absent"):
        diffs.append(f"token state {token_state!r} instead of "
                     f"{'reused (ok)' if announced['token']['exists'] else 'created (absent)'}")
    key = preview.get("backup_key") if isinstance(preview.get("backup_key"), dict) else {}
    wanted_key = {"path": announced["backup_key"]["path"], "state": "ok" if announced["backup_key"]["exists"]
                  else "absent", "action": "reuse" if announced["backup_key"]["exists"] else "create"}
    if key != wanted_key:
        diffs.append(f"backup key {key!r} instead of {wanted_key!r}")
    targets = preview.get("write_targets") if isinstance(preview.get("write_targets"), dict) else {}
    token_target = targets.get("token")
    if WINDOWS:  # W7-FIX: the identity carries acl/owner there (_winfs.owner_fields), never a mode
        if (token_target is None) == announced["token"]["exists"] or (
                token_target is not None and (token_target.get("kind") != "file"
                                              or not windows_identity_private(token_target)
                                              or token_target.get("nlink") != 1)):
            diffs.append("token file identity differs from the announcement")
    elif (token_target is None) == announced["token"]["exists"] or (
            token_target is not None and (token_target.get("kind") != "file" or token_target.get("mode") != 0o600
                                          or token_target.get("nlink") != 1)):
        diffs.append("token file identity differs from the announcement")
    store_target = targets.get("store", "missing")
    if store_target == "missing" or (store_target is not None and (
            store_target.get("kind") != "directory" or store_target.get("entries") != 0)):
        diffs.append("the store is not new and empty")
    provision = preview.get("provision") if isinstance(preview.get("provision"), dict) else {}
    if provision.get("ready") is not True or provision.get("download_bytes") != 0 or \
            provision.get("resources") != ["cl100k"] or provision.get("table_source") != "embedded":
        diffs.append("the resource plan is not the embedded table with nothing to fetch or write")
    digest = preview.get("plan_digest")
    if not isinstance(digest, str) or not HEX64.fullmatch(digest) or digest != quickstart_plan_digest(preview):
        diffs.append("plan_digest absent or not the digest of this preview")
    return diffs


class Terminal:
    """The controlling terminal, read and written directly (``curl ... | sh``: stdin is the script)."""

    def __init__(self, descriptor: int):
        self.descriptor = descriptor

    def write(self, text: str) -> None:
        data = text.encode("utf-8", "replace")
        while data:
            data = data[os.write(self.descriptor, data):]

    def readline(self, limit: int = 1024) -> str:
        """One TERMINATED line (LF) of at most ``limit`` bytes; an end of input before the end of the line, or a
        longer line, is no answer (``""``, a no): a prefix is never returned (4.3.0 W6, Codex W6 r1 B2)."""
        data = b""
        while len(data) <= limit:
            chunk = os.read(self.descriptor, 1)
            if not chunk:
                return ""
            if chunk == b"\n":
                return data.decode("utf-8", "replace")
            data += chunk
        return ""

    def close(self) -> None:
        os.close(self.descriptor)


# ---- 4.3.0, W6 (E4, D15): the question on Windows. The standard input handle must BE a console: GetFileType gives
# FILE_TYPE_CHAR (NUL and COM ports too) AND GetConsoleMode succeeds on it (a console only). The answer is read
# through that very handle (ReadConsoleW); the question is written to the standard output handle when it is a
# console too (WriteConsoleW), else to sys.stdout. No console device is ever opened by name: never CONIN$.
STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, FILE_TYPE_CHAR = -10, -11, 0x0002


def _console_api():
    """``kernel32`` with the five console functions typed (``ctypes``, standard library)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype, kernel32.GetStdHandle.argtypes = wintypes.HANDLE, [wintypes.DWORD]
    kernel32.GetFileType.restype, kernel32.GetFileType.argtypes = wintypes.DWORD, [wintypes.HANDLE]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.ReadConsoleW.restype = wintypes.BOOL
    kernel32.ReadConsoleW.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel32.WriteConsoleW.restype = wintypes.BOOL
    kernel32.WriteConsoleW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    return kernel32, ctypes, wintypes


def standard_console(which: int, api=None):
    """The standard handle ``which`` (``STD_INPUT_HANDLE``/``STD_OUTPUT_HANDLE``) when it IS a console, else None:
    ``GetFileType`` = ``FILE_TYPE_CHAR`` AND ``GetConsoleMode`` succeeds (D15). Opens nothing."""
    kernel32, ctypes, wintypes = api or _console_api()
    handle = kernel32.GetStdHandle(which & 0xFFFFFFFF)
    if not handle or handle == wintypes.HANDLE(-1).value:
        return None
    if kernel32.GetFileType(handle) != FILE_TYPE_CHAR:
        return None
    mode = wintypes.DWORD(0)
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return None
    return handle


class WindowsConsole:
    """The console PROVEN on the standard input handle (D15): read through that handle, never by opening a device."""

    def __init__(self, handle, output=None, api=None):
        self.handle, self.output = handle, output
        self.api = api or _console_api()

    def write(self, text: str) -> None:
        kernel32, ctypes, wintypes = self.api
        if self.output is None:
            sys.stdout.write(text)
            sys.stdout.flush()
            return
        while text:
            written = wintypes.DWORD(0)
            if not kernel32.WriteConsoleW(self.output, text, len(text), ctypes.byref(written), None) \
                    or not written.value:
                raise OSError(ctypes.get_last_error(), "WriteConsoleW failed")
            text = text[written.value:]

    def readline(self, limit: int = 1024) -> str:
        """One TERMINATED line (CR or LF) of at most ``limit`` characters; an end of input before the end of the
        line, or a longer line, is no answer (``""``, a no), never its prefix (Codex W6 r1, B2); a read error (Ctrl+C
        aborts ReadConsoleW) raises OSError, a no for the caller."""
        kernel32, ctypes, wintypes = self.api
        buffer, data = ctypes.create_unicode_buffer(256), ""
        while True:
            ends = [index for index in (data.find("\r"), data.find("\n")) if index >= 0]
            if ends:
                return data[:min(ends)] if min(ends) <= limit else ""
            if len(data) > limit:
                return ""
            read = wintypes.DWORD(0)
            if not kernel32.ReadConsoleW(self.handle, buffer, 256, ctypes.byref(read), None):
                raise OSError(ctypes.get_last_error(), "ReadConsoleW failed")
            if not read.value:
                return ""
            data += buffer[:read.value]

    def close(self) -> None:
        """Nothing to close: the standard handles belong to the process."""


def open_console(api=None):
    """``WindowsConsole`` of the standard input handle when it is a console, else None (preview only)."""
    try:
        api = api or _console_api()
        handle = standard_console(STD_INPUT_HANDLE, api)
        return None if handle is None else WindowsConsole(handle, standard_console(STD_OUTPUT_HANDLE, api), api)
    except (OSError, AttributeError, ImportError):
        return None


def open_terminal():
    """``/dev/tty`` or None (no controlling terminal: the one-command install stays a preview)."""
    if WINDOWS:
        return open_console()
    try:
        return Terminal(os.open("/dev/tty", os.O_RDWR | getattr(os, "O_NOCTTY", 0)))
    except OSError:
        return None


def confirmed(answer) -> bool:
    """Only y or yes (any case, surrounding spaces ignored) is a yes; everything else, EOF included, is a no. ASCII
    only (4.3.0 W6, Codex W6 r1): a Unicode space or letter around or in place of y is a no."""
    return isinstance(answer, str) and answer.isascii() and answer.strip().lower() in ("y", "yes")


def read_token_file(path) -> str:
    """The bearer token of a private file, for the authenticated /ready check after the install; never printed.

    Checks exactly: opened without following a final symbolic link (O_NOFOLLOW where available), a regular file
    owned by this user, no permission for group or others (0600, 0400 or 0700 pass), at most 257 bytes, and the
    token format. Hard links are not checked here; the product's reader (ops/auth.read_token: quickstart preview,
    doctor, relay) requires mode 0600 and a single link. ValueError.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ValueError(f"token file {path} cannot be opened ({type(exc).__name__})") from None
    try:
        status = os.fstat(descriptor)
        if not os.path.isfile(path) or status.st_uid != os.getuid() or status.st_mode & 0o077 or status.st_size > 257:
            raise ValueError(f"token file {path} is not a private regular file of this user")
        raw = os.read(descriptor, 258)
    finally:
        os.close(descriptor)
    raw = raw[:-1] if raw.endswith(b"\n") else raw
    text = raw.decode("ascii", "replace")
    if not TOKEN_PATTERN.fullmatch(text):
        raise ValueError(f"token file {path} does not hold a token of the expected format")
    return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_ready(url, token_path, *, expected_version=None, timeout=READY_TIMEOUT) -> dict:
    """Authenticated ``GET /ready`` of the local service; the token goes in the header only, never in the report."""
    result = {"ok": False, "code": None, "status": None, "url": url, "token_file": str(token_path),
              "ready": None, "reason": None, "version": None}
    try:
        token = read_token_file(token_path)
    except ValueError as exc:
        result.update(code="token_unreadable", reason=str(exc))
        return result
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            result["status"], body = response.status, response.read(65536)
    except urllib.error.HTTPError as exc:
        result.update(status=exc.code, code="ready_refused")
        return result
    except (urllib.error.URLError, OSError, ValueError) as exc:
        result.update(code="ready_unreachable", reason=type(exc).__name__)
        return result
    try:
        document = json.loads(body)
    except ValueError:
        document = None
    if not isinstance(document, dict):
        result["code"] = "ready_unreadable"
        return result
    result.update(ready=document.get("ready"), reason=document.get("reason"), version=document.get("version"))
    if result["status"] != 200 or document.get("ready") is not True or document.get("reason") != "ready":
        result["code"] = "ready_not_ready"
    elif expected_version is not None and document.get("version") != expected_version:
        result["code"] = "ready_version_mismatch"
    else:
        result["ok"] = True
    return result


def render_interactive(extras: dict) -> str:
    announced = extras["announced"]
    service, token = announced["service"], announced["token"]
    lines = ["", "ONE-COMMAND INSTALL: one confirmation covers everything listed above and below",
             "  before y         : " + WRITES_BEFORE_ANSWER,
             f"  profile          : {announced['profile']} (no resource download; the wheels listed above come from "
             "their pinned sources)"]
    for item in extras.get("downloads_after_y") or []:
        lines.append(f"  download after y : {item['object']} ({item['version']}), {item['size']} bytes "
                     f"(about {item['size'] / 1e6:.1f} MB), from {item['source']}, into {item['destination']}")
    lines += [f"  interpreter      : {announced['python']} (the venv)",
             f"  service          : {service['label']} on {service['url']} ({service['listens']}), manager "
             f"{service['manager']}, definition {service['definition']}",
             "  service program  : " + (windows_command if WINDOWS else quote)(service.get("argv") or []),
             f"  token            : {token['path']} ({token['state']})",
             f"  backup key       : {announced['backup_key']['path']} ({announced['backup_key']['state']})",
             f"  store            : {announced['store']} (new SQLite store); logs and journals: {announced['ops_dir']}",
             f"  clients ({announced['mode']}), files written:"]
    lines += [f"    - {item['client']}: {item['path']} [{'; '.join(item['evidence'])}] via {item['written_by']}"
              for item in announced["clients"]] or ["    (none)"]
    if announced["excluded_clients"]:
        lines.append("  clients NOT configured:")
        lines += [f"    - {item['client']}: {item['reason']}" for item in announced["excluded_clients"]]
    lines += ["  checked now      : " + CHECKED_BEFORE,
              "  checked after y  : " + CHECKED_AFTER,
              "  after y          : the plan is computed again and must not change; the venv is created; the "
              "quickstart preview run from it must match this announcement exactly (any blocker or difference stops "
              "before quickstart --apply); then quickstart --apply --expect-plan <its digest> and an authenticated "
              "/ready check",
              "  undo afterwards  : quickstart --undo STAMP --with-service, or uninstall (printed at the end); data "
              "is never deleted"]
    if WINDOWS:
        lines = [WINDOWS_AFTER_Y if line.startswith("  after y          :") else
                 f"  service          : {service['label']} on {service['url']} ({service['listens']}), "
                 f"{service.get('state')}" if line.startswith("  service          :") else line for line in lines]
    lines += ["  notice: " + notice for notice in extras["notices"]]
    lines += ["  REFUSED: " + message for _, message in extras["blockers"]]
    return "\n".join(lines)


def _announcement(plan: dict, extras: dict) -> str:
    """What the user confirmed, as one comparable text (the plan computed again after y must give the same)."""
    keys = ("venv", "work_dir", "uv_cache", "uv_python_dir", "requirements", "route", "profile", "acquisitions",
            "commands", "lock", "release", "download_bytes", "wheel_local")
    body = {key: plan.get(key) for key in keys}
    body["cell"] = (plan.get("cell") or {}).get("cell_id")
    body["announced"] = extras["announced"]
    return json.dumps(body, sort_keys=True, default=str)


def interactive(options, *, pin=None, run=subprocess.run, environ=None, host=None, out=None, terminal=None,
                ready=None, which=None, sleep=time.sleep, clock=time.time) -> dict:
    """The one-command install: complete preview, ONE confirmation, then venv, compared preview, apply, /ready."""
    environ = os.environ if environ is None else environ
    pin = load_pin() if pin is None else pin
    host = detect_host(environ=environ) if host is None else host
    out = sys.stdout if out is None else out
    terminal = open_terminal if terminal is None else terminal
    ready = check_ready if ready is None else ready
    which = shutil.which if which is None else which
    options = argparse.Namespace(**vars(options))
    options.profile = options.profile or "lexical"
    options.host = host
    report = {"schema_version": 1, "tool": "memory-os-bootstrap", "stage": "preview", "ok": False, "code": None,
              "error": None, "steps": [], "writes": "none (preview)", "announced": None, "plan": None, "apply": None,
              "quickstart_apply": None, "ready": None, "next": None}

    def say(text=""):
        print(text, file=out)

    def prepare(work_dir=None):
        extras = interactive_extras(options, host=host, environ=environ, which=which)
        planned = argparse.Namespace(**vars(options))
        planned.clients = extras["clients_arg"] or None
        planned.work_dir = work_dir or options.work_dir
        planned.replay = []
        plan = build_plan(planned, pin=pin, run=run, environ=environ, host=host, clock=clock)
        announced = extras["announced"]
        home_now = os.path.abspath(user_home(environ) if WINDOWS else environ.get("HOME") or os.path.expanduser("~"))
        legacy = native_path(home_now, STORE_SUBPATH) if WINDOWS else str(PurePosixPath(home_now) / STORE_SUBPATH)
        protected = (
            (announced["store"], "destination_in_store", "the store {}, which must stay new and empty"),
            (legacy, "destination_in_legacy_store", "the historical store location {} (even absent: creating it "
             "would make quickstart select it, and it is never used)"))
        for name in ("venv", "work_dir", "uv_cache", "uv_python_dir"):  # every place the bootstrap creates or fills
            value = plan.get(name)
            if not value:
                continue
            forms = {os.path.abspath(value), os.path.realpath(value)}
            for base, code, what in protected:
                bases = {os.path.abspath(base), os.path.realpath(base)}
                if any(form == item or form.startswith(item.rstrip(os.sep) + os.sep) for form in forms
                       for item in bases):
                    extras["blockers"].append((code, f"{code}: the {name} {value} is inside " + what.format(base)
                                               + "; choose another --venv/--work-dir/UV_PYTHON_INSTALL_DIR; "
                                               "nothing written"))
        announced["python"] = os.path.join(plan["venv"], "Scripts", "python.exe") if WINDOWS else \
            os.path.join(plan["venv"], "bin", "python")
        announced["service"].update(expected_service(python=announced["python"], store=announced["store"],
                                                     ops_dir=announced["ops_dir"], token=announced["token"]["path"]))
        for item in plan["acquisitions"]:
            if item["object"].startswith("CPython "):  # consented by the single y (one-command install)
                item["when"] = "after y (skipped by uv when already installed)"
        extras["downloads_after_y"] = [item for item in plan["acquisitions"] if item["object"].startswith("CPython ")]
        for code, message in extras["blockers"]:
            plan["blocker_codes"].append(code)
            plan["blockers"].append(message)
        plan["ok"], plan["next"] = not plan["blockers"], None
        return plan, extras, planned

    def stop(stage, code, message, *, kept=None):
        report.update(stage=stage, code=code, error=message if message.startswith(code) else f"{code}: {message}")
        say("  STOPPED: " + report["error"])
        if kept:
            say("  " + kept)
        return report

    plan, extras, planned = prepare()
    report.update(announced=extras["announced"], plan=_public(plan))
    try:  # the question is asked only when the WHOLE preview reached its output
        say(render(plan))
        say(render_interactive(extras))
        for stream in (out, sys.stdout, sys.stderr):  # visible before the question (tee, pipes)
            stream.flush()
    except (OSError, ValueError, AttributeError) as exc:
        report.update(stage="refused", code="preview_output_failed",
                      error=f"preview_output_failed: the preview could not be written out ({type(exc).__name__}); "
                            "no question is asked; the bootstrap wrote nothing")
        try:
            print(report["error"], file=sys.stderr)
        except (OSError, ValueError):
            pass
        return report
    if not plan["ok"]:
        return stop("refused", "preflight_refused", "preflight_refused: refused before any question; nothing written")
    tty = terminal()
    if tty is None and WINDOWS:
        report.update(stage="no-terminal", code="no_terminal")
        say(WINDOWS_NO_CONSOLE)
        say(WINDOWS_ASK_AGAIN)
        return report
    if tty is None:
        report.update(stage="no-terminal", code="no_terminal")
        say("  No terminal (/dev/tty) to ask the question: this was the preview only; the bootstrap wrote nothing "
            "(nothing in HOME, the store or any client configuration; no service).")
        say("  Run the same command from a terminal to answer it.")
        return report
    try:
        tty.write(CONFIRM_PROMPT)
        answer = tty.readline()
    except (OSError, KeyboardInterrupt):  # Ctrl-C at the question is a no
        answer = ""
    finally:
        try:
            tty.close()
        except OSError:
            pass
    if not confirmed(answer):
        report.update(stage="declined", code="not_confirmed")
        say("  Not confirmed (only y or yes installs): the bootstrap wrote nothing (nothing in HOME, the store or "
            "any client configuration; no service).")
        return report
    # ---- after y: nothing has been written yet; the plan must be the one that was announced
    again, extras_again, planned = prepare(work_dir=plan["work_dir"])
    if not again["ok"] or _announcement(again, extras_again) != _announcement(plan, extras):
        return stop("refused", "preflight_changed", "preflight_changed: the plan computed again after the "
                    "confirmation differs from the announced one (" + ("; ".join(again["blockers"]) or
                                                                        "machine state changed") + "); nothing written")
    planned.acquire_cpython = again["route"] == "i"  # the confirmation is the consent to the CPython listed above
    say("Confirmed. [1/3] venv, pinned wheels and quickstart preview from the venv (uv; this can take a minute)...")
    applied = apply_plan(again, planned, pin=pin, run=run, environ=environ, clock=clock)
    report.update(apply=_public(applied), steps=list(applied["steps"]), writes=list(applied["writes"]))
    venv, profile, clients = again["venv"], again["profile"], extras["clients_arg"]
    admin = os.path.join(venv, "Scripts", "memory-os-admin.exe") if WINDOWS else os.path.join(venv, "bin",
                                                                                              "memory-os-admin")
    announced = extras["announced"]
    by_hand = (f"The venv {venv} is kept (nothing is ever removed). The one-command install refuses an existing venv: "
               f"remove {venv} yourself before running it again, or give --venv. To continue by hand from it (the "
               "quickstart preview):\n" + follow_up(announced, quickstart_command(venv, profile, clients))) if WINDOWS \
        else (f"The venv {venv} is kept (nothing is ever removed). To continue by hand from it: "
              + follow_up(announced, quickstart_command(venv, profile, clients)) + " (preview). The one-command "
              "install refuses "
              f"an existing venv: remove {venv} yourself before running it again, or give --venv.")
    if not applied["ok"]:
        return stop("failed", applied["code"] or "apply_failed", applied["error"] or "the venv step failed",
                    kept=by_hand if applied.get("venv_kept") else "Nothing was installed.")
    differences = compare_preview(applied.get("_quickstart_plan"), extras["announced"],
                                  cell_id=(again.get("cell") or {}).get("cell_id"))
    if differences:
        report["differences"] = differences
        return stop("failed", "interactive_preview_mismatch", "interactive_preview_mismatch: the quickstart preview "
                    "run from the venv differs from what was announced (" + "; ".join(differences) + "); "
                    "quickstart --apply was NOT run; no service, token or client entry was written", kept=by_hand)
    # ---- quickstart --apply with exactly the announced clients (no download is announced, none is approved)
    say("[2/3] the quickstart preview matches the announcement; quickstart --apply (token, service, clients)...")
    command = quickstart_command(venv, profile, clients, apply=True, download_approved=False,
                                 expect_plan=applied["_quickstart_plan"]["plan_digest"])
    started = clock()
    code, text = _run(run, command, env=quickstart_environment(environ), timeout=QUICKSTART_APPLY_TIMEOUT)
    report["steps"].append({"step": "quickstart_apply", "command": quote(command), "returncode": code,
                            "elapsed_s": round(clock() - started, 3)})
    try:
        result = json.loads(text)
    except ValueError:
        result = None
    result = result if isinstance(result, dict) else {}
    stamp = result.get("stamp") if isinstance(result.get("stamp"), str) else None
    report["quickstart_apply"] = {"returncode": code, "ok": result.get("ok"), "stage": result.get("stage"),
                                  "code": result.get("code"), "error": result.get("error"), "stamp": stamp}
    undo = follow_up(announced, [admin, "quickstart", "--undo", stamp, "--with-service"]) if stamp else None
    doctor = follow_up(announced, [admin, "doctor"])
    if code != 0 or result.get("ok") is not True:
        return stop("failed", "quickstart_apply_failed", "quickstart_apply_failed: quickstart --apply did not "
                    f"complete (code {result.get('code')!r}: {result.get('error')!r})",
                    kept=((("Its journal is kept; roll back with:\n" + undo) if undo else
                           "No journal stamp was reported.") + "\nThen inspect with:\n" + doctor) if WINDOWS else
                    (f"Its journal is kept; roll back with: {undo}" if undo else
                     "No journal stamp was reported.") + f" Then inspect with {doctor}.")
    if WINDOWS:
        # W6: no service manager on Windows (D11): quickstart --apply has proven the installation with its temporary
        # foreground server (/ready of that very process, doctor, relay) and stopped it; nothing serves now, so no
        # /ready check here. The next step is the foreground serve, bound to the announced installation.
        serve = follow_up(announced, [admin, "serve", "--profile", profile])
        report.update(ok=True, stage="complete", code=None, error=None,
                      ready={"ok": None, "code": "not_checked_windows_foreground", "status": None},
                      next={"serve": serve, "doctor": doctor, "undo": undo,
                            "uninstall": follow_up(announced, [admin, "uninstall"])})
        say("")
        say(f"Memory OS AI is installed (profile {profile}); quickstart --apply proved it with a temporary foreground "
            "server, now stopped. Start the service yourself, in the foreground (Ctrl+C stops it):")
        say(serve)
        say("  configured clients (restart them, then check that the memory-os-ai tools appear): "
            + ", ".join(item["client"] for item in extras["announced"]["clients"]))
        say("  check (with the service running):\n" + doctor)
        say("  undo:\n" + (undo or "quickstart --undo STAMP --with-service (no stamp was reported)"))
        say("  remove (your data is never deleted; this shows the plan, then run it again with --apply):\n"
            + report["next"]["uninstall"])
        try:
            target = os.path.join(again["work_dir"], "interactive-report.json")
            write_new(target, json.dumps(_public(report), indent=1, ensure_ascii=False))
            report["report_path"] = target
            say("  report: " + target)
        except OSError:
            report["report_path"] = None
        return report
    # ---- authenticated /ready, token read from its file
    token_path = extras["announced"]["token"]["path"]
    say(f"[3/3] authenticated {READY_URL} check...")
    seen = None
    for attempt in range(READY_ATTEMPTS):
        started = clock()
        seen = ready(READY_URL, token_path, expected_version=pin.get("version"))
        report["steps"].append({"step": "ready", "command": "GET " + READY_URL + " (Authorization from "
                                + token_path + ")", "returncode": seen.get("status"),
                                "elapsed_s": round(clock() - started, 3)})
        if seen.get("ok") or attempt == READY_ATTEMPTS - 1:
            break
        sleep(READY_PAUSE)
    report["ready"] = seen
    if not seen.get("ok"):
        return stop("failed", "ready_check_failed", f"ready_check_failed: {READY_URL} answered {seen.get('code')} "
                    f"(status {seen.get('status')})", kept=f"Inspect with {doctor}"
                    + (f"; roll back with: {undo}" if undo else ""))
    report.update(ok=True, stage="complete", code=None, error=None,
                  next={"doctor": doctor, "undo": undo,
                        "uninstall": follow_up(announced, [admin, "uninstall"]) + " (preview), then the same with "
                                     "--apply"})
    say("")
    say(f"Memory OS AI is installed and ready ({READY_URL}, profile {profile}).")
    say("  configured clients (restart them, then check that the memory-os-ai tools appear): "
        + ", ".join(item["client"] for item in extras["announced"]["clients"]))
    say("  next: " + report["next"]["doctor"])
    say("  undo: " + (undo or "quickstart --undo STAMP --with-service (no stamp was reported)") + "  |  remove: "
        + report["next"]["uninstall"] + " (your data is never deleted)")
    try:
        target = os.path.join(again["work_dir"], "interactive-report.json")
        write_new(target, json.dumps(_public(report), indent=1, ensure_ascii=False))
        report["report_path"] = target
        say("  report: " + target)
    except OSError:
        report["report_path"] = None
    return report


# ---------------------------------------------------------------- command line

def render(report: dict) -> str:
    """Human-readable report (``--json`` prints the whole structure)."""
    system, uv, cell, proof = report["system"], report["uv"], report["cell"], report["cell"]["proof"]
    interpreter, attested, release = report["interpreter"] or {}, report["sqlite_attestation"], report["release"]
    distribution = system["distribution"] or {}
    lines = [
        f"Memory OS AI bootstrap - {report['stage']} - writes: {report['writes'] if isinstance(report['writes'], str) else len(report['writes'])}"
        f" - network: {report['network']}",
        f"  bootstrap sha256 : {report['bootstrap']['sha256']}",
        f"  system           : {system['os']} {system['arch']}"
        + (f" ({distribution.get('id')} {distribution.get('version_id')})" if distribution else ""),
        f"  service manager  : {report['service_manager']['kind']} (available: {report['service_manager']['available']}, presence only)",
        f"  uv               : {uv['version'] or 'not read'} (minimum {uv['minimum']}) {uv['path'] or ''}",
        f"  route            : ({report['route']}) Python {interpreter.get('python')} {interpreter.get('probed') or interpreter.get('request') or ''}",
        f"  SQLite           : base {attested['base_interpreter']['version'] or 'declared ' + str(attested['base_interpreter']['declared'])}"
        f" | venv {attested['venv']['version'] or attested['venv']['state']} | server {attested['server']['state']}"
        f" (minimum {attested['minimum']})",
        f"  cell             : {cell['label']} (retained: {cell['retained']})",
        f"  proof state      : {proof['state']} [{proof['reason']}] - {proof['limit']}",
        f"  release          : {release['version'] or release['state']} "
        + (f"{release['wheel']['filename']} sha256 {release['wheel']['sha256']}" if release["wheel"] else "(no wheel pinned)"),
        "  lock             : " + (f"{report['lock']['profile']} / {report['lock']['constraints']} packages / sha256 "
                                     f"{report['lock']['sha256']}" if report["lock"] else "none"),
        f"  venv             : {report['venv']}",
        "  acquisitions (object | version | size in bytes | source | destination | when):",
    ]
    for item in report["acquisitions"]:
        lines.append(f"    - {item['object']} | {item['version'] or '-'} | {item['size'] if item['size'] is not None else 'unknown'}"
                     f" | {item['source']} | {item['destination']} | {item['when']}")
    lines.append(f"  bytes fetched by --apply: {report['download_bytes']}")
    for name, command in report["commands"].items():
        lines.append(f"  command [{name}]: {command}")
    for step in report.get("steps", []):
        lines.append(f"  step {step['step']}: return code {step['returncode']} in {step['elapsed_s']} s")
    if report.get("installed"):
        lines.append(f"  installed artifact: version {report['installed']['version']}, content digest "
                     f"{'matches' if report['installed']['ok'] else 'DOES NOT MATCH'} the pinned value")
    if report.get("quickstart"):
        lines.append(f"  quickstart preview (from the venv): ok={report['quickstart']['ok']}")
    lines += ["  notice: " + notice for notice in report["notices"]]
    lines += ["  REFUSED: " + blocker for blocker in report["blockers"]]
    if report.get("error"):
        lines.append("  FAILED: " + report["error"])
    if report.get("report_path"):
        lines.append("  report: " + report["report_path"])
    if report.get("next"):
        lines.append("  next (you launch it): " + report["next"])
    lines.append(f"  result: {'OK' if report['ok'] else 'NOT OK'}")
    return "\n".join(lines)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="memory_os_bootstrap.py", description="Memory OS AI bootstrap: preview by default "
                                "(no write, no network); --apply creates a durable venv through uv (never uvx).")
    p.add_argument("--uv", help="explicit path of the uv binary (>= 0.13.9); never looked up on PATH")
    p.add_argument("--profile", choices=PROFILES, help="install profile; no default")
    p.add_argument("--python", help="route (a): an existing durable interpreter (default: the one running this script)")
    p.add_argument("--cpython", metavar="X.Y", help="route (i): the standalone CPython named for this system and minor")
    p.add_argument("--venv", help=f"durable venv to create (default {DEFAULT_VENV})")
    p.add_argument("--work-dir", help="where the requirements file and the reports are written by --apply "
                   "(default: 'bootstrap' next to the venv)")
    p.add_argument("--wheelhouse", help="directory holding the pinned wheels: install offline, without any index")
    p.add_argument("--p9-manifest", help="LOCAL P9 manifest giving the proof state of this artifact (not signed)")
    p.add_argument("--clients", help="passed to the quickstart preview run from the venv")
    p.add_argument("--apply", action="store_true", help="create the venv and install (default: preview only)")
    p.add_argument("--acquire-cpython", action="store_true",
                   help="with --apply and --cpython: consent to the download of the named standalone CPython")
    p.add_argument("--json", action="store_true", help="print the whole report as JSON")
    p.add_argument("--interactive", action="store_true",
                   help="one-command install (lexical by default): complete preview, ONE [y/N] question read from "
                        "/dev/tty (no terminal: preview only), then venv, compared quickstart preview, quickstart "
                        "--apply and /ready; --clients overrides the detected clients")
    return p


def main(argv=None, *, pin=None, run=subprocess.run, environ=None, host=None, out=None, terminal=None, ready=None,
         which=None, sleep=time.sleep) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    options = parser().parse_args(arguments)
    out = sys.stdout if out is None else out
    if options.interactive:
        conflict = ("--apply" if options.apply else "--acquire-cpython" if options.acquire_cpython else
                    "--json" if options.json else None)
        if conflict:
            print(f"--interactive excludes {conflict}: it is the one-command install for a person at a terminal "
                  "(its single [y/N] confirmation creates the venv and consents to the listed CPython download); "
                  "use the preview / --apply route for scripts", file=sys.stderr)
            return 2
        options.replay = []
        report = interactive(options, pin=pin, run=run, environ=environ, host=host, out=out, terminal=terminal,
                             ready=ready, which=which, sleep=sleep)
        if report["ok"]:
            return 0
        return EXIT_NOT_CONFIRMED if report["stage"] in ("no-terminal", "declined") else 1
    if options.acquire_cpython and not (options.apply and options.cpython):
        print("--acquire-cpython is a consent given with --apply and --cpython X.Y", file=sys.stderr)
        return 2
    options.replay = [item for item in arguments if item != "--apply"]
    options.host = host
    plan = build_plan(options, pin=pin, run=run, environ=environ, host=host)
    report = apply_plan(plan, options, pin=pin, run=run, environ=environ) if options.apply else plan
    print(json.dumps(_public(report), indent=1, ensure_ascii=False) if options.json else render(report), file=out)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
