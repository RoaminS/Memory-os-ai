# Windows: start the server at logon (experimental, not qualified)

Since 4.5.0, on request only. **The qualified mode on Windows is still the foreground**: `memory-os-admin serve`, or the
proof that `quickstart --apply` makes with a temporary server. Nothing here runs unless you type it, and no installer
creates the task.

**Status: experimental, not qualified.** The decisions are tested on every system with a simulated Task Scheduler. The
native tests (`.github/workflows/windows-task.yml`) had not run yet when this page was written. Whatever their result,
a hosted runner cannot show a real logon, a sign-out, a shutdown, battery, a group policy, an endpoint protection,
Windows 10 or Windows 11.

## Use

```powershell
$admin = "$HOME\.memory-os\venv\Scripts\memory-os-admin.exe"
& $admin logon-task create --profile lexical            # preview: writes nothing, shows the exact task
& $admin logon-task create --profile lexical --apply    # --expect-plan <plan_digest> binds it to that preview
& $admin logon-task start --apply                       # now, without waiting for the next logon
& $admin logon-task status
& $admin logon-task stop --apply                        # or: restart --apply
& $admin logon-task remove --apply                      # the server must be stopped; your memories stay
```

Each command prints one JSON object. Without `--apply`, nothing changes.

## What is created

- One Task Scheduler task in the root folder, `memory-os-ai.<label>.<8 hex digits>`: at the logon of **your** account,
  with your interactive token, least privilege, no password, no administrator right, no time limit. It is not a Windows
  service: nothing runs while you are signed out.
- One private file, `logon-task.json`, in the operations directory (`%USERPROFILE%\.local\state\memory-os` by default): the
  command and settings of the server. It holds the **path** of the token file, never the token; neither does the task.
- The task runs the windowless interpreter of your environment. It supervises one server: it starts it, starts it
  again if it ends by itself (after 10 seconds, doubled up to 5 minutes), and writes to `logs\server.err`.

## What protects it

- A name already taken is refused; nothing is ever replaced.
- After creation the task is read back and compared field by field, its owner and rights included. From then on, a task
  that is not exactly ours is reported and **never started or removed**: `status` names the fields that differ.
- The task carries the SHA-256 of its definition file: a file changed afterwards starts nothing.
- A program that another account could change is refused, and the reason names the folder and the account. `Program
  Files`, your profile and the folders of `uv` (its junctions included) are accepted as long as only you, the system and
  the administrators may write there.
- The operations directory itself may be readable by other accounts (installations made before 4.5.0 let it inherit the
  rights of your profile), but it must be a real folder, belong to you, the system or the administrators, and nobody else
  may write, create, delete or replace anything there. What it holds stays strictly private, reading included: `logs`,
  the definition, the records and `logon-task.removed`. Otherwise `create` refuses (`private_directory_unsafe`), names the
  folder and the account, and changes no permission. A new installation creates that directory private.
- If what Windows registered is not exactly what was asked, the task is left as it is: not attested and not changed. Its
  definition is withdrawn, which only keeps our supervisor from running; the task itself stays registered and, unless
  Windows disabled it, runs at each of your logons whatever command it holds. `create` says so (`left_in_scheduler`,
  `left_active`), and `status`, `doctor` and `uninstall` keep reporting it until you remove it by hand.
- `start` reads the task again after waiting for the Task Scheduler, right before it asks it to run: a task replaced or
  changed during that wait is refused and never started.
- `uninstall` refuses while the task exists, and says which commands remove it. `quickstart --undo` does not touch the
  task: it says that it remains.

## How it stops

The server has no window, so there is no Ctrl+C. `stop` sets a named kernel event that only your account may open; the
supervisor then sends the server the same Ctrl+Break as `serve` does, and the stop is confirmed by the end of the
processes, the release of the store, the free port, and the Task Scheduler itself reporting no running instance. A start is
confirmed by new processes (number and creation date) and by the answer of that very server. This opens no network endpoint and needs no new dependency. After
30 seconds without an end, the supervisor ends the server by force and says so (`exit_code` 5); SQLite then recovers its
log at the next start. `clean` is true only when the server ended as asked; `server_exit_code` is its own code. "End task" in the Task Scheduler, a sign-out or a shutdown also end it without the clean stop: prefer `stop`.

## Limits

- After an update into another environment: `stop`, `remove` with the old one, `create` with the new one. `doctor` warns
  when the interpreter of the task no longer exists. Before going back to 4.4.1 or earlier, remove the task: those
  versions do not know it.
- Uninstalling by deleting the environment leaves a task that fails at each logon. Remove it first, or by hand:
  `schtasks /Delete /TN "<name shown by status>"`.
- `logs\server.err` is put aside as `server.err.1` when it exceeds 5 MiB, before the next start of the server.
- Backups are not scheduled on Windows. A SQLite store is backed up without a stop
  (`memory-os-admin backup --backend sqlite --online --apply`); the older JSONL backup that stops the service is refused.
- A company policy may forbid the creation of tasks: the refusal is reported (`logon_task_access_denied`) and the
  foreground remains.
