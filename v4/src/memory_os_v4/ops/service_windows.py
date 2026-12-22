"""4.5.0, Lot 7: the managed start on Windows, on request: a Task Scheduler task at the logon of THIS user.

Status: EXPERIMENTAL, NOT QUALIFIED, until its native tests have passed on a Windows runner; a real logon, a sign-out and
a shutdown are not covered by a runner at all. The foreground ``memory-os-admin serve`` stays the default and the only
qualified mode: no other command creates, starts or removes the task, and an installation without it is unchanged
(``service.select`` still finds no manager on Windows; gate P5W).

``memory-os-admin logon-task create|status|start|stop|restart|remove``: every action that changes something is a preview
unless ``--apply`` is given (``create`` also takes ``--expect-plan``, the digest of a preview).

What is installed (design O2 of ``WINDOWS_SERVICE_STUDY_v1.md``):

- ``<ops_dir>/logon-task.json``, the private definition: the command and the environment ``memory-os-admin serve`` resolves
  for this installation (``serve.plan``, with all its checks). Paths and settings only: the token stays in its file.
- one task of the root folder, ``memory-os-ai.<label>.<8 hex digits of the SID>``: trigger "logon of this SID", interactive
  token, least privilege, no password, no time limit, one instance. Its command is the venv's ``pythonw.exe`` (no
  window) running ``ops/logon_run.py`` on that file, with the file's SHA-256: a definition changed afterwards is
  refused at the next start.

Rules: the task is registered with ``TASK_CREATE`` (a name already taken is refused, nothing replaced), read back, and
compared field by field with what the definition on disk renders (``differences``: every field of ours equal, no field
that is not ours, owner and rights limited to this user, SYSTEM and Administrators). ``owned`` is that equality; a task that
is ``foreign`` (no definition of ours) or ``modified`` is never started, stopped or removed, only reported with the command
to remove it by hand. A removed definition goes to ``<ops_dir>/logon-task.removed/``.

The stop never goes through the Task Scheduler (its "End" terminates the process): the supervisor waits for a named
event (``wintask.StopEvent``) and sends the server the Ctrl+Break that ``serve`` sends; the stop is confirmed by the end of
the supervisor, its lock, the writer lease, the port AND the Task Scheduler, whose own instance ends later (it follows the
venv's launcher): until then it would ignore a new start while answering S_OK. For the same reason a start is proven by
the identity of the processes that serve (PID and creation date, after the request), never by the answer of ``Run``.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from xml.sax.saxutils import escape

from .. import _winfs
from . import wintask

FORMAT = "memory-os-logon-task/1"
DEFINITION, RUN_RECORD, LOCK = "logon-task.json", "logon-task.run.json", "logon-task.lock"
LAST_RUN = "logon-task.last.json"       # how the last supervisor ended: its code and the server's own
LEFT = "logon-task.left.json"           # a task of ours that could not be attested was left in the Task Scheduler
REMOVED = "logon-task.removed"
QUALIFICATION = "experimental, not qualified"
RUN_MODULE = "memory_os_v4.ops.logon_run"
MAX_DEFINITION = 64 * 1024
MAX_XML = 256 * 1024
MAX_COMMAND = 259                       # the schema's pathType
STEP = 0.5                              # no wait of this module is longer (a signal does not interrupt one on Windows)
START_BOUND = 180.0                     # as the apply of quickstart waits for /ready
LAUNCH_BOUND = 30.0                     # the task engine starts the supervisor within this, or it does not run here
STOP_GRACE = 30.0                       # the supervisor's bound for a clean stop, then the job is ended (declared)
STOP_BOUND = STOP_GRACE + 10.0
IDLE_BOUND = 15.0                       # the Task Scheduler sees the end of its instance within this
TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
SYSTEM_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544"})
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


class LogonTaskRefused(RuntimeError):
    """Nothing was changed, unless ``facts`` says what was. ``code`` is stable; no message of the system is copied."""

    def __init__(self, code: str, message: str, **facts):
        super().__init__(f"{code}: {message}")
        self.code, self.facts = code, facts


# ---------------------------------------------------------------------------------------------- the definition
def task_name(label: str, sid: str) -> str:
    """One name per label and account: two users of one machine never meet in the root folder."""
    if not LABEL.fullmatch(label):
        raise LogonTaskRefused("logon_task_label_invalid", "letters, digits, '.', '_' and '-' only, 128 at most")
    return f"memory-os-ai.{label}.{hashlib.sha256(sid.encode()).hexdigest()[:8]}"


def definition_bytes(definition: dict) -> bytes:
    return (json.dumps(definition, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def parse_definition(data: bytes) -> dict:
    """The definition, of exactly the shape ``build_definition`` writes; ``ValueError`` otherwise."""
    document = json.loads(data.decode("utf-8"))
    keys = {"format": str, "label": str, "task": str, "sid": str, "supervisor": str, "ops_dir": str, "argv": list,
            "env": dict, "store_dir": str, "port": int, "version": str, "rendering": int}
    if not isinstance(document, dict) or set(document) != set(keys) or document["format"] != FORMAT \
            or any(type(document[key]) is not kind for key, kind in keys.items()) \
            or document["rendering"] not in RENDERINGS:
        raise ValueError("unexpected logon task definition")
    argv, env = document["argv"], document["env"]
    if any(not isinstance(word, str) for word in argv) or argv[1:7] != [
            "-m", "memory_os_v4.server", "--transport", "http", "--host", "127.0.0.1"] \
            or any(not isinstance(value, str) for value in env.values()) or not all(
                name.startswith("MEMORY_V4_") or name in ("TOKENIZERS_PARALLELISM", "HF_HUB_OFFLINE", "HF_HUB_CACHE",
                                                          "HF_HOME", "TRANSFORMERS_OFFLINE") for name in env) \
            or not {"MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_DIR"} <= set(env):
        raise ValueError("unexpected command or environment in the logon task definition")
    return document


def build_definition(settings, plan: dict, *, sid: str, version: str) -> dict:
    """The recorded command of ``serve.plan`` (``argv``, ``server_env``): nothing of this shell's environment."""
    label = settings.service_label or "local.memory-os-v4"
    return {"format": FORMAT, "rendering": max(RENDERINGS), "label": label, "task": task_name(label, sid), "sid": sid, "version": version,
            "supervisor": str(Path(plan["argv"][0]).with_name("pythonw.exe")), "ops_dir": str(settings.ops_dir),
            "argv": list(plan["argv"]), "env": dict(plan["server_env"]), "store_dir": str(settings.store_dir),
            "port": settings.port}


