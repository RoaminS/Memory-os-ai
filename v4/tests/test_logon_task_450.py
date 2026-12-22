"""4.5.0, Lot 7: the Windows logon task, its decisions on every system (the real Task Scheduler, kernel event and console:
``test_logon_task_windows_450.py``, on a Windows runner only).

Simulated here, and said so: ``FakeScheduler`` keeps tasks as the service does (a taken name is refused, the XML comes back
with fields added and defaults dropped); ``FakeCom`` is a set of COM objects whose vtables hold ``ctypes`` callbacks, so
``wintask.Scheduler`` runs its real calling code; the supervisor gets a fake child, event and clock. No port, no process,
no sleep. The files are real, in a private temporary directory.
"""
from __future__ import annotations

import ast
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from memory_os_v4 import _winfs
from memory_os_v4.ops import backup, cli, doctor, logon_run, serve, service, service_windows as sw, uninstall, wintask
from memory_os_v4.ops.settings import OpsSettings

SRC = Path(__file__).resolve().parents[1] / "src/memory_os_v4"
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
OTHER = "S-1-5-21-1111111111-2222222222-3333333333-1002"
RENDERING_1 = "f499ec8cf748488dd173e8a7b8027417af01d2dfc6adf0d6826d7795283a8253"
ACCOUNT = "POSTE\\Zoé"
ALL = 0x001F01FF


def task_of(xml, *, owner=SID, aces=None, enabled=True, state="ready", last_result=0x41303):
    return {"xml": xml, "owner": owner, "enabled": enabled, "state": state, "last_result": last_result,
            "aces": [(0, 0, ALL, sid) for sid in (SID, *sorted(sw.SYSTEM_SIDS))] if aces is None else aces}


def service_form(xml):
    """The XML as the service may give it back: a name instead of the trigger's SID, defaults dropped, fields added."""
    for old, new in ((f"<LogonTrigger>\n      <Enabled>true</Enabled>\n      <UserId>{SID}", f"<LogonTrigger>\n      <UserId>{ACCOUNT}"),
                     ("      <RunLevel>LeastPrivilege</RunLevel>\n", ""),
                     ("    <Hidden>false</Hidden>\n", "    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>\n"),
                     ("<RestartOnIdle>false</RestartOnIdle>", "<Duration>PT10M</Duration><WaitTimeout>PT1H</WaitTimeout>")):
        assert xml.count(old) == 1, old
        xml = xml.replace(old, new)
    return xml


class FakeScheduler:
    """``instance``: None, or until when (machine time) the service still has an instance of the task. A ``run`` meanwhile
    answers S_OK and starts nothing ([MS-TSCH], SchRpcRun, IgnoreNew); otherwise ``on_run`` is what the task does."""

    def __init__(self, tasks=None):
        self.tasks, self.calls, self.fail, self.warning, self.form = dict(tasks or {}), [], {}, 0, service_form
        self.instance, self.machine, self.answer, self.on_run = None, None, 0, lambda: None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def _called(self, name, *facts):
        if name != "read":
            self.calls.append((name, *facts))
        if name in self.fail:
            raise wintask.SchedulerError(self.fail[name])

    def read(self, name):
        self._called("read")
        task = self.tasks.get(name)
        return {**task, "state": "running"} if task is not None and self.busy() else task

    def busy(self):
        return self.instance is not None and self.machine.now < self.instance

    def register(self, name, xml, sddl):
        self._called("register", name, sddl)
        if name in self.tasks:
            raise wintask.SchedulerError(0x800700B7)
        self.tasks[name] = task_of(self.form(xml))
        return self.warning

    def run(self, name):
        self._called("run", name)
        if not self.busy() and self.answer != 1:
            self.on_run()
        return self.answer

    def delete(self, name):
        self._called("delete", name)
        del self.tasks[name]


class FakeMachine(sw.Machine):
    """No time passes by itself: ``sleep`` moves the clock and may act (``on_sleep``)."""

    def __init__(self, scheduler):
        self.fake, self.now, self.on_sleep = scheduler, 0.0, lambda: None
        self.port_state, self.lease_state, self.signals, self.handles, self.unsafe = "free", "free", [], {}, {}
        self.asked = []
        self.answer_pid = None
        scheduler.machine = self

    def filetime(self):
        return 1000 + int(self.now * 100)

    def sid(self):
        return SID

    def account(self, sid):
        return ACCOUNT

    def scheduler(self):
        return self.fake

    def signal_stop(self, name):
        self.signals.append(name)
        return True

    def process(self, pid):
        if pid not in self.handles:
            raise OSError("no such process")
        return self.handles[pid]

    def port(self, port):
        return self.port_state

    def lease(self, store_dir):
        return self.lease_state

    def responder(self, settings):
        return self.answer_pid

    def ready(self, settings):
        return self.answer_pid is not None

    def unsafe_directory(self, path):
        return self.unsafe.get(str(path))

    def unsafe_container(self, path):
        return self.unsafe.get("container")

    def unsafe_program(self, path, closed):
        self.closed = [str(folder) for folder in closed]
        self.asked.append(str(path))
        return self.unsafe.get("program")

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.on_sleep()


@pytest.fixture
def place(tmp_path, monkeypatch):
    """An installation under a path with a space and accents, its scheduler and its machine."""
    root = tmp_path / "Données de Zoé"
    scripts = root / "venv/Scripts"
    scripts.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe"):
        (scripts / name).write_bytes(b"")
    settings = OpsSettings(url="http://127.0.0.1:41999/mcp/", token_file=root / "http.token", store_dir=root / "store",
                           backup_dir=root / "backups", backup_key=root / "backup.key", ops_dir=root / "ops",
                           service_label=None)
    token = "factice-" + "A" * 40                                        # a dummy value of the right shape
    from memory_os_v4.ops.auth import write_secret_file
    write_secret_file(settings.token_file, token.encode())
    env = {"MEMORY_V4_DIR": str(settings.store_dir), "MEMORY_V4_TOKEN_FILE": str(settings.token_file),
           "MEMORY_V4_URL": settings.url, "MEMORY_V4_OPS_DIR": str(settings.ops_dir),
           "MEMORY_V4_RETRIEVAL_PROFILE": "lexical", "TOKENIZERS_PARALLELISM": "false"}
    argv = [str(scripts / "python.exe"), "-m", "memory_os_v4.server", "--transport", "http", "--host", "127.0.0.1",
            "--port", "41999", "--warm"]
    asked = []

    def plan(given, *, profile=None, python=None):
        asked.append(profile)
        return {"argv": argv, "env": {"PATH": "x", **env}, "server_env": dict(env), "profile": "lexical"}
    monkeypatch.setattr(serve, "plan", plan)
    scheduler = FakeScheduler()
    return SimpleNamespace(root=root, settings=settings, env=env, argv=argv, token=token, scheduler=scheduler, asked=asked,
                           machine=FakeMachine(scheduler), name=sw.task_name("local.memory-os-v4", SID),
                           definition=settings.ops_dir / sw.DEFINITION, scripts=scripts)


def created(place):
    report = sw.create(place.settings, profile="lexical", machine=place.machine)
    assert report["ok"] is True, report
    place.scheduler.calls.clear()
    return report


def files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def refusal(call, *args, **kwargs):
    with pytest.raises(sw.LogonTaskRefused) as caught:
        call(*args, **kwargs)
    return caught.value


# ------------------------------------------------------------------------------------------------ create
def test_the_preview_writes_nothing_and_the_creation_is_read_back_identical(place):
    before = files(place.root)
    preview, definition = sw.preview_create(place.settings, profile="lexical", machine=place.machine)
    assert preview["ok"] is True and preview["blockers"] == [] and place.asked == ["lexical"]
    assert files(place.root) == before and place.scheduler.calls == [] and place.scheduler.tasks == {}
    assert preview["qualification"] == "experimental, not qualified"
    report = sw.create(place.settings, profile="lexical", expect_plan=preview["plan_digest"], machine=place.machine)
    assert (report["ok"], report["task"]) == (True, {"name": place.name, "state": "owned"})
    assert place.scheduler.calls == [("register", place.name, sw.task_sddl(SID))]
    assert sw.parse_definition(place.definition.read_bytes()) == definition
    state = sw.inspect(place.settings, machine=place.machine)
    assert (state["definition"], state["task"], state["differences"], state["process"]) == ("ok", "owned", [], "stopped")
    assert place.definition.stat().st_mode & 0o777 == 0o600 or os.name == "nt"


def test_the_definition_names_this_user_without_elevation_password_or_secret(place):
    preview, definition = sw.preview_create(place.settings, profile="lexical", machine=place.machine)
    xml, found = preview["task"]["xml"], sw.fields(preview["task"]["xml"])
    assert (found["Principals/Principal/UserId"], found["Triggers/LogonTrigger/UserId"]) == (SID, SID)
    assert (found["Principals/Principal/LogonType"], found["Principals/Principal/RunLevel"]) == (
        "InteractiveToken", "LeastPrivilege")
    assert (found["Settings/ExecutionTimeLimit"], found["Settings/DisallowStartIfOnBatteries"],
            found["Settings/StopIfGoingOnBatteries"], found["Settings/MultipleInstancesPolicy"]) == (
        "PT0S", "false", "false", "IgnoreNew")
    assert (found["Settings/AllowStartOnDemand"], found["Settings/Priority"]) == ("true", "5")        # 5: normal
    assert found["Actions/Exec/Command"] == str(place.scripts / "pythonw.exe")
    data = sw.definition_bytes(definition)
    assert found["Actions/Exec/Arguments"] == subprocess.list2cmdline(
        ["-I", "-m", "memory_os_v4.ops.logon_run", str(place.definition), "--sha256", hashlib.sha256(data).hexdigest()])
    assert place.token not in xml and place.token.encode() not in data and "assword" not in xml
    assert "PATH" not in definition["env"]                                # nothing of this shell's environment


def test_the_rights_of_the_task_are_this_user_the_system_and_the_administrators():
    assert sw.task_sddl(SID) == f"D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{SID})"


def test_a_rendering_is_frozen_and_chosen_by_the_definition(place, monkeypatch):
    """N5: the text of rendering 1 never changes (another one is ADDED): a task created by 4.5.0 stays ours later."""
    definition = {"rendering": 1, "label": "l", "sid": SID, "supervisor": "C:\\v\\pythonw.exe", "ops_dir": "C:\\o"}
    monkeypatch.setattr(sw.os.path, "join", lambda *parts: "\\".join(parts))
    text = sw.render(definition, "0" * 64)
    monkeypatch.undo()
    assert hashlib.sha256(text.encode()).hexdigest() == RENDERING_1
    assert list(sw.RENDERINGS) == [1]


def test_a_later_rendering_does_not_make_an_existing_task_foreign(place, monkeypatch):
    created(place)
    monkeypatch.setitem(sw.RENDERINGS, 2, lambda definition, digest: sw._render_1(definition, digest).replace("PT0S", "PT9H"))
    assert sw.inspect(place.settings, machine=place.machine)["task"] == "owned"
    assert sw.remove(place.settings, machine=place.machine)["stage"] == "removed"
    created(place)                                                        # a new one uses the new rendering
    assert json.loads(place.definition.read_bytes())["rendering"] == 2
    assert "PT9H" in place.scheduler.tasks[place.name]["xml"]
    monkeypatch.delitem(sw.RENDERINGS, 2)                                 # an older version does not know it
    assert sw.inspect(place.settings, machine=place.machine)["definition"] == "unreadable"


