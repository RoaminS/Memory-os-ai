"""4.5.0, Lot 7: the logon task against the REAL Windows: Task Scheduler (COM), kernel event, hidden console, Job Object.

Run by ``.github/workflows/windows-task.yml`` only, whose verdict (``tools/w1/task_report.py``) wants the exact inventory and
counts apart what could not be played: the installed wheel of this commit in the
venv of the cell lock (``MEMORY_OS_TASK_VENV``), the published 4.4.1 in another (``MEMORY_OS_TASK_OLD_VENV``), a second
real account of the Users group (``MEMORY_OS_TASK_STANDARD_USER``, ``_PASSWORD``), which may read the venv, and a directory
whose folder ``out`` it may write (``MEMORY_OS_TASK_SHARED``). Every installation lives under a path with a space, accents and a letter outside the Western
code pages; the workflow puts the venv under such a path too. Every measure is a line starting ``L7-MEASURE``.

Each test makes its own installation: one that fails says nothing about the next. The task of the product has an
interactive token: it runs only while its user is logged on, and whether a hosted runner is in that case was never
measured (4.2.0, W0 created a task and did not run it). ``probe`` measures it with a trivial task. Without a session, the
tests that start the PRODUCT's task are ``NOT PLAYED``, with the measure as their reason, never green. The supervisor, its
hidden console, its event, its job and the Task Scheduler's own view are then still exercised by the
``..._under_s4u`` tests: the same command in a task of the TEST, whose logon type is S4U ("Service for User": the task runs
without a session, no password is given nor stored; an administrator has the batch logon right it needs: Microsoft,
"Security Contexts for Tasks"). The product never uses that type.

What these tests cannot prove, whatever their result: the trigger itself (a real logon: the task is started on demand),
a sign-out, a shutdown, battery, a group policy, an endpoint protection, Windows 10 and 11 (the runner is Windows
Server, its account an administrator without UAC).

On another system the ``test_windows_*`` tests are removed at the end of the module (never skipped).
"""
from __future__ import annotations

import contextlib
import ctypes
import functools
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import time

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import logon_run, service_windows as sw, wintask

WINDOWS = os.name == "nt"
HOME_NAME = "Données de Zoé Łódź"


def measure(name, /, **values):
    print("L7-MEASURE " + json.dumps({"measure": name, **values}, sort_keys=True, default=str), flush=True)


def required(name):
    value = os.environ.get(name)
    assert value, f"{name} is required"
    return value


def wait_for(look, seconds, what):
    """The first true value of ``look()``, polled every 0.2 s within a bound; a failure names what was awaited.
    ``what``: a text, or a function called WHEN IT FAILS (the log read before the wait would be empty)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = look()
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError(f"not seen within {seconds} s: {what() if callable(what) else what}")


TASK_LOGON_S4U = 2                        # taskschd.h; the tests only


def register(scheduler, name, xml, sid, *, s4u=False):
    """Register for the interactive token, as the product, or (the tests only) for S4U."""
    product = wintask.TASK_LOGON_INTERACTIVE_TOKEN
    if s4u:
        assert xml.count("<LogonType>InteractiveToken<") == 1
        xml = xml.replace("<LogonType>InteractiveToken<", "<LogonType>S4U<")
        wintask.TASK_LOGON_INTERACTIVE_TOKEN = TASK_LOGON_S4U
    try:
        return scheduler.register(name, xml, sw.task_sddl(sid))
    finally:
        wintask.TASK_LOGON_INTERACTIVE_TOKEN = product


def windows_error(exc):
    return {"error": getattr(exc, "code", None) or type(exc).__name__, "winerror": getattr(exc, "winerror", None),
            "hresult": wintask.hexadecimal(getattr(exc, "hresult", None))}


def said(call):
    """The value of a call, or the name and number of its Windows error."""
    try:
        return call()
    except OSError as exc:
        return windows_error(exc)


@functools.lru_cache(maxsize=1)
def probe() -> dict:
    """Once: does a trivial task run here, with an interactive token and with S4U? Every answer of Windows is kept."""
    root, sid, out = Path(os.environ["TEMP"]) / f"probe-{secrets.token_hex(4)}", _winfs.current_sid(), {}
    root.mkdir()
    for kind in ("InteractiveToken", "S4U"):
        name, mark = f"memory-os-ai.probe.{secrets.token_hex(4)}", root / f"{kind}.txt"
        script = root / f"{kind}.py"
        script.write_text("import ctypes, os, sys\ns = ctypes.c_ulong()\n"
                          "ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(s))\n"
                          "open(sys.argv[1], 'w').write(str(s.value))\nsys.exit(7)\n", encoding="utf-8")
        definition = {"rendering": 1, "label": "probe", "sid": sid, "supervisor": sys.executable, "ops_dir": str(root)}
        xml = sw.render(definition, "0" * 64)
        begin, end = xml.index("<Arguments>") + 11, xml.index("</Arguments>")
        xml = xml[:begin] + subprocess.list2cmdline([str(script), str(mark)]) + xml[end:]
        facts = out[kind] = {"ran": False}
        try:
            with wintask.Scheduler() as scheduler:
                facts["register"] = said(lambda: wintask.hexadecimal(register(scheduler, name, xml, sid, s4u=kind == "S4U")))
                if isinstance(facts["register"], str):
                    try:
                        facts["run"] = said(lambda: wintask.hexadecimal(scheduler.run(name)))
                        deadline, states = time.monotonic() + 30, []
                        while time.monotonic() < deadline and not mark.exists():
                            state = scheduler.read(name)["state"]
                            states += [state] if states[-1:] != [state] else []
                            time.sleep(0.2)
                        facts["idle"] = said(lambda: sw.wait_idle(name, machine=sw.Machine(), scheduler=scheduler))
                        facts.update(ran=mark.exists(), session=mark.read_text() if mark.exists() else None, states=states,
                                     last_result=wintask.hexadecimal(scheduler.read(name)["last_result"]))
                    finally:
                        scheduler.delete(name)
        except OSError as exc:
            facts["scheduler"] = windows_error(exc)
    measure("probe", **out)
    return out


def needs_a_session():
    """The test starts the product's task: not played, the measure being the reason, when no such task runs here."""
    facts = probe()["InteractiveToken"]
    if not facts["ran"]:
        pytest.skip("NOT PLAYED: a trivial task with an interactive token does not run here: " + json.dumps(facts, sort_keys=True))