# ---------------------------------------------------------------------------------------------- the XML of the task
def _plain(text: str, what: str) -> str:
    """A path the task engine uses as it is: it would expand ``%NAME%`` and ``$(Arg0)``; a quote ends a word."""
    if re.search(r'[\x00-\x1f\x7f"%]|\$\(', text):
        raise LogonTaskRefused("logon_task_path_unsupported", f"the {what} holds a quote, '%', '$(' or a control "
                               "character, which the Task Scheduler would interpret: use another path")
    return text


def render(definition: dict, digest: str) -> str:
    """The task of a definition, by the rendering it was CREATED with: a later version that changes one field of the task
    adds a rendering and keeps this one, so an existing task stays ours (it can be started, stopped and removed)."""
    return RENDERINGS[definition["rendering"]](definition, digest)


def _render_1(definition: dict, digest: str) -> str:
    """FROZEN since 4.5.0 (its output is held by a digest in the tests). The task, every setting written out (the defaults of the Task Scheduler stop a task after 72 hours, do not start
    it on battery, stop it when the power cord leaves, and run it below normal priority)."""
    path = _plain(os.path.join(definition["ops_dir"], DEFINITION), "operations directory")
    command, directory = _plain(definition["supervisor"], "interpreter path"), definition["ops_dir"]
    longest = os.path.join(directory, REMOVED, "00000000T000000Z-000000.json")
    if max(map(len, (command, path, longest, os.path.join(directory, "logs", "server.err.1")))) > MAX_COMMAND:
        raise LogonTaskRefused("logon_task_path_unsupported", f"a path longer than {MAX_COMMAND} characters")
    arguments = subprocess.list2cmdline(["-I", "-m", RUN_MODULE, path, "--sha256", digest])
    sid = definition["sid"]
    settings = "".join(f"    <{name}>{value}</{name}>\n" for name, value in (
        ("MultipleInstancesPolicy", "IgnoreNew"), ("DisallowStartIfOnBatteries", "false"),
        ("StopIfGoingOnBatteries", "false"), ("AllowHardTerminate", "true"), ("StartWhenAvailable", "false"),
        ("RunOnlyIfNetworkAvailable", "false"), ("AllowStartOnDemand", "true"), ("Enabled", "true"),
        ("Hidden", "false"), ("RunOnlyIfIdle", "false"), ("WakeToRun", "false"), ("ExecutionTimeLimit", "PT0S"),
        ("Priority", "5")))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{TASK_NS}">
  <RegistrationInfo>
    <Author>Memory OS ai</Author>
    <Description>Memory OS ai server of this user ({escape(definition['label'])}). Created by memory-os-admin logon-task create; remove it with memory-os-admin logon-task remove --apply.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(sid)}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(sid)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
{settings}  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(directory)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


RENDERINGS = {1: _render_1}


def fields(xml: str) -> dict:
    """``{path: text}`` of every leaf and attribute of a task document; a repeated element has its rank in its path, so
    a second trigger or action is a field of its own. ``ValueError`` on anything that is not a plain task document."""
    import xml.etree.ElementTree as ET
    if len(xml) > MAX_XML or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("not a plain task document")
    try:
        root = ET.fromstring(re.sub(r"^\ufeff?\s*<\?xml[^>]*\?>", "", xml, count=1))  # noqa: S314 - DTD refused above: no entity to expand
    except ET.ParseError:
        raise ValueError("not a well-formed task document") from None
    prefix, out = "{" + TASK_NS + "}", {}

    def walk(element, path):
        if not element.tag.startswith(prefix):
            raise ValueError("an element outside the task schema")
        for name, value in element.attrib.items():
            out[f"{path}@{name}"] = value
        seen: dict = {}
        for child in element:
            name = child.tag.removeprefix(prefix)
            seen[name] = seen.get(name, 0) + 1
            walk(child, "/".join(filter(None, (path, name + (f"[{seen[name]}]" if seen[name] > 1 else "")))))
        if len(element) == 0:
            out[path] = (element.text or "").strip()
        elif (element.text or "").strip() or any((child.tail or "").strip() for child in element):
            raise ValueError("text between the elements of a task document")
    walk(root, "")
    if root.tag != prefix + "Task":
        raise ValueError("not a task document")
    return out


USER_FIELDS = ("Triggers/LogonTrigger/UserId", "Principals/Principal/UserId")
# Fields the service may ADD to what was registered, each with the only values accepted.
ADDED = {"Settings/UseUnifiedSchedulingEngine": ("true", "false"),
         "Settings/DisallowStartOnRemoteAppSession": ("false",),
         "Settings/IdleSettings/Duration": ("PT10M",), "Settings/IdleSettings/WaitTimeout": ("PT1H",)}
# Fields the service may DROP because our value is the default of the schema.
DEFAULTS = {"Triggers/LogonTrigger/Enabled": "true", "Principals/Principal/RunLevel": "LeastPrivilege",
            "Settings/MultipleInstancesPolicy": "IgnoreNew", "Settings/AllowHardTerminate": "true",
            "Settings/StartWhenAvailable": "false", "Settings/RunOnlyIfNetworkAvailable": "false",
            "Settings/AllowStartOnDemand": "true", "Settings/Enabled": "true", "Settings/Hidden": "false",
            "Settings/RunOnlyIfIdle": "false", "Settings/WakeToRun": "false",
            "Settings/IdleSettings/RestartOnIdle": "false"}