def test_a_path_too_long_for_one_of_our_files_is_refused(place):
    from dataclasses import replace
    for extra, fits in ((0, False), (47, False), (48, True)):
        length = sw.MAX_COMMAND - extra - len(str(place.root)) - 1
        settings = replace(place.settings, ops_dir=place.root / ("x" * length))
        if fits:
            assert sw.preview_create(settings, machine=place.machine)[0]["ok"] is True
        else:
            assert refusal(sw.preview_create, settings, machine=place.machine).code == "logon_task_path_unsupported"


def test_every_program_of_the_task_is_checked(place, monkeypatch):
    base = place.root / "base.exe"
    base.write_bytes(b"")
    monkeypatch.setattr(sw.sys, "_base_executable", str(base), raising=False)
    sw.preview_create(place.settings, machine=place.machine)
    assert place.machine.asked == [str(place.scripts / "pythonw.exe"), str(place.scripts / "python.exe"), str(base),
                                   sw.__file__]
    assert place.machine.closed == [str(place.root / "venv"), str(SRC.parent)]


def test_a_token_that_would_reach_the_definition_is_refused(place, monkeypatch):
    place.env["MEMORY_V4_LOG_FILE"] = "/tmp/" + place.token
    real = serve.plan
    monkeypatch.setattr(serve, "plan", lambda *a, **k: {**real(*a, **k), "server_env": dict(place.env)})
    exc = refusal(sw.create, place.settings, machine=place.machine)
    assert exc.code == "logon_task_secret_in_definition" and place.token not in str(exc)
    assert not place.definition.exists() and place.scheduler.calls == []


def test_a_taken_name_is_refused_and_the_other_task_is_untouched(place):
    foreign = task_of("<x/>", owner=OTHER)
    place.scheduler.tasks[place.name] = foreign
    report = sw.create(place.settings, machine=place.machine)
    assert report["ok"] is False and [b["code"] for b in report["blockers"]] == ["logon_task_name_taken"]
    # taken between the preview and the registration: TASK_CREATE refuses, the definition is withdrawn
    place.scheduler.tasks.clear()
    real = place.scheduler.register
    place.scheduler.register = lambda *a: (place.scheduler.tasks.update({place.name: foreign}), real(*a))[1]
    assert refusal(sw.create, place.settings, machine=place.machine).code == "logon_task_name_taken"
    assert place.scheduler.tasks == {place.name: foreign} and not place.definition.exists()
    for action in (sw.start, sw.remove):
        assert refusal(action, place.settings, machine=place.machine).code == "logon_task_foreign"
    assert place.scheduler.tasks == {place.name: foreign}
    assert not [c for c in place.scheduler.calls if c[0] in ("run", "delete")]


def test_access_denied_is_said_and_nothing_stays(place):
    place.scheduler.fail["register"] = 0x80070005
    exc = refusal(sw.create, place.settings, machine=place.machine)
    assert exc.code == "logon_task_access_denied" and exc.facts["hresult"] == "0x80070005"
    assert not place.definition.exists() and place.scheduler.tasks == {}
    assert Path(exc.facts["retired"] + ".json").is_file()
    place.scheduler.fail = {"read": 0x80070005}                            # unreadable is never "absent"
    report = sw.create(place.settings, machine=place.machine)
    assert [b["code"] for b in report["blockers"]] == ["logon_task_unreadable"]
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_unreadable"


def test_a_readback_that_differs_withdraws_the_definition_and_leaves_the_task(place, monkeypatch):
    place.scheduler.form = lambda xml: xml.replace("LeastPrivilege", "HighestAvailable")
    exc = refusal(sw.create, place.settings, machine=place.machine)
    assert exc.code == "logon_task_readback_differs" and exc.facts["differences"] == ["Principals/Principal/RunLevel"]
    assert place.name in place.scheduler.tasks and not place.definition.exists()         # withdrawn; the task, untouched
    assert [c[0] for c in place.scheduler.calls] == ["register"] and "schtasks /Delete" in str(exc)
    # Withdrawing our definition does not neutralise a task that holds another command: it is said to stay active.
    assert (exc.facts["left_in_scheduler"], exc.facts["left_active"]) == (place.name, True)
    assert "stays active" in str(exc) and not any(claim in str(exc) for claim in ("cannot start", "harmless"))
    monkeypatch.setattr(sw, "Machine", lambda: place.machine)
    assert "still runs at each logon" in doctor._logon_task(place.settings, False).detail
    state = sw.inspect(place.settings, machine=place.machine)             # N4: the task left behind stays visible
    assert (state["left_behind"], state["task"]) == (True, "foreign") and sw.opted_in(place.settings.ops_dir)
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_foreign"
    place.scheduler.tasks.clear()                                         # removed by hand
    assert sw.remove(place.settings, machine=place.machine)["stage"] == "nothing-to-remove"
    assert not sw.opted_in(place.settings.ops_dir)


def test_a_disabled_task_left_behind_is_said_disabled(place):
    place.scheduler.form = lambda xml: xml
    real = place.scheduler.register

    def register(name, xml, sddl):
        warning = real(name, xml, sddl)
        place.scheduler.tasks[name]["enabled"] = False
        return warning
    place.scheduler.register = register
    exc = refusal(sw.create, place.settings, machine=place.machine)
    assert exc.code == "logon_task_readback_differs" and exc.facts["left_active"] is False
    assert "disabled" in str(exc) and place.scheduler.tasks[place.name]["enabled"] is False


def test_a_trigger_the_service_refuses_removes_the_new_task(place):
    place.scheduler.warning = 0x4131B                                     # SCHED_S_SOME_TRIGGERS_FAILED
    assert refusal(sw.create, place.settings, machine=place.machine).code == "logon_task_trigger_refused"
    assert place.scheduler.tasks == {} and not place.definition.exists()


def test_every_unsafe_place_or_changed_plan_blocks_before_any_write(place):
    before = files(place.root)
    assert refusal(sw.create, place.settings, expect_plan="0" * 64, machine=place.machine).code == "plan_changed"
    place.machine.unsafe["program"] = "a folder on its path can be changed by another account"
    (place.scripts / "pythonw.exe").unlink()
    codes = [b["code"] for b in sw.create(place.settings, machine=place.machine)["blockers"]]
    assert codes == ["logon_task_interpreter_missing", "logon_task_program_unsafe"]
    del before["venv/Scripts/pythonw.exe"]
    assert files(place.root) == before and place.scheduler.calls == []


def test_the_state_folder_has_its_own_rule_and_what_it_holds_the_strict_one(place):
    """Romain, 2026-12-22: only ``ops_dir`` itself may be readable by others; ``logs`` and ``logon-task.removed`` may not."""
    ops = place.settings.ops_dir
    for name in ("logs", sw.REMOVED):
        (ops / name).mkdir(parents=True)
    before = files(place.root)
    strict = "not a private directory of this user only"
    place.machine.unsafe[str(ops)] = strict                               # asked for the folder itself, it would refuse
    assert sw.preview_create(place.settings, machine=place.machine)[0]["blockers"] == []
    for key, said in (("container", "C:\\x: another account may write to it"), (str(ops / "logs"), strict),
                      (str(ops / sw.REMOVED), strict)):
        place.machine.unsafe[key] = said
        report = sw.create(place.settings, machine=place.machine)
        assert [b["code"] for b in report["blockers"]] == ["private_directory_unsafe"]
        assert said in report["blockers"][0]["message"]
        del place.machine.unsafe[key]
    assert files(place.root) == before and place.scheduler.calls == []


def test_a_state_folder_found_unsafe_after_the_preview_stops_the_creation(place, monkeypatch):
    real = _winfs.makedirs_private

    def makedirs_private(path, **kwargs):
        real(path, **kwargs)
        place.machine.unsafe["container"] = "C:\\x: another account may write to it"
    monkeypatch.setattr(_winfs, "makedirs_private", makedirs_private)
    exc = refusal(sw.create, place.settings, machine=place.machine)
    assert exc.code == "private_directory_unsafe" and "nothing written" in str(exc)
    assert not place.definition.exists() and not (place.settings.ops_dir / "logs").exists() and place.scheduler.calls == []


def test_a_removal_never_puts_the_definition_in_a_folder_others_may_read(place):
    created(place)
    folder = place.settings.ops_dir / sw.REMOVED
    folder.mkdir()
    place.machine.unsafe[str(folder)] = "not a private directory of this user only"
    before = files(place.root)
    exc = refusal(sw.remove, place.settings, machine=place.machine)
    assert exc.code == "private_directory_unsafe" and "nothing removed" in str(exc)
    assert files(place.root) == before and place.scheduler.calls == [] and place.name in place.scheduler.tasks
    folder.rename(folder.with_name("aside"))                              # what the message says to do
    assert sw.remove(place.settings, machine=place.machine)["stage"] == "removed" and folder.is_dir()


def test_the_journal_creates_every_missing_folder_through_the_private_call(tmp_path, monkeypatch):
    """A new Windows installation has a private operations directory from its first file; an existing one is left alone."""
    from memory_os_v4.ops import quickstart
    asked, real = [], _winfs.makedirs_private
    monkeypatch.setattr(_winfs, "makedirs_private", lambda path, **kwargs: (asked.append(path), real(path, **kwargs))[1])
    root = tmp_path.resolve() / "home" / quickstart.JOURNAL_SUBDIR
    journal = quickstart.new_journal(root)
    assert asked == [root] and journal.parent == root and quickstart._private(journal, 0o700, directory=True)


@pytest.mark.parametrize("bad", ["100%PATH%", "a$(Arg0)b", 'a"b', "a\nb"])
def test_a_path_the_task_engine_would_interpret_is_refused(place, bad):
    from dataclasses import replace
    settings = replace(place.settings, ops_dir=place.root / bad)
    assert refusal(sw.preview_create, settings, machine=place.machine).code == "logon_task_path_unsupported"


def test_a_label_that_could_leave_the_root_folder_is_refused():
    for label in ("a\\b", "..", "a/b", "", "a b", "é"):
        assert refusal(sw.task_name, label, SID).code == "logon_task_label_invalid"
    assert sw.task_name("x", SID) != sw.task_name("x", OTHER)


