# Windows: a managed start for the server, a study (4.4.0)

> **4.5.0 (Lot 7).** Option O2 is implemented as an opt-in, experimental and not qualified:
> [docs/WINDOWS_LOGON_TASK.md](../../docs/WINDOWS_LOGON_TASK.md), `ops/service_windows.py`. Where it departs from the sketch of
> section 4: the Task Scheduler is called through its COM interface with `ctypes`, not `schtasks.exe` (which answers the
> same code for "absent" and "denied"); the event is in the global namespace (the same user, from any of his sessions);
> the manager is separate from `launchd` and `systemd`, so the plan of an installation does not change; a restart after a
> failure is made by the supervisor, not by the task. Section 5 says that a runner has no interactive logon session: that was
> never measured (W0 created a task and did not run it); `windows-task.yml` measures it first. The rest of this page is the study of 4.4.0, unchanged.

## 0. Status

- **Study only. 4.4.0 changes nothing on Windows**: the server runs in the foreground (`memory-os-admin serve`,
  decision D11 of 4.3.0), and no scheduled task, service or start-up entry is created by any command.
- This document claims no support. It compares the options, states the requirements any of them must meet, and
  recommends one for 4.5.0; the decision belongs to the maintainer.
- Nothing here is a procedure for users: no command line in this document is offered for use. Facts about Windows
  itself that were not measured by this project are marked **to verify** (against primary sources: Microsoft
  documentation of the Task Scheduler schema, `schtasks`, console control events and the Service Control Manager).
- Code is named by module and symbol, as of the 4.4.0 tree; line numbers are deliberately not given.

History of the decision: 4.2.0 (D16) kept `serve` in the foreground and deferred a scheduled task until it is
qualified on a standard account; the W0 measurement of 4.2.0 (question Q5) showed that, on the elevated GitHub-hosted
runner, a task triggered at logon can be created and deleted, while a standard account was not measured; 4.3.0 (D11)
kept the foreground only and deferred the task "after a measure on a standard account (4.4.0 or later)". The 4.4.0
contract asks for a short study, without implementation unless decided.

## 1. Current behaviour (4.4.0)

- **Detection.** `ops/cell.py`, `_service_manager`: the manager is detected by presence only; outside macOS
  (`launchd`) and Linux (`systemd --user`) it reports `kind: None`. `ops/service.py`, `select` returns no manager, and
  `unavailable` names launchd and systemd only.
- **Install.** `ops/quickstart.py`: a plan without a manager carries the service step `state: "foreground"` and
  `manager: None`; the preview shows `FOREGROUND_NOTICE` ("a scheduled task is deferred"). `apply` proves the
  installation with a TEMPORARY foreground server, a child in a Job Object (`_foreground_popen`), checked through
  `/ready`, `doctor` and a relay connection, then stopped by `CTRL_BREAK_EVENT` with exit code 0 within its bound
  (`_stop_foreground`). Its `next_step` asks the user to start the service in the foreground: nothing runs after the
  apply. The plan digest (`PLAN_DIGEST_SERVICE_KEYS`) fixes the shape of this plan, which `install.ps1` binds with
  `--expect-plan`.
- **serve.** `ops/serve.py`, `run_foreground_windows`: `execve` does not replace a process on Windows, so the server
  is ONE child in a new process group; Ctrl+C and Ctrl+Break received by `serve` are forwarded as `CTRL_BREAK_EVENT`,
  which requires a shared console. Every wait is at most 0.5 s (E6); the stop is bounded by the WAL busy timeout
  (5 s) plus a margin (E5); a requested stop exits 0. `installation_settings` reads the environment of a manager
  definition; on Windows there is none, and it falls back to the settings of the installation.
- **Server.** `server.py`, `_exit_cleanly_on_stop_signals` and `_ignore_further_stops_windows`: the re-raised
  `SIGBREAK` becomes a clean exit; further stops are ignored once the clean stop has begun.
- **Single writer.** The writer lease (`writer_lock.py`, `LockFileEx` on a reserved byte) is the only proof that a
  server runs: `serve.writer_lease_state`. `uninstall` reads it and refuses while a server holds it
  (`uninstall_serve_running`); `doctor` reports the `service` check as PASS when `/ready` answers, WARN otherwise,
  never FAIL, and advises starting the server in the foreground.
