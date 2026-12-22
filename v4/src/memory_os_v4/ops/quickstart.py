"""``memory-os-admin quickstart``: guided first install (D1, owner Claude, Codex review/integration).

Target location: ``memory_os_v4/ops/quickstart.py``. Contract: QUICKSTART_CONTRACT_v1.md + Codex amendments Q1-Q6
(DISTRIBUTION_D1a_v1.md §1):
- Q1 ``preview`` writes NOTHING (no directory, token, journal, model, cache, download); reads only the configs of the
  chosen clients and the state of resources (provision.plan), never an assistant auth file.
- Q2 a download requires separate consent (``download_approved``); ``apply`` alone downloads nothing.
- Q3 ``undo`` restores only OUR entry, and only if it is still the one we wrote; otherwise refusal.
- Q4 never act on a service that is not ours (label + executable + token checked).
- Q5 backups 0700/0600; reports show only our entry, masked, without foreign configuration.
- Q6 demo on a unique ``memory-os-demo-<id>`` project, no collision, no replay of an uncertain write.
JSON clients: semantic merge of the ``memory-os-ai`` key only, atomic write preserving the mode. Zed (JSONC) and the
TOML clients (Codex, Grok): written only when there is no existing entry and the file is safe; otherwise refusal with
the snippet to apply by hand. Claude Code: ``claude mcp add --scope user`` (the CLI maintains ~/.claude.json).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile  # noqa: F401  (_winfs.mkstemp calls tempfile.mkstemp on POSIX; tests patch qs.tempfile)
import time
import re
import uuid
import platform  # noqa: F401  (read through ops/cell.py; install fixtures patch qs.platform.machine)
from pathlib import Path

from .. import _winfs
from . import cell, sqlite_runtime
from . import service as managers
from .clients import (
    CLIENTS,  # noqa: F401 (re-exported: qs.CLIENTS)
    platform_clients,
    SERVER,
    Client,
    ClientPathError,
    classify,
    client_notices,
    read_entry,
    relay_command,
    strict_loads,
)

DEFAULT_CLIENTS = ("claude-code", "codex")
JOURNAL_ROOT = Path("~/.local/state/memory-os/quickstart")
JOURNAL_SUBDIR = ".local/state/memory-os/quickstart"  # below the selected HOME
SENSITIVE = ("TOKEN", "KEY", "SECRET", "PASSWORD", "BEARER")


def parse_clients_arg(value, default=DEFAULT_CLIENTS):
    """The single ``--clients`` rule: absent or empty -> ``default``; otherwise an exact ``split(',')``.

    Nothing is stripped or case-folded: an inexact name stays in the tuple and is refused afterwards as
    an unknown client. ``scripts/memory_os_bootstrap.py`` (stdlib only) carries a copy of this rule.
    """
    return tuple(value.split(',')) if value else default


class QuickstartError(RuntimeError):
    """Refusal with a stable ``code`` (SETUP_4_1_0.md §11); the message never carries foreign text."""

    def __init__(self, message: str, code: str = "quickstart_refused"):
        super().__init__(message)
        self.code = code


# ---------- pure helpers ----------

def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"  # e.g. mode 000: a refusal for the caller, never a crash of a preview


def _read(path: Path) -> str:
    """Text of a client file with its line endings untouched (CRLF stays CRLF)."""
    return path.read_bytes().decode("utf-8")


def _eol(text: str | None) -> str:
    return "\r\n" if text and "\r\n" in text else "\n"


def _safe_path(path: Path, home: Path) -> None:
    """Reject redirection outside HOME and special files, including dangling links."""
    if not path.absolute().is_relative_to(home.absolute()):
        raise QuickstartError("Config path outside selected HOME")
    for parent in [path, *path.parents]:
        if parent == home.parent:
            break
        if _winfs.is_link(parent):
            raise QuickstartError("Symlink config path: manual setup required")
    if path.exists() and not path.is_file():
        raise QuickstartError("Config is not a regular file")
    if path.exists() and (path.stat().st_nlink != 1
                          or not _winfs.is_owned(path.stat(), path=path, effective=False)):
        raise QuickstartError("Config must be owned by this user with one link")


def _mask(entry: dict | None) -> dict | None:
    if not isinstance(entry, dict):
        return entry
    out = dict(entry)
    env = out.get("env")
    if isinstance(env, dict):
        out["env"] = {k: ("***" if any(s in k.upper() for s in SENSITIVE) else v) for k, v in env.items()}
    return out


def desired_entry(client: Client, python: str, env: dict[str, str]) -> dict:
    """Semantic entry we want for this client (no token: the relay reads its 0600 file)."""
    command, args = relay_command(python)
    env = {"MEMORY_V4_CLIENT_ID": client.key, **env}
    if client.fmt == "zed":
        return {"source": "custom", "command": command, "args": args, "env": env}
    if client.fmt in {"vscode", "claude-user"}:
        return {"type": "stdio", "command": command, "args": args, "env": env}
    if client.fmt == "copilot-json":   # VS Code on Linux: Copilot user configuration (all tools; approvals kept)
        return {"type": "stdio", "command": command, "args": args, "env": env, "tools": ["*"]}
    if client.fmt == "grok-toml":
        return {"command": command, "args": args, "env": env, "enabled": True}
    return {"command": command, "args": args, "env": env}


def _same(a: dict | None, b: dict | None) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def _entry_hash(entry: dict) -> str:
    # default=str: a TOML entry may hold a date; it is foreign, it only has to be hashable.
    return hashlib.sha256(json.dumps(entry, sort_keys=True, default=str).encode()).hexdigest()


def installation_identity(env: dict) -> str:
    """Destination identity: WHICH service an entry points to (URL + token file).

    It is not a proof of ownership: anyone can write these two values in a configuration.
    """
    document = {"url": env.get("MEMORY_V4_URL"), "token_file": env.get("MEMORY_V4_TOKEN_FILE")}
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()


def _port_state(port: int, *, timeout: float = 0.5) -> str:
    """``listening`` | ``free`` | ``unknown`` (``ops/service.py``: ``free`` is only a refused connection).

    A timeout, a permission error or any other failure of the probe is ``unknown``: it is never
    a free port, so it never lets an install start nor a stop be called confirmed.
    """
    return managers.port_state(port, timeout=timeout)


# ---------- recognised form, destination identity, proof of ownership (SETUP_4_1_0.md §5.2) ----------

RELAY_ARGS = ["-m", "memory_os_v4.ops.relay"]
RELAY_ENV = frozenset({"MEMORY_V4_CLIENT_ID", "MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR"})
INTERPRETER = re.compile(r"python(3(\.[0-9]+)?)?")
# Transport keys a client adds around command/args/env, with the only value we write for each.
# Transport keys a client format adds to the relay entry, each with the ONLY value we write. 4.1.3: "tools": ["*"]
# for the Copilot user configuration of VS Code on Linux (``copilot-json``); any other tools value is a loose form.
TRANSPORT_KEYS = {"type": "stdio", "source": "custom", "enabled": True, "tools": ["*"]}


# 4.3.0, W5: the interpreter of a relay entry on Windows (``python.exe`` of the venv, ``Scripts\\python.exe``), an
# absolute Windows path; Windows compares file names case-insensitively.
WINDOWS_INTERPRETER = re.compile(r"python(3(\.[0-9]+)?)?\.exe", re.IGNORECASE)


def windows_interpreter(command) -> bool:
    """Windows form of the interpreter check of ``relay_form`` (``ntpath``: the same answer on every host)."""
    import ntpath
    return (isinstance(command, str) and ntpath.isabs(command) and ntpath.splitdrive(command)[0] != ""
            and WINDOWS_INTERPRETER.fullmatch(ntpath.basename(command)) is not None)


def relay_form(entry) -> bool:
    """Strict recognised form: an ABSOLUTE interpreter running exactly ``-m memory_os_v4.ops.relay``.

    Anything else is a loose form, even when ``clients.classify`` calls it ``relay``: wrapper,
    foreign program, extra or leading argument, relative interpreter, console script, legacy
    script, an entry also carrying a URL, an extra variable. A form is not a proof of ownership.
    """
    if not isinstance(entry, dict) or set(entry) - {"command", "args", "env", *TRANSPORT_KEYS}:
        return False
    if any(key in entry and entry[key] != value for key, value in TRANSPORT_KEYS.items()):
        return False
    command = entry.get("command")
    if _winfs.WINDOWS:
        if not windows_interpreter(command):   # 4.3.0, W5: the interpreter is python.exe on Windows
            return False
    elif not isinstance(command, str) or not os.path.isabs(command) or not INTERPRETER.fullmatch(os.path.basename(command)):
        return False
    if entry.get("args") != RELAY_ARGS:
        return False
    env = entry.get("env", {})
    return isinstance(env, dict) and not set(env) - RELAY_ENV and all(isinstance(v, str) for v in env.values())


def entry_identity(entry) -> str | None:
    """Destination identity of an entry carrying both variables, else None. Not a proof of ownership."""
    env = entry.get("env") if isinstance(entry, dict) else None
    if not isinstance(env, dict):
        return None
    if not all(isinstance(env.get(key), str) for key in ("MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE")):
        return None
    return installation_identity(env)


def _private(path: Path, mode: int, *, directory: bool = False) -> bool:
    """Owned by this user, exact mode, not a link; a file must also have a single hard link."""
    try:
        info = path.lstat()
    except OSError:
        return False
    kind_ok = (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) and not _winfs.is_reparse(info)
    return (kind_ok and _winfs.is_private(info, mode=mode, path=path, effective=False)
            and (directory or info.st_nlink == 1))


def journal_trusted(directory: Path) -> bool:
    """Trusted journal (§6): private directory, private single-link files, no symbolic link on the path."""
    root = directory.parent
    if _winfs.is_link(directory) or any(_winfs.is_link(p) for p in [root, *root.parents]):
        return False
    try:
        root_info = root.lstat()
    except OSError:
        return False
    if (not stat.S_ISDIR(root_info.st_mode) or not _winfs.is_owned(root_info, path=root, effective=False)
            or _winfs.writable_by_others(root_info, path=root)):
        return False
    if not _private(directory, 0o700, directory=True):
        return False
    names = [name for name in ("journal.json", "install.json") if (directory / name).exists() or _winfs.is_link(directory / name)]
    return bool(names) and all(_private(directory / name, 0o600) for name in names)


def _trusted_journals(journal_root: Path):
    """(path of journal.json, document) for every trusted client journal, in path order."""
    for path, document, _ in _trusted_journal_files(journal_root):
        yield path, document


def _trusted_journal_files(journal_root: Path):
    """(path, document, SHA-256 of the bytes read) for every trusted client journal, in path order."""
    try:
        directories = sorted(p for p in journal_root.iterdir())
    except OSError:
        return
    if _winfs.is_link(journal_root):
        return
    for directory in directories:
        path = directory / "journal.json"
        if not journal_trusted(directory) or not path.is_file():
            continue
        try:
            data = path.read_bytes()
            document = json.loads(data.decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(document, dict) and isinstance(document.get("records"), list):
            yield path, document, hashlib.sha256(data).hexdigest()


def _record_digest(record: dict) -> str | None:
    """Digest of the entry a journal record applied; a 4.0.9 record holds the entry itself."""
    if "applied_entry_sha256" in record:
        value = record["applied_entry_sha256"]
        return value if isinstance(value, str) else None
    applied = record.get("applied_entry")
    return _entry_hash(applied) if isinstance(applied, dict) else None


def _record_proves(record: dict, client_key: str, digest: str, identity: str) -> bool:
    if not isinstance(record, dict) or record.get("client") != client_key or record.get("status") != "applied":
        return False
    if record.get("revoked") or _record_digest(record) != digest:
        return False
    if "applied_entry_sha256" in record:
        return record.get("installation_identity") == identity
    return entry_identity(record.get("applied_entry")) == identity  # 4.0.9 journal: the exact entry is the binding


def proof_of_ownership(journal_root: Path, client_key: str, entry, identity: str) -> list:
    """Trusted journals proving that THIS installation wrote ``entry`` for THIS client (maybe none)."""
    if not isinstance(entry, dict) or not relay_form(entry) or entry_identity(entry) != identity:
        return []
    digest = _entry_hash(entry)
    return [path for path, document in _trusted_journals(journal_root)
            if any(_record_proves(record, client_key, digest, identity) for record in document["records"])]


def revoke_proofs(journal_root: Path, client_key: str, digest: str, by: str, *, progress: list | None = None) -> int:
    """Durably revoke every record (same client, same digest) of every trusted journal; returns their count.

    A proof is consumed by the removal it authorises. Journals are rewritten in path order through
    ``_atomic_write`` (mode kept). A write failure propagates: revocations already written stay
    (they are never undone) and are counted in ``progress``.
    """
    done = progress if progress is not None else []
    for path, document, read_sha256 in _trusted_journal_files(journal_root):
        changed = False
        for record in document["records"]:
            if (isinstance(record, dict) and record.get("client") == client_key
                    and _record_digest(record) == digest and not record.get("revoked")):
                record.update(revoked=True, revoked_by=by)
                changed = True
        if changed:
            # The journal must still be the bytes this rewrite was built from (another run of the tool).
            _atomic_write(path, json.dumps(document, indent=1, ensure_ascii=False), expected=read_sha256)
            done.append(str(path))
    return len(done)


# ---------- client formats ----------

class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise _DuplicateKey("duplicate key")
    return dict(pairs)


def _json_has_duplicate_keys(text: str) -> bool:
    try:
        json.loads(text or "{}", object_pairs_hook=_no_duplicates)
    except _DuplicateKey:
        return True
    except ValueError:
        return False
    return False


def _dump_json(data, original: str | None) -> str:
    """Serialise keeping the indentation unit, the final newline and non-ASCII text of ``original``."""
    if original is None or not original.strip():
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    unit = re.search(r"\n([ \t]+)\S", original)
    text = json.dumps(data, indent=unit.group(1) if unit else None, ensure_ascii=False)
    return (text + ("\n" if original.endswith("\n") else "")).replace("\n", _eol(original))


def _toml_block(client: Client, entry: dict) -> str:
    lines = [f"[mcp_servers.{SERVER}]", f"command = {json.dumps(entry['command'])}", f"args = {json.dumps(entry['args'])}"]
    if client.fmt == "grok-toml":
        lines.append("enabled = true")
    lines.append(f"[mcp_servers.{SERVER}.env]")
    lines += [f"{json.dumps(k)} = {json.dumps(v)}" for k, v in entry.get("env", {}).items()]
    return "\n".join(lines) + "\n"


def _toml_candidate(client: Client, prior: str, entry: dict) -> tuple[str, str] | None:
    """(new text, appended text) when appending keeps the file valid, else None.

    The candidate is parsed BEFORE any write and accepted only if its data equal the previous
    data plus our entry; the previous bytes are a prefix of the new file.
    """
    import copy
    import tomllib
    appended = ("" if not prior or prior.endswith("\n") else "\n") + ("\n" if prior else "") + _toml_block(client, entry)
    appended = appended.replace("\n", _eol(prior))
    try:
        before = tomllib.loads(prior)
        after = tomllib.loads(prior + appended)
    except (ValueError, TypeError):
        return None
    expected = copy.deepcopy(before)
    servers = expected.setdefault("mcp_servers", {})
    if not isinstance(servers, dict) or SERVER in servers:
        return None
    servers[SERVER] = entry
    return (prior + appended, appended) if after == expected else None


def _json_key(client: Client) -> str:
    return {"vscode": "servers", "zed": "context_servers"}.get(client.fmt, "mcpServers")


def _entry_in_text(client: Client, text: str) -> dict | None:
    """Our server entry inside a copy of a JSON client file (used to read a private backup)."""
    from .clients import _jsonc
    data = _jsonc(text) if client.fmt == "zed" else strict_loads(text or "{}")
    servers = data.get(_json_key(client), {}) if isinstance(data, dict) else {}
    entry = servers.get(SERVER) if isinstance(servers, dict) else None
    return entry if isinstance(entry, dict) else None


# ---------- preview (Q1: zero writes) ----------

def preview(*, home: Path, python: str, env: dict[str, str], clients: tuple[str, ...] = DEFAULT_CLIENTS,
            port: int = 8765, token_file: Path | None = None, provision_plan: dict | None = None,
            replace_existing: tuple[str, ...] = (), journal_root: Path | None = None) -> dict:
    """Read-only plan. ``provision_plan`` = result of provision.plan() (computed by the caller, without network).

    An existing entry that is not exactly ours is never replaced silently (§5.2): only a strict
    relay form pointing to this installation AND proven by a trusted journal is replaced without
    asking; everything else needs the client named in ``replace_existing``. TOML is never rewritten.
    """
    selected = [c for c in platform_clients() if c.key in clients]
    unknown = sorted(set(clients) - {c.key for c in selected})
    stray = sorted(set(replace_existing) - set(clients))
    if stray:
        raise QuickstartError("Consent names a client that is not selected: " + ", ".join(stray),
                              code="client_consent_unselected")
    journal_root = journal_root or home / JOURNAL_SUBDIR
    token_file = token_file or home / ".config/memory-os/http.token"
    token_state = "absent"  # noqa: S105 - a state, not a credential
    if _winfs.WINDOWS:   # 4.3.0 W7-FIX: no mode bits on Windows; the token is judged by its private DACL
        token_state = windows_token_state(token_file)
    elif token_file.exists():
        mode = token_file.stat().st_mode & 0o777
        token_state = "ok" if mode == 0o600 else f"bad-permissions:{oct(mode)}"
    disk_free = shutil.disk_usage(home).free
    identity = installation_identity(env)
    plan_clients = []
    for c in selected:
        want = desired_entry(c, python, env)
        try:
            path = c.config_path(home)
        except ClientPathError as exc:
            plan_clients.append({"client": c.key, "name": c.name, "path": None, "file_sha256": None,
                                 "current_class": "absent", "desired": _mask(want),
                                 "desired_sha256": _entry_hash(want),
                                 "installation_identity": identity, "current_identity": None,
                                 "ownership": "unproven",
                                 "action": "refuse-" + exc.code.replace("_", "-"),
                                 "refusal_code": exc.code, "refusal": str(exc), "note": c.note})
            if _winfs.WINDOWS:
                from .clients import windows_snippet
                plan_clients[-1]["manual_snippet"] = windows_snippet(c, python, env)   # W5: what to paste
            continue
        _safe_path(path, home)
        state, current = read_entry(c, home)
        kind = classify(current)
        current_identity = entry_identity(current)
        proven = bool(current) and bool(proof_of_ownership(journal_root, c.key, current, identity))
        raw = None
        if path.exists():
            try:
                raw = _read(path)
            except (OSError, ValueError):
                raw = None
        if raw is not None and not c.fmt.endswith("toml") and c.fmt != "zed" and _json_has_duplicate_keys(raw):
            action = "refuse-json-duplicate-keys"  # at any level: a duplicate could mask an entry
        elif state == "unreadable":
            action = "refuse-unreadable"
        elif _same(current, want):
            action = "unchanged"
        elif c.fmt == "zed" and raw is not None and _is_jsonc(raw):
            action = "refuse-jsonc-manual"  # comments: never rewrite the user's file
        elif c.fmt.endswith("toml"):
            if current is not None:
                action = "refuse-toml-existing-manual"  # never rewritten, no consent possible
            elif _toml_candidate(c, raw or "", want) is None:
                action = "refuse-toml-structure-manual"
            else:
                action = "create"
        elif raw is not None and c.fmt != "zed" and _json_has_duplicate_keys(raw):
            action = "refuse-json-duplicate-keys"
        elif current is None:
            action = "create"
        elif c.key in replace_existing:
            action = "replace"  # named consent for this client only
        elif kind == "relay" and current_identity == identity:
            action = "replace" if proven else "refuse-existing-relay-unproven"
        elif kind == "relay":
            action = "refuse-existing-relay-other-installation"
        else:
            action = "refuse-existing-" + kind
        plan_clients.append({"client": c.key, "name": c.name, "path": str(path), "file_sha256": _sha(path),
                             "current_class": kind, "desired": _mask(want),
                             "desired_sha256": _entry_hash(want),
                             "installation_identity": identity, "current_identity": current_identity,
                             "ownership": "journal" if proven else "unproven",
                             "action": action, "note": c.note})
    return {"version": 1, "created_at": time.time(), "platform": sys.platform, "python": python,
            "unknown_clients": unknown, "disk_free_bytes": disk_free, "port": port, "port_state": _port_state(port),
            "token": {"path": str(token_file), "state": token_state},
            "provision": provision_plan, "clients": plan_clients,
            "downloads_required_bytes": (provision_plan or {}).get("download_bytes", 0),
            "writes": "none (preview)"}


def windows_token_state(token_file) -> str:
    """4.3.0 W7-FIX, Windows only: the state of an existing token file, judged like ``ops/auth.read_secret_file`` and
    the private client files of W5: ``ok`` only for a regular file (no link, no reparse point) with a single link whose
    DACL is the private one of ``_winfs`` (owner = this user, protected, exactly one ACE: full access to this user;
    ``_winfs.owner_fields_private``). Otherwise ``bad-acl:<reason>`` (kind, link count or owner fields: metadata only,
    never the content). ``absent`` when nothing stands at the path (not even a link). Read through ``target_identity``,
    the identity the plan digest binds (``write_targets``), so the state and that identity come from the same rule."""
    identity = target_identity(token_file)
    if identity is None:
        return "absent"
    if identity.get("kind") != "file":
        return f"bad-acl:{identity.get('kind')}"
    if identity.get("nlink") != 1:
        return f"bad-acl:links={identity.get('nlink')}"
    if not _winfs.owner_fields_private(identity, mode=0o600):
        return "bad-acl:" + ("owner" if identity.get("acl") == "private" else f"acl={identity.get('acl')}")
    return "ok"


def _is_jsonc(raw: str) -> bool:
    try:
        json.loads(raw or "{}")
    except ValueError:
        return True
    return False


# ---------- client writes ----------

class _Sentinel:
    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return self.name


ABSENT = _Sentinel("ABSENT")        # the target must not exist at the last moment
UNGUARDED = _Sentinel("UNGUARDED")  # only a journal file inside a fresh private directory created by THIS run
_ANY = _Sentinel("ANY")             # (callers of _write_client only) no preview digest to compare with
JOURNAL_FILES = frozenset({"journal.json", "install.json", "uninstall.json"})
_FRESH_JOURNALS: set[str] = set()   # directories created by new_journal() in this process; only ever added to


class RemovalUnconfirmed(QuickstartError):
    """The ``claude`` CLI returned zero but the file read back does not hold the expected state."""

    def __init__(self, message: str = "claude CLI returned zero but the expected entry state is not confirmed"):
        super().__init__(message)


class EntryChanged(QuickstartError):
    """The target is no longer the one the caller was authorised to change; nothing was written."""

    def __init__(self, message: str = "The memory-os-ai entry changed; it is not removed"):
        super().__init__(message, code="client_entry_changed")


def _expected_of(digest: str | None):
    """Expectation for a target whose bytes were read with digest ``digest`` (None: there was no file)."""
    return ABSENT if digest is None else digest


def _read_verified(path: Path) -> bytes | None:
    """THE last-look read, shared by every mutation path. It NEVER follows a link.

    Returns None when ``lstat`` says the name does not exist (a dangling symbolic link is not
    absent), or the bytes of a regular file with a single hard link, read through a descriptor
    opened with ``O_NOFOLLOW | O_NONBLOCK`` whose identity (device, inode) is the one ``lstat`` saw
    before and still sees after the read. Any other object (symbolic link, directory, FIFO,
    several hard links, a file swapped during the read) raises ``EntryChanged``.
    """
    changed = EntryChanged("The target is not the plain file expected; nothing written")
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise changed from None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise changed
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)  # never blocks on a FIFO
    except OSError:
        raise changed from None
    try:
        opened = os.fstat(fd)
        blocks = []
        while True:
            block = os.read(fd, 1 << 16)
            if not block:
                break
            blocks.append(block)
    except OSError:
        raise changed from None
    finally:
        os.close(fd)
    try:
        after = os.lstat(path)
    except OSError:
        raise changed from None
    if (len({(info.st_dev, info.st_ino) for info in (before, opened, after)}) != 1
            or not stat.S_ISREG(after.st_mode) or after.st_nlink != 1):
        raise changed
    return b"".join(blocks)


def _verify_target(path: Path, expected) -> None:
    """Last look at the target, immediately before ``os.replace`` (see ``_read_verified``).

    ``ABSENT``: the name must not exist. A digest: a plain single-link file with exactly these
    bytes. ``UNGUARDED``: absent, or a plain single-link file. Otherwise ``EntryChanged``.
    """
    data = _read_verified(path)
    if expected is UNGUARDED:
        return
    found = ABSENT if data is None else hashlib.sha256(data).hexdigest()
    if found != expected:
        raise EntryChanged("The target changed while the write was prepared; nothing written")


_UNSET = _Sentinel("UNSET")


def _claude_guard(client: Client, home: Path, *, file_sha256=_UNSET, entry_sha256=_UNSET, name_absent=False):
    """Pre-command check for Claude Code, immediately before EACH mutating ``claude mcp`` command.

    Same last look as every other mutation (``_read_verified``: never follows a link; a dangling
    link, a directory, a FIFO or a multi-link file is refused), then, on the bytes just read:
    ``file_sha256`` (None: the file must not exist), ``entry_sha256`` (our entry must be exactly
    this one), ``name_absent`` (our name must not be in the user-scope table; true absence of the
    file qualifies). Returns our current entry. Any mismatch raises ``EntryChanged``: no further
    command is run and what is there is left as it is.
    """
    path = client.config_path(home)
    data = _read_verified(path)
    if file_sha256 is not _UNSET and (None if data is None else hashlib.sha256(data).hexdigest()) != file_sha256:
        raise EntryChanged("The client file changed since the preview; nothing written")
    entry = None
    if data is not None and data.strip():
        try:
            # Strict: a duplicated key at ANY level is refused (a second ``mcpServers`` table or a second
            # ``memory-os-ai`` key could mask an entry behind the last value).
            document = strict_loads(data.decode("utf-8"))
            servers = document.get(_json_key(client), {}) if isinstance(document, dict) else None
            if not isinstance(servers, dict):
                raise ValueError("unexpected server table")
            present = SERVER in servers  # KEY MEMBERSHIP: a null value is a present name, not an absence
            entry = servers.get(SERVER)
        except (ValueError, RecursionError):
            raise EntryChanged("The client file is no longer readable; nothing written") from None
    else:
        present = False
    if name_absent and present:
        raise EntryChanged("A memory-os-ai entry appeared before the claude command; nothing written")
    if present and not isinstance(entry, dict):
        raise EntryChanged("The memory-os-ai entry is not an object; nothing written")
    if entry_sha256 is not _UNSET and (not isinstance(entry, dict) or _entry_hash(entry) != entry_sha256):
        raise EntryChanged()
    return entry


def _atomic_write(path: Path, text: str, *, expected) -> None:
    """Prepare first, verify last, then replace. ``expected`` is REQUIRED and explicit:

    - a SHA-256 hex string: the target must still have exactly these bytes;
    - ``ABSENT``: the target must not exist;
    - ``UNGUARDED``: accepted only for ``journal.json`` / ``install.json`` / ``uninstall.json`` inside a
      private 0700 directory that ``new_journal`` created in this very run; anywhere else it is refused.

    There is no default and no state shared between calls: a forgotten expectation is a
    ``TypeError``, never an unprotected write. The temporary file is fully prepared (write, flush,
    fsync, close, chmod) BEFORE the target is looked at one last time; the comparison is the very
    last step, with nothing but ``os.replace`` after it. A mismatch unlinks the temporary file
    and raises ``EntryChanged``. A target that is a symbolic link, not a regular file, or has
    several hard links is refused before the preparation AND at the last look (``_verify_target``,
    which uses ``lstat`` and ``O_NOFOLLOW``): every alias of a file is either the same single-link
    path or a refusal, including one that appears while the temporary file is prepared.
    """
    if _winfs.is_link(path) or (path.exists() and not path.is_file()):
        raise QuickstartError("Unsafe write target")
    if path.exists() and path.stat().st_nlink != 1:
        raise QuickstartError("Unsafe write target: several hard links")
    if expected is UNGUARDED:
        directory = path.parent
        if (path.name not in JOURNAL_FILES or str(directory.resolve()) not in _FRESH_JOURNALS
                or not _private(directory, 0o700, directory=True)):
            raise QuickstartError("Unguarded write refused outside a fresh private journal of this run")
    elif expected is not ABSENT and not (isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{64}", expected)):
        raise QuickstartError("Invalid write expectation")
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = _winfs.mkstemp(dir=path.parent, prefix=f".{path.name}.")  # Windows: private, binary
    try:
        try:
            stream = os.fdopen(fd, "w", encoding="utf-8", newline="")
        except BaseException:
            try:
                os.close(fd)                        # never leaked: on Windows it would keep tmp from being removed
            except OSError:
                pass                                # already closed by io.open's own cleanup
            raise
        with stream as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        # The last look (never follows a link), then nothing but os.replace. Windows: a target held open elsewhere
        # is retried, then file_busy (E3); the last look runs again before EVERY attempt.
        _winfs.replace(tmp, path, before=lambda: _verify_target(path, expected))
        _winfs.sync_dir(path.parent)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _claude(argv: list[str], home: Path, *, run) -> int | None:
    """Run the ``claude`` CLI against the selected HOME; only its return code is kept (None: timeout)."""
    if _winfs.WINDOWS and run is subprocess.run:
        return _claude_windows(argv, home)
    try:
        return run(["claude", *argv], capture_output=True, text=True, timeout=30,
                   env={**os.environ, "HOME": str(home)}).returncode
    except subprocess.SubprocessError:
        return None


def claude_add_args(entry: dict) -> list[str]:
    """The arguments of ``claude mcp add`` for ``entry`` (those ``_claude_add`` passes), for the Windows preflight."""
    flags = [x for k, v in entry.get("env", {}).items() for x in ("--env", f"{k}={v}")]
    return ["mcp", "add", "--scope", "user", "--transport", "stdio", *flags, SERVER, "--",
            entry["command"], *entry["args"]]


def _claude_windows(argv: list[str], home: Path) -> int | None:
    """Windows (4.3.0, W5): ``claude`` resolved by PATH and PATHEXT (absolute directories only), an ``.exe`` run
    directly, a ``.cmd`` through ``cmd.exe /d /s /c`` after its arguments are checked, never a ``.ps1``; in a Job
    Object, waited by steps of 0.5 s (``ops/winproc.py``). Node reads the profile from ``USERPROFILE``: it is set to
    the selected HOME, as ``HOME`` is on POSIX. A command that cannot be run safely: ``QuickstartError`` with its
    code, nothing run."""
    from . import winproc
    from .clients import windows_paste
    resolution = winproc.resolve_cli("claude", environ=os.environ)
    paste = windows_paste("claude", argv)
    try:
        return winproc.run_cli(resolution, argv, env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
                               paste=paste)
    except winproc.CliRefused as exc:
        raise QuickstartError(str(exc), code=exc.code) from None


def _claude_add(client: Client, home: Path, entry: dict, *, run, file_sha256=_UNSET) -> int | None:
    """``claude mcp add`` of ``entry``, guarded immediately before the command: our name must be ABSENT
    from a verified plain file, or the file truly absent (an entry or an object put there by someone
    else is never replaced)."""
    _claude_guard(client, home, file_sha256=file_sha256, name_absent=True)
    flags = [x for k, v in entry.get("env", {}).items() for x in ("--env", f"{k}={v}")]
    return _claude(["mcp", "add", "--scope", "user", "--transport", "stdio", *flags, SERVER, "--",
                    entry["command"], *entry["args"]], home, run=run)


def _write_client(client: Client, home: Path, entry: dict, *, run=subprocess.run,
                  expected_file_sha256=_ANY, produced: list | None = None) -> str:
    """Write OUR entry; the target is verified immediately before each mutation.

    JSON / TOML: the candidate is built from the bytes read here, whose digest must be
    ``expected_file_sha256`` when one is given (None: no file); the temporary file is prepared,
    and the target must still have the digest of those bytes at the last moment before
    ``os.replace`` (``_atomic_write``). Claude Code: ``_claude_guard`` runs immediately before
    ``claude mcp remove`` (file digest of the preview, else the entry found) and before every
    ``claude mcp add`` (our name absent): the add of a create, the add after a remove, and the
    best-effort return to a previous entry. Any mismatch raises ``EntryChanged``: no further command.
    """
    path = client.config_path(home)
    _safe_path(path, home)
    if client.fmt == "claude-user":
        preview_sha = _UNSET if expected_file_sha256 is _ANY else expected_file_sha256
        existing = _claude_guard(client, home, file_sha256=preview_sha)
        if existing is not None:
            # Immediately before the remove: the file of the preview, and the entry just read.
            _claude_guard(client, home, file_sha256=preview_sha, entry_sha256=_entry_hash(existing))
            if _claude(["mcp", "remove", "--scope", "user", SERVER], home, run=run) != 0:
                raise QuickstartError("claude mcp remove refused; previous entry retained")
            code = _claude_add(client, home, entry, run=run)
        else:
            code = _claude_add(client, home, entry, run=run, file_sha256=preview_sha)
        if code != 0:
            if existing is not None and relay_form(existing) and existing != entry:
                # Best effort: put back a previous entry of OUR strict form (no secret, plain shape).
                # Any other previous entry stays in the private backup only: the CLI cannot express it.
                try:
                    _claude_add(client, home, existing, run=run)
                except EntryChanged:
                    pass  # someone wrote an entry or put another object meanwhile: theirs stays
            raise QuickstartError(f"claude mcp add failed ({code})")
        return "claude-cli"
    try:
        data_bytes = path.read_bytes()
    except FileNotFoundError:
        data_bytes = None
    built_from = None if data_bytes is None else hashlib.sha256(data_bytes).hexdigest()
    if expected_file_sha256 is not _ANY and built_from != expected_file_sha256:
        raise EntryChanged("The client file changed since the preview; nothing written")
    raw = None if data_bytes is None else data_bytes.decode("utf-8")
    if client.fmt.endswith("toml"):
        candidate = _toml_candidate(client, raw or "", entry)
        if candidate is None:
            raise QuickstartError("TOML structure cannot be extended safely; apply the snippet by hand")
        if produced is not None:  # digest of the bytes WE produce, taken before they are written
            produced.append(hashlib.sha256(candidate[0].encode("utf-8")).hexdigest())
        _atomic_write(path, candidate[0], expected=_expected_of(built_from))
        return "toml-append"
    if raw is not None and _json_has_duplicate_keys(raw):
        raise QuickstartError("JSON config with duplicate keys; edit it by hand")
    data = strict_loads(raw or "{}") if raw is not None else {}
    servers = data.setdefault(_json_key(client), {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or (SERVER in servers and not isinstance(servers[SERVER], dict)):
        raise QuickstartError("Unexpected server table or entry; edit the file by hand")
    servers[SERVER] = entry
    text = _dump_json(data, raw)
    if produced is not None:  # digest of the bytes WE produce, taken before they are written
        produced.append(hashlib.sha256(text.encode("utf-8")).hexdigest())
    _atomic_write(path, text, expected=_expected_of(built_from))
    return "json-merge"


def _expect(entry, expected_sha256: str | None) -> None:
    if expected_sha256 is not None and (not isinstance(entry, dict) or _entry_hash(entry) != expected_sha256):
        raise EntryChanged()


def removal_text(client: Client, home: Path, *, previous: dict | None = None,
                 toml_appended: str | None = None, expected_sha256: str | None = None) -> str | None:
    return _removal(client, home, previous=previous, toml_appended=toml_appended,
                    expected_sha256=expected_sha256)[1]


def _removal(client: Client, home: Path, *, previous: dict | None = None, toml_appended: str | None = None,
             expected_sha256: str | None = None) -> tuple[str | None, str | None]:
    """(text read, text to write): the file after OUR entry is removed (or ``previous`` put back).

    ``expected_sha256``: digest of the entry the caller may remove. It is compared with the entry
    found IN THE TEXT READ HERE, the very text the candidate is built from: an entry that changed
    since the authorisation raises ``EntryChanged`` and nothing is written. Both are None for Claude Code.

    Computed and VALIDATED before anything is written or revoked; raises ``QuickstartError`` when
    the removal cannot be done without touching foreign content: JSON with duplicate keys, a TOML
    whose result does not parse back to the previous data minus our entry, a previous entry the
    ``claude`` CLI cannot express (only our own strict relay form is put back through it).
    """
    path = client.config_path(home)
    _safe_path(path, home)
    if client.fmt == "claude-user":
        if previous is not None and not relay_form(previous):
            raise QuickstartError("The previous Claude Code entry cannot be restored through the claude CLI; "
                                  "it is kept in the private backup of the journal: restore it by hand")
        _claude_guard(client, home, **({} if expected_sha256 is None else {"entry_sha256": expected_sha256}))
        return None, None
    text = _read(path)
    if client.fmt.endswith("toml"):
        # Only absent entries can be appended; remove their exact text or table spans,
        # leaving unrelated TOML/application edits intact.
        import copy
        import tomllib
        if previous is not None:
            raise QuickstartError("Existing TOML entry was not eligible for automatic apply")
        if toml_appended and text.count(toml_appended) == 1:
            candidate = text.replace(toml_appended, "", 1)
        else:
            retained, skipping = [], False
            for line in text.splitlines(keepends=True):
                if line.lstrip().startswith("["):
                    header = line.strip().split("#", 1)[0].strip()
                    skipping = header in {f"[mcp_servers.{SERVER}]", f"[mcp_servers.{SERVER}.env]"}
                if not skipping:
                    retained.append(line)
            candidate = "".join(retained)
        try:
            expected = copy.deepcopy(tomllib.loads(text))
            servers = expected.get("mcp_servers")
            if not isinstance(servers, dict) or SERVER not in servers:
                raise ValueError("entry not in the expected table")
            _expect(servers[SERVER], expected_sha256)
            del servers[SERVER]
            after = tomllib.loads(candidate)
            if not servers and "mcp_servers" not in after:
                del expected["mcp_servers"]
            if after != expected:
                raise ValueError("removal would change foreign content")
        except EntryChanged:
            raise
        except (ValueError, TypeError):
            raise QuickstartError("TOML entry cannot be removed safely; edit the file by hand") from None
        return text, candidate
    if _json_has_duplicate_keys(text):
        raise QuickstartError("JSON config with duplicate keys; edit it by hand")
    data_cfg = strict_loads(text or "{}")
    servers = data_cfg.setdefault(_json_key(client), {}) if isinstance(data_cfg, dict) else None
    if not isinstance(servers, dict):
        raise QuickstartError("Unexpected server table; edit the file by hand")
    _expect(servers.get(SERVER), expected_sha256)
    if previous is None:
        servers.pop(SERVER, None)
    else:
        servers[SERVER] = previous
    return text, _dump_json(data_cfg, text)


def remove_client_entry(client: Client, home: Path, *, run=subprocess.run, previous: dict | None = None,
                        toml_appended: str | None = None, expected_sha256: str | None = None) -> None:
    """Semantic removal of OUR entry (or return to ``previous``); everything else in the file is kept.

    Never a restore of the backup: what was written to the file since is preserved. JSON keeps
    its formatting; TOML loses exactly the text we appended when it is still there, else the
    span of our two tables. The candidate is validated before the write, and the entry is
    re-checked against ``expected_sha256`` on the bytes the write is built from (compare, then
    write): an entry changed meanwhile, even during the revocation, raises ``EntryChanged``.
    """
    original, candidate = _removal(client, home, previous=previous, toml_appended=toml_appended,
                                   expected_sha256=expected_sha256)
    if client.fmt == "claude-user":
        # ``_removal`` has just run the guard on the expected entry: immediately before the remove.
        if _claude(["mcp", "remove", "--scope", "user", SERVER], home, run=run) != 0:
            raise QuickstartError("claude mcp remove failed; entry retained")
        if previous:
            # Revalidated immediately before the restoring add: our name must be absent.
            if _claude_add(client, home, previous, run=run) != 0:
                raise QuickstartError("claude mcp add failed; previous entry kept in the private backup")
        # A zero return code is not the state: the file is read back, and only the expected state
        # (our entry gone, or exactly ``previous`` back) is a removal or a restoration.
        state, now = read_entry(client, home)
        gone = previous is None and now is None and state in {"ok", "missing-config"}
        back = (previous is not None and state == "ok" and isinstance(now, dict)
                and _entry_hash(now) == _entry_hash(previous))
        if not (gone or back):
            raise RemovalUnconfirmed()
        return
    path = client.config_path(home)
    # Prepare first, verify last: the target must still be the bytes the candidate was built from.
    _atomic_write(path, candidate, expected=hashlib.sha256(original.encode("utf-8")).hexdigest())


def _missing_parents(path: Path, home: Path) -> list:
    """Directories below HOME that do not exist yet on the way to ``path``, deepest first."""
    missing = []
    for parent in path.parents:
        if parent == home or not parent.is_relative_to(home):
            break
        try:
            os.lstat(parent)
        except FileNotFoundError:
            missing.append(str(parent))
        except OSError:
            break
        else:
            break
    return missing


def created_file(record, path: Path) -> str | None:
    """Digest of the client file THIS record created, when the file on disk is still exactly that file.

    Undo option (b), 4.1.1: a client file is removed only when the install journal attests both
    facts: the file did not exist before the install (``file_absent_before``, written before the
    write) and the bytes on disk are the bytes the install itself PRODUCED
    (``file_created_sha256``: computed from the text before it was written, journaled only if
    the file read back after the write was exactly that text). A file that existed before, a
    record of an older journal, a file written by the ``claude`` CLI, a file changed by anyone
    since our write: None, and the entry is removed semantically as before, the file staying
    in place.
    """
    if not isinstance(record, dict) or record.get("status") != "applied" or record.get("file_absent_before") is not True:
        return None
    if record.get("method") not in {"json-merge", "toml-append"}:
        return None  # only a file whose every byte this code produced
    digest = record.get("file_created_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or record.get("path") != str(path):
        return None
    return digest if _plist_is(path, digest) else None


def remove_created_file(record, path: Path, home: Path, journal_dir: Path, name: str) -> dict | None:
    """Take the client file this record created out of the client's directory; None when it is not removable.

    The file is MOVED into the private journal (same last look and rename as a service
    definition: plain single-link file with the journaled digest, not following a link), so
    it is gone for the client and its bytes are kept. The directories the install created for
    it are removed when, and only when, they are empty real directories.

    Residual window, declared: the digest is checked by path and the rename follows it, as two
    system calls. A writer that replaces the file between that check and the rename has its
    file moved into the journal (recoverable there, not destroyed). This is the same window as
    for a service definition; it is narrowed, not closed.
    """
    digest = created_file(record, path)
    if digest is None:
        return None
    try:
        _safe_path(path, home)
    except QuickstartError:
        return None
    moved = _move_plist(path, journal_dir, digest, name)
    if moved is None:
        return None
    removed = []
    recorded = record.get("dirs_absent_before")
    for index, text in enumerate(recorded if isinstance(recorded, list) else []):
        expected = path.parents[index] if index < len(path.parents) else None
        if not isinstance(text, str) or expected is None or text != str(expected) or expected == home \
                or not expected.is_relative_to(home):
            break  # only the chain of parents of this very file, below HOME
        try:
            info = os.lstat(expected)
            if not stat.S_ISDIR(info.st_mode) or not _winfs.is_owned(info, path=expected, effective=False):
                break
            os.rmdir(expected)  # refuses a directory that is not empty: whatever was added since stays
        except OSError:
            break
        removed.append(text)
    return {"file": "removed-created-by-install", "file_moved_to": moved, "dirs_removed": removed}


def created_file_record(journal_root: Path, client_key: str, digest: str, identity: str, path: Path):
    """The trusted, unrevoked journal record proving this entry AND attesting the file as created by us."""
    for _, document in _trusted_journals(journal_root):
        for record in document["records"]:
            if _record_proves(record, client_key, digest, identity) and created_file(record, path) is not None:
                return record
    return None


def backup_client_file(path: Path, backup: Path) -> str:
    """Verbatim private copy (0600, fsync) taken before a write; returns its SHA-256.

    The only place where a pre-existing secret of the file may survive: never shown, never
    copied into a journal, quoted by path with ``backup_may_hold_secrets``.
    """
    if _winfs.WINDOWS:
        # Windows (4.3.0, W1): chmod cannot make a copy private; the copy is a NEW file created with the private
        # DACL of the current user (``_winfs.open``), exclusively and without following a link, then given the
        # source's dates as copy2 does.
        data = path.read_bytes()
        fd = _winfs.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        shutil.copystat(path, backup)
        return _sha(backup)
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)
    with backup.open('rb') as stream:
        os.fsync(stream.fileno())
    return _sha(backup)


def apply_clients(plan: dict, *, home: Path, python: str, env: dict[str, str], journal_root: Path | None = None,
                  run=subprocess.run, journal_dir: Path | None = None) -> dict:
    """Writes the client entries from the preview (Q3/Q5). Refuses any file modified since the preview.

    The journal binds client, entry and installation (``applied_entry_sha256``,
    ``installation_identity``) and never holds a previous entry in clear: only its class and digest.
    """
    if plan.get("unknown_clients"):
        raise QuickstartError("Unknown clients; re-preview with explicit supported choices")
    for item in plan["clients"]:
        client = next(c for c in platform_clients() if c.key == item["client"])
        if _entry_hash(desired_entry(client, python, env)) != item['desired_sha256']:
            raise QuickstartError("Desired entry changed since preview")
    jdir = journal_dir or new_journal(journal_root or home / JOURNAL_SUBDIR)
    stamp = jdir.name
    journal = jdir / "journal.json"
    records = []
    identity = installation_identity(env)
    def persist():
        _atomic_write(journal, json.dumps({"version": 1, "stamp": stamp, "records": records},
                                         indent=1, ensure_ascii=False), expected=UNGUARDED)
        journal.chmod(0o600)
    persist()
    for item in plan["clients"]:
        client = next(c for c in platform_clients() if c.key == item["client"])
        if item["action"].startswith("refuse") and item.get("path") is None:
            records.append({"client": client.key, "path": None, "action": item["action"],
                            "status": item["action"]})
            continue
        try:
            path = client.config_path(home)
        except ClientPathError as exc:
            raise QuickstartError(str(exc), code=exc.code) from None
        if str(path) != item["path"]:
            raise QuickstartError("Preview path differs from client registry")
        _safe_path(path, home)
        rec = {"client": client.key, "path": str(path), "action": item["action"], "status": "skipped"}
        if item["action"] == "unchanged" or item["action"].startswith("refuse"):
            rec["status"] = item["action"]
            records.append(rec)
            continue
        if _sha(path) != item["file_sha256"]:
            rec["status"] = "conflict-file-changed-since-preview"
            records.append(rec)
            continue
        _, before = read_entry(client, home)
        if path.exists():
            backup = jdir / f"{client.key}.bak"
            rec["backup"] = str(backup)
            rec["backup_sha256"] = backup_client_file(path, backup)
            rec["backup_may_hold_secrets"] = True
        elif client.fmt != "claude-user":
            # 4.1.1, undo option (b): the file does not exist before this install writes it. Journaled
            # BEFORE the write, with the directories the write will create. The digest added after
            # the write is the digest of the bytes THIS code produced, not of whatever is on disk.
            # Claude Code is excluded: ``~/.claude.json`` is written by the ``claude`` CLI, the
            # provenance of its whole content is not established here, so it keeps the semantic
            # removal (``claude mcp remove``) and is not taken away as a file.
            rec["file_absent_before"] = True
            rec["dirs_absent_before"] = _missing_parents(path, home)
        want = desired_entry(client, python, env)
        if before is not None:
            rec["previous_class"] = classify(before)
            rec["previous_entry_sha256"] = _entry_hash(before)
        rec["applied_entry"] = want  # our own entry: no secret, and the binding a 4.0.9 journal relied on
        rec["applied_entry_sha256"] = _entry_hash(want)
        rec["installation_identity"] = identity
        if client.fmt.endswith("toml"):
            candidate = _toml_candidate(client, _read(path) if path.exists() else "", want)
            if candidate is not None:
                rec["toml_appended"] = candidate[1]
        records.append(rec)
        rec["status"] = "pending"  # write-ahead evidence survives CLI/write failure
        persist()
        if _sha(path) != item["file_sha256"]:
            rec["status"] = "conflict-file-changed-since-preview"
            persist()
            continue
        if before is not None:
            # A replace REMOVES the entry in place: the proof of that entry is consumed here, like by an
            # undo or an uninstall, so the old entry re-created later by hand is never ours again.
            try:
                rec["revoked_journals"] = revoke_proofs(jdir.parent, client.key, _entry_hash(before), stamp)
            except (OSError, ValueError, QuickstartError):
                rec["status"] = "revocation-failed-entry-untouched"
                persist()
                continue
        try:
            # The file must still be the one the preview showed, on the bytes the write is built from:
            # a writer that slipped in since the last check (during the revocation of a replace
            # included) keeps its entry; this client is a conflict, the others are still handled.
            produced = []
            rec["method"] = _write_client(client, home, want, run=run, expected_file_sha256=item["file_sha256"],
                                          produced=produced)
            state, after = read_entry(client, home)
            rec["status"] = "applied" if state == "ok" and _same(after, want) else f"verify-failed:{state}"
            if (rec["status"] == "applied" and rec.get("file_absent_before") is True and len(produced) == 1
                    and _plist_is(path, produced[0])):
                # The proof of creation is the digest of the bytes we produced, and it is journaled only
                # if the file read back right after the write is exactly those bytes. A file that
                # another writer already changed carries no proof: its entry is removed semantically.
                rec["file_created_sha256"] = produced[0]
        except EntryChanged:
            rec["status"] = "conflict-file-changed-since-preview"
            persist()
            continue
        except (OSError, ValueError, QuickstartError, subprocess.SubprocessError):
            rec["status"] = "failed-or-partial"
            persist()
            raise QuickstartError(f"Client {client.key} failed; private journal retained: {stamp}",
                                  code="client_write_failed") from None
        persist()
    persist()
    hidden = ("applied_entry", "previous_entry", "toml_appended")
    return {"stamp": stamp, "journal": str(journal),
            "records": [{k: v for k, v in r.items() if k not in hidden} for r in records]}


def new_journal(root: Path) -> Path:
    if any(_winfs.is_link(p) for p in [root, *root.parents]):
        raise QuickstartError("Symlink journal path refused")
    # 4.5.0: on Windows every MISSING folder down to the journals is created private, so the operations directory of a new
    # installation is private from the start; the ACL of an existing one is never changed. POSIX: the same ``mkdir`` as
    # before. The ``chmod`` of the journals' own folder is that of 4.4.x (on Windows: its read-only attribute, no right).
    _winfs.makedirs_private(root)
    root.chmod(0o700)
    path = root / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex)
    _winfs.mkdir_private(path)  # exclusive creation: a fresh directory nobody else has (Windows: private DACL)
    _FRESH_JOURNALS.add(str(path.resolve()))
    return path


# ---------- stopping OUR service: confirmed stop first, plist moved last (SETUP_4_1_0.md §6) ----------

STOP_CODES = {"stop-failed": "service_stop_failed", "stop-timeout": "service_stop_timeout",
              "stop-unconfirmed": "service_stop_unconfirmed",
              "refused-changed-since-install": "service_changed_since_install",
              # The definition is no longer the plain file the install wrote: a link, a directory or any
              # other object stands in its place, or it is gone while its job is loaded or cannot be read.
              "refused-definition-not-a-file": "service_changed_since_install",
              "refused-job-without-definition": "service_changed_since_install",
              # The manager attests the absence of the job but the port is not attested free: nothing
              # was stopped by this run, and nothing is moved nor reported as finished.
              "absence-unconfirmed": "service_stop_unconfirmed",
              "refused-job-not-attested": "service_changed_since_install"}


def _free_name(journal_dir: Path, name: str) -> Path:
    """An unused name inside the private journal directory (``lstat`` only)."""
    index, target = 0, journal_dir / name
    while True:
        try:
            os.lstat(target)
        except FileNotFoundError:
            return target
        index += 1
        target = journal_dir / f"{name}.{index}"


def _move_plist(plist: Path, journal_dir: Path, sha256: str, name: str | None = None) -> str | None:
    """The definition is MOVED into the private journal, never deleted; None when it is no longer ours.

    Order: the destination is chosen FIRST (private directory, unused name); the check of the
    definition (``_plist_is``: plain single-link file with the journaled digest, never following
    a link) is the LAST step; then the rename, with no other I/O in between. The same move takes
    a systemd unit, and a client file this installation created (4.1.1, undo option (b)).
    """
    if _winfs.is_link(journal_dir) or not _private(journal_dir, 0o700, directory=True):
        return None
    target = _free_name(journal_dir, name or plist.name)
    if not _plist_is(plist, sha256):
        return None
    try:
        os.rename(plist, target)
    except OSError:
        return None  # e.g. another volume: the definition stays where it is, reported as not moved
    return str(target)


def _plist_is(plist: Path, sha256: str) -> bool:
    """The definition is still the plain single-link file with the journaled digest (never follows a link)."""
    try:
        data = _read_verified(plist)
    except EntryChanged:
        return False
    return data is not None and hashlib.sha256(data).hexdigest() == sha256


def _definition_kind(path: Path) -> str:
    """``file`` | ``missing`` | ``other`` | ``unknown`` by ``lstat`` alone (a link is never followed).

    ``missing`` is only the name not existing at all; a symbolic link (dangling or not), a
    directory or any special file is ``other``; an ``lstat`` that fails otherwise is ``unknown``.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "unknown"
    return "file" if stat.S_ISREG(mode) else "other"