# ------------------------------------------------------------------------------------------------ the comparison
CHANGES = {
    "another command": ("pythonw.exe</Command>", "evil.exe</Command>", "Actions/Exec/Command"),
    "another argument": ("--sha256", "--other", "Actions/Exec/Arguments"),
    "elevated": ("<RunLevel>LeastPrivilege", "<RunLevel>HighestAvailable", "Principals/Principal/RunLevel"),
    "stored password": ("<LogonType>InteractiveToken", "<LogonType>Password", "Principals/Principal/LogonType"),
    "another user": (f"<Enabled>true</Enabled>\n      <UserId>{SID}", f"<Enabled>true</Enabled>\n      <UserId>{OTHER}",
                     "Triggers/LogonTrigger/UserId"),
    "disabled": ("<Enabled>true</Enabled>\n    <Hidden>", "<Enabled>false</Enabled>\n    <Hidden>", "Settings/Enabled"),
    "time limit": ("PT0S", "PT72H", "Settings/ExecutionTimeLimit"),
    "time limit dropped": ("    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n", "", "Settings/ExecutionTimeLimit"),
    "second action": ("  </Actions>", "<Exec><Command>x</Command></Exec></Actions>", "Actions/Exec[2]/Command"),
    "second trigger": ("  </Triggers>", "<BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>",
                       "Triggers/BootTrigger/Enabled"),
    "a delay": ("    </LogonTrigger>", "<Delay>PT1M</Delay></LogonTrigger>", "Triggers/LogonTrigger/Delay"),
    "another setting": ("    <Priority>", "<DeleteExpiredTaskAfter>PT0S</DeleteExpiredTaskAfter><Priority>",
                        "Settings/DeleteExpiredTaskAfter"),
    "a comment element": ("<Exec>", "<Exec xmlns:x='u'><x:y/>", "document"),
    "a DTD": ("<Task ", "<!DOCTYPE Task><Task ", "document"),
}


@pytest.mark.parametrize("case", sorted(CHANGES))
def test_one_changed_field_is_modified_and_never_touched(place, case):
    old, new, field = CHANGES[case]
    place.scheduler.form = lambda xml: xml
    created(place)
    task = place.scheduler.tasks[place.name]
    assert task["xml"].count(old) == 1, case
    task["xml"] = task["xml"].replace(old, new)
    state = sw.inspect(place.settings, machine=place.machine)
    assert (state["task"], state["differences"]) == ("modified", [field])
    before = files(place.root)
    for action in (sw.start, sw.remove):
        assert refusal(action, place.settings, machine=place.machine).code == "logon_task_modified"
    assert place.scheduler.calls == [] and files(place.root) == before


def test_the_owner_the_rights_and_the_activation_are_part_of_the_comparison(place):
    created(place)
    good = place.scheduler.tasks[place.name]
    ours = good["aces"]
    for change, field in (({"owner": OTHER}, "owner"), ({"aces": [*ours, (0, 0, 0x120089, "S-1-1-0")]}, "rights"),
                          ({"aces": [*ours, (0, 0, ALL, OTHER)]}, "rights"), ({"enabled": False}, "enabled"),
                          ({"aces": [*ours, (17, 0, None, None)]}, "rights")):
        place.scheduler.tasks[place.name] = {**good, **change}
        state = sw.inspect(place.settings, machine=place.machine)
        assert (state["task"], state["differences"]) == ("modified", [field]), change
    null = sw.differences(sw.render(sw.parse_definition(place.definition.read_bytes()), "x"),
                          {**good, "aces": None}, sid=SID, account=ACCOUNT, name=place.name)
    assert "rights" in null


def test_a_definition_changed_or_moved_is_never_ours(place):
    created(place)
    data = place.definition.read_bytes()
    document = json.loads(data)
    for change in ({"argv": ["evil.exe", *document["argv"][1:]]}, {"port": 1}, {"label": "other"}):
        place.definition.write_bytes(sw.definition_bytes({**document, **change}))
        state = sw.inspect(place.settings, machine=place.machine)
        assert state["task"] in ("modified", "foreign") and not (state["task"] == "owned"), change
    for bad in (b"", b"{}", data[:-20], data.replace(b'"argv"', b'"argw"'),
                sw.definition_bytes({**document, "env": {**document["env"], "PATH": "x"}})):
        place.definition.write_bytes(bad)
        state = sw.inspect(place.settings, machine=place.machine)
        assert (state["definition"], state["task"]) == ("unreadable", "foreign"), bad[:40]
    if os.name != "nt":
        place.definition.write_bytes(data)
        place.definition.chmod(0o644)                                     # readable by others: not our private file
        assert sw.inspect(place.settings, machine=place.machine)["definition"] == "unreadable"


# ------------------------------------------------------------------------------------------------ start, stop, remove
class Handle:
    """A process held by its handle."""

    def __init__(self, pid, created, *, parent=1, code=None):
        self.pid, self.created, self.parent, self.code, self.closed = pid, created, parent, code, 0

    def exit_code(self):
        return self.code

    def close(self):
        self.closed += 1


class Running(Handle):
    """A supervisor simulated by its two files (the held lock, the record), its server and the answer on the port."""

    def __init__(self, place, pid=700, server_pid=800, code=0, created=None, lag=0.0):
        machine = place.machine
        super().__init__(pid, machine.filetime() if created is None else created)
        self.place, self.ops, self.final, self.ends, self.lag = place, place.settings.ops_dir, code, True, lag
        self.lock = logon_run.take_lock(self.ops / sw.LOCK)
        logon_run.write_record(self.ops / sw.RUN_RECORD, {"pid": pid, "created": self.created, "server_pid": server_pid,
                                                          "event": "Global\\memory-os-ai.stop.x"})
        machine.handles[pid] = self
        machine.handles[server_pid] = Handle(server_pid, self.created, parent=pid)
        machine.handles[server_pid + 1] = Handle(server_pid + 1, self.created, parent=server_pid)     # its interpreter
        machine.answer_pid, machine.lease_state, machine.port_state = server_pid + 1, "held", "listening"
        place.scheduler.instance = float("inf")

    def wait(self, timeout):
        assert 0 < timeout <= sw.STEP
        self.place.machine.now += timeout
        if self.ends and self.place.machine.signals:
            self.quit()
        return self.lock is None

    def quit(self):
        machine = self.place.machine
        if self.lock is not None:
            logon_run.write_record(self.ops / sw.LAST_RUN, {"pid": self.pid, "created": self.created, "code": self.final,
                                                            "server_code": 3 if self.final else 0, "sent": 1})
            os.close(self.lock)
            self.lock, self.code = None, self.final
            for pid in [pid for pid in machine.handles if pid != self.pid]:
                machine.handles[pid].code = 0
            machine.answer_pid, machine.lease_state, machine.port_state = None, "free", "free"
            self.place.scheduler.instance = machine.now + self.lag       # the service follows the launcher, later


def later(place, seconds, action):
    """Do ``action`` once, when the simulated time has advanced by ``seconds``."""
    at, done = place.machine.now + seconds, []

    def look():
        if place.machine.now >= at and not done:
            done.append(True)
            action()
    place.machine.on_sleep = look


def test_start_proves_a_new_supervisor_and_its_own_server(place):
    created(place)
    machine, box = place.machine, {}
    place.scheduler.on_run = lambda: later(place, 2, lambda: box.update(it=Running(place)))
    report = sw.start(place.settings, machine=machine)
    assert report["ok"] is True and place.scheduler.calls == [("run", place.name)]
    assert report["supervisor"] == {"pid": 700, "created": box["it"].created}
    assert report["server"] == {"pid": 801, "created": box["it"].created} and box["it"].created >= report["requested_at"]
    assert refusal(sw.start, place.settings, machine=machine).code == "logon_task_running"
    assert all(handle.closed for handle in (box["it"], machine.handles[801]))
    box["it"].quit()


@pytest.mark.parametrize("what", ["an older supervisor", "a dead supervisor", "a foreign server", "an older server",
                                  "a dead server", "another supervisor under the recorded number"])
def test_start_never_accepts_a_process_that_is_not_the_new_one(place, what):
    created(place)
    machine = place.machine
    machine.now = 50.0

    def appear():
        it = Running(place, created=10 if what == "an older supervisor" else None)
        server = machine.handles[801]
        if what == "a dead supervisor":
            it.code = 1
        elif what == "another supervisor under the recorded number":
            machine.handles[700] = Handle(700, it.created + 1)
        elif what == "a foreign server":
            server.parent = 2
        elif what == "an older server":
            server.created = 10
        elif what == "a dead server":
            server.code = 1
        place.it = it
    place.scheduler.on_run = lambda: later(place, 1, appear)
    exc = refusal(sw.start, place.settings, machine=machine)
    assert exc.code == ("logon_task_not_started" if "supervisor" in what else "logon_task_not_ready")
    place.it.quit()


def test_a_supervisor_that_appears_then_ends_is_not_a_start(place):
    created(place)
    machine = place.machine

    def appear():
        it = Running(place, code=3)
        machine.answer_pid = None                                         # it loads, then fails
        later(place, 2, it.quit)
    place.scheduler.on_run = lambda: later(place, 1, appear)
    exc = refusal(sw.start, place.settings, machine=machine)
    assert exc.code == "logon_task_not_started" and machine.now <= sw.LAUNCH_BOUND + 2 * sw.STEP


def test_start_is_refused_when_busy_or_gone_and_reports_a_task_that_does_not_run(place):
    created(place)
    for attribute, values in (("port_state", ("unknown", "listening")), ("lease_state", ("held", "unknown"))):
        for value in values:                                              # an unread port or lease is never free
            setattr(place.machine, attribute, value)
            assert refusal(sw.start, place.settings, machine=place.machine).code == "logon_task_port_or_store_busy"
        setattr(place.machine, attribute, "free")
    assert place.scheduler.calls == []
    exc = refusal(sw.start, place.settings, machine=place.machine)        # accepted by the service, nothing starts
    assert exc.code == "logon_task_not_started" and exc.facts["last_result"] == "0x00041303"
    assert (exc.facts["hresult"], exc.facts["task_state"]) == ("0x00000000", "ready")
    assert sw.LAUNCH_BOUND <= place.machine.now <= sw.LAUNCH_BOUND + 2 * sw.STEP
    place.scheduler.answer = 1                                            # S_FALSE: "Return S_FALSE upon failure"
    now = place.machine.now
    exc = refusal(sw.start, place.settings, machine=place.machine)
    assert (exc.code, exc.facts["hresult"], place.machine.now) == ("logon_task_not_started", "0x00000001", now)
    place.scheduler.answer, now = 0x41325, place.machine.now              # queued, then nothing: the bound decides
    exc = refusal(sw.start, place.settings, machine=place.machine)
    assert exc.facts["hresult"] == "0x00041325" and place.machine.now >= now + sw.LAUNCH_BOUND
    place.scheduler.fail["run"] = 0x80041320
    exc = refusal(sw.start, place.settings, machine=place.machine)
    assert exc.facts["hresult"] == "0x80041320" and "user_not_logged_on" in str(exc)
    (place.scripts / "pythonw.exe").unlink()
    assert refusal(sw.start, place.settings, machine=place.machine).code == "logon_task_interpreter_missing"


def test_a_queued_start_is_waited_for(place):
    """SCHED_S_TASK_QUEUED is a success: the supervisor that comes later is the proof."""
    created(place)
    box, place.scheduler.answer = {}, 0x41325
    place.scheduler.on_run = lambda: later(place, 1, lambda: box.update(it=Running(place)))
    assert sw.start(place.settings, machine=place.machine)["ok"] is True
    box["it"].quit()


def test_start_refuses_an_unreadable_lock(place, monkeypatch):
    created(place)
    monkeypatch.setattr(sw, "lock_state", lambda path: "unknown")
    assert refusal(sw.start, place.settings, machine=place.machine).code == "logon_task_process_unknown"
    assert refusal(sw.stop, place.settings, machine=place.machine).code == "logon_task_process_unknown"
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_running"
    assert place.scheduler.calls == [] and place.machine.signals == []