class Installation:
    """One installation of its own: HOME, port, label, and the commands of one venv."""

    def __init__(self, root: Path, venv: str):
        self.home, self.label = root / HOME_NAME, "ci-" + secrets.token_hex(4)
        self.home.mkdir(parents=True, exist_ok=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        assert self.port != 8765
        self.scripts = Path(venv) / "Scripts"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("MEMORY_V4_", "MEMORY_OS_TASK_", "PYTHONPATH"))}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), MEMORY_V4_SERVICE_LABEL=self.label,
                        MEMORY_V4_URL=f"http://127.0.0.1:{self.port}/mcp/", PYTHONUTF8="1")
        self.twin = None                                                  # the task of the test, under S4U
        self.ops, self.name = self.home / ".local/state/memory-os", sw.task_name(self.label, _winfs.current_sid())
        self.store = self.home / ".local/share/memory-os/store"

    def admin(self, *argv, timeout=300):
        done = subprocess.run([str(self.scripts / "python.exe"), "-I", "-m", "memory_os_v4.ops.cli", *argv], env=self.env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              cwd=self.home)
        try:
            report = json.loads(done.stdout)
        except ValueError:
            report = {"unreadable": done.stdout[-2000:]}
        return done.returncode, report, done.stderr[-2000:]

    def task(self, action, *argv):
        code, report, stderr = self.admin("logon-task", action, *argv)
        facts = {key: value for key, value in report.items() if key not in ("task_xml", "definition")}
        if isinstance(facts.get("task"), dict):
            facts["task"] = {key: value for key, value in facts["task"].items() if key != "xml"}
        measure("command", action=action, argv=list(argv), rc=code, report=facts, stderr=stderr)
        return code, report

    def create(self):
        code, report, stderr = self.admin("token", "create")
        assert (self.home / ".config/memory-os/http.token").is_file(), (code, report, stderr)
        code, report = self.task("create", "--profile", "lexical", "--apply")
        assert code == 0 and report["task"] == {"name": self.name, "state": "owned"}, (report, stderr, said(self.registered))
        return report

    def registered(self):
        with wintask.Scheduler() as scheduler:
            return scheduler.read(self.name)

    @contextlib.contextmanager
    def under_s4u(self):
        """The product's own task text (same command, same digest) in a task of the test that needs no session."""
        facts = probe()["S4U"]
        assert facts["ran"], f"no task runs here even under S4U: {facts}"
        self.twin = self.name + ".s4u"
        with wintask.Scheduler() as scheduler:
            code = register(scheduler, self.twin, scheduler.read(self.name)["xml"], _winfs.current_sid(), s4u=True)
            measure("s4u", register=wintask.hexadecimal(code), run=said(lambda: scheduler.run(self.twin)))
            yield scheduler
            idle = sw.wait_idle(self.twin, machine=sw.Machine(), scheduler=scheduler)
            measure("s4u_idle", **idle, last_result=wintask.hexadecimal(scheduler.read(self.twin)["last_result"]))
            assert idle["idle"] is True
            scheduler.delete(self.twin)

    def settings(self):
        from memory_os_v4.ops.settings import OpsSettings
        return OpsSettings(url=self.env["MEMORY_V4_URL"], token_file=self.home / ".config/memory-os/http.token",
                           store_dir=self.store, backup_dir=self.home / "b", backup_key=self.home / "k",
                           ops_dir=self.ops, service_label=self.label)

    def ready(self):
        return sw.Machine().ready(self.settings())

    def facts(self):
        """What a failed assertion shows: the task as the service sees it, how the last supervisor ended, the log."""
        task = said(self.registered)
        last = self.ops / sw.LAST_RUN
        return {"state": task and {k: task.get(k) for k in ("state", "last_result", "error", "hresult")},
                "last": last.read_text() if last.exists() else None, "log": self.log(), "probe": probe()}

    def record(self):
        return sw.read_run_record(self.ops)

    def log(self):
        path = self.ops / "logs/server.err"
        return path.read_text(encoding="utf-8", errors="replace")[-4000:] if path.exists() else None

    def processes(self):
        """The supervisor, the server's launcher and the process that answers, each held by its handle."""
        record = wait_for(self.record, 30, "the run record")
        pids = {record["pid"], record["server_pid"]} - {None}
        from memory_os_v4.ops.auth import health_responder_pid
        answered = health_responder_pid(self.settings())
        return [_winfs.ProcessHandle(pid) for pid in sorted(pids | ({answered} if answered else set()))]