def _service_port(service) -> int | None:
    """The TCP port the planned command listens on (``--port N`` of its arguments), or None."""
    argv = service.get("argv") if isinstance(service, dict) else None
    if not isinstance(argv, list) or argv.count("--port") != 1:
        return None
    index = argv.index("--port") + 1
    value = argv[index] if index < len(argv) else None
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,4}", value) or int(value) > 65535:
        return None
    return int(value)


def _await_stop(service, port, *, run, stop_timeout, sleep, clock) -> tuple:
    """THE confirmation of a stop, shared by every path: ``(job state, port state)`` as last observed.

    Confirmed means, in ONE round of observation: the manager attests the absence by its strict
    predicate AND the port is ``free`` (a refused connection, nothing else). The wait is bounded
    by ``clock`` (monotonic): ``stop_timeout`` is the TOTAL time, observations included, not a
    sum of pauses. No round starts after the deadline, and each observation gets what remains as
    its own limit (at most 5 s for the manager, 0.5 s for the port). A round that started is
    completed, so both facts always come from the same round: the port probe keeps at least
    0.1 s, the only overrun of a wait longer than a second. One complete round is always made,
    even with a zero ``stop_timeout`` (limits then: 1 s for the manager, 0.1 s for the port).
    """
    deadline = clock() + max(0.0, float(stop_timeout))
    state, port_state, first = 'unknown', 'unknown', True
    while True:
        remaining = deadline - clock()
        if not first and remaining <= 0:
            break
        state = _job_state(service, run=run, timeout=min(5.0, max(remaining, 1.0) if first else remaining))
        port_state = _port_state(port, timeout=min(0.5, max(deadline - clock(), 0.1)))
        first = False
        if state == 'absent' and port_state == 'free':
            break
        remaining = deadline - clock()
        if remaining <= 0:
            break
        sleep(min(0.25, remaining))
    return state, port_state