def test_start_waits_until_the_service_has_no_instance_left(place):
    """B1: with an instance still there, ``Run`` answers S_OK and starts nothing."""
    created(place)
    box = {}
    place.scheduler.on_run = lambda: box.update(it=Running(place))
    place.scheduler.instance = 4.0
    report = sw.start(place.settings, machine=place.machine)
    assert report["ok"] is True and box["it"].created >= 1000 + 400       # asked once the instance was gone
    box["it"].quit()
    place.scheduler.instance, place.scheduler.calls[:] = float("inf"), []
    now = place.machine.now
    exc = refusal(sw.start, place.settings, machine=place.machine)
    assert (exc.code, exc.facts["task_state"]) == ("logon_task_still_running", "running") and place.scheduler.calls == []
    assert 15 <= place.machine.now - now <= 15 + sw.STEP                  # the bound itself, written out
    for state in ("queued", "unknown"):
        place.scheduler.instance, place.scheduler.tasks[place.name]["state"] = None, state
        assert refusal(sw.start, place.settings, machine=place.machine).code == "logon_task_still_running"


@pytest.mark.parametrize("change", ["its command", "its rights", "its owner", "its definition", "its removal",
                                    "its definition and the task rendered from it"])
def test_a_task_replaced_while_the_service_is_waited_for_is_never_run(place, change):
    """Codex 450 Lot 7, r1: ``wait_idle`` may last 15 s; the task is attested again after it, right before ``Run``."""
    created(place)
    box, scheduler = {}, place.scheduler
    scheduler.on_run = lambda: box.update(it=Running(place))
    scheduler.instance = 4.0

    def replace():
        task = scheduler.tasks[place.name]
        if change == "its command":
            task["xml"] = task["xml"].replace("<Command>", "<Command>C:\\Users\\Public\\x\\", 1)
        elif change == "its rights":
            task["aces"] = [*task["aces"], (0, 0, ALL, "S-1-1-0")]
        elif change == "its owner":
            task["owner"] = OTHER
        elif change.startswith("its definition"):
            document = json.loads(place.definition.read_bytes())
            data = sw.definition_bytes({**document, "port": 41998})
            place.definition.write_bytes(data)
            if change != "its definition":                                # consistent: the task alone would be "owned"
                xml = sw.render(sw.parse_definition(data), hashlib.sha256(data).hexdigest())
                scheduler.tasks[place.name] = task_of(scheduler.form(xml))
        else:
            del scheduler.tasks[place.name]
    later(place, 2, replace)
    exc = refusal(sw.start, place.settings, machine=place.machine)
    assert exc.code == "logon_task_changed" and "nothing was started" in str(exc)
    assert scheduler.calls == [] and "it" not in box                     # ``Run`` never asked
    assert place.machine.now >= 2.0                                       # refused after the change, during the wait


@pytest.mark.parametrize("lag", [0.0, 1.0, 6.0])
def test_restart_starts_another_process_whatever_the_delay_of_the_service(place, lag):
    created(place)
    first, box = Running(place, lag=lag), {}
    place.scheduler.on_run = lambda: later(place, 1, lambda: box.update(it=Running(place, pid=710, server_pid=810)))
    report = sw.restart(place.settings, machine=place.machine)
    assert (report["stage"], report["stopped"]["stopped"]["pid"], report["supervisor"]["pid"]) == ("restarted", 700, 710)
    assert report["supervisor"]["created"] > first.created and report["stopped"]["clean"] is True
    assert report["stopped"]["task_idle_after"] >= lag - sw.STEP
    box["it"].quit()


def test_stop_asks_once_and_confirms_by_observations(place):
    created(place)
    running = Running(place, lag=3.0)
    report = sw.stop(place.settings, machine=place.machine)
    assert (report["stage"], report["clean"], report["exit_code"], report["server_exit_code"]) == ("stopped", True, 0, 0)
    assert (report["task_state"], report["stop_sent"]) == ("ready", 1) and report["task_idle_after"] >= 3
    assert place.machine.signals == ["Global\\memory-os-ai.stop.x"] and running.closed == 1
    assert place.scheduler.calls == []                                    # never the "End" of the Task Scheduler
    assert sw.stop(place.settings, machine=place.machine)["stage"] == "not-running"


def test_stop_is_not_done_while_the_service_still_has_an_instance_or_cannot_be_read(place):
    created(place)
    Running(place, lag=float("inf"))
    exc = refusal(sw.stop, place.settings, machine=place.machine)
    assert exc.code == "logon_task_stop_unconfirmed" and (exc.facts["task_state"], exc.facts["exit_code"]) == ("running", 0)
    assert refusal(sw.stop, place.settings, machine=place.machine).code == "logon_task_stop_unconfirmed"     # stopped, yet
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_stop_unconfirmed"
    place.scheduler.fail["read"] = 0x80041322
    exc = refusal(sw.stop, place.settings, machine=place.machine)
    assert (exc.code, exc.facts["hresult"]) == ("logon_task_stop_unconfirmed", "0x80041322")
    assert place.scheduler.calls == []


def test_a_server_that_ended_with_three_is_reported_as_such(place):
    created(place)
    Running(place, code=logon_run.EXIT_ABRUPT)
    report = sw.stop(place.settings, machine=place.machine)
    assert (report["clean"], report["exit_code"], report["server_exit_code"]) == (False, 4, 3)


@pytest.mark.parametrize("attribute, value", [("port_state", "listening"), ("port_state", "unknown"),
                                              ("lease_state", "held"), ("lease_state", "unknown")])
def test_a_stop_needs_a_free_port_and_a_free_store(place, attribute, value):
    created(place)
    running = Running(place)
    quit_really = running.quit

    def quit_but():
        quit_really()
        setattr(place.machine, attribute, value)
    running.quit = quit_but
    exc = refusal(sw.stop, place.settings, machine=place.machine)
    assert exc.code == "logon_task_stop_unconfirmed" and exc.facts["exit_code"] == 0


def test_a_stop_that_is_not_confirmed_is_said_and_nothing_is_forced(place):
    created(place)
    running = Running(place)
    running.ends = False
    exc = refusal(sw.stop, place.settings, machine=place.machine)
    assert exc.code == "logon_task_stop_unconfirmed" and len(place.machine.signals) == 1
    assert exc.facts["supervisor"] == "held" and sw.STOP_BOUND <= place.machine.now <= sw.STOP_BOUND + sw.STEP
    running.created += 1                                                  # the recorded PID now names another process
    assert refusal(sw.stop, place.settings, machine=place.machine).code == "logon_task_process_unknown"
    assert len(place.machine.signals) == 1
    running.quit()


def test_remove_reads_the_task_again_right_before_it_deletes_it(place):
    created(place)
    real, seen = place.scheduler.read, []

    def read(name):
        seen.append(name)
        if len(seen) == 3:                                                # first look, idle, then the last look
            place.scheduler.tasks[name] = {**place.scheduler.tasks[name], "enabled": False}
        return real(name)
    place.scheduler.read = read
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_changed"
    assert place.scheduler.calls == [] and place.definition.exists()


def test_remove_needs_a_stopped_server_then_retires_the_definition_and_keeps_the_data(place):
    created(place)
    place.settings.store_dir.mkdir()
    (place.settings.store_dir / "store.sqlite3").write_bytes(b"data")
    running = Running(place)
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_running"
    running.quit()
    place.scheduler.fail["delete"] = 0x80070005
    assert refusal(sw.remove, place.settings, machine=place.machine).code == "logon_task_not_removed"
    assert place.definition.exists()
    place.scheduler.fail.clear()
    data = place.definition.read_bytes()
    report = sw.remove(place.settings, machine=place.machine)
    assert report["stage"] == "removed" and place.scheduler.tasks == {} and not place.definition.exists()
    assert Path(report["retired"] + ".json").read_bytes() == data and Path(report["retired"] + ".xml").is_file()
    assert (place.settings.store_dir / "store.sqlite3").read_bytes() == b"data" and place.settings.token_file.exists()
    assert sw.remove(place.settings, machine=place.machine)["stage"] == "nothing-to-remove"
    assert sw.create(place.settings, machine=place.machine)["ok"] is True                  # it can be created again


# ------------------------------------------------------------------------------------------------ the programs it starts
INSTALLER, SYSTEM, ADMINS, USERS = ("S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464", "S-1-5-18",
                                    "S-1-5-32-544", "S-1-5-32-545")
AUTHENTICATED, EVERYONE, READ, MODIFY = "S-1-5-11", "S-1-1-0", 0x1200A9, 0x1301BF
ROOT_ACES = [(0, 0, ALL, SYSTEM), (0, 0, ALL, ADMINS), (0, 0, READ, USERS), (0, 0, 0x4, AUTHENTICATED),
             (0, 0xB, 0xE0010000, AUTHENTICATED)]                         # C:\\ as Windows creates it: create a folder, only
SYSTEM_ACES = [(0, 0, ALL, INSTALLER), (0, 0, ALL, SYSTEM), (0, 0, ALL, ADMINS), (0, 0, READ, USERS),
               (0, 0xB, 0x10000000, "S-1-3-0")]
MINE = [(0, 0, ALL, SYSTEM), (0, 0, ALL, ADMINS), (0, 0, ALL, SID)]


def disk(**changes):
    """Two usual installations and a ``uv`` one; ``changes`` maps a path to its altered facts."""
    tree = {"C:\\": ("directory", INSTALLER, ROOT_ACES)}
    for path, kind in (("C:\\Program Files", "directory"), ("C:\\Program Files\\Python311", "directory"),
                       ("C:\\Program Files\\Python311\\python.exe", "file")):
        tree[path] = (kind, INSTALLER if kind == "directory" else ADMINS, SYSTEM_ACES)
    tree["C:\\Users"] = ("directory", SYSTEM, SYSTEM_ACES)
    for path in (HOME, UV, UV + "\\cpython-3.11.18", UV + "\\cpython-3.11.18\\python.exe", UV + "\\cpython-3.11",
                 UV + "\\cpython-3.11\\python.exe"):
        kind = "file" if path.endswith(".exe") else "link" if path.endswith("3.11") else "directory"
        tree[path] = (kind, SID, MINE)
    tree.update(changes.pop("tree", {}))
    return tree


HOME, UV = "C:\\Users\\Zoé Dupont", "C:\\Users\\Zoé Dupont\\uv"


def judge(path, tree, closed=()):
    def facts(item):
        if item not in tree:
            raise FileNotFoundError(item)
        if isinstance(tree[item], OSError):
            raise tree[item]
        return dict(zip(("kind", "owner", "aces"), tree[item]))
    return sw.program_problem(path, mine={SID}, closed=closed, facts=facts,
                              resolve=lambda p: (p + "\\").replace("cpython-3.11\\", "cpython-3.11.18\\")[:-1])


def test_the_usual_places_of_a_python_are_accepted():
    """B3: Program Files (owned by the system, read-only for others), a profile, and the junction ``uv`` makes."""
    for path in ("C:\\Program Files\\Python311\\python.exe", UV + "\\cpython-3.11.18\\python.exe",
                 UV + "\\cpython-3.11\\python.exe"):
        assert judge(path, disk()) is None, path