- **Logs.** Since 4.4.0 (I9) the server writes `logs/server.log` itself, attached after the bind, with one writer
  (`server.log.lock`) and never the file that standard error already is (`log_file_is_stderr`). Before the bind,
  everything goes to standard error: on Windows today, the console of `serve`. There is no equivalent of the
  `StandardErrorPath` of the launchd plist or of the `StandardError=append:` of the systemd unit.
- **Token and data.** `_winfs` creates private files with a protected DACL holding one ACE for the current user,
  owned by that user, without `SYSTEM`; `ops/auth.py`, `read_secret_file`, refuses a file that is not private to
  the current user. The server must therefore run under the SID of the user who installed it.
- **Relay.** It never starts a server: with none listening it answers that the server is unreachable and that
  nothing was sent. The dashboard (`memory-os-admin ui`) and the hooks need a running server as well.
- **setup and backups.** The backup and health jobs that `memory-os-admin setup` can write are launchd jobs, macOS
  only. No scheduled backup exists on Windows.
- **Pre-existing gaps, outside this study** (reported for the maintainer): `ops/backup.py`, `_manager` falls back to
  `Launchd()` when the machine has no manager, so a qualified backup with a stop would call `launchctl` on Windows
  (it fails closed, with a misleading message); the service hint of `setup` (section 3) names Ubuntu only.

Qualification today: the windows-cell gate P5W (`tools/qualify413/windows_cell.py`, `p5w_apply_problems`,
`p5w_serve_problems`) requires the `foreground` service mode, the exact `serve` next step, a console window, a stop
by `CTRL_BREAK_EVENT` with code 0 within the bound and a refused `uninstall` while `serve` runs; the step "W4 service
and stop" of `windows-dev.yml` runs the native tests of `v4/tests/test_service_windows_430.py`, whose inventory
`tests/test_w1_tools.py` pins.

## 2. Requirements any option must meet

- **C1 No new dependency or binary.** The Windows closure has 37 packages; `pywin32` is in it only transitively
  (through `mcp`), not declared by `pyproject.toml`. Using it would make it a direct dependency in fact.
- **C2 No elevation**, neither to install nor to run (`install.ps1` never elevates).
- **C3 Account and DACL.** The process runs as the SID that owns the single ACE of the token, the store and the logs.
  `LocalSystem`, a virtual service account or a second ACE are excluded without a redesign of the file layer (W1).
- **C4 Logs (I9).** Standard error before the bind is redirected privately (`logs/server.err`, appended); one writer
  of the log; never the file that serves as standard error.
- **C5 Single writer.** A second start (manual plus managed) fails cleanly (lease, bind); `uninstall`, `--undo` and
  backups read the lease.
- **C6 Clean stop (E5, E6).** Engine closed, lease released, exit code 0, bound of 5 s plus the margin, waits of at
  most 0.5 s. A forced termination is only a declared last resort.
- **C7 Closed attestation when in doubt** (the rules of `ops/service.py`): the definition is read back and the process
  attributed; a timeout is never an absence; one stop, no retry; a removed definition goes to the private journal.
- **C8 No localized text is parsed**: XML only, never a CSV or list output of a system tool (the precedent of the
  `tasklist` reading by absolute path).
- **C9 System executables by absolute path**; the interpreter and its parent folders not writable by others (the rule
  of `_foreground_directory_safe`); never `cmd.exe` nor a PowerShell driven by the product.
- **C10 Plan digest and `--expect-plan`, gates P3 and P5W**: every change of the plan shape is a change of the
  qualification tooling, recorded as such.
- **C11 Undo and uninstall keep every byte** and remove only what is proven to be theirs.
- **C12 One cell**: x86_64, the standalone CPython 3.11 of the cell, as today.

## 3. Options compared