def differences(expected_xml: str, task: dict, *, sid: str, account: str | None, name: str) -> list:
    """The fields of the registered ``task`` (``wintask.Scheduler.read``) that are not those of ``expected_xml``, by path,
    never their value; [] is the definition "read back identical". ``account``: this SID's ``DOMAIN\\name``, the other way
    the service writes a user."""
    try:
        wanted, found = fields(expected_xml), fields(task["xml"])
    except ValueError:
        return ["document"]
    users = {sid.casefold(), *({account.casefold()} if account else ())}

    def normal(path, value):
        if path in USER_FIELDS:
            return sid if value.casefold() in users else "another user: " + value
        return {"1": "true", "0": "false"}.get(value, value) if DEFAULTS.get(path) in ("true", "false") else value
    out = [path for path in wanted if (normal(path, found[path]) if path in found else DEFAULTS.get(path))
           != normal(path, wanted[path])]
    added = {**ADDED, "RegistrationInfo/URI": ("\\" + name,)}
    # The service may also copy the descriptor it was given here; the real one is judged below.
    out += [path for path in found if path not in wanted and path != "RegistrationInfo/SecurityDescriptor"
            and found[path] not in added.get(path, ())]
    trusted = {sid, *SYSTEM_SIDS}
    if task.get("owner") not in trusted:
        out.append("owner")
    if _winfs.aces_granting(task.get("aces"), 0xFFFF_FFFF, trusted=trusted):
        out.append("rights")
    if not task.get("enabled"):
        out.append("enabled")
    return sorted(set(out))


def task_sddl(sid: str) -> str:
    """The task can be read, run, changed and deleted by this user, SYSTEM (the service needs it) and Administrators."""
    return f"D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{sid})"


# ---------------------------------------------------------------------------------------------- the programs it starts
def _facts_windows(path) -> dict:
    """``kind`` (directory, file, link, other), owner and ACEs of ``path`` itself, never of what a link points to."""
    import stat
    info = os.lstat(path)
    kind = ("link" if _winfs.is_reparse(info) else "directory" if stat.S_ISDIR(info.st_mode) else
            "file" if stat.S_ISREG(info.st_mode) else "other")
    handle = _winfs._meta_handle(path)
    try:
        _winfs.require_local_ntfs(handle=handle, path=path)
        security = _winfs._read_security(handle)
    finally:
        _winfs._CloseHandle(handle)
    return {"kind": kind, "owner": security.owner, "aces": security.aces}


def _accounts(sids) -> str:
    return ", ".join(f"{sid} ({_winfs.sid_name(sid)})" if _winfs.sid_name(sid) else str(sid) for sid in sids)


def program_problem(path: str, *, mine, closed=(), facts=None, resolve=None):
    """Why another account could change the program ``path`` that a logon starts, or None.

    Unlike the folder of the backup key, the folder of a program need not belong to this user: ``C:\\Program Files``, owned
    by the system and read-only for others, is the safest place. From the drive root to the file, every object must belong
    to this user, SYSTEM, Administrators or TrustedInstaller, and give nobody else the right to replace it or an entry of
    it; the file and the folder that holds it, no right to write or create either (a DLL planted next to a program is
    loaded by it), nor any folder of the path at or below one of ``closed``: the root of the environment and its
    ``site-packages``, where one added file (``pyvenv.cfg``, ``*.pth``, a package) runs at the next start. A link or junction (``uv`` makes one per minor version of Python) is judged itself, as a file is, then
    the path it leads to is walked again, where no link is left. An object whose owner and rights cannot be read is
    refused and said so, never called changeable."""
    facts, resolve = facts or _facts_windows, resolve or (lambda p: os.path.realpath(p, strict=True))
    trusted = {*mine, *_winfs.SYSTEM_OWNER_SIDS, _winfs.OWNER_RIGHTS_SID}

    def walk(target, shut, *, links):
        shut = [ntpath.normcase(folder).rstrip("\\") + "\\" for folder in shut]
        chain = [target]
        while ntpath.dirname(chain[-1]) != chain[-1]:
            chain.append(ntpath.dirname(chain[-1]))
        for item in reversed(chain):
            try:
                found = facts(item)
            except (OSError, ValueError) as exc:
                from .diagnostics import os_error_label
                return f"{item}: its owner and rights cannot be read ({os_error_label(exc)})"
            if found["kind"] == "other" or (found["kind"] == "link" and not links) or (
                    item == target and found["kind"] == "directory"):
                return f"{item}: not a plain file or folder"
            if found["owner"] not in trusted:
                return f"{item}: it belongs to another account, {_accounts([found['owner']])}"
            exposed = (found["kind"] == "link" or item in chain[:2]
                       or any((ntpath.normcase(item) + "\\").startswith(folder) for folder in shut))
            others = _winfs.aces_granting(found["aces"], _winfs.WRITE_RIGHTS if exposed else _winfs.REPLACE_RIGHTS,
                                          trusted=trusted)
            if others:
                return f"{item}: another account may change it: {_accounts(others)}"
        return None

    def real(item):
        return ntpath.normpath(resolve(item).removeprefix("\\\\?\\"))
    path, closed = ntpath.normpath(str(path)), [ntpath.normpath(str(folder)) for folder in closed]
    problem = walk(path, closed, links=True)
    if problem:
        return problem
    try:
        final, final_closed = real(path), [real(folder) for folder in closed]
    except OSError as exc:
        from .diagnostics import os_error_label
        return f"{path}: the file it leads to cannot be read ({os_error_label(exc)})"
    return None if ntpath.normcase(final) == ntpath.normcase(path) else walk(final, final_closed, links=False)


CREATOR_OWNER_SID = "S-1-3-0"             # in an inheritable ACE: whoever creates the entry