@pytest.fixture
def make(tmp_path):
    """Installations whose task and processes never survive the test, whatever it asserted."""
    made = []

    def one(venv="MEMORY_OS_TASK_VENV", root="one"):
        made.append(Installation(tmp_path / root, required(venv)))
        return made[-1]
    yield one
    for installation in made:
        record = installation.record()
        if record is not None and sw.lock_state(installation.ops / sw.LOCK) == "held":
            try:
                supervisor = _winfs.ProcessHandle(record["pid"])
                supervisor.terminate()
                supervisor.wait(10)
                supervisor.close()
            except OSError as exc:
                measure("cleanup", error=type(exc).__name__)
        try:                                                              # no artifact is kept: the log of the job is all
            last = installation.ops / sw.LAST_RUN
            measure("server_err", label=installation.label, text=installation.log(),
                    last=last.read_text(encoding="utf-8") if last.exists() else None)
        except OSError as exc:
            measure("server_err", label=installation.label, error=type(exc).__name__)
        with wintask.Scheduler() as scheduler:
            for name in filter(None, (installation.name, installation.twin)):
                if scheduler.read(name) is not None:
                    scheduler.delete(name)


def gone(handles, seconds=15):
    try:
        return all(handle.wait(seconds) for handle in handles)
    finally:
        for handle in handles:
            handle.close()


def test_windows_the_task_is_created_once_and_read_back_identical(make):
    """Creation, the definition read back field by field, its rights, and what the service changed in the text."""
    it = make()
    code, preview = it.task("create", "--profile", "lexical")
    assert code == 1 and preview["blockers"][0]["code"] == "token_missing" and it.registered() is None
    it.create()
    task, sid = it.registered(), _winfs.current_sid()
    data = (it.ops / sw.DEFINITION).read_bytes()
    rendered = sw.render(sw.parse_definition(data), hashlib.sha256(data).hexdigest())
    wanted, found = sw.fields(rendered), sw.fields(task["xml"])
    measure("readback", xml=task["xml"], owner=task["owner"], aces=task["aces"], state=task["state"],
            dropped=sorted(set(wanted) - set(found)), added={k: found[k] for k in sorted(set(found) - set(wanted))},
            rewritten={k: [wanted[k], found[k]] for k in sorted(set(wanted) & set(found)) if wanted[k] != found[k]},
            account=_winfs._sid_name_windows(sid))
    token = (it.home / ".config/memory-os/http.token").read_text().strip()
    assert token not in task["xml"] and token.encode() not in data
    assert found["Principals/Principal/LogonType"] == "InteractiveToken" and HOME_NAME in found["Actions/Exec/Arguments"]
    assert {ace[3] for ace in task["aces"]} <= {sid, *sw.SYSTEM_SIDS} and task["owner"] in {sid, *sw.SYSTEM_SIDS}
    code, status = it.task("status")
    assert code == 0 and (status["task"], status["differences"], status["process"]) == ("owned", [], "stopped")
    code, again = it.task("create", "--profile", "lexical", "--apply")
    assert code == 1 and again["blockers"][0]["code"] == "logon_task_exists" and it.registered()["xml"] == task["xml"]
    code, removed = it.task("remove", "--apply")
    assert code == 0 and removed["stage"] == "removed" and it.registered() is None
    assert it.task("status")[1]["task"] == "absent"