| | O1 foreground (today) | O2 logon task | O2-bis Run key or Startup folder | O3 Windows service | O4 started by the relay |
|---|---|---|---|---|---|
| Elevation | none | none (to verify for a standard account) | none | required | none |
| New dependency or binary | none | none (system `schtasks.exe`) | none (`winreg`) | a host binary (pywin32, NSSM, WinSW) or a large ctypes host | none |
| Account and DACL (C3) | the user | the user, interactive token | the user | LocalSystem or a stored password: breaks C3 | the user |
| Clean stop | proven (P5W, W4) | needs a new stop channel | needs a new stop channel | service stop control | tied to the client's process tree |
| Restart on failure | no | yes (task setting) | no | yes | at the next client start |
| Before logon | no | no | no | yes (no value for a personal memory) | no |
| Logs before the bind | console | must be redirected (C4) | must be redirected | must be redirected | client's pipes |
| Attestation | lease | XML read back, process attributed | registry value read back | SCM state | none |
| Qualification in CI | yes | partly (elevated runner) | partly | elevated runner only | no |
| Uninstall | nothing to remove | delete the task, journal its XML | delete the value | delete the service | nothing |
| Security surface | none new | a logon persistence (may alert an EDR) | a logon persistence | a system service | the client's tree |

- **O1, manual foreground (current).** No right needed, nothing persistent, a proven stop. In exchange: a window to
  keep open, a restart at each session, and without it the relays answer "unreachable" and the dashboard and hooks
  are unavailable.
- **O2, Task Scheduler at the user's logon.** A logon trigger bound to the current user's SID, an interactive token,
  least privilege, no stored password. Created by the system `schtasks.exe` from an XML document rendered by the
  standard library, read back as XML, started on demand. Rejected variants: the PowerShell ScheduledTasks module (C9)
  and COM through pywin32 (C1). Defaults to set explicitly in the XML (Microsoft defaults, **to verify**): an
  execution time limit of 72 hours by default (to be disabled); no start on battery by default (both battery
  settings to be cleared); a lower priority by default (to be measured); the "ignore new" policy for multiple
  instances; restart on failure (the counterpart of launchd `KeepAlive` and systemd `Restart=always`); the working
  directory set to the ops directory. Unknown: creation by a standard account and under a group policy (Q5bis); the
  effect of ending a task (whole process tree or one process); what happens at sign-out and shutdown to a process
  without a console (**to verify**, then measure); whether a window appears at start.
- **O2-bis, the user's Run key or Startup folder.** `winreg` is in the standard library and no elevation is needed;
  but there is no restart on failure, the user can disable it, and the length of the command line is to verify. It is
  the fallback if Q5bis fails.
- **O3, a Windows service.** `sc.exe` alone cannot host `python.exe`, which does not speak the service control
  protocol (start error 1053, **to verify**). A host is needed: a large ctypes host of our own
  (`StartServiceCtrlDispatcherW`), `pythonservice.exe` of pywin32 (C1, DLLs in the environment, the isolated launcher
  E7), or NSSM or WinSW (third-party binaries outside the locked closure and outside gates P4 and P9, antivirus false
  positives; maintenance state **to verify**). Elevation is required, and the account is either LocalSystem or a
  virtual account (incompatible with C3) or the user's account with a stored password and the "log on as a service"
  right. In its favour: a clean stop by the service control manager and a start before logon (of no value for a
  personal memory). Rejected for 4.5.0; to reopen with a team or company mode.
- **O4, a server started on demand by the relay.** No right needed, nothing persistent; but the server would be born
  in the process tree, often the Job Object, of the MCP client, and die with it (breakaway from the job to measure for
  each client); races between relays (arbitrated by the lease and the bind, at the cost of a complex recovery); a
  warm start longer than the initialization delays of clients (the relay prefetches the catalog within 5 s); handles
  inherited from the stdio pipes that can block the client; the contract of the relay changes ("nothing was sent", no
  replay, the identity checks of 4.4.0); impossible to qualify in CI. Rejected (a later opt-in at most).

## 4. Recommendation for 4.5.0

**O2 as an opt-in**; the foreground stays the default until the proof on a standard account. Sketch of a design, for
review, not a commitment:

- A manager `WindowsLogonTask` in `ops/service.py`, with the interface of `Launchd` and `SystemdUser`: kind
  `windows-task`; a private definition in the ops directory (the recorded environment, paths only, never the token);
  the XML rendered from it and its digest in the installation record; `read_environment` wired to
  `serve.installation_settings`.