def container_problem(path, *, sid, mine, facts=None):
    """Why the operations directory ``path`` may not hold the files of the task (a sentence that names the folder at
    fault: this one or one above it), or None (4.5.0, Romain's decision of
    2026-12-22, for this ONE folder). An installation made before 4.5.0 let it inherit the rights of the profile, so other
    accounts may READ it; nobody else may write there. Every private thing it holds keeps the strict rule, read included:
    ``logs`` and ``logon-task.removed`` (``unsafe_directory``), the definition and the records (``_read_private``).

    The folder itself: a real folder, never a link or a reparse point, on local NTFS; it belongs to this user (``sid``),
    SYSTEM or Administrators; no other account has a right to write, create, delete or replace, on the folder or by
    inheritance on what is created in it (an inherit-only ACE counts; CREATOR OWNER is one of those three, the only ones
    who create there). Every folder above it: the anchor rule of the backup key path
    (``backup._check_key_directories_windows``). What cannot be read or interpreted is refused. No ACL is ever changed."""
    facts, path = facts or _facts_windows, str(path)
    if not ntpath.splitdrive(path)[0] or not ntpath.isabs(path) or ".." in re.split(r"[\\/]", path):
        return f"{path}: not an absolute path of a drive"
    chain = [ntpath.normpath(path)]
    while ntpath.dirname(chain[-1]) != chain[-1]:
        chain.append(ntpath.dirname(chain[-1]))
    for item in reversed(chain):
        try:
            found = facts(item)
        except (OSError, ValueError) as exc:
            from .diagnostics import os_error_label
            return f"{item}: its owner and rights cannot be read ({os_error_label(exc)})"
        if found["kind"] != "directory":
            return f"{item}: a link, a junction or not a folder"
        owner, aces = found["owner"], found["aces"]
        if item != chain[0]:
            guard = _winfs.directory_rights(owner, aces, mine=mine)
            if (guard["mine"] and not guard["shared"]) or (guard["root"] and not guard["replaceable"]):
                continue
            if guard["mine"] or guard["root"]:
                return (f"{item}: another account may change it: "
                        f"{_accounts(guard['writers'] if guard['mine'] else guard['replacers'])}")
            return f"{item}: it belongs to another account, {_accounts([owner])}"
        if owner not in {sid, *SYSTEM_SIDS}:
            return f"{item}: it belongs to another account, {_accounts([owner])}"
        inherited = None if aces is None else [(kind, 0, mask, who) for kind, _flags, mask, who in aces]
        others = _winfs.aces_granting(inherited, _winfs.WRITE_RIGHTS | _winfs.REPLACE_RIGHTS, trusted={
            sid, *SYSTEM_SIDS, _winfs.OWNER_RIGHTS_SID, CREATOR_OWNER_SID})
        if others:
            return f"{item}: another account may write to it: {_accounts(others)}"
    return None


# ---------------------------------------------------------------------------------------------- the machine (replaced in tests)
class Machine:
    """What this module reads and does outside its files; the tests give a simulated one."""

    def sid(self) -> str:
        return _winfs.current_sid()

    def account(self, sid: str):
        return _winfs._sid_name_windows(sid)

    def scheduler(self):
        return wintask.Scheduler()

    def signal_stop(self, name: str) -> bool:
        return wintask.signal_stop(name)

    def process(self, pid: int):
        return _winfs.ProcessHandle(pid)

    def port(self, port: int) -> str:
        from .service import port_state
        return port_state(port)

    def lease(self, store_dir) -> str:
        from .serve import writer_lease_state
        return writer_lease_state(store_dir)

    def responder(self, settings):
        from .auth import health_responder_pid
        return health_responder_pid(settings)

    def ready(self, settings) -> bool:
        from .auth import SecretFileError, http_get
        try:
            return http_get(settings.ready_url, settings, timeout=2)[0] == 200
        except SecretFileError:
            return False

    def unsafe_directory(self, path):
        """Why the private directory ``path`` may not be used, or None."""
        from .quickstart import _foreground_directory_safe
        return None if _foreground_directory_safe(Path(path)) else "not a private directory of this user only"

    def unsafe_container(self, path):
        """Why the operations directory itself may not hold the task's files, or None (``container_problem``)."""
        return container_problem(path, sid=_winfs.current_sid(), mine=_winfs.owner_sids())

    def unsafe_program(self, path, closed):
        return program_problem(str(path), mine=_winfs.owner_sids(), closed=closed)

    def filetime(self) -> int:
        """Now, in the unit and from the origin of a process creation date (100 ns since 1601)."""
        return time.time_ns() // 100 + 116_444_736_000_000_000

    clock = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)


# ---------------------------------------------------------------------------------------------- state
def _read_private(path: Path, limit: int):
    """The bytes of a private file of this user, None when absent; ``ValueError`` when it is not one."""
    from .auth import read_secret_file
    try:
        return read_secret_file(path, max_bytes=limit)
    except FileNotFoundError:
        return None


def lock_state(path: Path) -> str:
    """``held`` (a supervisor runs), ``free``, ``absent`` or ``unknown``: the reading of ``serve.writer_lease_state``."""
    try:
        if not os.path.lexists(path):
            return "absent"
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)
    except OSError:
        return "unknown"
    try:
        _winfs.lock(fd, shared=True)
        _winfs.unlock(fd)
        return "free"
    except BlockingIOError:
        return "held"
    except OSError:
        return "unknown"
    finally:
        os.close(fd)


def read_run_record(ops_dir) -> dict | None:
    """What the running supervisor wrote about itself; None when absent or not of its shape."""
    try:
        document = json.loads((_read_private(Path(ops_dir) / RUN_RECORD, 4096) or b"null").decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict) or not isinstance(document.get("event"), str) \
            or any(type(document.get(key)) is not int for key in ("pid", "created")) \
            or type(document.get("server_pid")) not in (int, type(None)):
        return None
    return document