def test_windows_the_probe_says_which_tasks_run_here():
    """A trivial task, by our own calls. It must run at least under S4U; with an interactive token, whether it runs is the
    MEASURE that decides what the other tests may prove."""
    facts = probe()
    assert facts["S4U"]["ran"], facts
    for kind, seen in facts.items():
        if seen["ran"]:
            assert (seen["register"], seen["run"], seen["last_result"]) == ("0x00000000", "0x00000000", "0x00000007"), (kind, facts)
            assert seen["idle"]["idle"] is True, (kind, facts)


def test_windows_start_restart_stop_and_remove_leave_no_process(make):
    """On demand, as a logon would start it: ready, restarted (another process, same store), stopped with code 0."""
    needs_a_session()
    it = make()
    it.create()
    code, started = it.task("start", "--apply")
    assert code == 0, (started, it.facts())
    first = it.processes()
    assert len(first) >= 2 and started["supervisor"]["pid"] in {handle.pid for handle in first}
    code, refused = it.task("remove", "--apply")
    assert code == 1 and refused["code"] == "logon_task_running"
    code, uninstall, _ = it.admin("uninstall")
    assert code == 1 and "uninstall_logon_task_present" in uninstall["blocker_codes"]
    code, checks, _ = it.admin("doctor", "--json")
    service = next(check for check in checks if check["area"] == "service")
    measure("doctor", service=service)
    assert service["status"] == "PASS" and "experimental" in service["detail"]
    code, restarted = it.task("restart", "--apply")
    assert code == 0 and restarted["stopped"]["clean"] is True and gone(first), (restarted, it.facts())
    assert restarted["supervisor"] != started["supervisor"] and restarted["server"] != started["server"]
    assert restarted["supervisor"]["created"] >= restarted["requested_at"] > started["supervisor"]["created"]
    second = it.processes()
    code, stopped = it.task("stop", "--apply")
    measure("log", text=it.log())
    assert code == 0 and (stopped["exit_code"], stopped["port"], stopped["task_state"]) == (0, "free", "ready"), (
        stopped, it.facts())
    assert stopped["writer_lease"] in ("free", "absent") and gone(second)
    assert it.record() is None and it.task("stop", "--apply")[1]["stage"] == "not-running"
    assert it.task("remove", "--apply")[0] == 0 and it.registered() is None
    assert (it.store / "store.sqlite3").is_file()


def test_windows_the_supervisor_starts_and_stops_cleanly_under_s4u(make):
    """Without any session: the product's command, its hidden console, its event and its job; the product's ``stop``."""
    it = make()
    it.create()
    with it.under_s4u():
        wait_for(it.ready, 180, lambda: f"/ready ({it.facts()})")
        handles = it.processes()
        assert len(handles) >= 2
        code, stopped = it.task("stop", "--apply")
        assert code == 0 and (stopped["exit_code"], stopped["server_exit_code"], stopped["port"]) == (0, 0, "free"), (
            stopped, it.facts())
        assert stopped["stop_sent"] >= 1 and gone(handles)
    assert it.task("remove", "--apply")[0] == 0 and (it.store / "store.sqlite3").is_file()


def stop_while_loading(it):
    """Ask the stop as soon as a server is recorded, long before ``/ready``; no process is left."""
    record = wait_for(lambda: (it.record() or {}).get("server_pid") and it.record(), 60,
                      lambda: f"a server ({it.facts()})")
    handles = [_winfs.ProcessHandle(record["pid"]), _winfs.ProcessHandle(record["server_pid"])]
    code, stopped = it.task("stop", "--apply")
    assert code == 0 and stopped["exit_code"] in (logon_run.EXIT_CLEAN, logon_run.EXIT_ABRUPT), (stopped, it.facts())
    assert gone(handles) and stopped["port"] == "free"