def stop_owned_service(service: dict, plist_sha256: str | None, journal_dir: Path, *, run,
                       stop_timeout: float = 10.0, sleep=time.sleep, port: int | None = None,
                       clock=None) -> dict:
    """Stop the job this installation owns and move its plist into ``journal_dir``.

    Sequence: the plist still has the journaled digest; the loaded job is re-attested (program,
    arguments, token file, directory) right before the stop; ONE ``launchctl bootout``, no retry,
    no forced kill; the stop is CONFIRMED within ``stop_timeout`` (``_await_stop``: the job
    attested absent AND the port free, total time on a monotonic clock); only then the plist
    moves. Only an explicit "Could not find service" is absence: an error or a timeout of an
    observation is indeterminate, never absent, never a free port. Returns
    ``{"outcome": ..., ["code"], ...}``.

    EVERY successful outcome rests on the same confirmation (``_await_stop``: in one round, the
    manager attests the absence AND the port refuses the connection), whatever stands at the
    path of the definition and whether or not this run sent a stop:
    - a symbolic link, a directory or any object that is not a plain file: refusal
      (``refused-definition-not-a-file``), nothing stopped, nothing moved;
    - no file at all: ``<noun>-already-absent`` only after that confirmation; a job still
      loaded, foreign or unreadable is ``refused-job-without-definition``;
    - the file is ours and the job is already absent (interrupted install, or a second run
      after a ``stop-unconfirmed``): the definition moves only after that confirmation;
    - job absent but port listening or unreadable: ``absence-unconfirmed`` (with what was
      seen): nothing moves, the caller fails, it never reports a finished rollback.
    A stop command that fails or does not answer is not retried, and it is no proof that
    nothing stopped: the state is observed once and reported with the refusal (``observation``,
    ``port``); it stays a refusal, the definition stays in place.

    4.1.1: the same sequence through the service interface (``ops/service.py``). With
    ``systemd --user`` the stop is ONE ``systemctl --user disable --now``, absence is read from
    ``systemctl --user show`` and the outcomes say ``unit`` where launchd says ``plist``.
    ``port`` is the port of the service (default: ``--port`` of the planned command); a plan
    naming no port cannot be confirmed stopped, so nothing is stopped.
    """
    manager = managers.manager_of(service)
    noun = manager.noun if manager else "plist"
    clock = clock or time.monotonic

    def refused(outcome, **facts):
        return {"outcome": outcome, "code": STOP_CODES[outcome], **facts}

    def seen(state):
        return "indeterminate" if state == "unknown" else state
    if manager is None or not isinstance(service.get("path"), str):
        return refused("refused-job-not-attested")  # a manager this build does not know: nothing is stopped
    if port is None:
        port = _service_port(service)
    if not isinstance(port, int) or isinstance(port, bool):
        return refused("refused-job-not-attested")  # no port to confirm a stop with: nothing is stopped
    plist = Path(service["path"])
    kind = _definition_kind(plist)
    if kind not in {"file", "missing"}:
        return refused("refused-definition-not-a-file")
    def one_round():
        # One complete round of THE confirmation (manager AND port), without any wait.
        return _await_stop(service, port, run=run, stop_timeout=0, sleep=sleep, clock=clock)
    if kind == "missing":
        # The absence of the FILE says nothing about the JOB nor about the port: both are observed.
        state, port_state = one_round()
        if state != "absent":
            return refused("refused-job-without-definition", observation=seen(state), port=port_state)
        if port_state != "free":
            return refused("absence-unconfirmed", observation="absent", port=port_state)
        if _definition_kind(plist) != "missing":
            # The path is read again AFTER the probes: a definition that appeared meanwhile is not "absent".
            return refused("refused-changed-since-install", observation="absent", port=port_state)
        # Declared TOCTOU limit (contract rev. 5, D6 bis): nothing excludes a definition or a job
        # appearing after this last look.
        return {"outcome": f"{noun}-already-absent"}
    if plist_sha256 is None or not _plist_is(plist, plist_sha256):
        return refused("refused-changed-since-install")
    state = _job_state(service, run=run)
    if state == "absent":  # never loaded (interrupted install), or stopped by an earlier, unconfirmed run
        state, port_state = one_round()
        if state != "absent" or port_state != "free":
            return refused("absence-unconfirmed", observation=seen(state), port=port_state)
        moved = _move_plist(plist, journal_dir, plist_sha256)
        if moved is None:
            return refused("refused-changed-since-install")
        # Declared TOCTOU limit (contract rev. 5, D6 bis): the absence was observed BEFORE the move and
        # before ``after_remove`` (systemd ``daemon-reload``); a job reappearing during them is not seen.
        return {"outcome": f"{noun}-moved-job-was-absent", f"{noun}_moved_to": moved,
                **manager.after_remove(service, run=run)}
    if state != "loaded":
        return refused("refused-job-not-attested")
    if not _plist_is(plist, plist_sha256):
        # Read again AFTER the attestation (an observation takes time), right before the stop: the
        # job attested above is stopped only while its definition is still the journaled file.
        return refused("refused-changed-since-install")
    # Declared TOCTOU limit (contract rev. 5, D6 bis): between this re-reading and the stop command
    # a substitution is not excluded (no atomic transaction over the file and the manager).
    stop = _bootout(service, run=run)
    if stop != "ok":
        # Not retried, and no proof that nothing stopped: observed once, reported, still refused.
        state, port_state = one_round()
        return refused("stop-timeout" if stop == "timeout" else "stop-failed",
                       observation=seen(state), port=port_state)
    state, port_state = _await_stop(service, port, run=run, stop_timeout=stop_timeout, sleep=sleep, clock=clock)
    if state != "absent" or port_state != "free":
        # The definition stays in place: the job may still run, or something still holds the port.
        return refused("stop-unconfirmed", observation=seen(state), port=port_state)
    moved = _move_plist(plist, journal_dir, plist_sha256)
    if moved is None:
        return refused("refused-changed-since-install")
    # Declared TOCTOU limit (contract rev. 5, D6 bis): the stop was confirmed BEFORE the move and
    # before ``after_remove`` (systemd ``daemon-reload``); a job reappearing during them is not seen.
    return {"outcome": f"stopped-and-{noun}-moved", f"{noun}_moved_to": moved,
            **manager.after_remove(service, run=run)}


def _definition_sha(step) -> str | None:
    """Digest of the service definition an install journal recorded (plist or systemd unit)."""
    if not isinstance(step, dict):
        return None
    value = step.get("plist_sha256") or step.get("unit_sha256")
    return value if isinstance(value, str) else None


def _created_service(installed) -> bool:
    steps = installed.get("steps") if isinstance(installed, dict) else None
    step = steps.get("service") if isinstance(steps, dict) else None
    return isinstance(step, dict) and step.get("created") is True


def _attestable_service(installed: dict) -> bool:
    """The journal names the service precisely enough to re-attest the job and find who depends on it."""
    from urllib.parse import urlsplit
    service, env = installed.get("service"), installed.get("ops_env")
    if not isinstance(service, dict) or not isinstance(env, dict) or not isinstance(env.get("MEMORY_V4_URL"), str):
        return False
    if not (isinstance(service.get("label"), str) and isinstance(service.get("path"), str)
            and isinstance(service.get("argv"), list) and isinstance(service.get("env"), dict)
            and all(isinstance(service["env"].get(key), str) for key in ("MEMORY_V4_TOKEN_FILE", "MEMORY_V4_DIR"))):
        return False
    try:
        return bool(urlsplit(env["MEMORY_V4_URL"]).port)
    except ValueError:
        return False


def retained_items(paths: dict) -> list:
    """What is never removed, restored, replaced or even opened: ``{kind, path, exists}``."""
    items = []
    for kind in ("store", "backups", "backup-key", "token", "resources", "journals", "logs"):
        value = paths.get(kind)
        if not value:
            continue
        values = sorted(value.values()) if isinstance(value, dict) else [value]
        if not values:
            continue
        item = {"kind": kind, "path": values[0], "exists": any(Path(v).exists() for v in values)}
        if len(values) > 1:
            item["paths"] = values
        items.append(item)
    return items