@pytest.mark.parametrize("path, item, change, said", [
    ("C:\\Program Files\\Python311\\python.exe", "C:\\Program Files\\Python311", ("directory", INSTALLER, [
        *SYSTEM_ACES, (0, 0, 0x2, USERS)]), "another account may change it"),                       # a DLL can be planted
    ("C:\\Program Files\\Python311\\python.exe", "C:\\Program Files\\Python311\\python.exe", ("file", ADMINS, [
        *SYSTEM_ACES, (0, 0, MODIFY, EVERYONE)]), "another account may change it"),
    ("C:\\Program Files\\Python311\\python.exe", "C:\\Program Files", ("directory", INSTALLER, [
        *SYSTEM_ACES, (0, 0, 0x40, AUTHENTICATED)]), "another account may change it"),              # delete a child
    ("C:\\Program Files\\Python311\\python.exe", "C:\\", ("directory", OTHER, ROOT_ACES), "belongs to another account"),
    ("C:\\Program Files\\Python311\\python.exe", "C:\\Program Files\\Python311", ("directory", INSTALLER, None),
     "another account may change it"),                                                              # no DACL: everyone
    ("C:\\Program Files\\Python311\\python.exe", "C:\\Program Files\\Python311", PermissionError("x"), "cannot be read"),
    (UV + "\\cpython-3.11\\python.exe", UV + "\\cpython-3.11", ("link", SID, [*MINE, (0, 0, 0x100, OTHER)]),
     "another account may change it"),                                                              # the junction itself
    (UV + "\\cpython-3.11\\python.exe", UV + "\\cpython-3.11", ("link", OTHER, MINE), "belongs to another account"),
    (UV + "\\cpython-3.11\\python.exe", UV + "\\cpython-3.11.18", ("directory", SID, [*MINE, (0, 0, 0x2, OTHER)]),
     "another account may change it"),                                                              # where it leads
    (UV + "\\cpython-3.11\\python.exe", UV + "\\cpython-3.11.18", ("link", SID, MINE), "not a plain file or folder"),
    (UV + "\\cpython-3.11.18\\python.exe", UV + "\\cpython-3.11.18\\python.exe", ("directory", SID, MINE),
     "not a plain file or folder"),
])
def test_a_place_another_account_may_change_is_refused_with_its_own_reason(path, item, change, said):
    problem = judge(path, disk(tree={item: change}))
    assert problem and problem.startswith(item + ": ") and said in problem, problem
    assert ("may change" in problem) is (said == "another account may change it")          # never a false motive


STATE = HOME + "\\.local\\state\\memory-os"


def contained(path=STATE, **changes):
    """``container_problem`` on a usual profile whose folders inherit its rights, as an installation of 4.4.1 left them."""
    tree = disk(tree={**{STATE.rsplit("\\", up)[0]: ("directory", SID, MINE) for up in range(3)}, **changes.pop("tree", {})})

    def facts(item):
        if item not in tree:
            raise FileNotFoundError(item)
        if isinstance(tree[item], OSError):
            raise tree[item]
        return dict(zip(("kind", "owner", "aces"), tree[item]))
    return sw.container_problem(path, sid=SID, mine={SID, *changes.pop("mine", ())}, facts=facts)


@pytest.mark.parametrize("owner, aces", [
    (SID, [(0, 0, ALL, SID)]), (SID, MINE), (SYSTEM, MINE), (ADMINS, MINE),
    (SID, [*MINE, (0, 3, READ, USERS), (0, 0, READ, EVERYONE), (0, 0xB, 0x80000000, OTHER)]),       # others may read
    (SID, [*MINE, (0, 0xB, 0x10000000, "S-1-3-0"), (0, 0, ALL, "S-1-3-4")]),                       # creator, owner
    (SID, [*MINE, (1, 0, ALL, OTHER)]), (SID, [])])                                                # a denial gives nothing
def test_a_state_folder_others_may_only_read_is_accepted(owner, aces):
    assert contained(tree={STATE: ("directory", owner, aces)}) is None


WRITES = {"add a file": 0x2, "add a folder": 0x4, "extended attributes": 0x10, "delete a child": 0x40, "attributes": 0x100,
          "delete": 0x10000, "change the rights": 0x40000, "take the ownership": 0x80000, "maximum": 0x2000000,
          "generic all": 0x10000000, "generic write": 0x40000000, "modify": MODIFY}


@pytest.mark.parametrize("flags", [0, 0x3, 0xB], ids=["here", "inherited", "inherit-only"])
@pytest.mark.parametrize("right", sorted(WRITES))
def test_a_state_folder_another_account_may_change_is_refused(right, flags):
    for who in (OTHER, USERS, EVERYONE, AUTHENTICATED, INSTALLER, "S-1-3-1"):
        problem = contained(tree={STATE: ("directory", SID, [*MINE, (0, flags, WRITES[right], who)])})
        assert problem and problem.startswith(f"{STATE}: another account may write to it") and who in problem, problem


@pytest.mark.parametrize("item, change, said", [
    (STATE, ("link", SID, MINE), "a link, a junction or not a folder"),
    (STATE, ("file", SID, MINE), "a link, a junction or not a folder"),
    (STATE, ("directory", OTHER, MINE), "belongs to another account"),
    (STATE, ("directory", INSTALLER, MINE), "belongs to another account"),                         # three owners, no fourth
    (STATE, ("directory", SID, None), "may write to it"),                                          # no DACL: everyone
    (STATE, ("directory", SID, [*MINE, (17, 0, None, None)]), "may write to it"),                  # not interpreted
    (STATE, PermissionError("x"), "cannot be read"),
    (HOME + "\\.local", ("link", SID, MINE), "a link, a junction or not a folder"),
    (HOME + "\\.local", ("directory", SID, [*MINE, (0, 0, 0x4, USERS)]), "may change it"),
    (HOME + "\\.local", ("directory", OTHER, MINE), "belongs to another account"),
    ("C:\\Users", ("directory", SYSTEM, [*SYSTEM_ACES, (0, 0, 0x40, USERS)]), "may change it"),
    ("C:\\", ("directory", INSTALLER, [*ROOT_ACES, (0, 0, MODIFY, AUTHENTICATED)]), "may change it"),
])
def test_a_state_folder_reached_or_owned_by_another_is_refused(item, change, said):
    problem = contained(tree={item: change})
    assert problem and problem.startswith(item + ": ") and said in problem, problem


@pytest.mark.parametrize("path", ["state", "\\state", "C:state", "C:\\a\\..\\b", "C:/a/../b", ""])
def test_a_state_folder_without_an_absolute_path_is_refused(path):
    assert "not an absolute path" in contained(path)


def test_another_group_as_the_default_owner_of_this_process_is_not_this_user():
    """``mine`` holds the token's default owner too; for the folder itself only the user, SYSTEM and Administrators count."""
    assert "belongs to another account" in contained(tree={STATE: ("directory", OTHER, MINE)}, mine=[OTHER])
    assert "may write to it" in contained(tree={STATE: ("directory", SID, [*MINE, (0, 0, ALL, OTHER)])}, mine=[OTHER])


@pytest.mark.parametrize("folder", ["", "\\Lib", "\\Lib\\site-packages", "\\Lib\\site-packages\\memory_os_v4"])
def test_nobody_else_may_add_a_file_to_the_environment(folder):
    """A ``pyvenv.cfg``, a ``.pth`` or a package added there runs at the next start: at the root, in ``site-packages``, and
    in every folder between them and our code; above the environment, adding is harmless."""
    venv, names = HOME + "\\venv", ["", "\\Lib", "\\Lib\\site-packages", "\\Lib\\site-packages\\memory_os_v4",
                                      "\\Lib\\site-packages\\memory_os_v4\\ops"]
    code = venv + names[-1] + "\\service_windows.py"
    tree = {**{venv + name: ("directory", SID, MINE) for name in names}, code: ("file", SID, MINE)}
    closed = (venv, venv + "\\Lib\\site-packages")
    assert judge(code, disk(tree=tree), closed) is None
    for right in (0x2, 0x4):                                              # add a file, add a folder
        wide = {**tree, venv + folder: ("directory", SID, [*MINE, (0, 0, right, USERS)])}
        problem = judge(code, disk(tree=wide), closed)
        assert problem and problem.startswith(venv + folder + ": another account may change it") and USERS in problem
    assert judge(code, disk(tree={**tree, HOME: ("directory", SID, [*MINE, (0, 0, 0x2, USERS)])}), closed) is None
    beside = {**tree, HOME + "\\venv-2": ("directory", SID, [*MINE, (0, 0, 0x2, USERS)]),
              HOME + "\\venv-2\\x": ("directory", SID, MINE), HOME + "\\venv-2\\x\\p.exe": ("file", SID, MINE)}
    assert judge(HOME + "\\venv-2\\x\\p.exe", disk(tree=beside), closed) is None      # a name that only begins alike


def test_the_closed_folders_are_followed_through_a_junction():
    link, real = UV + "\\cpython-3.11", UV + "\\cpython-3.11.18"
    tree = {folder + name: (kind, SID, aces) for folder in (link, real) for name, kind, aces in (
        ("\\a", "directory", MINE), ("\\a\\b", "directory", MINE), ("\\a\\b\\p.exe", "file", MINE))}
    assert judge(link + "\\a\\b\\p.exe", disk(tree=tree), (link,)) is None
    tree[real + "\\a"] = ("directory", SID, [*MINE, (0, 0, 0x2, USERS)])
    problem = judge(link + "\\a\\b\\p.exe", disk(tree=tree), (link,))
    assert problem and problem.startswith(real + "\\a: another account")


def test_a_folder_that_others_may_only_add_to_is_accepted_above_and_refused_next_to_the_program():
    add = [*SYSTEM_ACES, (0, 0, 0x6, USERS)]
    path = "C:\\Program Files\\Python311\\python.exe"
    assert judge(path, disk(tree={"C:\\Program Files": ("directory", INSTALLER, add)})) is None
    assert judge(path, disk(tree={"C:\\Program Files\\Python311": ("directory", INSTALLER, add)}))


# ------------------------------------------------------------------------------------------------ the supervisor
class Child:
    """``lives`` waits of the event before it ends by itself; ``ends_on_break``: waits after the Ctrl+Break."""

    def __init__(self, pid, *, lives=None, code=1, ends_on_break=1, break_code=0, left=0):
        self.pid, self.lives, self.code, self.ends_on_break = pid, lives, code, ends_on_break
        self.break_code, self.left, self.returncode, self.broken = break_code, left, None, False
        self.closed = self.terminated = False

    def poll(self):
        if self.returncode is None and self.lives is not None:
            self.lives -= 1
            if self.lives < 0:
                self.returncode = self.code
        return self.returncode

    def wait(self, timeout):
        assert 0 < timeout <= sw.STEP
        if self.broken and self.returncode is None:
            self.ends_on_break -= 1
            if self.ends_on_break <= 0:
                self.returncode = self.break_code
        if self.returncode is None:
            World.now += timeout
            raise subprocess.TimeoutExpired("child", timeout)
        return self.returncode

    def active_processes(self):
        self.left -= 1
        return max(0, self.left)

    def terminate_job(self, code):
        self.terminated = True

    def close(self):
        self.closed = True


class World:
    now = 0.0


