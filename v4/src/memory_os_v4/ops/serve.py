"""4.1.3 Lot 3: ``memory-os-admin serve``, the shared service in the FOREGROUND, without launchd or systemd.

For machines and environments without a supported service manager (a container, WSL2, a terminal session), and the
only mode allowed on an unqualified platform (decision D7).

* The environment is the one quickstart writes into a service definition (``quickstart._service_plan`` without a
  manager): store, token file, loopback URL, backend, profile and resources. Nothing is written by ``serve``.
* What quickstart checks before installing is checked before starting: the cell (or the explicit
  ``--allow-unqualified-platform``), the qualified runtime and build, the existing private token (never created
  here), the provisioned resources of the profile.
* POSIX: the process is then REPLACED by the server (``os.execve``): it listens on 127.0.0.1 only, handles SIGINT and
  SIGTERM itself (clean shutdown, engine closed, writer lease released) and its exit code is the command's.
* Windows (4.3.0, W4; contract 4.3.0 E5, E6, D11): ``execve`` does not replace a process there. The server is started
  as ONE child in a new process group (``CREATE_NEW_PROCESS_GROUP``), with the same argv and environment, and
  ``serve`` stays in the foreground until it exits (``run_foreground_windows``):

  - Ctrl+C (``SIGINT``) and Ctrl+Break (``SIGBREAK``) received by ``serve`` are FORWARDED to the child's group as
    ``CTRL_BREAK_EVENT`` (a ``CTRL_C_EVENT`` cannot be limited to a process group, and a child of a new group ignores
    Ctrl+C); the server stops cleanly on it (uvicorn, then the engine is closed, the writer lease released). A
    console Ctrl+Break reaches both processes: the second delivery is harmless (uvicorn forces an exit only on a
    repeated SIGINT, never forwarded). ``serve`` never kills the child: it waits for its own exit.
  - Exit code (D11, documented product code): the child's code is the command's, except after a forwarded stop, where
    ``UVICORN_SIGNAL_EXIT`` (3: the C runtime's ``_exit(3)`` when uvicorn re-raises the captured ``SIGBREAK`` with
    the default action) is read as a stop on a signal and becomes ``SIGNAL_STOP_EXIT`` (only when a stop was
    actually FORWARDED to the running child: a failed forwarding, or an event that came after the child's exit, keeps
    the child's 3; Codex W4 r1, point 4) (0: a requested stop is a
    clean stop, as SIGINT/SIGTERM on POSIX). The server itself turns that re-raised ``SIGBREAK`` into a clean exit 0
    (``server._exit_cleanly_on_stop_signals``), so 3 only comes from a server without that handler.
  - E6: every wait of ``serve`` on Windows is a ``wait(timeout=WAIT_STEP)`` of at most 0.5 s, never a blocking
    ``wait()``: a signal does not interrupt a blocking call on Windows (W0: a ``SIGBREAK`` handler ran only at the end
    of a 20 s ``time.sleep``), so the forwarding handler runs within ``WAIT_STEP`` of the event.
  - E5: a reader holding the WAL pair can delay the stop AT MOST by the busy timeout of the store's SQLite
    connection (``WAL_WAIT_SECONDS`` = 5 s, ``sqlite_store``: ``busy_timeout=5000``): a BOUND, not a delay the stop
    goes through. Measured on windows-2025 (``test_service_windows_430.py``): with a reader holding a read transaction
    the stop took about 0.4 s (the product's close runs no explicit checkpoint; the 5.4 s of W0 came from the
    ``wal_checkpoint(TRUNCATE)`` of its witness application); the server exits anyway and leaves the WAL and SHM files
    to the reader, which removes them when it ends. The test bound is ``WAL_WAIT_SECONDS + STOP_MARGIN_SECONDS``. A
    reader never prevents the stop.
* Inherited ``MEMORY_V4_*`` variables are dropped: only the installation's own environment reaches the server.
  Declared exception, as for ``quickstart``: an explicit ``MEMORY_V4_CL100K_PATH`` is honoured by the provisioning
  plan (``provision.plan``) and written into the server environment, so the server uses the table the operator named.
  Declared exception (4.4.0, I9, arbitrage R5): the log variables ``MEMORY_V4_LOG_LEVEL``, ``MEMORY_V4_LOG_FILE``
  (``-``: standard error, e.g. for ``docker logs``), ``MEMORY_V4_LOG_MAX_BYTES`` and ``MEMORY_V4_LOG_BACKUPS``
  (``logfile.ENV_NAMES``, none secret) are handed to the server as they are when present, and shown in ``server_env``;
  the server validates them (an invalid value refuses its start).
* The installation is the one quickstart set up: when a service definition exists, its RECORDED environment (store,
  token file, URL, ops directory) is used; otherwise the same new-install rule as quickstart
  (``quickstart.settings_for_install``) chooses the store. The build is attested in every case, including
  ``--allow-unqualified-platform`` (which waives the platform cell only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from .. import _winfs

# 4.3.0, W4 (contract 4.3.0 E5, E6, D11): the foreground child of ``serve`` on Windows.
UVICORN_SIGNAL_EXIT = 3           # C runtime _exit(3): uvicorn re-raised the captured SIGBREAK, default action
SIGNAL_STOP_EXIT = 0              # the documented product code of a stop on a signal (a requested stop is clean)
WAIT_STEP = 0.5                   # E6: no wait of serve on Windows is longer (a signal does not interrupt one)
WAL_WAIT_SECONDS = 5.0            # E5: busy timeout of the store connection (sqlite_store: busy_timeout=5000)
STOP_MARGIN_SECONDS = 3.0         # E5: the stop ends within WAL_WAIT_SECONDS + STOP_MARGIN_SECONDS of the event
CREATE_NEW_PROCESS_GROUP = 0x0000_0200   # Win32 process creation flag (subprocess.CREATE_NEW_PROCESS_GROUP)

UNQUALIFIED_ENV = "MEMORY_V4_PLATFORM_UNQUALIFIED"
UNQUALIFIED_WARNING = ("WARNING: unqualified platform ({label}): Memory OS AI makes no qualification claim here; "
                       "lexical profile, foreground `serve` only, no service installed. Report problems with the "
                       "platform named.")


class ServeRefused(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def plan(settings, *, profile=None, allow_unqualified=False, home=None, environ=None, detected=None,
         python=None, container_listen_all=False, container=None) -> dict:
    """The exact foreground command (argv, env) of this installation, or ``ServeRefused``. Writes nothing."""
    from . import cell, provision, qualified_runtime, quickstart
    from .auth import read_token
    from .. import readiness
    from ..sqlite_store import MIN_SQLITE

    home = Path(home) if home is not None else Path.home()
    environ = os.environ if environ is None else environ
    python = python or str(Path(sys.executable).absolute())
    notices: list[str] = []
    if container_listen_all:
        from ..http_security import in_container
        if not (in_container() if container is None else container):
            raise ServeRefused("container_listen_outside_container", "--container-listen-all is accepted only inside "
                               "a container (/.dockerenv or /run/.containerenv); the loopback rule is unchanged here")
    detected = cell.detect() if detected is None else detected
    settings = installation_settings(settings, home)
    installed = quickstart._installed_profile(settings, home)
    effective = profile or installed
    if effective is None:
        raise ServeRefused("setup_profile_required", "pass --profile lexical or --profile semantic; no default")
    if installed and profile and installed != profile:
        raise ServeRefused("setup_profile_conflict", f"this installation is {installed}; --profile {profile} refused")
    unqualified = not detected.get("retained")
    if unqualified:
        if not allow_unqualified:
            raise ServeRefused("runtime_unqualified", f"{detected.get('refusal') or 'unretained platform cell'}; "
                               "add --allow-unqualified-platform to run the lexical profile in the foreground anyway")
        if effective != "lexical":
            raise ServeRefused("platform_unqualified_lexical_only",
                               "--allow-unqualified-platform accepts the lexical profile only")
        if not detected.get("sqlite_ok"):
            raise ServeRefused("sqlite_too_old", f"SQLite >= {'.'.join(map(str, MIN_SQLITE))} is required, even on "
                               f"an unqualified platform (loaded: {detected.get('sqlite_version')})")
        if sys.version_info < (3, 11):
            raise ServeRefused("python_too_old", "Python >= 3.11 is required")
        if detected.get("implementation") != "cpython":
            raise ServeRefused("python_not_cpython", "CPython is required (sqlite3 extension and locks)")
        notices.append(UNQUALIFIED_WARNING.format(label=detected.get("label") or "unknown"))
    identity = readiness.build_identity()
    if identity.get("identity_source") != "embedded_descriptor" or not identity.get("commit") \
            or identity.get("source_dirty"):
        raise ServeRefused("build_unqualified", "install a qualified wheel; source/env identity is insufficient "
                           "(--allow-unqualified-platform waives the platform cell, never the build)")
    if not unqualified:
        acceptance = cell.acceptance(detected, profile=effective)
        if not acceptance["ok"]:
            raise ServeRefused(acceptance["code"], acceptance["message"])
        runtime = qualified_runtime.inspect_current(profile=effective, extras=("ops", "brief"),
                                                    cell_id=detected["cell_id"])
        if not runtime["ok"]:
            raise ServeRefused("runtime_unqualified", "installed package versions differ from the cell lock: "
                               + ", ".join(sorted(runtime.get("mismatches") or {})))
    try:
        token = read_token(settings.token_file)
    except (OSError, ValueError) as exc:
        raise ServeRefused("token_unsafe", f"{settings.token_file}: {exc}") from None
    if token is None:
        raise ServeRefused("token_missing", f"no token file at {settings.token_file}; create it first with "
                           "`memory-os-admin token create` (serve never creates one)")
    try:
        resources = provision.plan(resources=("cl100k",)) if effective == "lexical" else provision.plan()
        if (effective == "semantic" and not resources["ready"] and not resources["download_bytes"]
                and resources["cache_source"] == "private"):
            # A verified local model: the server copies it into its own cache when it starts (``own_local_model``).
            source = resources["local_copy_from"]
            resources = {**resources, "ready": True,
                         "env": {**resources["env"], **({"HF_HUB_CACHE": source} if source else {})}}
    except provision.ProvisionError as exc:
        raise ServeRefused("resources_refused", str(exc)) from None
    if not resources["ready"]:
        raise ServeRefused("resources_missing", "provision the resources of the profile first "
                           "(`memory-os-admin provision`); serve downloads nothing")
    try:
        service = quickstart._service_plan(settings, home, python, resources["env"], backend=None,
                                           profile=effective, manager=None)
    except quickstart.QuickstartError as exc:
        raise ServeRefused(getattr(exc, "code", None) or "serve_refused", str(exc)) from None
    from .. import onnx_embed
    if effective == "semantic" and onnx_embed.named(environ.get("MEMORY_V4_EMBED_MODEL")):
        notices.append("WARNING: MEMORY_V4_EMBED_MODEL names the experimental ONNX encoder, which serve does not start: "
                       "the PyTorch encoder is used, and a store written with ONNX is encoded again "
                       "(v4/docs/ONNX_ENCODER_v1.md)")
    env = {key: value for key, value in environ.items() if not key.startswith("MEMORY_V4_")}
    env.update(service["env"])
    from ..logfile import ENV_NAMES as LOG_ENV_NAMES
    from ..telemetry import ENV_NAMES as TELEMETRY_ENV_NAMES        # 4.5.0 (Lot 4)
    log_env = {key: environ[key] for key in (*LOG_ENV_NAMES, *TELEMETRY_ENV_NAMES)
               if key in environ}   # 4.4.0 (I9, R5): declared exception
    env.update(log_env)
    argv = list(service["argv"])
    if unqualified:
        env[UNQUALIFIED_ENV] = "1"
    if container_listen_all:
        # D8: listen on every interface of the CONTAINER; clients still use the loopback URL, the host publishes
        # 127.0.0.1:<same port>, Host/Origin stay restricted to loopback authorities, the token file stays 0600.
        from ..http_security import CONTAINER_LISTEN_ENV
        env[CONTAINER_LISTEN_ENV] = "1"
        argv[argv.index("--host") + 1] = "0.0.0.0"  # noqa: S104 - inside a container only, explicit option
        notices.append("container: listening on 0.0.0.0 inside the container only; publish it on the host as "
                       f"127.0.0.1:{settings.port}:{settings.port} (Host/Origin stay restricted to loopback)")
    return {"ok": True, "profile": effective, "cell": detected.get("cell_id"), "cell_label": detected.get("label"),
            "unqualified": unqualified, "argv": argv, "env": env,
            "server_env": {k: env[k] for k in (*service["env"], *log_env, *([UNQUALIFIED_ENV] if unqualified else []),
                                               *(["MEMORY_V4_CONTAINER_LISTEN_ALL"] if container_listen_all else []))},
            "notices": notices}


def installation_settings(settings, home: Path):
    """The settings of THIS installation: the recorded environment of its service definition when there is one,
    otherwise quickstart's new-install rule. Nothing is written."""
    from dataclasses import replace
    from . import quickstart
    from . import service as managers

    manager = managers.host_manager()
    label = settings.service_label or "local.memory-os-v4"
    if manager is not None:
        path = manager.definition_path(label, home)
        if path.is_file() and not _winfs.is_link(path):
            try:
                recorded = manager.read_environment(path)
            except (OSError, ValueError, AttributeError) as exc:
                raise ServeRefused("service_definition_unreadable", f"{path}: {type(exc).__name__}") from None
            keys = ("MEMORY_V4_DIR", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_URL", "MEMORY_V4_OPS_DIR")
            if not isinstance(recorded, dict) or not all(isinstance(recorded.get(k), str) for k in keys):
                raise ServeRefused("service_definition_unreadable", f"{path}: incomplete recorded environment")
            return replace(settings, store_dir=Path(recorded["MEMORY_V4_DIR"]),
                           token_file=Path(recorded["MEMORY_V4_TOKEN_FILE"]), url=recorded["MEMORY_V4_URL"],
                           ops_dir=Path(recorded["MEMORY_V4_OPS_DIR"]))
    settings, _ = quickstart.settings_for_install(settings, home=home)
    return settings


def main(args, settings) -> int:
    try:
        result = plan(settings, profile=args.profile, allow_unqualified=args.allow_unqualified_platform,
                      container_listen_all=args.container_listen_all)
    except ServeRefused as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": str(exc)}), file=sys.stderr)
        return 2
    for notice in result["notices"]:
        print(notice, file=sys.stderr)
    if args.dry_run:
        # Paths and flags only: the token value is never read into the plan.
        print(json.dumps({key: result[key] for key in ("ok", "profile", "cell", "cell_label", "unqualified",
                                                       "argv", "server_env")}, indent=1, sort_keys=True))
        return 0
    sys.stdout.flush()
    sys.stderr.flush()
    if _winfs.WINDOWS:
        return run_foreground_windows(result["argv"], result["env"])
    os.execve(result["argv"][0], result["argv"], result["env"])   # noqa: S606 - the argv of our own plan, no shell; never returns
    return 1  # pragma: no cover


def exit_code_windows(code: int, *, stop_requested: bool) -> int:
    """The command's exit code for the child's ``code`` (D11): after a stop forwarded to the running child
    (``stop_requested``: a forwarding that SUCCEEDED, never a mere request), 0 and
    ``UVICORN_SIGNAL_EXIT`` are a stop on a signal (``SIGNAL_STOP_EXIT``); any other code is the child's, as a signed
    32-bit value (an NTSTATUS such as 0xC000013A is returned as the same 32 bits)."""
    if stop_requested and code in (0, UVICORN_SIGNAL_EXIT):
        return SIGNAL_STOP_EXIT
    return code - (1 << 32) if code > 0x7FFF_FFFF else code


def run_foreground_windows(argv, env, *, popen=None, signals=None, kill=None, step: float = WAIT_STEP,
                           on_forward=None) -> int:
    """Windows: run the server as one child of a new process group, forward Ctrl+C/Ctrl+Break, return its code.

    The handlers are installed BEFORE the child exists (a stop requested while it starts is forwarded as soon as it
    exists). They are restored only when the child could not be started; once it ran they STAY installed until this
    process exits (it returns to exit): a console Ctrl+Break reaches every process of the console, and its delivery to
    ``serve`` may come after the child already stopped on it; with the default action restored, that late delivery
    ended ``serve`` with STATUS_CONTROL_C_EXIT instead of the documented code (run 46610754512). ``popen``,
    ``signals``, ``kill`` and ``on_forward`` (called with the signal number after each forwarding) are injected by
    the tests; ``step`` is at most ``WAIT_STEP`` (E6). A forwarding that fails is reported by listed class name and
    Windows error number only (``"OSError (winerror 6)"``, 4.4.0 #234, ``diagnostics.os_error_label``)."""
    import signal as signal_module
    import subprocess

    from .diagnostics import os_error_label

    signals = signals or signal_module
    popen = popen or subprocess.Popen
    kill = kill or os.kill
    if not 0 < step <= WAIT_STEP:
        raise ValueError(f"step must be in (0, {WAIT_STEP}]")
    state = {"child": None, "requested": [], "forwarded": 0, "errors": []}

    def forward():
        try:
            kill(state["child"].pid, signals.CTRL_BREAK_EVENT)
            state["forwarded"] += 1
        except OSError as exc:          # nothing else is tried: the child is never killed by serve
            state["errors"].append(os_error_label(exc))

    def handler(signum, frame):
        state["requested"].append(signum)
        if state["child"] is not None and state["child"].poll() is None:
            forward()
            if on_forward is not None:
                on_forward(signum)

    previous = {signum: signals.signal(signum, handler) for signum in (signals.SIGINT, signals.SIGBREAK)}
    try:
        child = popen(argv, env=env, creationflags=CREATE_NEW_PROCESS_GROUP)
    except BaseException:
        for signum, before in previous.items():
            signals.signal(signum, before)
        raise
    state["child"] = child
    if state["requested"] and not state["forwarded"] and child.poll() is None:
        forward()                      # requested while the child was being created
    while True:
        try:
            code = child.wait(timeout=step)
            break
        except subprocess.TimeoutExpired:
            continue
    if state["errors"]:
        print(json.dumps({"ok": False, "code": "serve_stop_not_forwarded", "errors": state["errors"]}),
              file=sys.stderr)
    return exit_code_windows(code, stop_requested=state["forwarded"] > 0)


def writer_lease_state(store_dir) -> str:
    """4.3.0, W4 (decision on requirement 5): whether a server holds the writer lease of ``store_dir``, read only.

    ``absent`` (no ``writer.lock``: no server ever opened this store), ``held`` (another process holds the lease: a
    running server, e.g. a foreground ``serve``), ``free``, or ``unknown`` (a link, not a regular file, unreadable:
    callers refuse). ``writer.lock`` is opened for reading without following a link and a SHARED non-blocking lock is
    tried, then released at once: a reader's shared lock never looks like a server, and nothing is written."""
    path = Path(store_dir) / "writer.lock"
    try:
        if not path.exists() and not _winfs.is_link(path):
            return "absent"
        if _winfs.is_link(path) or not path.is_file():
            return "unknown"
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW)
    except OSError:
        return "unknown"
    try:
        try:
            _winfs.lock(fd, shared=True)
        except BlockingIOError:
            return "held"
        except OSError:
            return "unknown"
        _winfs.unlock(fd)
        return "free"
    finally:
        os.close(fd)