def undo(stamp: str, *, home: Path, journal_root: Path | None = None, run=subprocess.run,
         with_service: bool = False, stop_timeout: float = 10.0, sleep=time.sleep) -> dict:
    """Q3: restores the previous entry ONLY if our entry is still the one applied; otherwise refusal.

    Clients: semantic removal of our entry (never the backup put back). The proof that
    authorised the removal is revoked first, durably. Service: only with ``with_service`` and
    only the one THIS install created, through ``stop_owned_service``. Data: never touched.

    4.1.1, option (b): a client file this install CREATED (absent before, still the bytes the
    install left; both attested by this journal) leaves the client's directory instead of
    staying there as an empty shell: it is moved into this journal. A file that existed before,
    or was changed since, keeps the semantic removal above.
    """
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{32}", stamp):
        raise QuickstartError("Invalid journal stamp")
    journal_root = journal_root or home / JOURNAL_SUBDIR
    directory = journal_root / stamp
    if not journal_trusted(directory):
        raise QuickstartError("Journal is not private or its path is not safe; nothing done", code="journal_unsafe")
    journal, install = directory / "journal.json", directory / "install.json"
    try:
        data = json.loads(journal.read_text(encoding="utf-8")) if journal.is_file() else {"records": []}
        installed = json.loads(install.read_text(encoding="utf-8")) if install.is_file() else None
    except (OSError, ValueError):
        raise QuickstartError("Journal unreadable; nothing done", code="journal_unsafe") from None
    out = []
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise QuickstartError("Journal malformed; nothing done", code="journal_unsafe")
    for rec in data["records"]:
        client = next((c for c in platform_clients() if isinstance(rec, dict) and c.key == rec.get("client")), None)
        if client is None:
            continue  # not a record of a known client: nothing we may act on
        if rec.get("status") not in {"applied", "pending", "failed-or-partial"}:
            out.append({"client": rec["client"], "undo": "nothing-to-undo"})
            continue
        digest = _record_digest(rec)
        try:
            path = client.config_path(home)
        except ClientPathError as exc:
            out.append({"client": client.key, "undo": "refused-" + exc.code.replace("_", "-")})
            continue
        state, current = read_entry(client, home)
        file_gone = (state == "missing-config" and isinstance(rec.get("file_created_sha256"), str)
                     and not os.path.lexists(path))  # option (b): the file we created has left
        if (state == "ok" or file_gone) and current is None and rec.get("revoked"):
            # Already removed by an earlier undo or uninstall (the proof is revoked, the entry is gone):
            # a second run has nothing to do here, so a rollback whose stop failed can be finished later.
            out.append({"client": client.key, "undo": "nothing-to-undo"})
            continue
        if state != "ok" or not isinstance(current, dict) or digest is None or _entry_hash(current) != digest:
            out.append({"client": client.key, "undo": "refused-entry-changed-since-apply"})
            continue
        if rec.get("revoked"):
            # The proof was consumed by an earlier removal: the same entry, back by hand, is not ours to remove.
            out.append({"client": client.key, "undo": "refused-proof-revoked"})
            continue
        if str(path) != rec["path"]:
            raise QuickstartError("Journal config path differs from registry")
        _safe_path(path, home)
        previous = rec.get("previous_entry")  # 4.0.9 journals only; newer ones never hold it in clear
        if "previous_entry_sha256" in rec:
            # The exact previous entry is read back from the private backup, after both digests are checked.
            previous = None
            try:
                backup = Path(rec["backup"])
                if _private(backup, 0o600) and _sha(backup) == rec.get("backup_sha256"):
                    previous = _entry_in_text(client, backup.read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError, TypeError):
                previous = None
            if previous is None or _entry_hash(previous) != rec["previous_entry_sha256"]:
                out.append({"client": client.key, "undo": "refused-backup-changed"})
                continue
        try:
            # Validated before anything is revoked or written: an unsafe removal leaves entry AND proof intact.
            removal_text(client, home, previous=previous, toml_appended=rec.get("toml_appended"),
                         expected_sha256=digest)
        except EntryChanged:
            out.append({"client": client.key, "undo": "refused-entry-changed-since-apply"})
            continue
        except (OSError, ValueError, QuickstartError, RecursionError):
            out.append({"client": client.key, "undo": "refused-removal-manual"})
            continue
        # Undo option (b): attested BEFORE the revocation rewrites the journal (the record in hand is kept).
        ours_alone = created_file(rec, path) is not None
        file_facts = {}
        if rec.get("file_absent_before") is True and not ours_alone:
            # Changed since, or not proven to be only our bytes: the file stays, our entry leaves.
            file_facts = {"file": "kept-not-proven-ours-alone"}
        try:
            # Revocation first, removal second: a failed removal leaves the entry unproven, never removable by default.
            revoke_proofs(journal_root, client.key, digest, stamp)
        except (OSError, ValueError, QuickstartError):
            out.append({"client": client.key, "undo": "revocation-failed-entry-untouched"})
            continue
        if ours_alone:
            # The file holds nothing but what this install wrote: it leaves the client's directory whole.
            gone = remove_created_file(rec, path, home, directory, f"{client.key}.created-by-install")
            if gone is not None:
                out.append({"client": client.key, "undo": "restored", **gone})
                continue
            file_facts = {"file": "kept-not-proven-ours-alone"}  # changed at the last look: semantic removal
        try:
            remove_client_entry(client, home, run=run, previous=previous, toml_appended=rec.get("toml_appended"),
                                expected_sha256=digest)
        except EntryChanged:
            # Changed DURING the revocation: it is someone else's entry now, and it is left alone.
            out.append({"client": client.key, "undo": "refused-entry-changed-since-apply"})
            continue
        except RemovalUnconfirmed:
            # The CLI said zero and the file read back is not the expected one: never "restored".
            out.append({"client": client.key, "undo": "unconfirmed-entry-state-after-claude-cli"})
            continue
        except (OSError, ValueError, KeyError, QuickstartError, subprocess.SubprocessError):
            out.append({"client": client.key, "undo": "failed-entry-kept-unproven"})
            continue
        out.append({"client": client.key, "undo": "restored", **file_facts})
    clients_done = all(item["undo"] in {"restored", "nothing-to-undo"} for item in out)
    result = {"stamp": stamp, "ok": clients_done, "results": out, "data_restored_from_copy": False}
    if not clients_done:
        result["code"] = "undo_partial"
    if not with_service:
        result["service"] = {"undo": "not-requested"}
    elif not _created_service(installed):
        result["service"] = {"undo": "not-created-by-this-install"}
    elif not _attestable_service(installed):
        # A journal that says it created the service but cannot describe it (4.0.9 journal, no usable
        # URL): the job cannot be attested, so it is never stopped from here.
        result.update(ok=False, code="service_changed_since_install")
        result["service"] = {"undo": "refused-job-not-attested"}
    elif not clients_done:
        # A client still configured must not be left pointing to a stopped service.
        result["service"] = {"undo": "kept-clients-incomplete"}
    else:
        from . import uninstall
        from urllib.parse import urlsplit
        port = urlsplit(installed["ops_env"]["MEMORY_V4_URL"]).port  # checked by _attestable_service
        # Same rule as the uninstall (§7): the service outlives every entry that depends, or may depend, on it.
        remaining = uninstall.remaining_dependencies(home, port)
        if remaining:
            result["service"] = {"undo": "kept-clients-remaining", "remaining_clients": sorted(remaining),
                                 "remaining_dependencies": dict(sorted(remaining.items()))}
        else:
            stopped = stop_owned_service(installed["service"], _definition_sha(installed["steps"]["service"]),
                                         directory, run=run, stop_timeout=stop_timeout, sleep=sleep, port=port)
            code = stopped.pop("code", None)
            result["service"] = {"undo": stopped.pop("outcome"), **stopped}
            if code:
                result.update(ok=False, code=code)
    if isinstance(installed, dict) and isinstance(installed.get("paths"), dict):
        result["retained"] = retained_items({**installed["paths"], "journals": str(journal_root)})
    else:
        result["retained"] = []
    return result


PLAN_DIGEST_VERSION = 4  # 3 (4.1.3, CI run 2): modification and change dates in the identity of a file;
                         # 4 (4.2.0, D4): the backup key that the apply creates or reuses
PLAN_DIGEST_CLIENT_KEYS = ("client", "path", "file_sha256", "action", "desired_sha256", "current_class", "ownership")
PLAN_DIGEST_SERVICE_KEYS = ("label", "path", "argv", "env", "state", "sha256", "manager", "plist", "unit",
                            "loaded_state")


def target_identity(path, *, count_entries=False) -> dict | None:
    """What a write decision depends on for ``path`` (no content, never a secret): None when absent.

    ``count_entries`` only where emptiness decides (the store): the ops and journal directories receive files of
    their own (a caller's work directory, logs) that change no write decision of an apply."""
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return {"kind": "unreadable"}
    kind = ("link" if _winfs.is_reparse(status) else "directory" if stat.S_ISDIR(status.st_mode)
            else "file" if stat.S_ISREG(status.st_mode) else "other")
    # POSIX "mode"/"uid"; Windows "acl"/"owner" (``_winfs.owner_fields``; a link or other object: None, None).
    owner = (_winfs.owner_fields(status, path=path) if kind in ("file", "directory") or not _winfs.WINDOWS
             else {"acl": None, "owner": None})
    identity = {"kind": kind, **owner, "dev": status.st_dev, "ino": status.st_ino}
    if kind == "file":  # a directory's link count follows its entries on some file systems (APFS): files only
        # Dates, files only (the ops and journal directories receive files of their own). ext4, xfs and tmpfs reuse
        # a freed inode at once: a file deleted then recreated with the same size keeps device and inode, but not
        # its change date (set by the kernel at creation, write, chmod or link; os.utime cannot set it) nor, as a
        # rule, its modification date. Declared limit: before Linux 6.13 (no multigrain timestamps) both advance
        # at the kernel tick (1-4 ms), so a recreation within the same tick, same inode and same size stays
        # invisible. Metadata only: the token's content never enters the identity nor the digest.
        # Windows (4.3.0 W7-FIX, declared limit): st_ctime_ns is there the CREATION date (NTFS, CPython 3.11 of the
        # cell), not a change date: a write, a rename or an ACL change does not move it, SetFileTime can set it (as
        # it can set the modification date), and file-system tunneling gives a file created under the name of a file
        # deleted or renamed in the same directory less than 15 s before (default MaximumTunnelEntryAgeInSeconds)
        # that file's creation date. So ctime_ns proves no recreation on Windows: a recreation is seen by ino (the
        # NTFS file reference: another MFT record, or the same record with its sequence number incremented), size
        # and mtime_ns; an in-place rewrite of the same size whose dates are set back (SetFileTime: this user, given
        # the private DACL, or an administrator) keeps device, file reference, size and dates, and stays invisible
        # where the POSIX change date would show it.
        identity.update(size=status.st_size, nlink=status.st_nlink, mtime_ns=status.st_mtime_ns,
                        ctime_ns=status.st_ctime_ns)
    if kind == "directory" and count_entries:
        try:
            identity["entries"] = len(os.listdir(path))
        except OSError:
            identity["entries"] = None
    return identity


def backup_key_plan(settings, backend, new_install=True) -> dict:
    """4.2.0 (D4, option A): the SQLite backup key of this install, announced in the preview and bound by the plan
    digest. A NEW SQLite install creates it (``create``, after the token, 0600, never printed); a valid existing key
    is reused (``reuse``); an unsafe file blocks the preview (``refuse``). An EXISTING installation without its key is
    never given a new one by a reconfiguration (Codex 4.2.0 r1, point 9): ``none``, with a notice (restore the copy
    or run ``backup-key create`` explicitly). JSONL: ``none``. Undo keeps it, like the token. Only file metadata is
    read here, never the key."""
    identity = target_identity(settings.backup_key)
    if identity is None:
        state = "absent"
    elif identity.get("kind") == "file" and _winfs.owner_fields_private(identity, mode=0o600, effective=False) \
            and identity.get("nlink") == 1 and identity.get("size") == 32:
        state = "ok"
    else:
        state = f"unsafe:{identity.get('kind')}:{_winfs.describe_owner(identity)}"
    if backend != "sqlite":
        action = "none"
    elif state == "absent":
        action = "create" if new_install else "none"
    else:
        action = "reuse" if state == "ok" else "refuse"
    return {"path": str(settings.backup_key), "state": state, "action": action}


def write_targets(settings, home) -> dict:
    """Identity of every location an apply may create or reuse besides clients, service and resources."""
    return {"token": target_identity(settings.token_file), "backup_key": target_identity(settings.backup_key),
            "store": target_identity(settings.store_dir, count_entries=True),
            "ops_dir": target_identity(settings.ops_dir), "journals": target_identity(Path(home) / JOURNAL_SUBDIR)}