class Event:
    def __init__(self, at):
        self.at = at

    def wait(self, timeout):
        assert 0 <= timeout <= sw.STEP
        if World.now >= self.at:
            return True
        World.now += timeout
        return World.now >= self.at


def supervise(children, *, stop_at, interrupt=None):
    World.now, started, said = 0.0, [], []
    waiting = list(children)

    def spawn():
        child = waiting.pop(0)
        if isinstance(child, OSError):
            raise child
        started.append((World.now, child))
        return child

    def send(pid):
        next(c for _, c in started if c.pid == pid).broken = True
    code = logon_run.supervise(spawn, Event(stop_at), interrupt or send, lambda name, **f: said.append((name, f)),
                               clock=lambda: World.now)
    return code, started, said


def test_the_supervisor_stops_cleanly_and_leaves_no_job_open():
    child = Child(1, left=2)
    code, started, said = supervise([child], stop_at=5)
    assert code == logon_run.EXIT_CLEAN and child.closed and not child.terminated and len(started) == 1
    assert said[-1] == ("stopped", {"code": 0, "server_code": 0, "sent": 1})
    assert child.left <= 0                                                # ended only once its job was read empty


def test_a_stop_is_never_clean_while_a_process_of_the_job_remains():
    """The launcher ended with 0, another process of its job did not: no orphan is left behind a clean code."""
    child = Child(1, left=10**9)

    def tick():
        World.now += 2.0
        return 1
    child.active_processes = tick
    code, _, said = supervise([child], stop_at=1)
    assert code == logon_run.EXIT_FORCED and child.terminated and said[-1][1]["server_code"] == 0


def test_a_server_that_ended_by_itself_is_not_a_clean_stop():
    """N2: the stop is asked when the server has just ended with 3 (uvicorn could not start): nothing was sent."""
    child = Child(1)
    child.poll = lambda: child.returncode
    event = Event(1)
    real = event.wait

    def wait(timeout):
        asked = real(timeout)
        child.returncode = 3 if asked else None
        return asked
    event.wait = wait
    World.now, said = 0.0, []
    code = logon_run.supervise(lambda: child, event, lambda pid: pytest.fail("nothing to send to"),
                               lambda name, **facts: said.append((name, facts)), clock=lambda: World.now)
    assert code == logon_run.EXIT_ABRUPT and said[-1] == ("stopped", {"code": 4, "server_code": 3, "sent": 0})


def test_a_stop_while_the_server_is_loading_waits_for_its_console_then_for_its_end():
    attempts = []
    child = Child(1, ends_on_break=20)                                    # it loads a model for 10 s more

    def send(pid):
        attempts.append(World.now)
        if len(attempts) < 3:
            raise OSError("no console yet")
        child.broken = True
    code, _, _ = supervise([child], stop_at=0, interrupt=send)
    assert code == logon_run.EXIT_CLEAN and attempts[:3] == [0.0, 0.5, 1.0]        # two failures, then sent
    assert attempts[3:] == [6.0]                                          # again 5 s later: it was still alive
    abrupt = Child(2, break_code=0xC000013A)                              # its interpreter had no handler yet
    assert supervise([abrupt], stop_at=0)[0] == logon_run.EXIT_ABRUPT and abrupt.closed


def test_a_server_that_ignores_the_stop_is_ended_with_its_job_after_the_bound():
    child = Child(1, ends_on_break=10**6)
    code, _, said = supervise([child], stop_at=1)
    assert code == logon_run.EXIT_FORCED and child.terminated and child.closed
    assert said[-1] == ("stop_forced", {"code": 5, "after_seconds": sw.STOP_GRACE, "server_code": None, "sent": 6}) and World.now <= 1 + sw.STOP_GRACE + 1


def test_a_server_that_ends_by_itself_is_started_again_with_a_growing_bounded_delay():
    short = [Child(n, lives=0) for n in range(1, 9)]
    long_lived, last = Child(20, lives=200), Child(21)
    code, started, _ = supervise([*short[:3], OSError("gone"), *short[3:], long_lived, last], stop_at=10**4)
    assert code == logon_run.EXIT_CLEAN and all(child.closed for _, child in started)
    times = [at for at, _ in started]
    gaps = [round(b - a) for a, b in zip(times, times[1:])]
    assert gaps[:2] == [10, 20] and gaps[2] == 40 + 80                    # a start that fails counts as a short life
    assert max(gaps[3:-1]) <= logon_run.RESTART_MAX and gaps[-1] == 100 + 10           # it lived 100 s: 10 s again


def test_a_stop_between_two_starts_starts_nothing_more():
    assert supervise([Child(1, lives=0)], stop_at=4)[0] == logon_run.EXIT_CLEAN
    assert World.now <= 4 + sw.STEP


def logon(place, **kwargs):
    data = place.definition.read_bytes()
    spawned = []

    class Stop:
        def __init__(self, name):
            self.name, self.closed = name, False

        def wait(self, timeout):
            spawned and spawned[-1].update(record=sw.read_run_record(place.settings.ops_dir))
            return bool(spawned)

        def close(self):
            self.closed = True

    def spawn(argv, env, **options):
        child = Child(4321)
        spawned.append({"argv": argv, "env": env, "child": child, **options})
        return child
    code = logon_run.run(place.definition, kwargs.pop("digest", hashlib.sha256(data).hexdigest()), event=Stop, spawn=spawn,
                         interrupt=lambda pid: setattr(spawned[-1]["child"], "broken", True),
                         process=lambda pid: SimpleNamespace(pid=pid, created=9, close=lambda: None),
                         environ={"PATH": "p", "PYTHONPATH": "elsewhere", "MEMORY_V4_DIR": "inherited",
                                  "Memory_V4_TOKEN_FILE": "inherited", "USERPROFILE": "u"}, **kwargs)
    log = (place.settings.ops_dir / "logs/server.err").read_text(encoding="utf-8")
    return code, spawned, [json.loads(line) for line in log.splitlines()]


def test_the_run_starts_exactly_the_recorded_server_without_a_window(place):
    created(place)
    code, [seen], log = logon(place)
    assert code == 0 and seen["argv"] == place.argv and seen["cwd"] == str(place.settings.ops_dir)
    assert seen["env"] == {"PATH": "p", "USERPROFILE": "u", "PYTHONSAFEPATH": "1", **place.env}
    assert seen["creationflags"] == 0x0800_0000 | 0x200
    assert seen["record"]["server_pid"] == 4321 and seen["record"]["pid"] == os.getpid()
    assert seen["record"]["event"].startswith("Global\\memory-os-ai.stop.") and len(seen["record"]["event"]) == 25 + 32
    assert [line["logon_task"] for line in log] == ["server_started", "stopped"]
    assert sw.lock_state(place.settings.ops_dir / sw.LOCK) == "free" and sw.read_run_record(place.settings.ops_dir) is None
    assert place.token not in json.dumps(log)
    last = json.loads((place.settings.ops_dir / sw.LAST_RUN).read_text())
    assert last == {"pid": os.getpid(), "created": 9, "code": 0, "server_code": 0, "sent": 1}


def test_the_log_is_put_aside_between_two_servers_beyond_its_limit(place, monkeypatch):
    created(place)
    monkeypatch.setattr(logon_run, "LOG_LIMIT", 100)
    path = place.settings.ops_dir / "logs/server.err"
    log = logon_run.Log(path)
    log.turn()
    assert not path.with_name("server.err.1").exists()
    for text in (b"a" * 101, b"b" * 101):                                 # one file aside, never two
        os.write(log.fd, text)
        log.turn()
        assert path.with_name("server.err.1").read_bytes() == text and path.read_bytes() == b""
    log.close()
    os.chmod(path, 0o600)


def test_the_run_refuses_a_changed_definition_or_a_second_supervisor(place, monkeypatch):
    created(place)
    code, spawned, log = logon(place, digest="0" * 64)
    assert code == logon_run.EXIT_REFUSED and spawned == [] and log[-1]["code"] == "logon_task_definition_refused"
    monkeypatch.setattr(logon_run, "LOCK_ATTEMPTS", 1)
    held = logon_run.take_lock(place.settings.ops_dir / sw.LOCK)
    try:
        code, spawned, log = logon(place)
    finally:
        os.close(held)
    assert code == logon_run.EXIT_REFUSED and spawned == [] and log[-1]["code"] == "logon_task_running"


# ------------------------------------------------------------------------------------------------ the COM calls
class FakeCom:
    """COM objects made of ctypes callbacks, at the positions of taskschd.h; BSTRs are counted."""

    def __init__(self):
        self.functype, self.keep, self.strings, self.objects, self.log = ctypes.CFUNCTYPE, [], {}, {}, []
        self.tasks, self.closed, self.released, self.codes = {}, 0, [], {}

    def bstr(self, text):
        buffer = ctypes.create_unicode_buffer(text)
        address = ctypes.addressof(buffer)
        self.strings[address] = (buffer, text)
        return address

    def text(self, pointer):
        return self.strings[pointer][1] if pointer else ""

    def free(self, pointer):
        del self.strings[pointer]                                         # a double free is a KeyError

    def close(self):
        self.closed += 1

    def make(self, kind, **methods):
        """An object of ``kind`` whose methods are given by their position."""
        table = (ctypes.c_void_p * 32)()
        methods = {2: (ctypes.c_ulong, [], lambda this: self.released.append(kind) or 0), **methods}
        for index, (restype, argtypes, function) in methods.items():
            callback = self.functype(restype, ctypes.c_void_p, *argtypes)(function)
            self.keep.append(callback)
            table[int(index)] = ctypes.cast(callback, ctypes.c_void_p).value
        pointer = ctypes.c_void_p(ctypes.addressof(table))
        self.keep += [table, pointer]
        return ctypes.addressof(pointer)

    def out(self, target, value):
        target[0] = value
        return 0

    def service(self):
        pp, v, p, n = ctypes.POINTER(ctypes.c_void_p), wintask.VARIANT, ctypes.c_void_p, ctypes.c_int32
        hr = ctypes.c_int32

        def code(name):
            return ctypes.c_int32(self.codes.get(name, 0)).value

        def get(this, name, out):
            text = self.text(name)
            self.log.append(("get", text))
            if code("get"):
                return code("get")
            if text not in self.tasks:
                return ctypes.c_int32(0x80070002).value
            return self.out(out, self.task(text))

        def register(this, path, xml, flags, user, password, logon, sddl, out):
            name = self.text(path)
            self.log.append(("register", name, flags, user.vt, password.vt, logon, sddl.vt, self.text(sddl.value)))
            if name in self.tasks:
                return ctypes.c_int32(0x800700B7).value
            self.tasks[name] = self.text(xml)
            self.out(out, self.task(name))
            return code("register")

        def delete(this, name, flags):
            self.log.append(("delete", self.text(name), flags))
            return 0 if self.tasks.pop(self.text(name), None) is not None else ctypes.c_int32(0x80070002).value
        folder = self.make("folder", **{"13": (hr, [p, pp], get), "15": (hr, [p, n], delete),
                                        "16": (hr, [p, p, n, v, v, ctypes.c_int, v, pp], register)})

        def connect(this, *where):
            self.log.append(("connect", [item.vt for item in where]))
            return code("connect")
        return self.make("service", **{"10": (hr, [v] * 4, connect),
                                       "7": (hr, [p, pp], lambda this, name, out: self.log.append(
                                           ("folder", self.text(name))) or self.out(out, folder))})

    def task(self, name):
        pp, hr = ctypes.POINTER(ctypes.c_void_p), ctypes.c_int32

        def security(this, what, out):
            self.log.append(("security", what))
            return self.out(out, self.bstr("O:X"))
        return self.make("task", **{
            "9": (hr, [ctypes.POINTER(ctypes.c_int)], lambda this, out: self.out(out, 3)),
            "10": (hr, [ctypes.POINTER(ctypes.c_short)], lambda this, out: self.out(out, -1)),
            "12": (hr, [wintask.VARIANT, pp], lambda this, what, out: self.log.append(("run", name, what.vt)) or self.out(
                out, self.make("running"))),
            "16": (hr, [ctypes.POINTER(ctypes.c_int32)], lambda this, out: self.out(out, 0x41303)),
            "20": (hr, [pp], lambda this, out: self.out(out, self.bstr(self.tasks[name]))),
            "21": (hr, [ctypes.c_int32, pp], security)})