def end_of_the_supervisor(it):
    """``TerminateProcess`` on the supervisor (what "End task" does): its job closes, no orphan."""
    handles, record = it.processes(), it.record()
    supervisor = next(handle for handle in handles if handle.pid == record["pid"])
    supervisor.terminate(1)
    assert gone(handles)
    code, status = it.task("status")
    assert (status["process"], status["task"]) == ("stopped", "owned")


def test_windows_a_stop_while_the_server_is_loading_leaves_no_process(make):
    needs_a_session()
    it = make()
    it.create()
    with wintask.Scheduler() as scheduler:
        assert scheduler.run(it.name) == 0
    stop_while_loading(it)
    code, started = it.task("start", "--apply")                           # the store opens again
    assert code == 0, (started, it.facts())
    assert it.task("stop", "--apply")[1]["clean"] is True


def test_windows_a_stop_while_the_server_is_loading_leaves_no_process_under_s4u(make):
    it = make()
    it.create()
    with it.under_s4u():
        stop_while_loading(it)


def test_windows_the_end_of_the_supervisor_ends_the_server(make):
    needs_a_session()
    it = make()
    it.create()
    assert it.task("start", "--apply")[0] == 0, it.facts()
    end_of_the_supervisor(it)
    code, started = it.task("start", "--apply")
    assert code == 0, (started, it.facts())
    assert it.task("stop", "--apply")[1]["clean"] is True


def test_windows_the_end_of_the_supervisor_ends_the_server_under_s4u(make):
    it = make()
    it.create()
    with it.under_s4u():
        wait_for(it.ready, 180, lambda: f"/ready ({it.facts()})")
        end_of_the_supervisor(it)


def test_windows_a_taken_name_and_a_modified_task_are_never_touched(make):
    it = make()
    definition = {"rendering": 1, "label": it.label, "sid": _winfs.current_sid(), "supervisor": sys.executable, "ops_dir": str(it.ops)}
    other = sw.render(definition, "0" * 64).replace("<Priority>5", "<Priority>7")
    with wintask.Scheduler() as scheduler:
        assert scheduler.register(it.name, other, sw.task_sddl(definition["sid"])) == 0
    before = it.registered()
    it.admin("token", "create")
    code, refused = it.task("create", "--profile", "lexical", "--apply")
    assert code == 1 and refused["blockers"][0]["code"] == "logon_task_name_taken" and it.registered() == before
    with wintask.Scheduler() as scheduler:
        with pytest.raises(wintask.SchedulerError) as taken:              # TASK_CREATE itself refuses
            scheduler.register(it.name, other, sw.task_sddl(definition["sid"]))
        assert taken.value.code == "already_exists"
        scheduler.delete(it.name)
        with pytest.raises(wintask.SchedulerError) as absent:
            scheduler.delete(it.name)
        assert absent.value.code == "not_found"
    it.create()
    ours = it.registered()["xml"]
    with wintask.Scheduler() as scheduler:
        scheduler.delete(it.name)
        scheduler.register(it.name, ours.replace("<Priority>5", "<Priority>7"), sw.task_sddl(definition["sid"]))
    modified = it.registered()
    for action in ("start", "remove"):
        code, refused = it.task(action, "--apply")
        assert code == 1 and refused["code"] == "logon_task_modified", refused
        assert refused["differences"] == ["Settings/Priority"]
    assert it.registered()["xml"] == modified["xml"]


def test_windows_the_stop_event_is_private_unique_and_disappears():
    """The DACL of the kernel object read back: one ACE, this user; a second creation refused; no object left."""
    name = wintask.new_event_name()
    assert wintask.signal_stop(name) is False
    event = wintask.StopEvent(name)
    try:
        advapi32 = ctypes.WinDLL("advapi32")
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        advapi32.GetSecurityInfo.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ulong, *[ctypes.c_void_p] * 5]
        assert advapi32.GetSecurityInfo(event._handle, 6, 5, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                                        ctypes.byref(descriptor)) == 0    # SE_KERNEL_OBJECT, owner and DACL
        aces = _winfs.parse_acl(ctypes.string_at(dacl.value, _winfs.ACL.from_address(dacl.value).AclSize))
        measure("event", owner=_winfs._sid_string(owner), aces=aces)
        assert aces == [(0, 0, wintask.EVENT_ALL_ACCESS, _winfs.current_sid())]
        with pytest.raises(FileExistsError):
            wintask.StopEvent(name)
        assert event.wait(0) is False
        assert wintask.signal_stop(name) is True and event.wait(1) is True
    finally:
        event.close()
    assert wintask.signal_stop(name) is False