def plan_digest(plan: dict) -> str:
    """SHA-256 of what an apply of ``plan`` would write or reuse (4.1.3, one-command install).

    Covers the profile, backend, interpreter, port, token (path, state, and the metadata of an existing file:
    device, inode, mode, owner, size, link count, modification and change dates; never its content), client
    environment, cell, build identity, the whole resource plan (resources, files and destinations, presence, ref readiness, download bytes, environment), named consents, the identity of every other write target
    (store, ops directory, journals), every client (path, file digest, action, desired entry) and the whole service
    (label, definition path and text, argv, environment, state, job state). Volatile facts (time, free disk, port
    probe) are outside. Computed on the JSON form of the plan, so that a caller holding only the printed preview (the
    standard-library bootstrap) computes the same value; ``--expect-plan`` binds an apply to it.
    """
    service = plan.get("service") or {}
    body = {"version": PLAN_DIGEST_VERSION, "profile": plan.get("profile"), "backend": plan.get("backend"),
            "python": plan.get("python"), "port": plan.get("port"), "token": plan.get("token"),
            "backup_key": plan.get("backup_key"),
            "provision": plan.get("provision"), "write_targets": plan.get("write_targets"),
            "client_env": plan.get("client_env"), "cell_id": (plan.get("cell") or {}).get("cell_id"),
            "identity": plan.get("identity"), "downloads_required_bytes": plan.get("downloads_required_bytes"),
            "replace_existing": plan.get("replace_existing"),
            "clients": [{key: client.get(key) for key in PLAN_DIGEST_CLIENT_KEYS} for client in plan.get("clients") or []],
            "service": {key: service.get(key) for key in PLAN_DIGEST_SERVICE_KEYS}}
    canonical = json.dumps(json.loads(json.dumps(body, default=str)), sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def attestation_summary(attestation: dict | None) -> dict | None:
    """Both SQLite read-back values without any path: what every report carries, failures included."""
    if not attestation:
        return None
    interpreter, server = attestation.get('interpreter') or {}, attestation.get('server') or {}
    return {'minimum': attestation.get('minimum'), 'route': attestation.get('route'), 'ok': attestation.get('ok'),
            'code': attestation.get('code'),
            'interpreter': {key: interpreter.get(key) for key in ('version', 'ok', 'code', 'read_by', 'python')},
            'server': {key: server.get(key) for key in ('version', 'ok', 'state', 'code')}}


def report(plan: dict) -> dict:
    """Q5: anonymized report (paths relative to HOME, entries masked, no foreign configuration)."""
    home = str(Path.home())
    def anon(x):
        return x.replace(home, "~") if isinstance(x, str) else x
    return {"platform": plan["platform"], "port_state": plan["port_state"], "token": plan["token"]["state"],
            "backend": plan.get('backend'), "work_state": plan.get('work_state'),
            **({"sqlite_attestation": attestation_summary(plan['sqlite_attestation'])}
               if plan.get('sqlite_attestation') else {}),
            "runtime_qualified": plan.get('runtime_qualification', {}).get('ok'),
            "disk_free_gb": round(plan["disk_free_bytes"] / 1e9, 1), "downloads_required_bytes": plan["downloads_required_bytes"],
            **{key: plan[key] for key in ('disk_min_free_bytes', 'disk_required_free_bytes') if key in plan},
            "clients": [{"client": c["client"], "path": anon(c["path"]), "current_class": c["current_class"],
                         "action": c["action"]} for c in plan["clients"]]}


# ---------- orchestration: all mutations require explicit apply ----------

def _selected_backend(settings, home, requested=None):
    """A persisted backend is a hint only: ownership still requires the full preflight."""
    if requested is not None:
        if requested not in {'sqlite', 'jsonl'}:
            raise QuickstartError('Select sqlite or jsonl')
        return requested
    manager = managers.host_manager()
    if manager is None:
        return 'sqlite'  # no service manager here: no definition to read (the preflight refuses the install)
    label = settings.service_label or 'local.memory-os-v4'
    path = manager.definition_path(label, home)
    _safe_path(path, home)
    if path.exists():
        try:
            value = manager.read_environment(path).get('MEMORY_V4_STORE_BACKEND')
            if value in {'sqlite_s1', 'jsonl'}:
                return 'sqlite' if value == 'sqlite_s1' else 'jsonl'
        except (ValueError, AttributeError):
            pass  # full service preflight refuses an invalid/different plist
    return 'sqlite'


def settings_for_install(settings, *, backend=None, home=None):
    """Only new default SQLite installs get a new directory; never migrate legacy data."""
    from dataclasses import replace
    home = home or Path.home()
    chosen = _selected_backend(settings, home, backend)
    legacy = home / '.memory-os-v4'
    label = settings.service_label or 'local.memory-os-v4'
    manager = managers.host_manager()
    existing = manager is not None and manager.definition_path(label, home).exists()
    if (chosen == 'sqlite' and settings.store_dir == legacy and 'MEMORY_V4_DIR' not in os.environ
            and not existing and not legacy.exists()):
        settings = replace(settings, store_dir=home / '.local/share/memory-os/store')
    return settings, chosen


PROFILES = ('lexical', 'semantic')
# Decision R1 (pending, SETUP_4_1_0.md §16): profile of a NEW install when --profile is absent.
# None = no default, the preview is refused with setup_profile_required (the contract's recommendation).
# Flipping R1 to "default lexical" is this one constant ('lexical'), plus its test.
NEW_INSTALL_DEFAULT_PROFILE = None
# Encoder settings a lexical service must not carry (Config.validate_retrieval_profile refuses them).
ENCODER_ENV = ('MEMORY_V4_EMBED_MODEL', 'MEMORY_V4_EMBED_MAX_SEQ_LENGTH', 'MEMORY_V4_DEVICE',
               'MEMORY_V4_EMBED_DTYPE', 'MEMORY_V4_EMBED_BATCH_SIZE', 'HF_HUB_CACHE', 'MEMORY_V4_MODEL_CACHE')
PROFILE_INSTALL = {
    'lexical': ('memory-os-ai[ops,brief]', 'qualified_runtime_constraints_lexical_v1.txt'),
    'semantic': ('memory-os-ai[ops,brief,semantic]', 'qualified_runtime_constraints_v1.txt'),
}


def profile_install(profile: str, *, cell_id: str | None = None) -> tuple[str, str]:
    """``(requirement, constraints_filename)`` for ``(profile, cell_id)`` (detected cell when None)."""
    from . import qualified_runtime
    requirement, fallback = PROFILE_INSTALL[profile]
    resolved = cell_id if cell_id is not None else cell.detect().get('cell_id')
    if resolved is not None:
        entry = qualified_runtime.CELL_LOCKS.get((profile, resolved))
        if isinstance(entry, tuple) and len(entry) >= 2:
            return requirement, entry[1].name
    return requirement, fallback


_HOST = _Sentinel("HOST")  # "the manager of this machine": distinct from None, which is "no manager"


def _service_plan(settings, home, python, resource_env, *, backend=None, profile='semantic', manager=_HOST):
    """Service definition of one profile. ``semantic`` is the frozen 4.0.9 definition, byte for byte;
    ``lexical`` is that definition minus the encoder variables, plus the profile selector.

    The definition is rendered by the service manager of this machine (plist or systemd unit;
    same program, arguments and environment). Without a manager the plan describes the service
    and has no definition (``state: unsupported``): nothing can be installed.
    """
    if manager is _HOST:
        manager = managers.host_manager()
    if profile not in PROFILES:
        raise QuickstartError('Unknown install profile', code='setup_profile_unknown')
    label = settings.service_label or "local.memory-os-v4"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", label):
        raise QuickstartError("Invalid service label")
    if settings.url != f"http://127.0.0.1:{settings.port}/mcp/":
        raise QuickstartError("Quickstart supports the explicit 127.0.0.1 loopback URL")
    backend = _selected_backend(settings, home, backend)
    env = {"MEMORY_V4_DIR": str(settings.store_dir), "MEMORY_V4_TOKEN_FILE": str(settings.token_file),
           "MEMORY_V4_URL": settings.url, "MEMORY_V4_SERVICE_LABEL": label,
           "MEMORY_V4_STORE_BACKEND": 'sqlite_s1' if backend == 'sqlite' else 'jsonl',
           "MEMORY_V4_WORK_STATE": 'true' if backend == 'sqlite' else 'false'}
    if profile == 'semantic':
        from .provision import catalog
        env.update({"MEMORY_V4_EMBED_MODEL": catalog()['model_id'], "MEMORY_V4_EMBED_MAX_SEQ_LENGTH": "512"})
    env["MEMORY_V4_MAINTENANCE_MODE"] = "disabled"
    if profile == 'semantic':
        env.update({"MEMORY_V4_DEVICE": "auto", "MEMORY_V4_EMBED_DTYPE": "native", "MEMORY_V4_EMBED_BATCH_SIZE": "32"})
    env.update({"MEMORY_V4_BM25_PROFILE": "scoped_literal", "MEMORY_V4_LEXICAL_GUARD_K": "3",
                "TOKENIZERS_PARALLELISM": "false", "MEMORY_V4_OPS_DIR": str(settings.ops_dir), **resource_env})
    if profile == 'lexical':
        env = {key: value for key, value in env.items() if key not in ENCODER_ENV}
        env["MEMORY_V4_RETRIEVAL_PROFILE"] = "lexical"
    argv = [python, "-m", "memory_os_v4.server", "--transport", "http", "--host", "127.0.0.1",
            "--port", str(settings.port), "--warm"]
    if manager is None:
        # 4.3.0, W4 (decision on requirement 5): on Windows, no service manager by design (D11): the service is the
        # foreground ``serve``, and apply proves the installation with a temporary foreground child.
        return {"label": label, "path": None, "argv": argv, "env": env,
                "state": "foreground" if _winfs.WINDOWS else "unsupported", "sha256": None, "manager": None}
    try:
        xml = manager.render(label, argv, env, log=settings.ops_dir / "logs/server.err")
    except ValueError as exc:
        raise QuickstartError(f"The service definition cannot be written safely: {exc}") from None
    path = manager.definition_path(label, home)
    if not path.absolute().is_relative_to(home.absolute()):
        # Declared limit (4.1.1 L4): e.g. an absolute XDG_CONFIG_HOME outside the HOME. Nothing is written there.
        raise QuickstartError("The service definition directory is outside the selected HOME (XDG_CONFIG_HOME "
                              "outside HOME is not supported); nothing written", code="service_definition_outside_home")
    _safe_path(path, home)
    state = manager.state(path, xml)
    return {"label": label, "path": str(path), "argv": argv, "env": env, manager.text_key: xml,
            "state": state, "sha256": _sha(path), **manager.plan_extras(label)}


def adopt_model_cache(settings, home, python, service, resource_env, *, backend=None, profile='semantic',
                      manager=_HOST):
    """``(service, cache)``: a definition that differs from ours ONLY by its model cache is still ours when it declares
    one of ``provision.known_caches()`` (a closed list: the owned cache, the configured ones, the Hugging Face defaults
    that releases up to 4.4.1 wrote). Otherwise ``(service, None)``, unchanged. The model files are not looked at."""
    from . import provision
    if manager is _HOST:
        manager = managers.host_manager()
    if manager is None or profile == 'lexical' or service['state'] != 'foreign-or-different':
        return service, None
    try:
        definition = manager.read_environment(Path(service['path']))
        declared, chosen = definition.get('HF_HUB_CACHE'), definition.get(provision.MODEL_CACHE_ENV)
    except (OSError, ValueError, AttributeError):
        return service, None
    cache = next((known for known in provision.known_caches() if str(known) == declared), None)
    if cache is None:
        return service, None
    env = {key: value for key, value in resource_env.items() if key != provision.MODEL_CACHE_ENV}
    if chosen == declared:
        env[provision.MODEL_CACHE_ENV] = chosen
    ours = _service_plan(settings, home, python, {**env, 'HF_HUB_CACHE': declared}, backend=backend, profile=profile,
                         manager=manager)
    return (ours, cache) if ours['state'] == 'owned' else (service, None)


def _installed_profile(settings, home):
    """Profile recorded by an existing service definition (absent variable = semantic); None without one."""
    manager = managers.host_manager()
    if manager is None:
        return None
    label = settings.service_label or 'local.memory-os-v4'
    path = manager.definition_path(label, home)
    try:
        if _winfs.is_link(path) or not path.is_file():
            return None
        env = manager.read_environment(path)
        value = env.get('MEMORY_V4_RETRIEVAL_PROFILE', 'semantic') if isinstance(env, dict) else None
    except (OSError, ValueError, AttributeError):
        return None
    return value if value in PROFILES else None


def _job_run(argv, *, run, timeout):
    """One system command reduced to (return code, stdout, stderr); a timeout or OS error gives None.

    Callers only ever copy the command name and its return code into what we produce (§8).
    """
    return managers.job_run(argv, run=run, timeout=timeout)


def _job_observation(service, *, run, timeout: float = 5):
    """Attested state of the job of a service plan, through its manager (launchd when the plan names none)."""
    manager = managers.manager_of(service)
    if manager is None:
        return {'state': 'unknown'}
    return manager.observe(service, run=run, timeout=timeout)


def _job_state(service, *, run, timeout: float = 5):
    return _job_observation(service, run=run, timeout=timeout)['state']


def _startup_failure(observed, settings, home):
    """Structured, allow-listed facts about a crashing service (§8): never a line of its log.

    The raw log stays where the server wrote it, bytes unchanged; only its path, its size and
    class names of the closed list leave it.
    """
    from .diagnostics import exception_types
    path = settings.ops_dir / 'logs/server.err'
    facts = {key: observed.get(key) for key in ('state', 'runs', 'last_exit_code', 'pid', 'process_state')}
    facts.update(exception_types=[], log_path=str(path), log_bytes=None)
    try:
        _safe_path(path, home)
        with path.open('rb') as stream:
            stream.seek(0, 2)
            facts['log_bytes'] = stream.tell()
            stream.seek(max(0, facts['log_bytes'] - 8192))
            facts['exception_types'] = exception_types(stream.read(8192).decode('utf-8', errors='replace'))
    except (OSError, ValueError, RuntimeError):
        pass
    return facts


def _install_journals(root):
    """``install.json`` of the TRUSTED journals below a root, newest first, with dict-shaped sections."""
    found = []
    try:
        directories = sorted((p for p in root.iterdir() if p.is_dir() and not _winfs.is_link(p)), reverse=True)
    except OSError:
        return found
    for directory in directories:
        if not journal_trusted(directory):
            continue  # an untrusted directory names nothing and attests nothing
        try:
            document = json.loads((directory / 'install.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(document, dict):
            for key in ('steps', 'service', 'paths'):
                if not isinstance(document.get(key), dict):
                    document[key] = {}
            if not isinstance(document['steps'].get('service'), dict):
                document['steps']['service'] = {}
            found.append((directory, document))
    return found


# 4.3.0, W5: refusals of a client path on Windows (ops/clients.py), blocking like the other path refusals.
WINDOWS_PATH_REFUSAL_CODES = ('client_folder_invalid', 'client_folder_outside_home', 'client_desktop_msix',
                              'client_desktop_install_unknown')


def _windows_claude_preflight(block, client_cli, result, python, client_env) -> None:
    """Windows (W5): the ``claude`` command the apply would run, resolved now (``winproc.resolve_cli``) and refused
    now when it cannot be run safely: absent (``client_cli_missing``), a PowerShell script alone
    (``client_cli_powershell_only``), another kind of file (``client_cli_unsupported``), or a ``.cmd`` whose command
    line would hold a character ``cmd.exe`` interprets (``client_cli_unsafe_arguments``); each refusal carries the
    command to run by hand."""
    if not any(c['client'] == 'claude-code' and c['action'] in {'create', 'replace'} for c in result['clients']):
        return
    from . import winproc
    from .clients import windows_paste
    client = next(c for c in platform_clients() if c.key == 'claude-code')
    arguments = claude_add_args(desired_entry(client, python, client_env))
    resolution = winproc.resolve_cli('claude', environ=os.environ)
    client_cli['claude'] = resolution['path']
    client_cli['claude_kind'] = resolution['kind']
    refusal = winproc.cli_refusal(resolution, arguments,
                                  paste=windows_paste('claude', arguments))
    if refusal is not None:
        block(refusal.code, str(refusal))


def prepare(settings, *, clients=DEFAULT_CLIENTS, home=None, python=None, backend=None, run=subprocess.run,
            profile=None, replace_existing=(), which=shutil.which):
    """Pure read-only preflight. Does not invoke setup/create_token or use client auth.

    ``profile``: explicit for a new install (R1: no default); an owned service gives its own
    profile, which is read and never converted.
    """
    from .. import readiness
    from . import provision, qualified_runtime
    from .auth import read_token
    import importlib.util
    if profile is not None and profile not in PROFILES:
        raise QuickstartError('Unknown install profile: choose lexical or semantic', code='setup_profile_unknown')
    minimum = provision.min_free_bytes()
    home = home or Path.home()
    python = python or str(Path(sys.executable).absolute())
    backend = _selected_backend(settings, home, backend)
    client_env = {"MEMORY_V4_URL": settings.url, "MEMORY_V4_TOKEN_FILE": str(settings.token_file),
                  "MEMORY_V4_OPS_DIR": str(settings.ops_dir)}
    blockers, blocker_codes = [], []

    def block(code, message):
        blocker_codes.append(code)
        blockers.append(message)
    # 4.1.1 L4: the service manager comes from the detected cell (launchd, systemd --user, or none).
    host = cell.detect()
    manager = managers.select(host)
    installed = _installed_profile(settings, home)
    effective = profile or installed or NEW_INSTALL_DEFAULT_PROFILE
    if effective is None:
        # New install without --profile: refused, never defaulted, and nothing else is evaluated.
        result = preview(home=home, python=python, env=client_env, clients=clients, port=settings.port,
                         token_file=settings.token_file, provision_plan=None, replace_existing=replace_existing)
        block('setup_profile_required', 'setup_profile_required: a new install needs --profile lexical or '
              '--profile semantic; no default is chosen')
        return {**result, 'ok': False, 'profile': None, 'blockers': blockers, 'blocker_codes': blocker_codes,
                'service': None, 'backend': backend, 'work_state': backend == 'sqlite', 'notices': [],
                'client_env': client_env, 'writes': 'none (preview)', 'stage': 'preview'}

    def resources_for(name):
        return provision.plan(resources=('cl100k',)) if name == 'lexical' else provision.plan()

    def planned(name):
        """``(resource plan, service, adopted cache)``. The definition is recognised whatever the state of any cache. The
        model goes into the cache of Memory OS ai, also for an installation that declares another one (read, never
        written; its definition is not changed). When that cache is damaged, an installation whose own cache is intact
        goes on with it."""
        refusal = None
        try:
            wanted = resources_for(name)
            env = wanted['env']
        except provision.ProvisionError as exc:
            if name == 'lexical':
                raise
            refusal, wanted, env = exc, None, provision.service_env()
        found = _service_plan(settings, home, python, env, backend=backend, profile=name, manager=manager)
        found, cache = adopt_model_cache(settings, home, python, found, env, backend=backend, profile=name,
                                         manager=manager)
        if refusal is not None:
            wanted = None if cache is None else provision.plan(cache_dir=cache, cache_source='definition')
            if wanted is None or not wanted['ready']:
                raise refusal
        return wanted, found, cache
    resource_plan, service, adopted = planned(effective)
    wish = os.environ.get(provision.MODEL_CACHE_ENV)
    if effective == 'semantic' and adopted is not None and wish is not None:
        kept = service['env'].get(provision.MODEL_CACHE_ENV)
        if kept is None or not wish or not provision.same_path(kept, Path(wish).expanduser()):
            # The definition is kept as it is: the service would never use the folder filled for it.
            block('model_cache_conflict', f'model_cache_conflict: {provision.MODEL_CACHE_ENV} is set here, but the '
                  'installed service does not declare that folder and would not use it: unset the variable to keep the '
                  f'service as it is, or write the folder in both HF_HUB_CACHE and {provision.MODEL_CACHE_ENV} of '
                  f"{service['path']}, then load that definition again")
    if service['state'] == 'foreign-or-different' and installed and installed != effective:
        # The existing definition may be ours under ITS profile: a conversion request, not a foreign service.
        other_plan, other, _ = planned(installed)
        if other['state'] == 'owned':
            block('setup_profile_conflict', f'setup_profile_conflict: this installation is {installed}; '
                  f'--profile {effective} is refused (a profile is read, never converted)')
            resource_plan, service = other_plan, other
    result = preview(home=home, python=python, env=client_env, clients=clients, port=settings.port,
                     token_file=settings.token_file, provision_plan=resource_plan,
                     replace_existing=replace_existing)
    if effective == 'lexical' and backend != 'sqlite':
        block('setup_profile_backend_conflict', 'setup_profile_backend_conflict: the lexical profile requires the sqlite backend')
    sqlite_report = sqlite_runtime.inspect()
    # 4.1.1 §3: only the value read back BY THE INTERPRETER OF THE VENV counts. When ``python`` is
    # not the interpreter running this command, it is executed to read back its own library (and
    # its own version, hence its own cell): this command never answers for another interpreter.
    target_report, target_facts = sqlite_report, {}
    # E1 (4.3.0, W3): on Windows the interpreter is ALWAYS executed, the running one included: the only cell there
    # admits the named standalone CPython alone, proven by what the interpreter says of itself (standalone_check).
    if ((os.path.abspath(python) != os.path.abspath(sys.executable) or os.name == 'nt') and Path(python).is_file()
            and os.access(python, os.X_OK) and not sqlite_runtime.is_ephemeral(python)):
        target_report = sqlite_runtime.probe_target(python)
        probed = target_report.get('target')
        if probed:
            target_facts = {'python_version': tuple(int(part) for part in probed['python'].split('.')),
                            'implementation': probed['implementation'] or 'unknown',
                            'sqlite_version': target_report.get('version')}
    detected = cell.detect(**target_facts)
    # Route (a) or (i), else an actionable refusal.
    sqlite_attestation = sqlite_runtime.attestation(target_report, python=python, cell_id=detected.get('cell_id'))
    sqlite_attestation['command_interpreter'] = {'version': sqlite_report.get('version'), 'ok': bool(sqlite_report.get('ok')),
                                                 'code': sqlite_report.get('code'), 'executable': sys.executable}
    if backend == 'sqlite' and not target_report.get('ok'):
        block(target_report.get('code') or 'sqlite_runtime_unavailable', sqlite_attestation['message'])
    elif backend == 'sqlite' and not sqlite_report.get('ok'):
        # The target is fit but this command (which runs the WAL probe and the checks) is not.
        block(sqlite_report.get('code') or 'sqlite_runtime_unavailable', sqlite_runtime.refusal_message(
            sqlite_report, cell_id=detected.get('cell_id'),
            remedy=sqlite_runtime.standalone_plan(detected.get('cell_id'))))
    elif backend == 'sqlite' and sqlite_attestation.get('code') == 'standalone_required':
        # E1: a fit library on a standalone-only cell, but the interpreter is not the named standalone CPython.
        block('standalone_required', sqlite_attestation['message'])
    identity = readiness.build_identity()
    # 4.1.1: one of the retained cells, with its attested embedded lock for this profile; semantic stays on its cell.
    cell_acceptance = cell.acceptance(detected, profile=effective)
    if not cell_acceptance['ok']:
        block(cell_acceptance['code'], cell_acceptance['message'])
        runtime = {'ok': False, 'state': cell_acceptance['reason'], 'cell_id': detected.get('cell_id'),
                   'profile_id': None, 'expected': {}, 'actual': {}, 'mismatches': {},
                   'attestation': 'cell not accepted; lock not applied'}
    else:
        runtime = qualified_runtime.inspect_current(profile=effective, extras=('ops', 'brief'),
                                                    cell_id=detected['cell_id'])
    if identity.get('identity_source') != 'embedded_descriptor' or not identity.get('commit') or identity.get('source_dirty'):
        block('build_unqualified', 'build_unqualified: install a qualified wheel; source/env identity is insufficient')
    if cell_acceptance['ok'] and not runtime['ok']:
        from .. import __version__
        requirement, constraints = profile_install(effective, cell_id=detected.get('cell_id'))
        block('runtime_unqualified', f"runtime_unqualified ({runtime.get('state', 'drift')}): package versions differ: "
              + ', '.join(sorted(runtime['mismatches']))
              + f'; install the exact qualified dependencies of the {effective} profile '
              + f'(pip install -c {constraints} "{requirement}=={__version__}"), then re-preview')
    if not Path(python).is_file() or not os.access(python, os.X_OK) or sqlite_runtime.is_ephemeral(python):
        block('runtime_unqualified', 'absolute durable Python executable required (no uvx ephemeral runtime)')
    if importlib.util.find_spec('tiktoken') is None:
        block('runtime_unqualified', 'install memory-os-ai[ops,brief] before apply; no implicit dependency install')
    if result['unknown_clients']:   # 4.4.0 (C5): a fragment target is named, with the command that prints it
        from .client_fragments import unknown_hint
        block('client_unknown', 'unknown clients' + unknown_hint(result['unknown_clients']))
    path_refusal_codes = ('client_unsupported_on_os', 'client_env_override',
                          'client_xdg_outside_home', 'client_xdg_invalid')
    if _winfs.WINDOWS:
        path_refusal_codes += WINDOWS_PATH_REFUSAL_CODES
    for code in path_refusal_codes:
        refused = [c for c in result['clients'] if c.get('refusal_code') == code]
        if refused:
            block(code, '; '.join(c['refusal'] for c in refused))
    conflicts = [c['client'] for c in result['clients'] if c['action'].startswith('refuse-existing')]
    if conflicts:
        block('client_entry_conflict', 'client_entry_conflict: an existing memory-os-ai entry is not proven to be ours for '
              + ', '.join(conflicts) + '; nothing is overwritten silently (name the client with --replace-existing, '
              'or edit it by hand)')
    if any(c['action'].startswith('refuse') and not c['action'].startswith('refuse-existing')
           and c.get('refusal_code') not in path_refusal_codes for c in result['clients']):
        block('client_config_manual', 'manual client setup required; select only eligible clients')
    client_cli = {}
    if _winfs.WINDOWS:
        _windows_claude_preflight(block, client_cli, result, python, client_env)
    elif any(c['client'] == 'claude-code' and c['action'] in {'create', 'replace'} for c in result['clients']):
        client_cli['claude'] = which('claude')
        if not client_cli['claude']:
            block('client_cli_missing', 'client_cli_missing: the claude CLI is not on PATH; Claude Code is configured '
                  'only through claude mcp add --scope user')
    if any(c['client'] == 'claude-desktop' and c.get('refusal_code') != 'client_unsupported_on_os'
           for c in result['clients']):
        if _winfs.WINDOWS:
            from . import winproc
            desktop = winproc.claude_app_code(run=None if run is subprocess.run else run)
        else:
            desktop, _, _ = _job_run(['pgrep', '-x', 'Claude'], run=run, timeout=5)
        if desktop != 1:
            block('client_app_running', 'quit Claude Desktop before apply; live config may be rewritten by the app')
    # The preview validates an existing token (owner, mode 0600, one link, size, format; 4.0 behaviour): a corrupt
    # one is refused during this quickstart preview, before its apply. In the interactive bootstrap this preview
    # runs after the [y/N] answer and the venv creation, still before quickstart --apply. The value stays in this
    # frame: never returned, printed, hashed nor put in the plan or its digest.
    token = read_token(settings.token_file)
    required = max(minimum, resource_plan['peak_additional_bytes_upper_bound'] + 1_000_000_000)
    if result['disk_free_bytes'] < required:
        block('disk_guard', f'disk guard: {result["disk_free_bytes"]} bytes free < required {required} bytes '
              f'(effective minimum {minimum} bytes; provisioning peak + 1000000000 bytes margin)')
    loaded = _job_state(service, run=run) if manager is not None else 'unsupported'
    service['loaded_state'] = loaded
    if _winfs.WINDOWS and service['state'] == 'foreground':
        service['loaded_state'] = 'foreground'
        _foreground_preflight(block, settings, result)
        foreground_unsafe = _foreground_private_directories(block, settings)     # 4.3.0, W7-FIX3 (#227)
    elif manager is None:
        # No launchd and no usable systemd --user: said as such, never as an occupied port or label.
        block('service_manager_unavailable', managers.unavailable(host) + '; nothing written')
    elif service['state'] not in {'absent', 'owned'} or loaded in {'unknown', 'foreign-or-unattested'}:
        block('service_foreign', 'foreign/different/unattested service: no repair, stop or overwrite')
    if service['state'] == 'absent' and (loaded != 'absent' or result['port_state'] != 'free'):
        # A port that could not be probed is not a free port: same refusal, said as what it is.
        block('port_or_label_occupied', manager.occupied + (
            ' (the port could not be probed: its state is unknown, which is never a free port)'
            if result['port_state'] == 'unknown' else ''))
    if service['state'] == 'owned' and loaded == 'absent':
        # An interrupted install (plist written, job never loaded) is said here, not discovered at apply.
        stamp = next((directory.name for directory, document in _install_journals(home / JOURNAL_SUBDIR)
                      if document.get('steps', {}).get('service', {}).get('created') is True
                      and document.get('service', {}).get('path') == service['path']), '<stamp>')
        block('service_not_loaded', 'service_not_loaded: the service definition exists but its job is not loaded '
              f'(interrupted install); roll it back with quickstart --undo {stamp} --with-service, then re-preview')
    if service['state'] == 'owned' and token is None:
        block('service_foreign', 'existing service token missing; no replacement token')
    if service['state'] == 'absent' and settings.store_dir.exists() and any(settings.store_dir.iterdir()):
        block('store_not_empty', 'store_not_empty: non-empty store: use the qualified upgrade runbook, never reset/migrate here')
    if _winfs.WINDOWS and service['state'] == 'foreground':
        # 4.3.0, W7-FIX3 (Codex r2): the same checks, but a store or logs path is refused BY NAME, never replaced by
        # quickstart_refused or an exception (the branch below is the 4.1 code, unchanged, for every other case).
        _foreground_path_checks(block, settings, home, backend, foreground_unsafe)
    else:
        if backend == 'sqlite':
            from ..sqlite_store import validate_sqlite_target
            try:
                validate_sqlite_target(settings.store_dir)
            except ValueError:
                block('store_not_empty', 'SQLite target refused: choose a fresh non-legacy directory; no implicit migration')
        # Reject unexpected path redirects before any download/token write. 4.4.0 (I9): the HTTP server's own log
        # (logs/server.log) too, checked like server.err (the server refuses an unsafe one at run time anyway).
        for path in (settings.token_file, settings.backup_key,
                     settings.store_dir / ('store.sqlite3' if backend == 'sqlite' else 'items.jsonl'),
                     settings.ops_dir / 'logs/server.err', settings.ops_dir / 'logs/server.log'):
            _safe_path(path, home)
    key_plan = backup_key_plan(settings, backend, new_install=service['state'] == 'absent')
    if _winfs.WINDOWS and service['state'] == 'foreground':
        key_plan = backup_key_plan(settings, backend, new_install=True)   # a foreground install is always new
    if key_plan['action'] == 'refuse':
        block('backup_key_unsafe', f"backup_key_unsafe: {settings.backup_key} is not a valid 0600 key file of this "
              f"user ({key_plan['state']}); it is never overwritten: fix or move it, then re-preview")
    notices = []
    if adopted is not None and not provision.same_path(adopted, provision.private_cache()):
        notices.append('model_cache_shared: the service definition names a cache that other projects may empty; it is '
                       'only read and the definition is kept, and the model is loaded from the cache of Memory OS ai')
    if backend == 'sqlite' and key_plan['state'] == 'absent' and key_plan['action'] == 'none':
        notices.append(f'backup_key_missing: {settings.backup_key} is absent on this existing installation; a '
                       'reconfiguration never creates it: restore your copy, or run memory-os-admin backup-key create')
    if 'claude-code' in clients and (Path.cwd() / '.mcp.json').exists():
        notices.append('Project .mcp.json can override user scope; inspect it before claiming a connection')
    if 'gemini-cli' in clients:
        notices.append('Gemini CLI folder trust is a separate user choice; configuration does not prove a connection')
    notices += client_notices(clients, home)
    if manager is not None:
        notices += manager.notices(service['label'])
    if _winfs.WINDOWS and service['state'] == 'foreground':
        notices.append(FOREGROUND_NOTICE.format(profile=effective))
    return {**result, 'ok': not blockers, 'profile': effective, 'identity': identity, 'service': service,
            'backup_key': key_plan, 'write_targets': write_targets(settings, home),
            'blockers': blockers, 'blocker_codes': blocker_codes, 'sqlite_runtime': sqlite_report, 'notices': notices,
            'sqlite_attestation': sqlite_attestation,
            **({'sqlite_runtime_target': target_report} if target_report is not sqlite_report else {}),
            'disk_min_free_bytes': minimum, 'disk_required_free_bytes': required,
            'backend': backend, 'work_state': backend == 'sqlite', 'runtime_qualification': runtime,
            'cell': detected, 'cell_acceptance': cell_acceptance,
            'client_env': client_env, 'client_cli': client_cli, 'replace_existing': sorted(replace_existing),
            'writes': 'none (preview)', 'stage': 'preview'}


def _sqlite_triplet(value):
    return sqlite_runtime.triplet(value)


def _ready(settings, identity, *, backend='sqlite', profile='semantic'):
    """Readiness of the started service, exactly for the expected profile; None while it is not ready."""
    from .auth import http_get
    status, body = http_get(settings.ready_url, settings, timeout=2)
    if status not in (200, 503):
        return None
    try:
        response = json.loads(body)
    except (ValueError, TypeError):
        raise QuickstartError('Invalid readiness response') from None
    if response.get('commit') != identity['commit'] or response.get('version') != identity['version']:
        raise QuickstartError('Service build identity differs; no client config written')
    if status != 200:
        if response.get('reason') == 'retrieval_unavailable':    # 4.5.0 (Lot 2): the server stays up without its model
            raise QuickstartError('The service runs but cannot load its retrieval model; no client config written',
                                  code='service_startup_failed')
        return None
    mismatch = 'service_profile_mismatch'
    if response.get('ready') is not True or response.get('reason') != 'ready':
        raise QuickstartError('Retrieval not ready (work-only is insufficient)')
    caps = response.get('capabilities') or {}
    store = caps.get('store') if isinstance(caps.get('store'), dict) else {}
    expected_backend = 'sqlite_s1' if backend == 'sqlite' else 'jsonl'
    if (store.get('backend') != expected_backend or not store.get('instance_id')
            or caps.get('work_state') is not (backend == 'sqlite')):
        raise QuickstartError('Existing store/profile differs; use qualified upgrade runbook', code=mismatch)
    policies = caps.get('policies') if isinstance(caps.get('policies'), dict) else {}
    encoding = caps.get('encoding') if isinstance(caps.get('encoding'), dict) else {}
    tokenizer_ready = bool((caps.get('brief') or {}).get('tokenizer', {}).get('ready'))
    if profile == 'lexical':
        from ..config import LEXICAL_MARKER, LEXICAL_POLICY
        if (caps.get('retrieval_profile') != LEXICAL_MARKER or policies.get('ranking_policy') != LEXICAL_POLICY
                or policies.get('bm25_profile') != 'scoped_literal' or policies.get('lexical_guard_k') != 3
                or encoding.get('state') != 'absent_by_profile' or encoding.get('profile') is not None
                or not tokenizer_ready):
            raise QuickstartError('Service is not exactly the lexical profile; no client config written', code=mismatch)
    else:
        encoder = encoding.get('profile') or {}
        from .provision import catalog
        from .qualified_runtime import compare
        if not compare(encoder.get('runtime') or {}, encoding_only=True)['ok']:
            raise QuickstartError('Server encoder runtime differs from qualified package versions', code=mismatch)
        if (encoding.get('requested_device') != 'auto' or encoder.get('dtype') != 'native'
                or encoder.get('batch_size') != 32 or encoder.get('model_revision') != catalog()['revision']
                or encoder.get('max_seq_length') != 512 or encoding.get('model') != catalog()['model_id']
                or policies.get('bm25_profile') != 'scoped_literal' or policies.get('lexical_guard_k') != 3
                or not tokenizer_ready):
            raise QuickstartError('Service profile or exact tokenizer differs', code=mismatch)
    if backend == 'sqlite':
        # The SERVER process attests the library it loaded; this interpreter's own check is not enough.
        served = sqlite_runtime.server_attestation(store.get('sqlite_version'))
        refusal = None
        if served['state'] == 'unattested':
            refusal = QuickstartError('The running server does not attest a readable SQLite version',
                                      code='sqlite_runtime_unattested')
        elif not served['ok']:
            refusal = QuickstartError('The running server loaded a SQLite older than the engine floor (version '
                                      f"{served['version']}, minimum {sqlite_runtime.MIN_VERSION[0]}."
                                      f"{sqlite_runtime.MIN_VERSION[1]}.{sqlite_runtime.MIN_VERSION[2]}); start it "
                                      'from a durable interpreter whose loaded SQLite meets the minimum',
                                      code='sqlite_runtime_too_old')
        if refusal is not None:
            refusal.sqlite_server = served  # the value read back travels with the refusal, into the report
            raise refusal
    return response


async def _relay_probe(python, env, *, demo=False, expected=None):
    """Prove the packaged relay, not just direct HTTP. No mutation unless demo is explicit."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import anyio
    with anyio.fail_after(60):
        params = StdioServerParameters(command=python, args=['-m', 'memory_os_v4.ops.relay'],
            env={**os.environ, **env, 'MEMORY_V4_CLIENT_ID': 'quickstart', 'MEMORY_V4_PROJECT': '*',
                 'PYTHONPATH': '', 'PYTHONNOUSERSITE': '1'})
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            init = await session.initialize()
            if expected and init.serverInfo.version != expected['version']:
                raise QuickstartError('Relay handshake version differs')
            tools = await session.list_tools()
            required = {'memory_status', 'memory_chat_save', 'memory_search', 'memory_request_status'}
            if expected and expected['capabilities'].get('work_state'):
                required |= {'memory_task_list', 'memory_task_create', 'memory_task_update'}
            if not required <= {t.name for t in tools.tools}:
                raise QuickstartError('Relay tool contract missing')
            status = await session.call_tool('memory_status', {'project': '*'})
            if status.isError:
                raise QuickstartError('Relay memory_status failed')
            deployed = json.loads(status.content[0].text)
            if expected and deployed.get('capabilities', {}).get('store', {}).get('instance_id') != expected['capabilities']['store']['instance_id']:
                raise QuickstartError('Relay connected to a different store identity')
            if expected and expected.get('_data_dir') and deployed.get('data_dir') != expected['_data_dir']:
                raise QuickstartError('Relay store directory differs from selected installation')
            result = {'connected': True, 'tool_count': len(tools.tools), 'real_client_usage': 'unmeasured'}
            if expected and expected['capabilities'].get('work_state'):
                listed = await session.call_tool('memory_task_list',
                    {'project': 'memory-os-quickstart-check-' + uuid.uuid4().hex, 'limit': 1})
                task_result = json.loads(listed.content[0].text) if listed.content else {}
                if listed.isError or task_result.get('ok') is not True or not isinstance(task_result.get('tasks'), list):
                    raise QuickstartError('SQLite work state list failed; no automatic task mutation')
                result['work_state_read_verified'] = True
            if not demo:
                return result
            project = 'memory-os-demo-' + uuid.uuid4().hex
            request = 'quickstart-demo-' + uuid.uuid4().hex
            key = 'handoff-' + uuid.uuid4().hex
            saved = await session.call_tool('memory_chat_save', {
                'project_label': project, 'request_id': request,
                'messages': [{'role': 'user', 'content': f'Demo decision: {key}.'}],
                'facts': [{'text': f'The demo project decision is {key}.'}]})
            if saved.isError:
                # Never retry: relay journals uncertain mutations; operator resolves status.
                raise QuickstartError(f'Demo not confirmed; inspect memory_request_status for {request}; never replay')
            searched = await session.call_tool('memory_search', {'project': project, 'query': key, 'top_k': 10})
            if searched.isError or key not in json.dumps(searched.model_dump()):
                raise QuickstartError('Demo saved but not found; no replay or automatic cleanup')
            result['demo'] = {'project': project, 'request_id': request, 'saved_and_found': True,
                              'handoff_instruction': 'Ask a second chosen assistant to search this demo project; real cross-client use is not measured.'}
            return result


def _bootout(service, *, run):
    """One ``launchctl bootout``; returns 'ok', 'failed' (non-zero code) or 'timeout'. Output is never kept.

    Through the manager of the plan: ONE ``systemctl --user disable --now`` with ``systemd --user``.
    """
    manager = managers.manager_of(service)
    return manager.stop(service, run=run) if manager else 'failed'


def _confirmed_stop(service, port, *, run, stop_timeout=10.0, sleep=None, clock=None) -> dict:
    """ONE stop of our attested job, then a BOUNDED confirmation: ``{"stopped": bool, "outcome": ...}``.

    A zero return code of the stop command is not a stop. ``stopped`` is true only when, within
    ``stop_timeout``, the manager attests the absence by its strict predicate (launchd: return
    code 113 AND "Could not find service"; systemd: a complete, valid ``show`` with no main
    process, no activity and no activation, which is also how "no process" is read) AND the
    port of the service is ``free``: a refused connection. A port that cannot be read (timeout,
    permission, any other error) is ``unknown`` and confirms nothing. ``stop_timeout`` is the
    total time of the confirmation on a monotonic clock, observations included (``_await_stop``,
    the same confirmation as ``stop_owned_service``). Outcomes: ``confirmed``, ``stop-failed``,
    ``stop-timeout``, ``stop-not-confirmed`` (with what was last seen). No retry, no forced kill.
    """
    sent = _bootout(service, run=run)
    if sent != 'ok':
        # A stop command that failed or did not answer proves nothing either way: the state is
        # observed once and reported; it is never a confirmed stop (no retry, no second command).
        state, port_state = _await_stop(service, port, run=run, stop_timeout=0, sleep=sleep or time.sleep,
                                        clock=clock or time.monotonic)
        return {'stopped': False, 'outcome': 'stop-timeout' if sent == 'timeout' else 'stop-failed',
                'observation': 'indeterminate' if state == 'unknown' else state, 'port': port_state}
    state, port_state = _await_stop(service, port, run=run, stop_timeout=stop_timeout,
                                    sleep=sleep or time.sleep, clock=clock or time.monotonic)
    if state == 'absent' and port_state == 'free':
        return {'stopped': True, 'outcome': 'confirmed'}
    return {'stopped': False, 'outcome': 'stop-not-confirmed',
            'observation': 'indeterminate' if state == 'unknown' else state, 'port': port_state}


# ---------- 4.3.0, W4: Windows, no service manager (D11; decision on requirement 5, contract 4.3.0 §8) ----------
FOREGROUND_NOTICE = ('Windows: no service manager (D11; a scheduled task is deferred). The apply proves this '
                     'installation with a TEMPORARY foreground server (a process group of its own): /ready answered '
                     'by that very process, doctor and a relay connection, then a stop by CTRL_BREAK_EVENT with exit '
                     'code 0. Afterwards start the service yourself, in the foreground: memory-os-admin serve '
                     '--profile {profile} (Ctrl+C stops it).')
FOREGROUND_READY_STEP = 0.25           # E6: short waits only


def _secret_file_error():
    from .auth import SecretFileError
    return SecretFileError


def _foreground_preflight(block, settings, result) -> None:
    """A foreground install is always a new installation: its port free, its store empty (else refused)."""
    if result['port_state'] != 'free':
        block('port_or_label_occupied', f'port_or_label_occupied: port {settings.port} is not free '
              f'({result["port_state"]}; an unprobed port is never free): the temporary foreground server could '
              'not prove this installation; nothing written')
    if _foreground_directory_state(settings.store_dir) == 'full':     # 4.3.0, W7-FIX3: qualified before any listing
        block('store_not_empty', 'store_not_empty: non-empty store: on Windows quickstart proves a new installation '
              'only (no service manager); use the qualified upgrade runbook, never reset/migrate here')


def _foreground_directory_state(store) -> str:
    """4.3.0, W7-FIX3 (Codex r1): ``absent``, ``empty``, ``full`` or ``unusable`` for the store or the ``logs``
    directory, the path QUALIFIED by ``lstat`` before any listing: a file, a link, a reparse point, or an error of
    reading (``lstat`` or the listing itself: a directory whose listing is denied) is ``unusable`` (refused, named, by
    the preflight), never an exception."""
    try:
        info = os.lstat(store)
    except FileNotFoundError:
        return 'absent'
    except OSError:
        return 'unusable'
    if not stat.S_ISDIR(info.st_mode) or _winfs.is_reparse(info):
        return 'unusable'
    try:
        with os.scandir(store) as entries:
            return 'full' if next(entries, None) is not None else 'empty'
    except OSError:
        return 'unusable'


def _foreground_grants_outside(security, mine) -> bool:
    """4.3.0, W7-FIX3 (Codex r1, point 3): the DACL of an existing store or ``logs`` directory gives a right (any
    right, read included) to an account outside this user, SYSTEM and Administrators, on the directory itself OR by
    inheritance (``OI``, ``CI``, ``IO`` ACEs, which the files created inside receive: SQLite's ``-wal``/``-shm``
    included). Unlike ``_winfs.aces_grant`` (whose contract, the rights on the object itself, stays), inherit-only
    ACEs count. A NULL DACL, an ACE that cannot be interpreted, CREATOR GROUP: outside. CREATOR OWNER (it becomes the
    creator: this user, or SYSTEM/Administrators, the only ones who may create there) and OWNER RIGHTS (the owner,
    this user here) are not. A deny ACE never narrows anything."""
    aces = security.get('aces')
    if aces is None:
        return True
    trusted = {*mine, _winfs.SYSTEM_SID, _winfs.ADMINISTRATORS_SID, _winfs.OWNER_RIGHTS_SID, 'S-1-3-0'}
    for kind, _flags, mask, sid in aces:
        if kind in _winfs.DENY_ACE_TYPES:
            continue
        if kind not in _winfs.ALLOW_ACE_TYPES or mask is None:
            return True
        if mask and sid not in trusted:
            return True
    return False


def _foreground_directory_safe(path) -> bool:
    """4.3.0, W7-FIX3 (#227; strict rule, Romain's decision of 2026-12-04): an EXISTING (or just created) store or
    ``logs`` directory of a foreground install may be used. Qualified first by ``lstat``: a real directory, no link
    nor reparse point. POSIX (never reached by the product: foreground installs are Windows only): ``_private`` (mode
    0700, this user). Windows: its DACL (read by handle, local NTFS: ``_winfs.security_of``) gives no right, effective
    or inheritable, to anyone but this user, SYSTEM and Administrators (``_foreground_grants_outside``); it IS the
    private protected DACL of ``_winfs`` (``_private``: owner this user, protected, one ACE for this user alone; no
    exception for a DACL inherited from the profile nor for TokenOwner); and every directory of its path passes the
    anchor rule of the backup key path (``backup._check_key_directories_windows``: from the drive root, no reparse
    point, ancestors this user's and writable by nobody else or root's with no entry replaceable by others, the
    directory itself this user's and writable by nobody else). Any error of reading: not usable."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode) or _winfs.is_reparse(info):
        return False
    if not _winfs.WINDOWS:
        return _private(path, 0o700, directory=True)
    from .backup import _check_key_directories_windows
    try:
        security, mine = _winfs.security_of(path=path), _winfs.owner_sids()
        if _foreground_grants_outside(security, mine) or not _private(path, 0o700, directory=True):
            return False
        _check_key_directories_windows(path / 'entry')   # the walk ends with ``path`` itself as its last directory
    except Exception:       # noqa: BLE001 - unreadable, refused by the rule, or anything else: never usable
        return False
    return True


def _foreground_unsafe_directories(settings) -> list:
    """4.3.0, W7-FIX3 (#227): the store (unusable, or empty and not usable; a non-empty one is ``store_not_empty``) and
    ``<ops_dir>/logs`` (unusable, or present and not usable) of a foreground install. They are never written into."""
    unsafe = []
    state = _foreground_directory_state(settings.store_dir)
    if state == 'unusable' or (state == 'empty' and not _foreground_directory_safe(settings.store_dir)):
        unsafe.append(settings.store_dir)
    logs = settings.ops_dir / 'logs'
    state = _foreground_directory_state(logs)          # Codex r1 (P1 0f4f570): an unreadable logs is refused too
    if state == 'unusable' or (state in ('empty', 'full') and not _foreground_directory_safe(logs)):
        unsafe.append(logs)
    elif state == 'full':
        # Codex r2: an existing server log receives the raw output of the server: it must be a private file of this
        # user (regular, one link, no reparse point, the private DACL), else refused; never changed, never written.
        log = logs / 'server.err'
        try:
            os.lstat(log)
        except FileNotFoundError:
            return unsafe
        except OSError:
            return unsafe + [log]
        if not _private(log, 0o600):
            unsafe.append(log)
    return unsafe


def _foreground_private_directories(block, settings) -> list:
    """4.3.0, W7-FIX3 (#227), preflight of a foreground install: an existing store or ``logs`` directory that may not be
    used, or an existing server log that is not a private file of this user, is refused, named. Returns them (the
    rest of the preflight never reads them again: ``_foreground_path_checks``)."""
    unsafe = _foreground_unsafe_directories(settings)
    for path in unsafe:
        block('private_directory_unsafe', f'private_directory_unsafe: {path} exists and may not be used: a store or '
              'logs directory must be a real directory (no link nor reparse point) with the private DACL of this user '
              '(protected, this user alone: a DACL inherited from the profile is not), on a path others may not '
              'change, and a server log a private file of this user; it is never written into: move it away (or remove '
              'it if it is empty), then re-preview; nothing written')
    return unsafe


def _foreground_path_checks(block, settings, home, backend, unsafe) -> None:
    """4.3.0, W7-FIX3 (Codex r2), preflight of a foreground install: the two checks of ``prepare`` that read the store
    and log paths (``validate_sqlite_target``, ``_safe_path``), with every refusal ON THOSE PATHS named
    (``private_directory_unsafe``) and never turned into ``quickstart_refused`` or an exception: a path already refused
    (``unsafe``) is not read again; a link on the path, a file that is not ours, or an error of reading is refused by
    name. The token and key paths keep their 4.1 check (``_safe_path``, raising)."""
    from .diagnostics import exception_label      # 4.4.0 #234: a listed class name or 'other', never a raw one
    store, logs = settings.store_dir, settings.ops_dir / 'logs'
    if backend == 'sqlite' and store not in unsafe:
        from ..sqlite_store import validate_sqlite_target
        try:
            validate_sqlite_target(store)
        except ValueError:
            block('store_not_empty', 'SQLite target refused: choose a fresh non-legacy directory; no implicit migration')
        except OSError as exc:
            unsafe.append(store)
            block('private_directory_unsafe', f'private_directory_unsafe: {store} cannot be read '
                  f'({exception_label(exc)}); it is never written into: fix or move it, then re-preview; nothing written')
    log = logs / 'server.err'
    for path, guarded in ((settings.token_file, None), (settings.backup_key, None),
                          (store / ('store.sqlite3' if backend == 'sqlite' else 'items.jsonl'), store), (log, logs)):
        if guarded is None:
            _safe_path(path, home)
            continue
        if guarded in unsafe or path in unsafe:
            continue
        try:
            _safe_path(path, home)
        except (QuickstartError, OSError) as exc:
            unsafe.append(guarded)
            block('private_directory_unsafe', f'private_directory_unsafe: {path} may not be used '
                  f'({exception_label(exc)}: a link on its path, not a regular file of this user with one link, or '
                  'unreadable); it is never written into: fix or move it, then re-preview; nothing written')


def _foreground_env(service_env: dict) -> dict:
    """The environment of the temporary child: the inherited one minus ``MEMORY_V4_*``, plus the plan's (as serve)."""
    env = {key: value for key, value in os.environ.items() if not key.startswith('MEMORY_V4_')}
    env.update(service_env)
    return env


def _foreground_popen(argv, env, stderr):
    """The temporary child of a Windows apply: the plan's server command, in a process group of its own AND in a Job
    Object of its own by construction (``_winfs.JobChild``: created suspended, assigned, resumed; Codex W4 r2, rule
    4). A failure to set up the job refuses before anything runs."""
    from .serve import CREATE_NEW_PROCESS_GROUP
    return _winfs.JobChild(argv, env, stderr_fd=stderr, creationflags=CREATE_NEW_PROCESS_GROUP)


def _foreground_defer_interrupts(foreground, signals=None) -> None:
    """Codex W4 r1, point 1: from BEFORE the temporary child exists until its cleanup has ended, Ctrl+C and Ctrl+Break
    are only RECORDED (``foreground['interrupted']``), never raised by the handler: no interruption can fall between
    the creation of the child and its registration, nor inside the cleanup. They are honoured at the checkpoints
    (``_foreground_checkpoint``: after the registration, in the readiness loop, between the stages), where the child
    is registered and the ``finally`` of the apply stops it. Main thread only (elsewhere no handler can be set)."""
    import signal
    import threading
    signals = signals or signal
    if threading.current_thread() is not threading.main_thread():
        return
    lock = foreground.setdefault('resume_lock', threading.RLock())

    def record(signum, frame):
        # W4 r5: under the lock of the resumption section (_winfs.resume_guarded): recorded either before the
        # predicate of an auxiliary (never resumed) or after its resumption (ended by its job); waits at most for a
        # predicate and one non-blocking native call. W4 r6: an RLock, so a second signal handled INSIDE this
        # handler (same main thread) re-enters instead of waiting for itself.
        with lock:
            foreground.setdefault('interrupted', []).append(signum)
    foreground['previous_handlers'] = {signum: signals.signal(signum, record)
                                       for signum in (signals.SIGINT, signals.SIGBREAK)}
    foreground['signals'] = signals


def _foreground_restore_interrupts(foreground) -> None:
    previous, signals = foreground.pop('previous_handlers', None), foreground.pop('signals', None)
    for signum, before in (previous or {}).items():
        signals.signal(signum, before)


def _foreground_checkpoint(foreground) -> None:
    """A recorded interruption is raised here, where the temporary child is registered (point 1)."""
    if foreground.get('interrupted'):
        raise KeyboardInterrupt


FOREGROUND_STEP = 0.5        # E6: every wait of the foreground phases, interruptions served at this pace


def _foreground_call(foreground, function, *args, step=FOREGROUND_STEP, **kwargs):
    """A blocking READ-ONLY call of the foreground phases (readiness, doctor) in a worker thread, waited for by steps
    of at most ``step``: a recorded interruption is raised within one step and the call is abandoned (Codex W4 r2,
    point 2). Never used for a write."""
    import threading
    _foreground_checkpoint(foreground)
    box = {}

    def run():
        try:
            box['value'] = function(*args, **kwargs)
        except BaseException as exc:      # noqa: BLE001 - handed back to the caller below
            box['error'] = exc
    worker = threading.Thread(target=run, name='memory-os-foreground-call', daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(step)
        _foreground_checkpoint(foreground)
    if 'error' in box:
        raise box['error']
    return box.get('value')


# Codex W4 r3, rule 4 (decision of Claude): the relay probe and the demo leave the process of the apply. They run in an
# AUXILIARY process (this interpreter, -I), started like the temporary server (``_winfs.JobChild``: a Job Object of its
# own, KILL_ON_JOB_CLOSE, created suspended, assigned, resumed), which prints ONE JSON line and exits 0 or 1. The apply
# only waits on its handle by steps, reads a code and a line: no anyio portal, no cooperative cancellation here.
# Every write of the demo goes through the server (``memory_chat_save`` over HTTP, SQLite transactions server-side);
# the relay keeps only its private ledger (``request_journal``), built for a relay that dies (orphan entries).
RELAY_AUX_DEADLINE = 75.0       # the probe's own fail_after(60) plus the start of an interpreter and of the relay
AUX_OUTPUT_MAX = 16 * 1024      # W4 r4: at most this many bytes of the auxiliary's answer are ever read
AUX_JSON_MAX_DEPTH = 64         # 4.3.1 Lot 2 (D6): explicit nesting bound of that answer, checked before json.loads
AUX_REFUSAL_CODES = frozenset({'quickstart_refused', 'relay_probe_failed'})   # 4.4.0 #234: our codes, a closed list
AUX_ERROR_MAX = 512             # 4.4.0 #234: longest message of ours accepted from an auxiliary
AUX_STDERR_TAIL = 8192          # 4.4.0 #234: bytes of its standard error classified (as ``_startup_failure``)
WINDOWS_COMMAND_LINE_MAX = 32_767   # CreateProcessW's limit in UTF-16 units, NUL included, checked before creation
RELAY_AUX_SCRIPT = r"""
import json, sys
spec = json.loads(sys.argv[1])
try:
    import anyio
    from memory_os_v4.ops import quickstart

    async def main():
        return await quickstart._relay_probe(spec["python"], spec["env"], demo=spec["demo"], expected=spec["expected"])
    result = anyio.run(main)
    line, code = {"ok": True, "result": result}, 0
except BaseException as exc:
    from memory_os_v4.ops import quickstart
    from memory_os_v4.ops.diagnostics import exception_label
    ours = isinstance(exc, quickstart.QuickstartError) and getattr(exc, "code", None) in quickstart.AUX_REFUSAL_CODES
    line = {"ok": False, "code": getattr(exc, "code", None) if ours else None,
            "error": str(exc) if ours else exception_label(exc)}
    code = 1
sys.stdout.buffer.write((json.dumps(line, default=str, ensure_ascii=True) + "\n").encode("ascii"))
sys.stdout.buffer.flush()
sys.exit(code)
"""


def _relay_expected(ready) -> dict:
    """W4 r4: the ONLY fields of the /ready answer that ``_relay_probe`` reads (version, work state, store instance,
    data directory): the command line of the auxiliary carries nothing else."""
    capabilities = ready.get('capabilities') if isinstance(ready.get('capabilities'), dict) else {}
    store = capabilities.get('store') if isinstance(capabilities.get('store'), dict) else {}
    return {'version': ready.get('version'), '_data_dir': ready.get('_data_dir'),
            'capabilities': {'work_state': capabilities.get('work_state'),
                             'store': {'instance_id': store.get('instance_id')}}}


def _relay_aux_argv(python, env, *, demo, expected):
    """The command of the auxiliary process (a test seam: a test replaces the script, never the mechanism)."""
    spec = {"python": python, "env": env, "demo": demo, "expected": expected}
    return [sys.executable, "-I", "-B", "-c", RELAY_AUX_SCRIPT, json.dumps(spec, default=str)]


def _foreground_aux_spawn(argv, *, stdout_fd, stderr_fd, may_resume=None, resume_lock=None):
    """The auxiliary process in a Job Object of its own and a process group of its own (a console Ctrl+C reaches the
    apply, which ends the job; never the auxiliary directly). ``may_resume`` is asked just before its first
    instruction, indivisibly from it under ``resume_lock`` (``_winfs.resume_guarded``)."""
    from .serve import CREATE_NEW_PROCESS_GROUP
    return _winfs.JobChild(argv, dict(os.environ), stdout_fd=stdout_fd, stderr_fd=stderr_fd,
                           creationflags=CREATE_NEW_PROCESS_GROUP, may_resume=may_resume, resume_lock=resume_lock)


def _foreground_end_job(job, *, clock=time.monotonic, sleep=time.sleep, budget=5.0) -> dict:
    """``TerminateJobObject``, then the job seen EMPTY (``ActiveProcesses == 0``), by waits of at most 0.5 s within
    ``budget``: ``ended`` or ``unconfirmed`` (never assumed). A failure to terminate is recorded by its listed class
    name and its Windows error number only (4.4.0 #234, ``diagnostics.os_error_label``)."""
    from .diagnostics import os_error_label
    out = {}
    try:
        job.terminate_job(1)
    except OSError as exc:
        out['terminate_error'] = os_error_label(exc)
    deadline = clock() + budget
    active = _foreground_active(job)
    while active != 0 and clock() < deadline:
        sleep(min(0.5, max(0.01, deadline - clock())))
        active = _foreground_active(job)
    out.update(outcome='ended' if active == 0 else 'unconfirmed', active_processes=active)
    return out


def _aux_result_valid(phase, result) -> bool:
    """The schema of a successful answer: what ``_relay_probe`` returns, nothing else."""
    if not isinstance(result, dict):
        return False
    allowed = {'connected', 'tool_count', 'real_client_usage', 'work_state_read_verified'} | (
        {'demo'} if phase == 'demo' else set())
    if set(result) - allowed or result.get('connected') is not True:
        return False
    if not isinstance(result.get('tool_count'), int) or isinstance(result.get('tool_count'), bool):
        return False
    if result.get('real_client_usage') != 'unmeasured':
        return False
    if 'work_state_read_verified' in result and result['work_state_read_verified'] is not True:
        return False
    if phase == 'demo':
        demo = result.get('demo')
        if not isinstance(demo, dict) or set(demo) != {'project', 'request_id', 'saved_and_found',
                                                       'handoff_instruction'}:
            return False
        if demo['saved_and_found'] is not True or not all(isinstance(demo[k], str)
                                                          for k in ('project', 'request_id', 'handoff_instruction')):
            return False
    return True


def _json_nesting_exceeds(text: str, limit: int) -> bool:
    """4.3.1 Lot 2 (D6): True when the nesting of arrays and objects goes beyond ``limit``, counted iteratively and
    OUTSIDE JSON strings: inside a string a backslash escapes the next character, so ``\\"`` does not end it and
    ``\\\\`` does not escape the closing quote. No recursion, hence the same answer on every CPython (3.12 and later
    parse 6 000 levels without a RecursionError, 3.11 does not). Only a text NOT refused by this bound reaches
    ``json.loads``: an invalid text that also nests beyond ``limit`` (``x`` then 65 ``[``) is labelled "JSON nested too
    deeply" rather than "not JSON" (refused either way); an invalid text within the bound is left to ``json.loads``."""
    depth = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in '[{':
            depth += 1
            if depth > limit:
                return True
        elif ch in ']}':
            depth -= 1
    return False


def _aux_answer(phase, raw: bytes):
    """W4 r4 (Codex, point 1): the answer of an auxiliary from at most ``AUX_OUTPUT_MAX`` bytes: strict UTF-8 (ASCII
    JSON), EXACTLY one complete line ended by ``\n``, a JSON object of the expected schema. ``(answer, None)`` or
    ``(None, reason)``; any deviation is a failure."""
    if len(raw) > AUX_OUTPUT_MAX:
        return None, 'output too large'
    try:
        text = raw.decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        return None, 'output not UTF-8'
    if not text.endswith('\n') or text.count('\n') != 1 or '\r' in text:
        return None, 'not exactly one complete line'
    if _json_nesting_exceeds(text[:-1], AUX_JSON_MAX_DEPTH):   # 4.3.1 Lot 2 (D6): never rely on RecursionError
        return None, 'JSON nested too deeply'
    try:
        answer = json.loads(text[:-1])
    except ValueError:
        return None, 'not JSON'
    except RecursionError:                      # W4 r5: kept as a guard behind the explicit bound (4.3.1 D6)
        return None, 'JSON nested too deeply'
    if not isinstance(answer, dict):
        return None, 'not a JSON object'
    if answer.get('ok') is True:
        if set(answer) != {'ok', 'result'} or not _aux_result_valid(phase, answer['result']):
            return None, 'unexpected result schema'
        return answer, None
    if (answer.get('ok') is False and set(answer) == {'ok', 'code', 'error'} and isinstance(answer['error'], str)
            and (answer['code'] is None or isinstance(answer['code'], str))):
        return answer, None
    return None, 'unexpected answer schema'


def _aux_failure(answer) -> tuple:
    """4.4.0 (#234): ``(error, code)`` of a failed answer. Ours only with a code of ``AUX_REFUSAL_CODES`` AND a message
    of printable ASCII of 1 to ``AUX_ERROR_MAX`` characters (kept as written, with its code); anything else is a
    foreign exception: a listed class name or ``other`` (W7-FIX2), code ``relay_probe_failed``; an unknown code is
    never echoed, its message never trusted."""
    from .diagnostics import EXCEPTION_TYPES, OTHER
    answer = answer or {}
    error, code = answer.get('error'), answer.get('code')
    if (isinstance(code, str) and code in AUX_REFUSAL_CODES and isinstance(error, str)
            and 0 < len(error) <= AUX_ERROR_MAX and error.isascii() and error.isprintable()):
        return error, code
    if error and error not in EXCEPTION_TYPES | {OTHER}:
        error = OTHER
    return error, 'relay_probe_failed'


def _aux_stderr_facts(path) -> dict:
    """4.4.0 (#234): what may leave the auxiliary's standard error: its size and the class names of the closed list at
    the start of the lines of its last ``AUX_STDERR_TAIL`` bytes (``diagnostics.exception_types``), never a line. A
    tail that starts inside the file drops its first (partial) line; nothing is read from an empty file."""
    from .diagnostics import exception_types
    facts = {'bytes': None, 'exception_types': []}
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)
        try:
            size, tail = os.fstat(fd).st_size, b''
            if size:
                os.lseek(fd, max(0, size - AUX_STDERR_TAIL), os.SEEK_SET)
                tail = os.read(fd, AUX_STDERR_TAIL)
        finally:
            os.close(fd)
    except OSError:
        return facts
    text = tail.decode('utf-8', errors='replace')
    if size > AUX_STDERR_TAIL:
        text = text.partition('\n')[2]
    facts.update(bytes=size, exception_types=exception_types(text))
    return facts


def _aux_remove_raw(record, *paths) -> None:
    """4.4.0 (#234): the raw files of an auxiliary whose job was SEEN EMPTY leave the journal (nothing holds them any
    more); a failure (Windows: a handle left by another program, winerror 32) is recorded by listed name and number
    (``raw_removed`` false, ``raw_error``), never fatal."""
    from .diagnostics import os_error_label
    record['raw_removed'] = True
    for path in paths:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            record['raw_removed'], record['raw_error'] = False, os_error_label(exc)


def _command_line_units(argv) -> int:
    """W4 r5: the size CreateProcessW checks: UTF-16 code units of the encoded command line (``list2cmdline``, as
    ``_winfs.JobChild`` builds it), terminating NUL included (a character outside the BMP counts 2)."""
    line = subprocess.list2cmdline([str(item) for item in argv])
    return len(line.encode('utf-16-le', errors='surrogatepass')) // 2 + 1


def _read_bounded(path, limit):
    fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)
    try:
        return os.read(fd, limit + 1)
    finally:
        os.close(fd)


def _foreground_aux(foreground, phase, argv, *, workdir, step=FOREGROUND_STEP, deadline=None,
                    clock=time.monotonic, sleep=time.sleep):
    """Run one auxiliary phase (``relay``, ``demo``) and return its result.

    - Never started once Ctrl+C was recorded: checked before the files are opened, again just before the creation,
      and LAST by ``may_resume`` just before the suspended child's first instruction (refused: terminated without
      running, ``KeyboardInterrupt``). The deadline counts from before the creation.
    - Waited for on its handle by steps of at most ``step``; ``deadline`` enforced HERE. Outcomes: ``expired``
      (``relay_probe_expired``), ``interrupted`` (``KeyboardInterrupt``), ``failed`` (``relay_probe_failed``).
    - A success needs the auxiliary's exit code 0, ONE valid line (``_aux_answer``, at most ``AUX_OUTPUT_MAX`` bytes)
      AND its job SEEN EMPTY afterwards (``ActiveProcesses == 0``, after ``TerminateJobObject`` if needed); otherwise
      ``relay_probe_failed`` (``aux_unconfirmed``). The job handle is always closed (KILL_ON_JOB_CLOSE: a last resort,
      never the proof).
    - 4.4.0 (#234): the auxiliary's raw ``{phase}-aux.out``/``.err`` (its line, its standard error and the relay's)
      leave the journal once its job was SEEN EMPTY, whatever the outcome (``exited``, ``interrupted`` or ``expired``
      ended): only ``stderr`` (``bytes``, ``exception_types`` of the closed list) and ``raw_removed`` (``raw_error``)
      are recorded. A job not seen empty, or a creation refused (``ResumeRefused``), leaves both files untouched and
      unread. A failed answer is ours only with a code of ``AUX_REFUSAL_CODES`` and a bounded message
      (``_aux_failure``); anything else is a listed class name or ``other``, code ``relay_probe_failed``."""
    import threading
    deadline = RELAY_AUX_DEADLINE if deadline is None else deadline
    began, outcome = clock(), None
    _foreground_checkpoint(foreground)
    record = foreground.setdefault('aux', {})[phase] = {}
    length = _command_line_units(argv)
    if length > WINDOWS_COMMAND_LINE_MAX:
        record.update(outcome='refused', command_line=length)
        raise QuickstartError(f'The {phase} check cannot start: its command line is {length} UTF-16 units with its '
                              f'terminator (Windows limit {WINDOWS_COMMAND_LINE_MAX}); nothing started',
                              code='relay_probe_failed')
    out_path, err_path = workdir / f'{phase}-aux.out', workdir / f'{phase}-aux.err'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW
    out_fd = _winfs.open(out_path, flags, 0o600)
    try:
        err_fd = _winfs.open(err_path, flags, 0o600)
        try:
            if foreground.get('interrupted'):               # again, just before the creation: nothing created
                record.update(outcome='interrupted', created=False, seconds=round(clock() - began, 3))
                raise KeyboardInterrupt
            try:
                job = _foreground_aux_spawn(argv, stdout_fd=out_fd, stderr_fd=err_fd,
                                            may_resume=lambda: not foreground.get('interrupted'),
                                            resume_lock=foreground.setdefault('resume_lock', threading.RLock()))
            except _winfs.ResumeRefused:
                record.update(outcome='interrupted', resumed=False, seconds=round(clock() - began, 3))
                raise KeyboardInterrupt from None
        finally:
            os.close(err_fd)
    finally:
        os.close(out_fd)
    foreground['aux_job'] = job
    confirmed = False
    try:
        while outcome is None:
            if foreground.get('interrupted'):
                outcome = 'interrupted'
            elif clock() - began >= deadline:
                outcome = 'expired'
            else:
                try:
                    job.wait(timeout=min(step, max(0.01, deadline - (clock() - began))))
                    outcome = 'exited'
                except subprocess.TimeoutExpired:
                    pass
        record.update(outcome=outcome, seconds=round(clock() - began, 3), code=job.poll(), resumed=True)
        active = _foreground_active(job)
        if outcome == 'exited' and active == 0:
            confirmed = True
        else:
            # The auxiliary and whatever it started (the relay) end with their job: nothing is waited for in them.
            record['end'] = _foreground_end_job(job, clock=clock, sleep=sleep)
            confirmed = record['end']['outcome'] == 'ended'
        record.update(confirmed=confirmed, active_processes=0 if confirmed else (record.get('end') or {}).get(
            'active_processes', active))
    finally:
        foreground.pop('aux_job', None)
        job.close()
    raw = None
    if confirmed:       # 4.4.0 #234: the job seen empty, nothing holds the auxiliary's files any more
        try:
            if outcome == 'exited':
                raw = _read_bounded(out_path, AUX_OUTPUT_MAX)
        finally:
            record['stderr'] = _aux_stderr_facts(err_path)
            _aux_remove_raw(record, out_path, err_path)
    if outcome == 'interrupted':
        raise KeyboardInterrupt
    if outcome == 'expired':
        ended = ('it was ended (its Job Object terminated and seen empty)' if confirmed
                 else 'its end is NOT confirmed (its Job Object could not be seen empty)')
        raise QuickstartError(f'The {phase} check exceeded {deadline:.0f} s; {ended}; journal retained, connection '
                              'not proven', code='relay_probe_expired')
    if not confirmed:
        record['error'] = 'aux_unconfirmed'
        raise QuickstartError(f'The {phase} check is not confirmed ended (aux_unconfirmed: its Job Object could not '
                              'be seen empty); journal retained, connection not proven', code='relay_probe_failed')
    answer, reason = _aux_answer(phase, raw)
    if record['code'] != 0 or answer is None or answer.get('ok') is not True:
        error, code = _aux_failure(answer)      # W7-FIX2 then 4.4.0 #234: our code AND a bounded message, or a name
        error = reason or error or f'exit code {record["code"]}'
        record['error'] = error
        raise QuickstartError(f'The {phase} check failed ({error}); journal retained, connection not proven', code=code)
    return answer['result']


def _foreground_attested(foreground, answered) -> bool:
    """The ``/ready`` responder, held by handle (``_winfs.ProcessHandle``: its PID cannot be reused while held), is
    IN THE JOB of the temporary child (``IsProcessInJob``; rule 4) and alive. No chain of parents, no enumeration."""
    child = foreground['child']
    if isinstance(answered, bool) or not isinstance(answered, int):
        return False
    responder = foreground.get('responder')
    if responder is None or responder.pid != answered:
        if responder is not None:
            responder.close()
            foreground.pop('responder', None)
        try:
            responder = _winfs.ProcessHandle(answered)
        except OSError:
            return False
        foreground['responder'] = responder
    try:
        return child.contains(responder) and responder.exit_code() is None
    except OSError:
        return False


def _foreground_active(child):
    """Processes still alive in the job, or None when the job cannot be read (never taken as zero)."""
    try:
        return child.active_processes()
    except OSError:
        return None


def _foreground_stop(foreground, *, kill=None, clock=time.monotonic, sleep=time.sleep) -> dict:
    """``CTRL_BREAK_EVENT`` to the child's group, then waits of at most ``serve.WAIT_STEP`` (E6) within
    ``WAL_WAIT_SECONDS + STOP_MARGIN_SECONDS`` until the JOB holds no active process (read on the job, never by
    enumerating; rule 4). Otherwise, or when the event cannot be sent: ``TerminateJobObject`` and the same confirmation
    (waits of at most 0.5 s, 5 s in all). ``outcome``: ``stopped`` (the job emptied on the event),
    ``exited-before-stop``, ``terminated`` (confirmed) or ``unconfirmed`` (the job still holds a process, or cannot be
    read); ``foreground['stopped']`` is set ONLY when the job was seen empty. A failure of the event or of the
    termination is recorded by listed class name and Windows error number only (4.4.0 #234)."""
    import signal
    from . import serve
    from .diagnostics import os_error_label
    child = foreground['child']
    kill = kill or os.kill
    bound = serve.WAL_WAIT_SECONDS + serve.STOP_MARGIN_SECONDS
    out = {'pid': child.pid, 'bound_seconds': bound}
    began = clock()
    if child.poll() is not None:
        out['already_exited'] = True
    active = _foreground_active(child)
    if active != 0:
        try:
            kill(child.pid, getattr(signal, 'CTRL_BREAK_EVENT', 1))     # the group of the child, even once it exited
            out['event'] = 'CTRL_BREAK_EVENT'
        except OSError as exc:
            out['event_error'] = os_error_label(exc)
        while 'event' in out and clock() - began < bound:
            active = _foreground_active(child)
            if active == 0:
                break
            if child.poll() is None:
                try:
                    child.wait(timeout=min(serve.WAIT_STEP, max(0.01, bound - (clock() - began))))
                except subprocess.TimeoutExpired:
                    pass
            else:
                sleep(min(serve.WAIT_STEP, max(0.01, bound - (clock() - began))))
            active = _foreground_active(child)
            if active == 0:
                break
    out['seconds'] = round(clock() - began, 3)
    code = child.poll()
    if active == 0 and code is not None:
        out.update(outcome='exited-before-stop' if out.get('already_exited') and 'event' not in out else 'stopped',
                   child_code=code, exit_code=serve.exit_code_windows(code, stop_requested='event' in out),
                   active_processes=0)
    else:
        out['job_terminated'] = True
        try:
            child.terminate_job(1)
        except OSError as exc:
            out['terminate_error'] = os_error_label(exc)
        deadline = clock() + 5.0
        active = _foreground_active(child)
        while active != 0 and clock() < deadline:
            sleep(min(0.5, max(0.01, deadline - clock())))
            active = _foreground_active(child)
        out.update(outcome='terminated' if active == 0 else 'unconfirmed', child_code=child.poll(), exit_code=None,
                   active_processes=active)
    if out['outcome'] != 'unconfirmed':
        foreground['stopped'] = True
        responder = foreground.pop('responder', None)
        if responder is not None:
            responder.close()
    return out


def _apply_foreground(foreground, plan, settings, service, *, home, timeout, clock, progress, record, leave, enter,
                      started, sleep=time.sleep, signals=None):
    """Windows apply, stages ``service`` and ``service_ready``: the temporary foreground child, attested by /ready."""
    from . import provision
    from .auth import responder_pid
    from .diagnostics import exception_label      # 4.4.0 #234
    if _port_state(settings.port) != 'free':
        raise QuickstartError('Port changed since the preview; token retained, nothing started', code='preflight_changed')
    if _foreground_directory_state(settings.store_dir) == 'full':     # 4.3.0, W7-FIX3: qualified before any listing
        raise QuickstartError('Store changed; nothing activated', code='preflight_changed')
    # 4.3.0, W7-FIX3 (#227): both created with the private DACL (``_winfs.makedirs_private``, read back at creation);
    # one that exists and is not private (refused by the preflight, revalidated by the apply) is refused again here,
    # before anything is created or started; each is read again once created (a directory put there meanwhile).
    if _foreground_unsafe_directories(settings):
        raise QuickstartError('Store or log directory changed: not a directory of this user only; nothing started',
                              code='preflight_changed')
    for directory in (settings.store_dir, settings.ops_dir / 'logs'):
        try:
            _winfs.makedirs_private(directory)
        except OSError as exc:
            raise QuickstartError(f'{directory} could not be created private ({exception_label(exc)}); nothing started',
                                  code='preflight_changed') from None
        if not _foreground_directory_safe(directory):
            raise QuickstartError(f'{directory} may not be used (not a directory of this user only); nothing started',
                                  code='preflight_changed')
    progress['service'].update(mode='foreground', manager=None)
    log = settings.ops_dir / 'logs' / 'server.err'
    fd = _winfs.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _winfs.O_NOFOLLOW, 0o600)
    # 4.3.0, W7-FIX3 (Codex r2): the log handed to the child is checked ON THIS HANDLE (an existing file included:
    # ``_winfs.open`` reads the DACL back only for a file it creates): a regular file, one link, the private DACL of
    # this user; else closed, refused by name, its bytes and its ACL untouched.
    try:
        info = os.fstat(fd)
        log_private = (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                       and _winfs.is_private(info, mode=0o600, fd=fd, effective=False))
    except OSError:
        log_private = False
    if not log_private:
        os.close(fd)
        raise QuickstartError(f'{log} is not a private file of this user (read on the handle opened); nothing started',
                              code='preflight_changed')
    _foreground_defer_interrupts(foreground, signals)     # point 1: nothing interrupts creation and registration
    try:
        child = _foreground_popen(service['argv'], _foreground_env(service['env']), fd)
        foreground['child'] = child
    finally:
        os.close(fd)
    progress['steps']['service'] = {'created': False, 'mode': 'foreground', 'pid': child.pid}
    record()
    _foreground_checkpoint(foreground)
    leave('service', started)
    start = enter('service')  # the stage stays "service" until the temporary server answers ready
    while clock() - start < timeout:
        _foreground_checkpoint(foreground)
        provision.guard(home)
        code = child.poll()
        if code is not None:
            progress['startup_failure'] = {'foreground_exit_code': code, 'log_path': str(log)}
            raise QuickstartError(f'Server startup failed: the temporary foreground server exited with code {code}; '
                                  f'private server log kept, content not copied: {log}', code='service_startup_failed')
        ready = _foreground_call(foreground, _ready, settings, plan['identity'], backend=plan['backend'],
                                 profile=plan.get('profile') or 'semantic')
        if ready:
            answered = responder_pid(ready)
            attested = _foreground_attested(foreground, answered)
            if attested:
                # Read again once the responder is held by handle: its PID now names that very process.
                again = _foreground_call(foreground, _ready, settings, plan['identity'], backend=plan['backend'],
                                         profile=plan.get('profile') or 'semantic')
                attested = responder_pid(again) == answered and _foreground_attested(foreground, answered)
            progress['responder'] = {'identified': answered is not None, 'same_process': attested,
                                     'foreground_child': child.pid, 'responder': answered}
            if not attested:
                raise QuickstartError('Readiness was answered, but not by the temporary foreground server this apply '
                                      'started (another process holds the port); no client config written',
                                      code='service_startup_failed')
            if plan['backend'] == 'sqlite' and 'sqlite_attestation' in plan:
                store = ((ready.get('capabilities') or {}).get('store') or {})
                progress['sqlite_attestation'] = {**plan['sqlite_attestation'], 'server':
                                                  sqlite_runtime.server_attestation(store.get('sqlite_version'))}
            leave('service_ready', start)
            return ready
        sleep(FOREGROUND_READY_STEP)
    _foreground_checkpoint(foreground)
    raise QuickstartError('Readiness timeout of the temporary foreground server; private server log kept; no client '
                          'config written', code='service_startup_failed')


def _foreground_finish(foreground, progress) -> None:
    """The ``finally`` of a Windows apply (Codex W4 r3): stop the temporary server (confirmed, one more attempt), then
    close every handle, then restore the signal handlers; each step runs even when the one before raised. Interruptions
    are still only recorded here: this cleanup is not interruptible. An exception of the stop is recorded by listed
    class name or ``other`` (4.4.0 #234)."""
    from .diagnostics import exception_label
    try:
        if foreground.get('child') is not None and not foreground.get('stopped'):
            try:
                progress['foreground_stop'] = _foreground_stop(foreground)
            except Exception as exc:          # noqa: BLE001 - recorded; the closes below run anyway
                progress['foreground_stop'] = {'outcome': 'unconfirmed', 'error': exception_label(exc)}
            if not foreground.get('stopped'):    # one more confirmed attempt, on the job
                try:
                    progress['foreground_stop_retry'] = _foreground_stop(foreground)
                except Exception as exc:      # noqa: BLE001 - recorded; the closes below run anyway
                    progress['foreground_stop_retry'] = {'outcome': 'unconfirmed', 'error': exception_label(exc)}
    finally:
        try:
            for key in ('aux_job', 'responder'):
                handle = foreground.pop(key, None)
                if handle is not None:
                    try:
                        handle.close()
                    except OSError:
                        pass
            if foreground.get('child') is not None and not foreground.get('closed'):
                # The job handle is closed last: KILL_ON_JOB_CLOSE ends whatever could not be confirmed (rule 4).
                foreground['closed'] = True
                progress['foreground_job_closed'] = True
                foreground['child'].close()
        finally:
            if foreground.get('aux'):
                progress['aux'] = foreground['aux']   # outcome, confirmation, active processes of each auxiliary
            if foreground.get('interrupted'):
                progress['interrupted'] = len(foreground['interrupted'])
            _foreground_restore_interrupts(foreground)


def _stop_foreground(foreground, settings, *, progress, enter, leave) -> None:
    """Last stage of a Windows apply: the temporary server stops on CTRL_BREAK_EVENT, code 0, within the bound, its
    port free and its writer lease released; then the user is told to start ``serve`` himself."""
    from .serve import writer_lease_state
    started = enter('foreground_stop')
    stopped = _foreground_stop(foreground)
    stopped['port'] = _port_state(settings.port)
    stopped['writer_lease'] = writer_lease_state(settings.store_dir)
    progress['foreground_stop'] = stopped
    leave('foreground_stop', started)
    if stopped['outcome'] != 'unconfirmed':
        foreground['child'].close()       # the job is empty: its handle closes, nothing can outlive it anyway
        foreground['closed'] = True
    if (stopped['outcome'] != 'stopped' or stopped['exit_code'] != 0 or stopped['seconds'] > stopped['bound_seconds']
            or stopped['port'] != 'free' or stopped['writer_lease'] not in ('free', 'absent')):
        raise QuickstartError('The temporary foreground server did not stop cleanly (CTRL_BREAK_EVENT, exit code 0 within '
                              f"{stopped['bound_seconds']} s, port free, writer lease released): {stopped['outcome']}, "
                              f"code {stopped['exit_code']}; journal retained, installation not qualified",
                              code='foreground_stop_failed')
    profile = progress.get('profile') or 'semantic'
    progress['next_step'] = {'action': 'start the service yourself, in the foreground',
                             'command': f'memory-os-admin serve --profile {profile}',
                             'stop': 'Ctrl+C (or Ctrl+Break) in its window',
                             'reason': 'no service manager on Windows (D11): nothing runs after this apply'}


def apply_install(plan, settings, *, download_approved=False, demo=False, home=None, run=subprocess.run,
                  probe=None, doctor_run=None, timeout=180, clock=time.monotonic, stop_timeout=10.0,
                  expected_plan=None):
    """Explicit apply. Journal every stage; failure preserves evidence, never repairs a foreign job.

    Stages: sqlite (WAL probe) -> resources -> token -> service -> service_ready -> clients -> checks
    -> demo (on request). Every duration comes from ``clock``. Diagnostics are structured and
    allow-listed (§8): no log line, subprocess output, doctor detail or foreign exception text.
    """
    from dataclasses import replace
    from . import provision, doctor
    from .auth import create_token, read_token, responder_pid
    from .diagnostics import exception_label
    import anyio
    home = home or Path.home()
    if not plan.get('ok'):
        raise QuickstartError('Preflight refused: ' + '; '.join(plan.get('blockers', [])), code='preflight_refused')
    if plan['provision']['download_bytes'] and not download_approved:
        raise QuickstartError('Resource download needs --download-approved; no token/service/config changed',
                              code='download_not_approved')
    profile = plan.get('profile') or 'semantic'
    # Revalidate every mutable input before resources or setup writes.
    cli_paths = plan.get('client_cli') or {}
    current = prepare(settings, clients=tuple(c['client'] for c in plan['clients']), home=home,
                      python=plan['python'], backend=plan['backend'], run=run, profile=profile,
                      replace_existing=tuple(plan.get('replace_existing', ())),
                      which=lambda name: cli_paths.get(name))
    if not current['ok'] or any(current.get(k) != plan.get(k) for k in ('identity', 'service', 'client_env',
                                                                         'backup_key')) \
            or (current.get('write_targets') or {}).get('backup_key') != (plan.get('write_targets') or {}).get('backup_key'):
        raise QuickstartError('Preflight changed; re-preview, nothing activated', code='preflight_changed')
    if any(a['file_sha256'] != b['file_sha256'] for a, b in zip(current['clients'], plan['clients'])):
        raise QuickstartError('Client file changed; re-preview before apply', code='preflight_changed')
    if expected_plan is not None and not plan_digest(plan) == plan_digest(current) == expected_plan:
        # 4.1.3 (--expect-plan): the plan applied must be the very plan a caller accepted; checked before any write.
        raise QuickstartError('The plan to apply differs from the accepted plan (--expect-plan); nothing written, '
                              're-preview', code='plan_digest_mismatch')
    if plan['service']['state'] == 'owned' and _ready(settings, plan['identity'], backend=plan['backend'],
                                                      profile=profile) is None:
        raise QuickstartError('Existing owned service not ready: no repair or config writes', code='service_not_ready')
    provision.guard(home)  # includes swap attestation even when all resources are already present
    journal = new_journal(home / JOURNAL_SUBDIR)
    service = plan['service']
    began = clock()
    progress = {'version': 1, 'stamp': journal.name, 'ok': False, 'stage': 'sqlite', 'steps': {},
                'profile': profile,
                'retained_on_undo': ['resources', 'token', 'backup-key', 'service', 'store'], 'started_at': time.time(),
                'backend': plan['backend'], 'work_state': plan['work_state'],
                'runtime_qualification': plan['runtime_qualification'],
                'installation_identity': installation_identity(plan['client_env']),
                'service': {'label': service['label'], 'path': service['path'], 'argv': service['argv'],
                            'env': {key: service['env'][key] for key in ('MEMORY_V4_TOKEN_FILE', 'MEMORY_V4_DIR')},
                            'state_at_preview': service['state'],
                            **({'manager': service['manager']} if service.get('manager') else {})},
                'paths': {'store': str(settings.store_dir), 'backups': str(settings.backup_dir),
                          'backup-key': str(settings.backup_key), 'token': str(settings.token_file),
                          'resources': {key: plan['provision']['env'][key]
                                        for key in ('HF_HUB_CACHE', 'MEMORY_V4_CL100K_PATH')
                                        if key in plan['provision'].get('env', {})},
                          'logs': str(settings.ops_dir / 'logs')},
                'ops_env': {**service['env'], 'MEMORY_V4_BACKUP_DIR': str(settings.backup_dir),
                            'MEMORY_V4_BACKUP_KEY': str(settings.backup_key)},
                'ops_notice': 'Use ops_env for doctor/health/backup in a fresh shell; quickstart never changes shell defaults.'}
    if 'sqlite_attestation' in plan:
        # §3: both values in EVERY report, a failed one included. The server value stays
        # ``not_running`` until the service itself publishes it (service_ready below).
        progress['sqlite_attestation'] = dict(plan['sqlite_attestation'])
    def record():
        _atomic_write(journal / 'install.json', json.dumps(progress, indent=1), expected=UNGUARDED)
        (journal / 'install.json').chmod(0o600)

    def enter(stage):
        progress['stage'] = stage
        record()
        return clock()

    def leave(step, started, **facts):
        progress['steps'].setdefault(step, {}).update(elapsed_ms=1000 * (clock() - started), **facts)
    record()
    if _winfs.WINDOWS:
        foreground = {}     # 4.3.0, W4: the temporary foreground child of a Windows install, stopped before return
    failure_code = 'sqlite_wal_unavailable'  # stable code of the step in progress, used for a foreign exception
    try:
        started = clock()
        if plan['backend'] == 'sqlite':
            # Functional proof, in the private journal directory, before resources, token and service.
            wal = sqlite_runtime.wal_probe(journal)
            if not wal.get('ok'):
                raise QuickstartError('SQLite cannot open a WAL database here; nothing activated',
                                      code=wal.get('code') or 'sqlite_wal_unavailable')
        leave('sqlite', started)
        failure_code = 'resources_failed'
        started = enter('resources')
        resources = provision.apply(plan['provision'], download_approved=download_approved)
        if not resources.get('ok') or not resources.get('ready'):
            raise QuickstartError('Resources not ready; no service activation', code='resources_failed')
        leave('resources', started, download_bytes=plan['provision']['download_bytes'])
        failure_code = 'token_failed'
        started = enter('token')
        created = create_token(settings.token_file)
        leave('token', started, created=created)
        key_plan = plan.get('backup_key') or {}
        if key_plan.get('action') in ('create', 'reuse'):     # 4.2.0 (D4): announced in the preview, in the digest
            failure_code = 'backup_key_failed'
            started = enter('backup-key')
            from .backup import existing_backup_key_id, new_backup_key
            # Codex 4.2.0 r2 (point 4): ``create`` only creates (an existing file raises), ``reuse`` only reuses
            # (a key gone since the preview raises, never replaced); r3 (point 3): the key reused is the very file
            # the preview recorded (identity checked on the descriptor actually opened).
            key_created = key_plan['action'] == 'create'
            key_id = (new_backup_key(settings.backup_key) if key_created else existing_backup_key_id(
                settings.backup_key, expected_identity=(plan.get('write_targets') or {}).get('backup_key') or {}))
            leave('backup-key', started, created=key_created, key_id=key_id)
        failure_code = 'service_bootstrap_failed'
        started = enter('service')
        manager = managers.manager_of(service)
        if _winfs.WINDOWS and service['state'] == 'foreground':
            # 4.3.0, W4: no service manager on Windows; a temporary foreground child proves the installation.
            ready = _apply_foreground(foreground, plan, settings, service, home=home, timeout=timeout, clock=clock,
                                      progress=progress, record=record, leave=leave, enter=enter, started=started)
        else:
            if manager is None:  # a plan without a manager never passes the preflight; kept as a last guard
                raise QuickstartError('No service manager; nothing activated', code='service_manager_unavailable')
            plist = Path(service['path'])
            if service['state'] == 'absent':
                if _sha(plist) != service['sha256'] or _port_state(settings.port) != 'free' or _job_state(service, run=run) != 'absent':
                    raise QuickstartError('Port/job/plist changed; token retained, nothing overwritten', code='preflight_changed')
                if settings.store_dir.exists() and any(settings.store_dir.iterdir()):
                    raise QuickstartError('Store changed; nothing activated', code='preflight_changed')
                settings.store_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                (settings.ops_dir / 'logs').mkdir(parents=True, exist_ok=True, mode=0o700)
                # No previous plist exists: create exclusively, never replace a race winner.
                from .auth import write_secret_file
                write_secret_file(plist, service[manager.text_key].encode())
                progress['steps']['service'] = {'created': True, manager.step_key: _sha(plist)}
                record()
                if _sha(plist) != hashlib.sha256(service[manager.text_key].encode()).hexdigest():
                    # Read again right before the start: only the definition this run produced is started.
                    raise QuickstartError('Service definition changed before its start; nothing activated',
                                          code='preflight_changed')
                # Declared TOCTOU limit (contract rev. 5, D6 bis): a substitution between this reading and the
                # start (systemd: also during ``daemon-reload``, which precedes ``enable --now``) is not excluded.
                if manager.start(service, run=run) != 0:
                    raise QuickstartError(manager.start_failed(journal.name), code='service_bootstrap_failed')
            leave('service', started)
            failure_code = 'service_startup_failed'
            start = enter('service')  # the stage stays "service" until the service answers ready
            ready = None
            for _ in range(int(timeout / .25) + 2):
                if clock() - start >= timeout:
                    break
                try:
                    provision.guard(home)
                except provision.ProvisionError:
                    if (service['state'] == 'absent' and _job_state(service, run=run) == 'loaded'
                            and _sha(plist) == _definition_sha(progress['steps']['service'])):
                        # Only our newly created, still attested job is stopped on a resource breach. The
                        # digest is read AFTER the attestation, right before the stop; what remains between
                        # it and the command is the declared TOCTOU limit (contract rev. 5, D6 bis).
                        # ``stopped`` is a CONFIRMED stop (job attested absent and port free, bounded wait).
                        progress['guard_stop'] = {'attempted': True, **_confirmed_stop(
                            service, settings.port, run=run, stop_timeout=stop_timeout)}
                    raise
                ready = _ready(settings, plan['identity'], backend=plan['backend'], profile=profile)
                if ready:
                    # A ready answer proves an application, not that OUR job provides it (D6 bis): the
                    # responder must be the process the manager attests for the installed job (launchd
                    # pid / systemd MainPID), say ``ok`` and name itself ``memory-os-v4``.
                    serving = _job_observation(service, run=run)
                    answered = responder_pid(ready)
                    if (serving['state'] != 'loaded' or serving.get('running') is not True
                            or not isinstance(serving.get('pid'), int) or answered != serving['pid']):
                        progress['responder'] = {'job_state': serving['state'], 'job_running': serving.get('running') is True,
                                                 'identified': answered is not None,
                                                 'same_process': False}
                        raise QuickstartError('Readiness was answered, but not by the attested process of the installed '
                                              'service (no running job, or another process holds the port); no client '
                                              'config written', code='service_startup_failed')
                    break
                observed = _job_observation(service, run=run)
                if (observed['state'] == 'loaded' and (observed.get('runs') or 0) >= 1
                        and observed.get('last_exit_code') not in (None, 0)
                        and ((observed.get('runs') or 0) >= 2 or
                             (not observed.get('pid') and observed.get('process_state') != 'running'))):
                    progress['startup_failure'] = _startup_failure(observed, settings, home)
                    # Only our new, unchanged plist and re-attested job can be stopped.
                    # Digest read AFTER the attestation, right before the stop (declared TOCTOU limit beyond
                    # that: contract rev. 5, D6 bis).
                    if (service['state'] == 'absent' and _job_state(service, run=run) == 'loaded'
                            and _sha(plist) == _definition_sha(progress['steps']['service'])):
                        progress['startup_failure']['stop_attempted'] = True
                        confirmed = _confirmed_stop(service, settings.port, run=run, stop_timeout=stop_timeout)
                        progress['startup_failure']['stopped'] = confirmed['stopped']
                        progress['startup_failure']['stop_outcome'] = confirmed['outcome']
                        if 'observation' in confirmed:
                            progress['startup_failure']['stop_observation'] = confirmed['observation']
                        if 'port' in confirmed:
                            progress['startup_failure']['stop_port'] = confirmed['port']
                    unconfirmed = progress['startup_failure'].get('stop_attempted') and not progress['startup_failure']['stopped']
                    raise QuickstartError('Server startup failed: ' + str(observed.get('runs')) +
                                          ' runs, last exit code ' + str(observed.get('last_exit_code')) +
                                          '; private server log kept, content not copied: ' +
                                          progress['startup_failure']['log_path'] +
                                          ('; stop not confirmed (' + progress['startup_failure']['stop_outcome'] +
                                           '): the service may still run, roll back with quickstart --undo ' +
                                           journal.name + ' --with-service' if unconfirmed else ''),
                                          code='service_startup_failed')
                time.sleep(.25)
            if not ready:
                raise QuickstartError('Readiness timeout; preserve logs/plist; no client config written',
                                      code='service_startup_failed')
            if plan['backend'] == 'sqlite' and 'sqlite_attestation' in plan:
                # Second read-back (§3): the value published by the server process itself, next to the first.
                store = ((ready.get('capabilities') or {}).get('store') or {}) if isinstance(ready, dict) else {}
                progress['sqlite_attestation'] = {**plan['sqlite_attestation'], 'server':
                                                  sqlite_runtime.server_attestation(store.get('sqlite_version'))}
            leave('service_ready', start)
        if _winfs.WINDOWS and foreground:
            _foreground_checkpoint(foreground)
        failure_code = 'client_write_failed'
        started = enter('clients')
        clients = apply_clients(plan, home=home, python=plan['python'], env=plan['client_env'],
                                journal_dir=journal, run=run)
        progress['clients'] = clients
        leave('clients', started)
        if any(r['status'] not in ('applied', 'unchanged') for r in clients['records']):
            raise QuickstartError('Client configuration refused; review retained journal, no forced write',
                                  code='client_write_failed')
        if _winfs.WINDOWS and foreground:
            _foreground_checkpoint(foreground)
        failure_code = 'doctor_failed'
        started = enter('checks')
        effective = replace(settings, service_label=service['label'])
        if _winfs.WINDOWS and foreground:
            checks = _foreground_call(foreground, doctor_run or doctor.run, effective)   # read only, interruptible
        else:
            checks = (doctor_run or doctor.run)(effective)
        selected = {c['client'] for c in plan['clients']}
        checks = [c for c in checks if not c.area.startswith('client:') or c.area.split(':', 1)[1] in selected]
        # Areas and statuses only: details and hints may quote anything (run doctor again to read them).
        progress['doctor'] = [{'area': c.area, 'status': c.status} for c in checks]
        failed = [c.area for c in checks if c.status == 'FAIL']
        if failed:
            raise QuickstartError('Doctor failed in: ' + ', '.join(failed) + '; journal retained, connection not '
                                  'qualified (run memory-os-admin doctor for the details)', code='doctor_failed')
        if read_token(settings.token_file) is None:
            raise QuickstartError('Token vanished; no handshake attempted', code='doctor_failed')
        if _winfs.WINDOWS and foreground:
            _foreground_checkpoint(foreground)
        failure_code = 'relay_probe_failed'
        ready = {**ready, '_data_dir': str(settings.store_dir)}
        async def connect():
            return await (probe or _relay_probe)(plan['python'], plan['client_env'], demo=False, expected=ready)
        if _winfs.WINDOWS and foreground:
            progress['relay'] = _foreground_aux(foreground, 'relay', _relay_aux_argv(
                plan['python'], plan['client_env'], demo=False, expected=_relay_expected(ready)), workdir=journal)
        else:
            progress['relay'] = anyio.run(connect)
        leave('checks', started)
        if progress['relay'].get('connected') is not True:
            raise QuickstartError('Relay connection not proven', code='relay_probe_failed')
        if _winfs.WINDOWS and foreground:
            _foreground_checkpoint(foreground)                 # never a demo after an interruption
        if demo:
            started = enter('demo')
            async def demonstrate():
                return await (probe or _relay_probe)(plan['python'], plan['client_env'], demo=True, expected=ready)
            if _winfs.WINDOWS and foreground:
                progress['demo'] = _foreground_aux(foreground, 'demo', _relay_aux_argv(
                    plan['python'], plan['client_env'], demo=True, expected=_relay_expected(ready)), workdir=journal)
            else:
                progress['demo'] = anyio.run(demonstrate)
            leave('demo', started)
        if _winfs.WINDOWS and foreground.get('child') is not None:
            _foreground_checkpoint(foreground)
            failure_code = 'foreground_stop_failed'
            _stop_foreground(foreground, settings, progress=progress, enter=enter, leave=leave)
        progress.update(ok=True, stage='complete', clients_restart_required=True, real_client_usage='unmeasured')
        progress['client_next_steps'] = [{'client': item['client'], 'state': 'configured',
                                        'action': 'restart client, check MCP tools, then perform an explicit save/search',
                                        'note': item['note']} for item in plan['clients']]
    except Exception as exc:  # MCP/AnyIO can wrap a failure in an ExceptionGroup; keep journal, never replay
        ours = isinstance(exc, (QuickstartError, provision.ProvisionError))
        # Our own messages are built without foreign content; anything else is reduced to a listed class name.
        progress['error'] = str(exc) if ours else exception_label(exc)
        if _winfs.WINDOWS and isinstance(exc, _secret_file_error()):
            # 4.3.0, W4 r1 (point 6): our own refusal of a secret path (directory, accounts, icacls, nothing changed)
            # is shown as written, not reduced to its class name; the code stays the step's (backup_key_failed).
            progress['error'] = str(exc)
        code = getattr(exc, 'code', None) if isinstance(exc, QuickstartError) else None
        progress['code'] = code if code and code != 'quickstart_refused' else failure_code
        attested = progress.get('sqlite_attestation')
        if (attested and progress['code'] in ('sqlite_runtime_too_old', 'sqlite_runtime_unattested')
                and progress['stage'] == 'service' and attested['server'].get('state') == 'not_running'):
            # The readiness check refused the value published by the server: the report keeps the very
            # value that was read back (version included), never "not running".
            served = getattr(exc, 'sqlite_server', None)
            progress['sqlite_attestation'] = {**attested, 'server': dict(served) if isinstance(served, dict) else {
                'version': None, 'ok': False, 'state': 'unattested', 'code': progress['code']}}
    finally:
        if _winfs.WINDOWS:
            _foreground_finish(foreground, progress)
        steps = progress['steps']
        progress['timing'] = {'profile': profile, 'download_bytes': plan['provision']['download_bytes'],
                              'steps_ms': {name: steps[name]['elapsed_ms'] for name in steps if 'elapsed_ms' in steps[name]},
                              'total_s': clock() - began, 'clock': 'monotonic'}
        progress['elapsed_s'] = progress['timing']['total_s']
        record()
    return progress