- `cell._service_manager`: presence of the system `schtasks.exe` only (absolute path), as for launchd.
- A managed mode of `serve`: no console; the child's standard error appended to `logs/server.err` through a private
  `_winfs` open; the child in a `JobChild`, so that no orphan survives the end of the task; a stop channel by a named
  kernel event in the session namespace, with a DACL for the user's SID only, awaited in steps of 0.5 s and leading to
  the same clean stop as `SIGBREAK` (alternative to measure: attaching to a console and generating the control
  event); a `memory-os-admin stop` command; no new HTTP endpoint.
- Attestation: the XML read back and compared after canonicalization (otherwise "foreign or different"); the process
  attributed by `/ready` and `/health`, with its parent and creation time read on its handle
  (`_winfs.ProcessHandle`), and the lease held.
- Uninstall and undo: the XML goes to the private journal, then the task is deleted; the lease and the port are read
  again.
- `doctor`: a WARN when the task targets an interpreter that no longer exists.
- Backups: `backup._manager` wired to the new manager (pause by disabling the task, to measure).
- Scheduled backup and health jobs on Windows (parity with macOS): a separate decision.

## 5. Qualification plan (4.5.0)

- Measurements M1 to M8 in `windows-dev.yml`, without gate value, each push on a separate go, artifacts kept 7 days:
  - M1 create, read back, run, end and delete a task from XML;
  - M2 the XML read back is stable once canonicalized;
  - M3 stop by the named event: exit code 0 within the bound, with a WAL reader;
  - M4 the effect of ending the task on `serve` and its job: no orphan, store intact;
  - M5 restart on failure;
  - M6 no time limit, battery settings;
  - M7 creation by a standard local account, if feasible (precedent: the adverse account of W6);
  - M8 reading of the lease and the port, during and after.
- A manual, non-blocking run on a Windows 11 desktop with a standard account (real logon trigger, no window,
  sign-out and shutdown followed by an integrity check of the store, group policy, Defender), reported like the
  manual SSH run of 4.4.0.
- Gates: a new native module (its `test_windows_*` tests removed at the end of the module on POSIX, without marker or
  skip) plus portable decision tests (XML rendering and reading, a fake `schtasks` like the fake `systemctl` of the
  service tests); a new `windows-dev.yml` step; an extension of P5W for the task, and of P3 (the task visible in the
  preview, nothing written before the answer). `v4/tests/test_service_windows_430.py` stays unchanged.
- Limits to declare: a runner is an administrator without an interactive logon session; Windows Server only.

## 6. Uninstall, upgrade, downgrade

- Removal is journaled (the XML kept privately), and the manual command to remove the task is printed when the
  product cannot prove the task is its own.
- A 4.4.x installation has no task: nothing to migrate.
- Going back from 4.5.0 to 4.4.x would leave a task that 4.4.x does not know: 4.5.0 must warn before, and `doctor`
  must flag a task that targets a removed environment (it would fail at every logon).
- A task that targets an environment must be removed before that environment.

## 7. What 4.4.0 ships

This document only, plus a line in the changelog and a declared limit in the release notes and the README. No code,
test, CI step, nor any change of `FOREGROUND_NOTICE`, of `doctor` or of the installers. The Windows classifier
declared in 4.4.0 (`Operating System :: Microsoft :: Windows`) covers the Windows cell as it is: it implies no
managed service.

## 8. Open questions (for the maintainer)

- Q1 Principle for 4.5.0: O2 as an opt-in, the foreground staying the default until the proof on a standard account;
  O2-bis as the fallback if a standard account or a group policy prevents the logon task (Q5bis).
- Q2 Stop channel of the managed mode: a named kernel event (recommended, after M3) or the console control event.
- Q3 Scheduled backup and health jobs on Windows, and the `backup._manager` gap: the same 4.5.0 scope or a separate
  one.
- Q4 A Windows 10 or 11 desktop machine with a standard account for the manual run: without it, the "standard
  account" limit stays declared in 4.5.0.
- Q5 A manual recipe for users before qualification: not recommended (it stays a measurement protocol here).

## 9. Sources to verify

Before any text of this study becomes a product text, the following are checked against primary sources (Microsoft
documentation), on a separate go for network access: the defaults of the Task Scheduler schema (time limit, battery,
priority, multiple instances, restart on failure); the XML import and export of `schtasks`; the console control
events at sign-out and shutdown for processes with and without a console; the start error of a non-service program
under the service control manager; the state and licence of NSSM and WinSW.