def test_the_com_calls_pass_their_arguments_and_free_everything():
    com, seen = FakeCom(), []

    def descriptor(sddl):
        seen.append(sddl)
        return {"owner": SID, "aces": []}
    with wintask.Scheduler(com, descriptor) as scheduler:
        assert com.log == [("connect", [0, 0, 0, 0]), ("folder", "\\")]
        assert scheduler.read("a") is None
        assert scheduler.register("a", "<é/>", "D:") == 0
        assert com.log[-1] == ("register", "a", 2, 0, 0, 3, 8, "D:")      # TASK_CREATE, no user, no password, token
        assert scheduler.read("a") == {"xml": "<é/>", "state": "ready", "enabled": True, "last_result": 0x41303,
                                       "owner": SID, "aces": []}
        assert seen == ["O:X"] and ("security", 5) in com.log
        with pytest.raises(wintask.SchedulerError) as taken:
            scheduler.register("a", "<x/>", "D:")
        assert (taken.value.code, com.tasks["a"]) == ("already_exists", "<é/>")
        assert scheduler.run("a") == 0
        assert ("run", "a", 1) in com.log
        com.codes["get"] = 0x80070005 - (1 << 32)
        with pytest.raises(wintask.SchedulerError) as denied:
            scheduler.read("a")                                           # denied is raised, never "absent"
        assert denied.value.code == "access_denied" and "0x80070005" in str(denied.value)
        com.codes.clear()
        scheduler.delete("a")
        with pytest.raises(wintask.SchedulerError):
            scheduler.delete("a")
    assert com.strings == {} and com.closed == 1 and com.released.count("running") == 1
    assert com.released[-2:] == ["folder", "service"]


@pytest.mark.parametrize("failing", [1, 2, 3])
def test_the_strings_allocated_before_a_failed_allocation_are_freed(failing):
    """Codex 450 Lot 7, r1: ``register`` allocates three BSTRs; the ones before a failure are freed, nothing registered."""
    com = FakeCom()
    real, made = com.bstr, []

    def bstr(text):
        made.append(text)
        if len(made) == failing:
            raise MemoryError("SysAllocStringLen")
        return real(text)
    with wintask.Scheduler(com, None) as scheduler:
        com.bstr = bstr
        with pytest.raises(MemoryError):
            scheduler.register("a", "<x/>", "D:")
        assert com.strings == {} and com.tasks == {} and len(made) == failing
    assert com.closed == 1


def test_a_scheduler_that_refuses_the_connection_is_closed_and_said():
    com = FakeCom()
    com.codes["connect"] = 0x80041315 - (1 << 32)
    with pytest.raises(wintask.SchedulerError) as caught:
        wintask.Scheduler(com, None)
    assert caught.value.code == "scheduler_not_running" and com.closed == 1 and com.released == ["service"]


# The values of taskschd.h, written out here (never read from the module): Microsoft's windows-rs,
# https://github.com/microsoft/windows-rs, crates/libs/windows/src/Windows/Win32/System/TaskScheduler/mod.rs (``TaskScheduler``,
# ``ITaskService``, the ``*_Vtbl`` structures, whose ``base__`` is the 7 methods of IDispatch), and taskschd.idl of mingw-w64.
CLSID = "9f36870fe5a4fc4cbd3e73e6154572dd"                                # 0f87369f-a4e5-4cfc-bd3e-73e6154572dd, in memory
IID = "c7a4ab2fa94d1340969720cc3fd40f85"                                  # 2faba4c7-4da9-4013-9697-20cc3fd40f85, in memory


def test_the_identifiers_constants_and_ranks_are_those_of_the_header():
    assert (wintask.CLSID_TASK_SCHEDULER, wintask.IID_ITASKSERVICE) == (
        "0f87369f-a4e5-4cfc-bd3e-73e6154572dd", "2faba4c7-4da9-4013-9697-20cc3fd40f85")
    ranks = {"service": "GetFolder GetRunningTasks NewTask Connect",
             "folder": "Name Path GetFolder GetFolders CreateFolder DeleteFolder GetTask GetTasks DeleteTask RegisterTask",
             "task": "Name Path State Enabled SetEnabled Run RunEx GetInstances LastRunTime LastTaskResult NumberOfMissedRuns "
                     "NextRunTime Definition Xml GetSecurityDescriptor"}
    at = {(kind, name): 7 + index for kind, names in ranks.items() for index, name in enumerate(names.split())}
    assert at["service", "GetFolder"] == wintask.SERVICE_GET_FOLDER == 7
    assert (wintask.SERVICE_CONNECT, wintask.FOLDER_GET_TASK, wintask.FOLDER_DELETE_TASK, wintask.FOLDER_REGISTER_TASK) == (
        at["service", "Connect"], at["folder", "GetTask"], at["folder", "DeleteTask"], at["folder", "RegisterTask"]) == (
        10, 13, 15, 16)
    assert (wintask.TASK_STATE, wintask.TASK_ENABLED, wintask.TASK_RUN, wintask.TASK_LAST_RESULT, wintask.TASK_XML,
            wintask.TASK_SECURITY) == tuple(at["task", name] for name in (
                "State", "Enabled", "Run", "LastTaskResult", "Xml", "GetSecurityDescriptor")) == (9, 10, 12, 16, 20, 21)
    assert (wintask.TASK_CREATE, wintask.TASK_LOGON_INTERACTIVE_TOKEN, wintask.RELEASE) == (2, 3, 2)
    assert wintask.STATES == {0: "unknown", 1: "disabled", 2: "queued", 3: "ready", 4: "running"}
    assert (wintask.VT_EMPTY, wintask.VT_NULL, wintask.VT_BSTR) == (0, 1, 8)
    assert wintask.CTRL_BREAK_EVENT == 1                                  # GenerateConsoleCtrlEvent: 0 is CTRL_C_EVENT


def test_the_structures_and_signatures_have_the_sizes_of_a_64_bit_windows():
    """VARIANT (oaidl.h): 8 bytes of header, then a union whose largest member is ``__tagBRECORD``, two pointers. A BSTR
    and a HANDLE are pointers, an HRESULT and a BOOL 32 bits: a pointer returned as an int would lose its upper half."""
    assert ctypes.sizeof(ctypes.c_void_p) == 8
    assert ctypes.sizeof(wintask.VARIANT) == 24 and wintask.VARIANT.value.offset == 8 and wintask.VARIANT.vt.size == 2
    assert bytes(wintask.VARIANT(vt=8, value=0x1122334455667788))[:16].hex() == "0800000000000000" + "8877665544332211"
    assert ctypes.sizeof(wintask.GUID) == 16

    def size(kind):
        return 0 if kind is None else ctypes.sizeof(kind)
    com = {name: (dll, size(returned), [size(a) for a in arguments])
           for name, (dll, returned, arguments) in wintask.COM_SIGNATURES.items()}
    assert com == {"CoInitializeEx": ("ole32", 4, [8, 4]), "CoUninitialize": ("ole32", 0, []),
                   "CoCreateInstance": ("ole32", 4, [8, 8, 4, 8, 8]), "SysAllocStringLen": ("oleaut32", 8, [8, 4]),
                   "SysStringLen": ("oleaut32", 4, [8]), "SysFreeString": ("oleaut32", 0, [8])}
    kernel = {name: (size(returned), [size(a) for a in arguments])
              for name, (returned, arguments) in wintask.KERNEL32_SIGNATURES.items()}
    assert kernel == {"CreateEventW": (8, [8, 4, 4, 8]), "OpenEventW": (8, [4, 4, 8]), "SetEvent": (4, [8]),
                      "CloseHandle": (4, [8]), "WaitForSingleObject": (4, [8, 4]), "AttachConsole": (4, [4]),
                      "FreeConsole": (4, []), "GenerateConsoleCtrlEvent": (4, [4, 4])}


class Dll:
    """A DLL whose functions are Python ones; ``ctypes`` attributes are accepted and kept."""

    def __init__(self, **functions):
        for name, function in functions.items():
            setattr(self, name, type("Function", (), {"__call__": staticmethod(function)})())


def test_the_com_object_asked_for_is_the_task_scheduler(monkeypatch):
    asked, freed = [], []

    def create(clsid, outer, context, iid, out):
        asked.append((bytes(clsid._obj).hex(), outer, context, bytes(iid._obj).hex()))
        out._obj.value = 0x1_0000_0008                                    # a pointer above 4 GiB comes back whole
        return 0
    dlls = {"ole32": Dll(CoInitializeEx=lambda reserved, model: model, CoUninitialize=lambda: freed.append("com"),
                         CoCreateInstance=create),
            "oleaut32": Dll(SysAllocStringLen=lambda text, units: asked.append((text, units)) or 0x2_0000_0000,
                            SysStringLen=lambda pointer: 0, SysFreeString=freed.append)}
    monkeypatch.setattr(wintask, "_winfs", WindowsView())
    monkeypatch.setattr(wintask.ctypes, "WinDLL", dlls.__getitem__, raising=False)
    monkeypatch.setattr(wintask.ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    com = wintask.Com()
    assert com.service() == 0x1_0000_0008 and asked == [(CLSID, None, 1, IID)]
    assert com.bstr("é𝄞") == 0x2_0000_0000 and asked[-1] == ("é𝄞", 3)      # UTF-16 units, not characters
    com.close()
    com.close()
    assert freed == ["com"]
    for function in (dlls["ole32"].CoCreateInstance, dlls["oleaut32"].SysAllocStringLen):
        assert function.argtypes and function.restype in (ctypes.c_int32, ctypes.c_void_p)


class Kernel:
    """kernel32 for events and consoles; ``fail``: the functions that answer 0."""

    def __init__(self, *fail, error=0):
        self.calls, self.fail, self.error = [], fail, error

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, *args))
            return 0 if name in self.fail else 0x1_0000_0010 if name in ("CreateEventW", "OpenEventW") else 1
        return call