def test_windows_a_program_is_judged_by_its_real_rights(tmp_path):
    """B3 against real descriptors: a program of the system, our interpreter, and a program reached through a junction (as
    ``uv`` makes one) are accepted; a folder or a file that others may change is refused, named. ``Program Files`` is only
    MEASURED: the image of a runner may have widened it."""
    import _winapi

    def judge(path):
        return sw.program_problem(str(path), mine=_winfs.owner_sids())
    installed = Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe"
    usual = {str(path): judge(path) for path in (Path(os.environ["SystemRoot"]) / "System32/cmd.exe", sys.executable,
                                                 getattr(sys, "_base_executable", sys.executable))}
    real = tmp_path / "cpython-3.11.18"
    real.mkdir()
    (real / "python.exe").write_bytes(b"x")
    link = tmp_path / "cpython-3.11"
    _winapi.CreateJunction(str(real), str(link))
    junction = judge(link / "python.exe")

    def widened(target, grant):
        subprocess.run(["icacls", str(target), "/grant", grant], check=True, capture_output=True)
        answer = judge(link / "python.exe")
        subprocess.run(["icacls", str(target), "/remove", "*S-1-1-0"], check=True, capture_output=True)
        return answer
    refused = {"file": widened(real / "python.exe", "*S-1-1-0:(W)"), "folder": widened(real, "*S-1-1-0:(WD)")}
    restored = judge(link / "python.exe")
    measure("programs", usual=usual, program_files={str(installed): judge(installed)}, junction=junction, refused=refused, restored=restored)
    assert junction is None and restored is None and not any(usual.values()), (usual, junction, restored)
    assert all(text and "S-1-1-0" in text and "another account may change it" in text for text in refused.values()), refused


def test_windows_the_state_folder_may_be_read_by_others_never_written(tmp_path):
    """Romain, 2026-12-22, against real descriptors: a state folder that inherits its rights (as 4.4.1 left it) or that others
    may read is accepted; any right to write, even by inheritance only, and a junction are refused; ``logs`` stays strictly
    private; ``new_journal`` creates the missing folders private and changes the rights of no existing one."""
    import _winapi
    from memory_os_v4.ops import quickstart
    machine, home = sw.Machine(), tmp_path / "home"
    state = home / "memory-os"
    state.mkdir(parents=True)

    def granted(judge, target, grant):
        subprocess.run(["icacls", str(target), "/grant", "*S-1-1-0:" + grant], check=True, capture_output=True)
        answer = judge(target)
        subprocess.run(["icacls", str(target), "/remove", "*S-1-1-0"], check=True, capture_output=True)
        return answer
    accepted = {"inherited": machine.unsafe_container(state),
                "read": granted(machine.unsafe_container, state, "(OI)(CI)(RX)")}
    refused = {grant: granted(machine.unsafe_container, state, grant) for grant in (
        "(WD)", "(AD)", "(DC)", "(DE)", "(WA)", "(WEA)", "(WDAC)", "(WO)", "(OI)(CI)(M)", "(OI)(CI)(IO)(W)")}
    link = home / "junction"
    _winapi.CreateJunction(str(state), str(link))
    junction = machine.unsafe_container(link)
    rights = {path: _winfs.security_of(path=path) for path in (tmp_path, home, state)}
    fresh = home / "fresh" / quickstart.JOURNAL_SUBDIR
    for root in (state / "quickstart", fresh):
        assert quickstart._private(quickstart.new_journal(root), 0o700, directory=True)
    unchanged = all(_winfs.security_of(path=path) == before for path, before in rights.items())
    _winfs.makedirs_private(state / "logs")
    logs = {"private": machine.unsafe_directory(state / "logs"),
            "readable": granted(machine.unsafe_directory, state / "logs", "(R)")}
    new = {str(path.relative_to(home)): machine.unsafe_directory(path) for path in (fresh, fresh.parent, fresh.parent.parent)}
    measure("state_folder", accepted=accepted, refused=refused, junction=junction, unchanged=unchanged, logs=logs, new=new,
            aces=rights[state]["aces"], owner=rights[state]["owner"])
    assert not any(accepted.values()) and unchanged and not any(new.values()), (accepted, new)
    assert all(text and "S-1-1-0" in text and "another account may write to it" in text for text in refused.values()), refused
    assert "a link, a junction" in junction and logs["private"] is None and logs["readable"]