def read_last_run(ops_dir, record: dict) -> dict:
    """How the supervisor of ``record`` ended, as it wrote it last; {} when that file is another's or unreadable."""
    try:
        document = json.loads((_read_private(Path(ops_dir) / LAST_RUN, 4096) or b"null").decode("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict) or any(document.get(key) != record[key] for key in ("pid", "created")):
        return {}
    return {"server_exit_code": document.get("server_code"), "stop_sent": document.get("sent")}


def opted_in(ops_dir) -> bool:
    """A logon task was created for this operations directory: its definition is there, or the trace of a task that was
    left in the Task Scheduler without one. Never raises."""
    return any(os.path.lexists(Path(ops_dir) / name) for name in (DEFINITION, LEFT))


def inspect(settings, *, machine=None, scheduler=None) -> dict:
    """Read-only state. ``definition``: absent | ok | unreadable; ``task``: absent | owned | modified | foreign |
    unknown; ``process``: running | stopped | unknown. A failed reading is ``unknown``, never an absence."""
    machine = machine or Machine()
    ops_dir, sid = Path(settings.ops_dir), machine.sid()
    name = task_name(settings.service_label or "local.memory-os-v4", sid)
    found = {"name": name, "definition": "absent", "task": "unknown", "differences": [], "port": settings.port,
             "left_behind": os.path.lexists(ops_dir / LEFT),
             "process": {"held": "running", "free": "stopped", "absent": "stopped"}.get(
                 lock_state(ops_dir / LOCK), "unknown")}
    definition = xml = None
    try:
        data = _read_private(ops_dir / DEFINITION, MAX_DEFINITION)
        if data is not None:
            definition = parse_definition(data)
            xml = render(definition, hashlib.sha256(data).hexdigest())
            if (definition["task"], definition["sid"], definition["ops_dir"]) != (name, sid, str(ops_dir)):
                raise ValueError("a definition of another installation")
            found.update(definition="ok", definition_sha256=hashlib.sha256(data).hexdigest(),
                         interpreter=definition["supervisor"],
                         interpreter_present=Path(definition["supervisor"]).is_file())
    except (OSError, ValueError, LogonTaskRefused):
        found["definition"], definition = "unreadable", None
    try:
        if scheduler is None:
            with machine.scheduler() as own:
                task = own.read(name)
        else:
            task = scheduler.read(name)
    except OSError as exc:
        found.update(error=getattr(exc, "code", None) or type(exc).__name__,
                     hresult=wintask.hexadecimal(getattr(exc, "hresult", None)))
    else:
        if task is None:
            found["task"] = "absent"
        elif definition is None:
            found["task"] = "foreign"
        else:
            found["differences"] = differences(xml, task, sid=sid, account=machine.account(sid), name=name)
            found["task"] = "modified" if found["differences"] else "owned"
        if task is not None:
            found.update(task_state=task.get("state"), last_result=wintask.hexadecimal(task.get("last_result")), task_xml=task.get("xml"))
    return found


def by_hand(name: str) -> str:
    """The command of the user's own hand for a task this tool will not touch."""
    return f'schtasks /Delete /TN "{name}"'


def _not_ours(state: dict) -> LogonTaskRefused:
    name = state["name"]
    if state["task"] == "unknown":
        return LogonTaskRefused("logon_task_unreadable", f"the task {name} cannot be read ({state.get('error')}, "
                                f"HRESULT {state.get('hresult')}): its "
                                "state is unknown, never absent; nothing changed", hresult=state.get("hresult"))
    if state["task"] == "absent":
        return LogonTaskRefused("logon_task_absent", "no logon task of this installation; create it with "
                                "`memory-os-admin logon-task create --profile <lexical|semantic> --apply`")
    which = ("foreign: no readable definition of ours describes it" if state["task"] == "foreign" else
             "modified: " + ", ".join(state["differences"]))
    return LogonTaskRefused("logon_task_" + state["task"], f"the task {name} is {which}. It is not touched. Look at it in "
                            f"the Task Scheduler; to remove it yourself: {by_hand(name)}", differences=state["differences"])


# ---------------------------------------------------------------------------------------------- create
def preview_create(settings, *, profile=None, machine=None, python=None) -> tuple:
    """(report, definition): the exact task and definition, and what blocks them. Writes nothing."""
    from .. import __version__
    from . import serve
    from .auth import read_token
    machine = machine or Machine()
    blockers = []

    def block(code, message):
        blockers.append({"code": code, "message": message})
    try:
        plan = serve.plan(settings, profile=profile, python=python)
    except serve.ServeRefused as exc:
        return {"ok": False, "stage": "preview", "qualification": QUALIFICATION,
                "blockers": [{"code": exc.code, "message": str(exc)}]}, None
    # ``serve.plan`` may have chosen the store (the new-install rule): what it resolved is what is recorded.
    from dataclasses import replace
    settings = replace(settings, store_dir=Path(plan["server_env"]["MEMORY_V4_DIR"]),
                       token_file=Path(plan["server_env"]["MEMORY_V4_TOKEN_FILE"]))
    definition = build_definition(settings, plan, sid=machine.sid(), version=__version__)
    data = definition_bytes(definition)
    parse_definition(data)
    digest = hashlib.sha256(data).hexdigest()
    xml = render(definition, digest)
    token = read_token(settings.token_file)
    if token and (token in xml or token.encode() in data):
        raise LogonTaskRefused("logon_task_secret_in_definition", "the token would be written in the task; refused")
    state = inspect(settings, machine=machine)
    if state["definition"] != "absent" or state["task"] not in ("absent", "unknown"):
        if state["task"] == "owned":
            block("logon_task_exists", "this installation already has its logon task; remove it first to change it")
        elif state["task"] == "absent":
            block("logon_task_definition_left", "a definition without its task remains: run `memory-os-admin logon-task "
                  "remove --apply` first")
        else:
            refused = _not_ours(state)
            block("logon_task_name_taken" if state["task"] == "foreign" else refused.code, str(refused))
    elif state["task"] == "unknown":
        block("logon_task_unreadable", str(_not_ours(state)))
    if not Path(definition["supervisor"]).is_file():
        block("logon_task_interpreter_missing", f"{definition['supervisor']} does not exist: the task needs the windowless "
              "interpreter of this environment")
    # The launcher of the venv, the interpreter it starts, and the code they run; nobody else adds a file to the venv's root
    # nor to the folder our package is imported from, down to each of them.
    closed = (Path(definition["supervisor"]).parent.parent, Path(__file__).parents[2])
    for path in (definition["supervisor"], definition["argv"][0],
                 getattr(sys, "_base_executable", None) or sys.executable, __file__):
        problem = machine.unsafe_program(path, closed) if os.path.lexists(path) else None
        if problem:
            block("logon_task_program_unsafe", f"{problem}. A program started at each logon must not be replaceable by "
                  "someone else; to see the rights (read only): icacls \"<path>\"")
            break
    for problem in _unsafe_places(settings.ops_dir, machine):
        block("private_directory_unsafe", problem)
    return {"ok": not blockers, "stage": "preview", "qualification": QUALIFICATION, "writes": "none (preview)",
            "task": {"name": definition["task"], "user": definition["sid"], "trigger": "logon of this user",
                     "run_level": "LeastPrivilege", "logon_type": "InteractiveToken", "password": "none", "xml": xml},
            "definition": {"path": str(settings.ops_dir / DEFINITION), "sha256": digest, "content": definition},
            "plan_digest": hashlib.sha256(digest.encode() + b"\n" + xml.encode("utf-8")).hexdigest(),
            "blockers": blockers,
            "notices": ["The task starts the server at the next logon of this user, and only then: it is not a Windows "
                        "service, and nothing runs while this user is signed out.",
                        "The foreground `memory-os-admin serve` remains the qualified mode on Windows."]}, definition


def _unsafe_places(ops_dir: Path, machine) -> list:
    """The folders of the task that exist and may not be used, each with its reason: the operations directory by its own
    rule (others may read it, never write), ``logs`` and ``logon-task.removed`` by the strict one (nobody else at all)."""
    found = [machine.unsafe_container(ops_dir) if os.path.lexists(ops_dir) else None]
    for path in (ops_dir / "logs", ops_dir / REMOVED):
        problem = machine.unsafe_directory(path) if os.path.lexists(path) else None
        found.append(problem and f"{path}: {problem}")
    return [problem for problem in found if problem]


def _retire(ops_dir: Path, xml: str | None) -> str:
    """The definition (and the task's XML) moved to the private folder of removed definitions."""
    folder = ops_dir / REMOVED
    _winfs.makedirs_private(folder)
    from .auth import write_secret_file
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + os.urandom(3).hex()
    if xml is not None:
        write_secret_file(folder / f"{stamp}.xml", xml.encode("utf-8"))
    if os.path.lexists(ops_dir / DEFINITION):
        _winfs.replace(ops_dir / DEFINITION, folder / f"{stamp}.json")
    return str(folder / stamp)


def _leave(ops_dir: Path, name: str) -> None:
    from .auth import write_secret_file
    try:
        write_secret_file(ops_dir / LEFT, json.dumps({"task": name}).encode("utf-8"))
    except FileExistsError:
        pass


def _forget_left(ops_dir: Path) -> None:
    try:
        os.unlink(ops_dir / LEFT)
    except FileNotFoundError:
        pass


def create(settings, *, profile=None, expect_plan=None, machine=None, python=None) -> dict:
    """Preview again, then: definition written (exclusive), task registered (``TASK_CREATE``), read back, compared."""
    from .auth import write_secret_file
    machine = machine or Machine()
    report, definition = preview_create(settings, profile=profile, machine=machine, python=python)
    if not report["ok"]:
        return report
    if expect_plan is not None and report["plan_digest"] != expect_plan:
        raise LogonTaskRefused("plan_changed", "the plan is not the one of the preview; nothing written")
    ops_dir, name, sid, xml = Path(settings.ops_dir), definition["task"], definition["sid"], report["task"]["xml"]
    for path in (ops_dir, ops_dir / "logs"):
        _winfs.makedirs_private(path)                    # a missing one only: an existing folder keeps its rights
        for problem in _unsafe_places(ops_dir, machine):
            raise LogonTaskRefused("private_directory_unsafe", f"{problem}; nothing written")
    try:
        write_secret_file(ops_dir / DEFINITION, definition_bytes(definition))
    except FileExistsError:
        raise LogonTaskRefused("logon_task_definition_left", "a definition appeared since the preview; nothing "
                               "changed") from None
    try:
        with machine.scheduler() as scheduler:
            warning = scheduler.register(name, xml, task_sddl(sid))
    except OSError as exc:
        code, retired = getattr(exc, "code", None) or type(exc).__name__, _retire(ops_dir, None)
        raise LogonTaskRefused({"already_exists": "logon_task_name_taken", "access_denied": "logon_task_access_denied"}.get(
            code, "logon_task_not_registered"), f"the Task Scheduler refused the registration ({code}); no task of ours "
            "exists, nothing was replaced", retired=retired,
            hresult=wintask.hexadecimal(getattr(exc, "hresult", None))) from None
    state = inspect(settings, machine=machine)
    if state["task"] != "owned":
        # Not deleted, not changed: what is registered is not what we rendered. Withdrawing the definition only keeps OUR
        # supervisor from running; a task with another command or action would still run it, so nothing claims it harmless.
        # ``LEFT`` keeps it visible to status, doctor, uninstall and undo.
        _leave(ops_dir, name)
        retired = _retire(ops_dir, state.get("task_xml"))
        active = None if state["task"] == "unknown" else "enabled" not in state["differences"]
        raise LogonTaskRefused("logon_task_readback_differs", f"the task {name} read back is not the one registered "
                               f"({state['task']}: {', '.join(state['differences']) or state.get('error')}). It was left "
                               "in the Task Scheduler as it is, not attested and not changed; "
                               + ("it stays active and runs at each logon of this user whatever it holds. " if active else
                                  "whether it is active is unknown. " if active is None else "Windows reports it disabled. ")
                               + f"Our definition was withdrawn, so our supervisor refuses to run from it. Remove the task "
                               f"yourself: {by_hand(name)}", differences=state["differences"], retired=retired,
                               left_in_scheduler=name, left_active=active)
    if warning:
        removed = remove(settings, machine=machine)
        raise LogonTaskRefused("logon_task_trigger_refused", "the Task Scheduler accepted the task but not its logon "
                               "trigger; the task was removed", hresult=wintask.hexadecimal(warning), removed=removed.get("retired"))
    _forget_left(ops_dir)
    return {"ok": True, "stage": "created", "qualification": QUALIFICATION, "task": {"name": name, "state": "owned"},
            "definition": report["definition"]["path"], "plan_digest": report["plan_digest"],
            "next_step": "it starts at your next logon; to start it now: memory-os-admin logon-task start --apply"}


# ---------------------------------------------------------------------------------------------- start, stop, remove
def _recorded(settings, definition: dict):
    """The settings of the INSTALLED task (its store, token file and URL), whatever this shell says."""
    from dataclasses import replace
    env = definition["env"]
    return replace(settings, store_dir=Path(definition["store_dir"]), url=env["MEMORY_V4_URL"],
                   token_file=Path(env["MEMORY_V4_TOKEN_FILE"]))


def _owned(settings, machine) -> dict:
    state = inspect(settings, machine=machine)
    if state["task"] != "owned":
        raise _not_ours(state)
    return state


def wait_idle(name: str, *, machine, scheduler=None) -> dict:
    """Wait, ``IDLE_BOUND`` at most, until the Task Scheduler ITSELF says that the task has no instance running or queued (or
    does not exist). ``idle`` is that reading; a state it does not know is not idle. ``OSError`` when it cannot be read."""
    if scheduler is None:
        with machine.scheduler() as own:
            return wait_idle(name, machine=machine, scheduler=own)
    began = machine.clock()
    while True:
        task = scheduler.read(name)
        state = None if task is None else task.get("state")
        idle, waited = state in (None, "ready", "disabled"), machine.clock() - began
        if idle or waited >= IDLE_BOUND:
            return {"idle": idle, "task_state": state, "seconds": round(waited, 2)}
        machine.sleep(STEP)


def _process(pid, machine, *, since: int, created=None, parent=None):
    """``{"pid", "created"}`` of a process alive now, created after ``since`` (and at ``created``, and by ``parent`` or being
    it, when given), read on its handle; None otherwise."""
    try:
        handle = machine.process(pid)
    except OSError:
        return None
    try:
        fits = (handle.exit_code() is None and handle.created >= since and (created is None or handle.created == created)
                and (parent is None or parent in (handle.pid, handle.parent)))
        return {"pid": handle.pid, "created": handle.created} if fits else None
    finally:
        handle.close()


def start(settings, *, machine=None) -> dict:
    """Run the owned task on demand, then prove it: a supervisor created after the request holds the lock, and ``/ready`` is
    answered by a server created after the request too, its child. The answer of the Task Scheduler proves nothing."""
    machine = machine or Machine()
    state = _owned(settings, machine)
    ops_dir, name = Path(settings.ops_dir), state["name"]
    if not state["interpreter_present"]:
        raise LogonTaskRefused("logon_task_interpreter_missing", f"{state['interpreter']} no longer exists: remove the "
                               "task, then create it again from the new environment")
    if state["process"] != "stopped":
        raise LogonTaskRefused("logon_task_running" if state["process"] == "running" else "logon_task_process_unknown",
                               "its server already runs" if state["process"] == "running" else "its lock cannot be read")
    data = _read_private(ops_dir / DEFINITION, MAX_DEFINITION)
    definition = parse_definition(data)
    settings = _recorded(settings, definition)
    lease, port = machine.lease(definition["store_dir"]), machine.port(definition["port"])
    if lease not in ("free", "absent") or port != "free":
        raise LogonTaskRefused("logon_task_port_or_store_busy", f"the store lease is {lease} and the port is {port}: stop "
                               "the server that runs now (a foreground serve: Ctrl+C in its window) first")
    try:
        with machine.scheduler() as scheduler:
            before = wait_idle(name, machine=machine, scheduler=scheduler)
            if not before["idle"]:
                raise LogonTaskRefused("logon_task_still_running", "the Task Scheduler still has an instance of this task "
                                       f"after {IDLE_BOUND:.0f} s, and would ignore a new one; nothing was started", **before)
            # The wait may have lasted IDLE_BOUND: the task (XML, owner, rights) and the definition just read are attested
            # again right before ``Run``, as ``remove`` does; a task replaced or changed meanwhile is never started.
            again = inspect(settings, machine=machine, scheduler=scheduler)
            if again["task"] != "owned" or again.get("definition_sha256") != hashlib.sha256(data).hexdigest():
                raise LogonTaskRefused("logon_task_changed", f"the task {name} changed while the Task Scheduler was waited "
                                       f"for ({again['task']}: {', '.join(again['differences']) or 'its definition'}); "
                                       f"nothing was started and it is not touched. To remove it yourself: {by_hand(name)}",
                                       differences=again["differences"])
            since = machine.filetime()
            answer = scheduler.run(name)
    except wintask.SchedulerError as exc:
        raise LogonTaskRefused("logon_task_not_started", f"the Task Scheduler refused the start ({exc.code})",
                               hresult=wintask.hexadecimal(exc.hresult)) from None
    began, supervisor = machine.clock(), None
    while machine.clock() - began < START_BOUND:
        record = read_run_record(ops_dir) if lock_state(ops_dir / LOCK) == "held" else None
        supervisor = None if record is None else _process(record["pid"], machine, since=since, created=record["created"])
        # S_FALSE alone is a failure; another success (0x00041325, "has asked the task to run") is waited for like S_OK.
        if supervisor is None and (answer == 1 or machine.clock() - began > LAUNCH_BOUND):
            after = inspect(settings, machine=machine)
            raise LogonTaskRefused("logon_task_not_started", "the Task Scheduler answered the request but no new "
                                   "supervisor runs (no interactive session of this user, perhaps); see "
                                   "logs/server.err", hresult=wintask.hexadecimal(answer),
                                   task_state=after.get("task_state"), last_result=after.get("last_result"))
        if supervisor is not None and record.get("server_pid") is not None and machine.ready(settings):
            server = _process(machine.responder(settings) or 0, machine, since=since, parent=record["server_pid"])
            if server is not None:
                return {"ok": True, "stage": "started", "qualification": QUALIFICATION, "task": name,
                        "supervisor": supervisor, "server": server, "requested_at": since,
                        "seconds": round(machine.clock() - began, 2)}
        machine.sleep(STEP)
    raise LogonTaskRefused("logon_task_not_ready", f"no readiness within {START_BOUND:.0f} s; the supervisor is left "
                           "running and keeps trying: see logs/server.err, stop it with logon-task stop --apply",
                           supervisor=supervisor)


def _idle_or_refuse(name: str, machine, **facts) -> dict:
    """The last condition of a stop: the Task Scheduler itself has no instance left."""
    try:
        idle = wait_idle(name, machine=machine)
    except OSError as exc:
        raise LogonTaskRefused("logon_task_stop_unconfirmed", "the Task Scheduler cannot be read: whether the task still "
                               "runs is unknown", hresult=wintask.hexadecimal(getattr(exc, "hresult", None)),
                               **facts) from None
    if not idle["idle"]:
        raise LogonTaskRefused("logon_task_stop_unconfirmed", "the Task Scheduler still reports an instance of the task "
                               f"after {IDLE_BOUND:.0f} s", task_state=idle["task_state"], **facts)
    return {"task_state": idle["task_state"], "task_idle_after": idle["seconds"]}


def stop(settings, *, machine=None) -> dict:
    """Ask the supervisor to stop and confirm it. It speaks to OUR process only, so a task modified meanwhile does not
    prevent the stop, and is not touched. One request, no forced end by this command."""
    machine = machine or Machine()
    ops_dir, name = Path(settings.ops_dir), task_name(settings.service_label or "local.memory-os-v4", machine.sid())
    held = lock_state(ops_dir / LOCK)
    if held in ("free", "absent"):
        return {"ok": True, "stage": "not-running", "qualification": QUALIFICATION, **_idle_or_refuse(name, machine)}
    record = read_run_record(ops_dir) if held == "held" else None
    if record is None:
        raise LogonTaskRefused("logon_task_process_unknown", "a supervisor may run but its record cannot be read; nothing "
                               "was sent: try again in a moment")
    try:
        handle = machine.process(record["pid"])
    except OSError:
        raise LogonTaskRefused("logon_task_process_unknown", "the recorded supervisor cannot be opened; nothing was "
                               "sent") from None
    try:
        if handle.created != record["created"]:
            raise LogonTaskRefused("logon_task_process_unknown", "the recorded process is another one; nothing was sent")
        began = machine.clock()
        if not machine.signal_stop(record["event"]):
            raise LogonTaskRefused("logon_task_process_unknown", "the supervisor's stop event is gone; nothing was sent")
        ended = False
        while not ended and machine.clock() - began < STOP_BOUND:
            ended = handle.wait(STEP)
        code = handle.exit_code() if ended else None
    finally:
        handle.close()
    try:
        settings = _recorded(settings, parse_definition(_read_private(ops_dir / DEFINITION, MAX_DEFINITION) or b"null"))
    except (OSError, ValueError):
        pass                                     # its definition is gone: the store and port of this shell are read
    facts = {"exit_code": code, "seconds": round(machine.clock() - began, 2), "supervisor": lock_state(ops_dir / LOCK),
             "writer_lease": machine.lease(settings.store_dir), "port": machine.port(settings.port),
             "stopped": {"pid": record["pid"], "created": record["created"]}, **read_last_run(ops_dir, record)}
    confirmed = ended and facts["supervisor"] != "held" and facts["writer_lease"] in ("free", "absent") \
        and facts["port"] == "free"
    if not confirmed:
        raise LogonTaskRefused("logon_task_stop_unconfirmed", "the stop was requested once and is not confirmed; nothing "
                               "was ended by force by this command", **facts)
    facts.update(_idle_or_refuse(name, machine, **facts))
    return {"ok": True, "stage": "stopped", "clean": code == 0, "qualification": QUALIFICATION, **facts}


def restart(settings, *, machine=None) -> dict:
    """``stop``, then ``start``; the new supervisor is another process than the one stopped."""
    machine = machine or Machine()
    stopped = stop(settings, machine=machine)
    started = start(settings, machine=machine)
    if started["supervisor"] == stopped.get("stopped"):
        raise LogonTaskRefused("logon_task_not_restarted", "the same supervisor still runs", stopped=stopped)
    return {**started, "stage": "restarted", "stopped": stopped}


def remove(settings, *, machine=None) -> dict:
    """Delete OUR task, stopped, then retire its definition. A definition left without a task is retired too."""
    machine = machine or Machine()
    ops_dir, state = Path(settings.ops_dir), inspect(settings, machine=machine)
    if state["task"] == "absent" and state["definition"] == "absent":
        _forget_left(ops_dir)
        return {"ok": True, "stage": "nothing-to-remove", "qualification": QUALIFICATION}
    if state["task"] not in ("owned", "absent"):
        raise _not_ours(state)
    if state["process"] != "stopped":
        raise LogonTaskRefused("logon_task_running", "its server runs (or its lock cannot be read): stop it first with "
                               "`memory-os-admin logon-task stop --apply`; nothing removed")
    folder = ops_dir / REMOVED                           # the definition and the task's text are about to be put there
    problem = machine.unsafe_directory(folder) if os.path.lexists(folder) else None
    if problem:
        raise LogonTaskRefused("private_directory_unsafe", f"{folder}: {problem}; nothing removed. Move that folder "
                               "elsewhere, then remove the task again: a private one is created")
    if state["task"] == "owned":
        _idle_or_refuse(state["name"], machine)
        try:
            with machine.scheduler() as scheduler:
                if inspect(settings, machine=machine, scheduler=scheduler)["task"] != "owned":
                    raise LogonTaskRefused("logon_task_changed", "the task changed while it was read; nothing removed")
                scheduler.delete(state["name"])
                left = scheduler.read(state["name"])
        except OSError as exc:
            raise LogonTaskRefused("logon_task_not_removed", "the Task Scheduler refused the removal "
                                   f"({getattr(exc, 'code', None) or type(exc).__name__}); the definition is kept",
                                   hresult=wintask.hexadecimal(getattr(exc, "hresult", None))) from None
        if left is not None:
            raise LogonTaskRefused("logon_task_not_removed", "the task is still there after its removal; the definition is "
                                   "kept")
    _forget_left(ops_dir)
    return {"ok": True, "stage": "removed", "qualification": QUALIFICATION, "task": state["name"],
            "retired": _retire(ops_dir, state.get("task_xml")), "data_deleted": False}


def notice(settings) -> dict | None:
    """What ``quickstart --undo`` says about a logon task it does not touch; None when there is none."""
    if not opted_in(settings.ops_dir):
        return None
    return {"logon_task": "kept", "message": "a logon task of this installation remains and starts its server at the next "
            "logon; to remove it: `memory-os-admin logon-task stop --apply`, then `memory-os-admin logon-task remove "
            "--apply`"}


# ---------------------------------------------------------------------------------------------- command
def main(args, settings) -> int:
    """``memory-os-admin logon-task``: one JSON object on stdout; 0, 1 (refused or blocked) or 2 (not Windows)."""
    from .diagnostics import os_error_label
    if not _winfs.WINDOWS:
        report = {"ok": False, "code": "logon_task_windows_only", "error": "the logon task exists on Windows only; "
                  "quickstart installs the launchd or systemd --user service elsewhere"}
        print(json.dumps(report, indent=1))
        return 2
    action = args.action
    try:
        if action == "create":
            report = (create(settings, profile=args.profile, expect_plan=args.expect_plan) if args.apply
                      else preview_create(settings, profile=args.profile)[0])
        elif action == "status" or not args.apply:
            state = inspect(settings)
            state.pop("task_xml", None)
            report = {"ok": state["task"] in ("absent", "owned") and state["definition"] != "unreadable",
                      "stage": "status" if action == "status" else "preview", "qualification": QUALIFICATION, **state}
            if action != "status":
                report["action"] = f"{action}: add --apply to do it"
        else:
            report = {"start": start, "stop": stop, "restart": restart, "remove": remove}[action](settings)
    except LogonTaskRefused as exc:
        report = {"ok": False, "code": exc.code, "error": str(exc), **exc.facts}
    except OSError as exc:
        ours = isinstance(exc, wintask.SchedulerError)                    # its text is our own: a name and the HRESULT
        report = {"ok": False, "code": "logon_task_failed", "error": str(exc) if ours else os_error_label(exc),
                  **({"hresult": wintask.hexadecimal(exc.hresult)} if ours else {})}
    print(json.dumps(report, indent=1))
    return 0 if report["ok"] else 1