@pytest.fixture
def kernel(monkeypatch):
    def use(*fail, error=0):
        fake = Kernel(*fail, error=error)
        monkeypatch.setattr(wintask, "_kernel32", lambda: fake)
        monkeypatch.setattr(wintask.ctypes, "set_last_error", lambda code: None, raising=False)
        monkeypatch.setattr(wintask.ctypes, "get_last_error", lambda: fake.error, raising=False)
        monkeypatch.setattr(wintask.ctypes, "WinError", lambda code: OSError(code, "a Windows error"), raising=False)
        return fake
    return use


def test_the_stop_is_a_ctrl_break_to_the_group_of_the_server_only(kernel):
    fake = kernel()
    wintask.send_ctrl_break(4321)
    assert fake.calls == [("FreeConsole",), ("AttachConsole", 4321), ("GenerateConsoleCtrlEvent", 1, 4321), ("FreeConsole",)]
    fake = kernel("AttachConsole", error=6)                               # no console yet: nothing sent
    with pytest.raises(OSError):
        wintask.send_ctrl_break(4321)
    assert [call[0] for call in fake.calls] == ["FreeConsole", "AttachConsole"]
    fake = kernel("GenerateConsoleCtrlEvent", error=87)
    with pytest.raises(OSError):
        wintask.send_ctrl_break(4321)
    assert fake.calls[-1] == ("FreeConsole",)                             # its console is left in every case


def test_the_event_is_created_once_with_its_rights_and_set_by_its_name(kernel, monkeypatch):
    given = []

    class Descriptor:
        attributes = ctypes.c_int(0)

        def __init__(self, sddl):
            given.append(sddl)

        def close(self):
            given.append("closed")
    view = type("View", (WindowsView,), {"_Descriptor": Descriptor, "current_sid": staticmethod(lambda: SID)})()
    monkeypatch.setattr(wintask, "_winfs", view)
    name = wintask.new_event_name()
    fake = kernel()
    event = wintask.StopEvent(name)
    assert given == [wintask.event_sddl(SID), "closed"]
    assert fake.calls[0][0] == "CreateEventW" and fake.calls[0][2:] == (True, False, name)     # manual reset, not set
    event.close()
    event.close()
    assert fake.calls[1:] == [("CloseHandle", 0x1_0000_0010)]
    fake = kernel(error=183)
    with pytest.raises(FileExistsError):
        wintask.StopEvent(name)
    assert fake.calls[-1][0] == "CloseHandle"
    fake = kernel()
    assert wintask.signal_stop(name) is True
    assert fake.calls == [("OpenEventW", 2, False, name), ("SetEvent", 0x1_0000_0010), ("CloseHandle", 0x1_0000_0010)]
    kernel("OpenEventW", error=2)
    assert wintask.signal_stop(name) is False
    kernel("OpenEventW", error=5)
    with pytest.raises(OSError):
        wintask.signal_stop(name)                                         # denied is not "absent"


def test_the_event_belongs_to_this_user_only_and_its_name_cannot_be_guessed():
    assert wintask.event_sddl(SID) == f"O:{SID}D:P(A;;0x1f0003;;;{SID})"
    names = {wintask.new_event_name() for _ in range(50)}
    assert len(names) == 50 and all(name.startswith("Global\\") for name in names)
    with pytest.raises(ValueError):
        wintask.signal_stop("Global\\another")


# ------------------------------------------------------------------------------------------------ the rest of the product
class WindowsView:
    """``_winfs`` as one module sees it on Windows, its functions being the real ones of this system."""
    WINDOWS = True

    def __getattr__(self, name):
        return getattr(_winfs, name)


class PosixView(WindowsView):
    WINDOWS = False


def test_the_foreground_stays_the_default_no_manager_is_ever_selected_on_windows():
    """P5W: the plan of an installation does not change, whether the logon task exists or not."""
    report = {"system": "windows", "cell_id": "windows-x86_64-py311", "service_manager": {"kind": None, "available": False}}
    assert service.select(report) is None and set(service.MANAGERS) == {"launchd", "systemd-user"}
    for name in ("quickstart.py", "serve.py", "service.py", "cell.py"):
        assert not {"service_windows", "logon_task", "wintask"} & set((SRC / "ops" / name).read_text(encoding="utf-8").replace(".", " ").split())


def test_backup_never_falls_back_to_launchd_on_windows(place, monkeypatch):
    monkeypatch.setattr(service, "host_manager", lambda: None)
    monkeypatch.setattr(backup, "_winfs", PosixView())
    assert isinstance(backup._manager(), service.Launchd)                 # elsewhere: as before 4.5.0
    monkeypatch.setattr(backup, "_winfs", WindowsView())
    monkeypatch.setattr(backup.subprocess, "run", lambda *a, **k: pytest.fail("no command may be run"))
    with pytest.raises(backup.BackupError, match="service_manager_unavailable"):
        backup._manager()
    assert backup._service_status("x") == "unknown"
    from dataclasses import replace
    monkeypatch.setattr(backup, "load_or_create_key", lambda path: b"k" * 32)     # its Windows directory walk: not here
    place.settings.store_dir.mkdir()
    (place.settings.store_dir / "items.jsonl").write_bytes(b"")
    record = backup.backup(replace(place.settings, service_label="x"))
    assert record["ok"] is False and "service_manager_unavailable" in record["error"] and "restart" not in record
    assert "launchctl" not in json.dumps(record) and not list(place.settings.backup_dir.glob("*"))


def test_doctor_reports_the_task_only_once_it_was_created(place, monkeypatch):
    monkeypatch.setattr(service, "host_manager", lambda: None)
    monkeypatch.setattr(doctor, "_winfs", WindowsView())
    assert "no service manager on Windows" in doctor._service(place.settings, True).detail
    created(place)
    monkeypatch.setattr(sw, "Machine", lambda: place.machine)
    ready = doctor._service(place.settings, True)
    assert ready.status == "PASS" and "experimental, not qualified" in ready.detail
    waiting = doctor._service(place.settings, False)
    assert waiting.status == "WARN" and waiting.hint == "memory-os-admin logon-task start --apply"
    (place.scripts / "pythonw.exe").unlink()
    assert "no longer exists" in doctor._service(place.settings, True).detail
    place.scheduler.tasks[place.name]["enabled"] = False
    changed = doctor._service(place.settings, True)
    assert changed.status == "WARN" and "modified" in changed.detail and "enabled" in changed.detail


def test_uninstall_refuses_while_the_task_exists(place, monkeypatch):
    monkeypatch.setattr(service, "host_manager", lambda: None)
    monkeypatch.setattr(uninstall, "_winfs", WindowsView())
    home = place.root / "home"
    home.mkdir(mode=0o700)

    def plan():
        return uninstall.plan(place.settings, home=home, python="/x/venv/bin/python", run=None, clients=())
    monkeypatch.setattr(uninstall.qs, "_port_state", lambda port: "free")
    before = plan()
    assert before["blocker_codes"] == [] and "logon_task" not in before["service"]
    created(place)
    assert plan()["blocker_codes"] == ["uninstall_logon_task_present"]
    sw.remove(place.settings, machine=place.machine)
    assert plan()["service"] == before["service"]


def test_the_command_previews_by_default_and_exists_on_windows_only(place, monkeypatch, capsys):
    monkeypatch.setattr(OpsSettings, "from_env", classmethod(lambda cls: place.settings))
    if os.name != "nt":
        assert cli.main(["logon-task", "status"]) == 2
        assert json.loads(capsys.readouterr().out)["code"] == "logon_task_windows_only"
    monkeypatch.setattr(sw, "_winfs", WindowsView())
    monkeypatch.setattr(sw, "Machine", lambda: place.machine)

    def call(*argv):
        code = cli.main(["logon-task", *argv])
        return code, json.loads(capsys.readouterr().out)
    code, preview = call("create", "--profile", "lexical")
    assert code == 0 and preview["stage"] == "preview" and place.scheduler.tasks == {}
    code, report = call("create", "--profile", "lexical", "--apply", "--expect-plan", "0" * 64)
    assert code == 1 and report["code"] == "plan_changed"
    assert call("create", "--profile", "lexical", "--apply", "--expect-plan", preview["plan_digest"])[0] == 0
    for action in ("start", "stop", "restart", "remove"):
        code, report = call(action)
        assert code == 0 and report["action"] == f"{action}: add --apply to do it"
    assert [c[0] for c in place.scheduler.calls] == ["register"]
    code, report = call("status")
    assert code == 0 and report["task"] == "owned" and "task_xml" not in report
    assert report["last_result"] == "0x00041303"
    place.scheduler.fail["read"] = 0x800710E0                             # B2: the number reaches the reports
    code, report = call("status")
    assert (code, report["task"], report["error"], report["hresult"]) == (1, "unknown", "request_refused", "0x800710e0")
    assert call("remove", "--apply")[1]["hresult"] == "0x800710e0"

    def broken():
        raise wintask.SchedulerError(0x8004130C)
    monkeypatch.setattr(sw, "remove", lambda settings: broken())
    code, report = call("remove", "--apply")
    assert (report["code"], report["hresult"], report["error"]) == ("logon_task_failed", "0x8004130c",
                                                                    "failed (HRESULT 0x8004130c)")
    monkeypatch.undo()
    monkeypatch.setattr(OpsSettings, "from_env", classmethod(lambda cls: place.settings))
    monkeypatch.setattr(sw, "_winfs", WindowsView())
    monkeypatch.setattr(sw, "Machine", lambda: place.machine)
    place.scheduler.fail.clear()
    assert call("remove", "--apply")[1]["stage"] == "removed"
    for bad in (["stop", "--profile", "lexical"], ["create", "--expect-plan", "0" * 64], ["create", "--apply", "--expect-plan", "x"]):
        with pytest.raises(SystemExit):
            cli.main(["logon-task", *bad])


def test_an_undo_says_that_the_task_remains(place, monkeypatch, capsys):
    """N3: ``quickstart --undo`` does not touch the task; its report names the two commands that do."""
    from memory_os_v4.ops import quickstart
    monkeypatch.setattr(OpsSettings, "from_env", classmethod(lambda cls: place.settings))
    monkeypatch.setattr(quickstart, "undo", lambda *a, **k: {"results": [{"undo": "restored"}]})

    def undo():
        assert cli.main(["quickstart", "--undo", "x"]) == 0
        return json.loads(capsys.readouterr().out)
    monkeypatch.setattr(cli, "_winfs", WindowsView())
    assert undo() == {"results": [{"undo": "restored"}]}
    created(place)
    kept = undo()["logon_task"]
    assert kept["logon_task"] == "kept" and "logon-task remove --apply" in kept["message"]
    monkeypatch.setattr(cli, "_winfs", PosixView())
    assert "logon_task" not in undo()


def test_every_wait_of_the_supervisor_and_of_the_manager_is_short():
    """E6, static: no blocking ``wait()``; a ``wait`` has a timeout of one step at most (asserted by the fakes above)."""
    for name in ("logon_run.py", "service_windows.py"):
        tree = ast.parse((SRC / "ops" / name).read_text(encoding="utf-8"))
        waits = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr in ("wait", "join", "communicate") and not isinstance(node.func.value, (ast.Constant))
                 and ast.unparse(node.func.value) not in ("os.path", "filter")]
        assert waits and all(node.args or node.keywords for node in waits), name
        for word in ("schtasks.exe", "powershell", "cmd.exe", "shell=True"):
            assert word not in ast.unparse(tree).lower().replace("`", ""), (name, word)