STANDARD = r"""
import ctypes, hashlib, json, sys
spec = json.load(open(sys.argv[1], encoding="utf-8"))
out = {"admin": bool(ctypes.windll.shell32.IsUserAnAdmin())}
try:
    from memory_os_v4 import _winfs
    from memory_os_v4.ops import service_windows as sw, wintask
    sid = out["sid"] = _winfs.current_sid()
    name = out["name"] = sw.task_name("ci-standard", sid)
    definition = {"rendering": 1, "label": "ci-standard", "sid": sid, "supervisor": sys.executable, "ops_dir": spec["shared"]}
    xml = sw.render(definition, "0" * 64)

    def attempt(call):
        try:
            return {"ok": call()}
        except OSError as exc:
            return {"error": getattr(exc, "code", None) or type(exc).__name__,
                    "hresult": wintask.hexadecimal(getattr(exc, "hresult", None)),
                    "winerror": getattr(exc, "winerror", None)}
    with wintask.Scheduler() as scheduler:
        out["register"] = attempt(lambda: scheduler.register(name, xml, sw.task_sddl(sid)))
        task = scheduler.read(name)
        if task is not None:
            out["xml"] = task["xml"]
            out["differences"] = sw.differences(xml, task, sid=sid, account=_winfs._sid_name_windows(sid), name=name)
            out["delete"] = attempt(lambda: scheduler.delete(name))
            out["after"] = scheduler.read(name) is None
        out["read_other"] = attempt(lambda: scheduler.read(spec["other_task"]) is not None)
        out["delete_other"] = attempt(lambda: scheduler.delete(spec["other_task"]))
        for_other = sw.render({**definition, "sid": spec["other_sid"]}, "0" * 64)
        out["register_for_other"] = attempt(lambda: scheduler.register(name + ".x", for_other, sw.task_sddl(sid)))
        elevated = xml.replace("LeastPrivilege", "HighestAvailable")
        out["register_highest"] = attempt(lambda: scheduler.register(name + ".h", elevated, sw.task_sddl(sid)))
        for extra in (name + ".x", name + ".h"):
            attempt(lambda: scheduler.delete(extra))
    out["signal_other"] = attempt(lambda: wintask.signal_stop(spec["event"]))
except Exception as exc:
    out["failed"] = f"{type(exc).__name__}: {exc}"
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"))
"""
AS_USER = r"""
$ErrorActionPreference = 'Stop'
$password = ConvertTo-SecureString $env:MEMORY_OS_TASK_STANDARD_PASSWORD -AsPlainText -Force
$credential = New-Object System.Management.Automation.PSCredential("$env:COMPUTERNAME\$env:MEMORY_OS_TASK_STANDARD_USER", $password)
$p = Start-Process -FilePath $args[0] -ArgumentList @('-I', '-B', "`"$($args[1])`"", "`"$($args[2])`"", "`"$($args[3])`"") `
  -WorkingDirectory $args[4] -Credential $credential -WindowStyle Hidden -PassThru `
  -RedirectStandardError (Join-Path $args[4] 'standard.err') -RedirectStandardOutput (Join-Path $args[4] 'standard.out')
$null = $p.Handle                  # kept open, or the exit code may be lost
$ended = $p.WaitForExit(120000)
if (-not $ended) { $p.Kill(); $p.WaitForExit() }
foreach ($name in 'standard.out', 'standard.err') {
  "--- $name"; Get-Content (Join-Path $args[4] $name) -Tail 60 -ErrorAction SilentlyContinue
}
"ended in time: $ended; exit code: $($p.ExitCode)"      # last: the test keeps the last 4,000 characters
if (-not $ended) { exit 9 }
exit 0
"""


def test_windows_a_standard_account_creates_its_own_task_and_cannot_touch_another(make):
    """A real account of the Users group (no administrator right), through its own logon: it registers, reads back
    identical and deletes a task at ITS logon, without elevation; it can neither delete the runner's task nor reach the
    stop event of another user. What it gets for a task of another user or for the highest run level is MEASURED."""
    it = make()
    it.create()
    shared = Path(required("MEMORY_OS_TASK_SHARED"))
    event = wintask.StopEvent(wintask.new_event_name())
    try:
        (shared / "standard.py").write_text(STANDARD, encoding="utf-8")
        (shared / "spec.json").write_text(json.dumps({
            "shared": str(shared), "other_task": it.name, "other_sid": _winfs.current_sid(), "event": event.name}),
            encoding="utf-8")
        (shared / "as-user.ps1").write_text(AS_USER, encoding="utf-8-sig")
        done = subprocess.run(["pwsh", "-NoProfile", "-File", str(shared / "as-user.ps1"),
                               str(it.scripts / "python.exe"), str(shared / "standard.py"),
                               str(shared / "spec.json"), str(shared / "out" / "result.json"), str(shared / "out")],
                              capture_output=True, text=True, timeout=180)
        # Printed whatever follows: without a result, the exit code and the error of the child are all there is.
        measure("standard_account_process", launcher=done.returncode, said=done.stdout[-4000:], error=done.stderr[-1000:])
        assert done.returncode == 0, (done.stdout[-4000:], done.stderr[-1000:])
        assert (shared / "out" / "result.json").is_file(), done.stdout[-4000:]
        result = json.loads((shared / "out" / "result.json").read_text(encoding="utf-8"))
        signalled = event.wait(0)
    finally:
        event.close()
    measure("standard_account", **result)
    assert result["admin"] is False and result["sid"] != _winfs.current_sid() and "failed" not in result, result
    assert result["register"] == {"ok": 0} and result["differences"] == [], result
    assert result["delete"] == {"ok": None} and result["after"] is True
    assert "error" in result["delete_other"] and it.registered() is not None
    assert "error" in result["signal_other"] and signalled is False


OLD_INSTALL = r"""
import json
from memory_os_v4 import __version__
from memory_os_v4.ops import quickstart
from memory_os_v4.ops.settings import OpsSettings
settings, backend = quickstart.settings_for_install(OpsSettings.from_env())
plan = quickstart.prepare(settings, clients=(), backend=backend, profile="lexical")
result = quickstart.apply_install(plan, settings, demo=True) if plan["ok"] else {"ok": False, "blockers": plan["blockers"]}
print(json.dumps({"version": __version__, "store": str(settings.store_dir), **{k: result.get(k) for k in ("ok", "code", "error", "blockers")}}))
"""


def content(store: Path) -> dict:
    """The identity of the store and the number of rows of each of its tables, read only."""
    con = sqlite3.connect(f"{(store / 'store.sqlite3').as_uri()}?mode=ro", uri=True)
    try:
        names = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        rows = {name: con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names}
        metadata = json.loads(con.execute("SELECT value_json FROM store_metadata WHERE key='metadata'").fetchone()[0])
        return {"rows": rows, "version": con.execute("PRAGMA user_version").fetchone()[0],
                "instance": metadata.get("store_instance_id")}
    finally:
        con.close()


def test_windows_an_installation_of_4_4_1_gets_the_task_of_this_version_and_keeps_its_data(make, tmp_path):
    """The published 4.4.1 installs in the foreground mode and writes a memory; this version, in its own venv, adds the
    task over the same store and token: same store, same schema, nothing lost; removed, 4.4.1 finds no trace of it."""
    old = make("MEMORY_OS_TASK_OLD_VENV")
    done = subprocess.run([str(old.scripts / "python.exe"), "-I", "-c", OLD_INSTALL], env=old.env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=400, cwd=old.home)
    installed = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {"stderr": done.stderr[-2000:]}
    measure("installed_441", **installed)
    assert installed.get("ok") is True and installed["version"] == "4.4.1", installed
    store = Path(installed["store"])
    before, token = content(store), (old.home / ".config/memory-os/http.token").read_bytes()
    new = old
    new.scripts = Path(required("MEMORY_OS_TASK_VENV")) / "Scripts"
    code, report = new.task("create", "--profile", "lexical", "--apply")
    assert code == 0, report
    with new.under_s4u():                                                 # no session needed: the server of this version
        wait_for(new.ready, 180, lambda: f"/ready ({new.facts()})")
        handles = new.processes()
        assert new.task("stop", "--apply")[1]["clean"] is True and gone(handles)
    after = content(store)
    measure("updated", before=before, after=after)
    assert (after["instance"], after["version"]) == (before["instance"], before["version"]) and before["instance"]
    assert all(after["rows"].get(name, 0) >= count for name, count in before["rows"].items())
    assert (old.home / ".config/memory-os/http.token").read_bytes() == token
    assert new.task("remove", "--apply")[0] == 0 and new.registered() is None and content(store) == after


def test_guard_the_native_tests_are_collected_on_windows_only():
    """Elsewhere they are absent, not skipped (their workflow and its exact inventory: ``tests/test_distribution_450.py``)."""
    assert any(name.startswith("test_windows_") for name in globals()) is WINDOWS


def test_guard_a_failed_wait_describes_the_moment_it_failed():
    log = []
    with pytest.raises(AssertionError, match="the cause"):
        wait_for(lambda: log.append("the cause"), 0.01, lambda: log[-1])


# The tests of Windows are not collected elsewhere (a skip would block the cells), as in test_service_windows_430.py.
if not WINDOWS:
    for _other in [name for name in globals() if name.startswith("test_windows_")]:
        globals().pop(_other)
    globals().pop("_other", None)
