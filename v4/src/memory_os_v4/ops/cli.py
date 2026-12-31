"""``memory-os-admin`` — operate a local memory-os-v4 ALPHA (see docs/OPERATIONS.md).

token create                 create the 0600 bearer-token file if missing (never printed)
backup-key create            create the 0600 SQLite backup key if missing (never printed; key id shown)
health [--confined]          daily health report (exit 1 on anomaly)
doctor [--json|--store-only]  read-only installation checks or local store counters
backup [--no-stop]           JSONL store: encrypted, consistent backup (stops/restarts the service);
                             SQLite store: backup --backend sqlite --online --apply (S4; needs the backup key)
restore-drill [--no-server]  decrypt latest backup in a temp dir, verify manifest, serve it on a temp port
hook session-start|stop-nudge   Claude Code hooks (stdin JSON → stdout JSON)
setup [--write-launchd DIR]  print client configs (the registry, then fragments to paste), hooks and launchd jobs
quickstart --profile P       guided install: preview by default, --apply to write, --undo STAMP [--with-service]
uninstall [--apply]          remove our client entries and our service; never deletes data
ui [--no-open] [--project P]  local dashboard on 127.0.0.1 (one-time link; the token never reaches the browser)
snippet TARGET               print a text to paste on stdout; writes nothing, installs no hook, never the token:
                             agents-md (shared-memory rules for a project's AGENTS.md; reads no setting) or
                             hermes|goose|opencode|cline|librechat|anythingllm|lm-studio|jan|cherry-studio|llama-cpp|stdio
                             (MCP fragment of a client configured by hand)
export-md --output PATH      one-way, read-only Markdown export of a SQLite store: --project P | --all-projects,
                             [--at ISO]; preview by default, --apply [--replace] writes the file (0600)
bridge prepare|verify        SSH tunnel to a server on another machine (macOS, Linux; runs nothing, never prints the
                             token it reads, declared limit: SSH_BRIDGE_v1.md, section 2):
                             prepare --ssh DEST --server-on remote|local [--port N] prints the exact ssh command;
                             verify [--expect-store-instance-id ID] checks the token file, /health, the server identity
serve [--profile P]          run the shared service in the foreground (no launchd/systemd); loopback only
provision [--apply]          preview pinned resources; no download without --apply --download-approved
purge --item ID|--project P   offline physical erasure in a SQLite store: preview by default, --apply --confirm SHA256;
                             --resume applies recorded purges to an older copy put back (docs/OPERATIONS.md, RB-07)
journal-prune --before ISO   offline SQLite journal maintenance: preview by default, --apply
logon-task ACTION [--apply]  Windows only, experimental, not qualified: start the server at this user's logon
                             (create, status, start, stop, restart, remove; a preview without --apply)
audit-naive-times [--tz Z]   read-only: items a pre-4.1.3 server may have dated from a naive local date
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from urllib.parse import urlsplit
from pathlib import Path

from .settings import URL_RULE, OpsSettings
from .. import _winfs


def _print_json(obj) -> None:
    # 4.3.0, W4 (run 46602778941): on Windows a redirected stdout outside UTF-8 mode is the ANSI code page (cp1252),
    # which cannot encode e.g. "\u2192" in the uninstall plan: the JSON is printed ASCII-escaped there (same data).
    print(json.dumps(obj, indent=1, ensure_ascii=True if _winfs.WINDOWS else False))


def cmd_serve(args, s: OpsSettings) -> int:
    from .serve import main
    return main(args, s)


def cmd_logon_task(args, s: OpsSettings) -> int:
    """4.5.0 (Lot 7): the Windows logon task, on request; one JSON object on stdout."""
    from .service_windows import main
    return main(args, s)


def cmd_ui(args, s: OpsSettings) -> int:
    """4.4.0 (Lot 3, D7, A16): the local dashboard; a refusal before service is one JSON object on stdout."""
    from .admin_ui import UiRefused, main
    from .diagnostics import exception_label
    try:
        return main(args, s)
    except UiRefused as exc:
        _print_json({"ok": False, "code": exc.code, "error": exc.message})
        # 4.4.0 (Lot 5, P3): an invalid relay timing variable exits 2, as in the relay and the bridge.
        return 2 if exc.code == "relay_settings_invalid" else 1
    except Exception as exc:  # noqa: BLE001 - never a traceback or a message of a foreign exception
        _print_json({"ok": False, "code": "ui_failed", "error": exception_label(exc)})
        return 1


def _ui_project(value: str) -> str:
    if not 1 <= len(value) <= 512 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise argparse.ArgumentTypeError("a project of 1 to 512 characters, without control characters")
    return value


def _absolute_python() -> str | None:
    """The running interpreter as an absolute path (as quickstart and uninstall write it), for the fragments of
    ``snippet`` and of ``setup`` section 1b; None when Python does not know it (the fragment is then refused)."""
    return str(Path(sys.executable).absolute()) if sys.executable else None


def cmd_snippet(args) -> int:
    """4.4.0 (Lot 4, N1): ``snippet TARGET`` prints a text to paste on standard output and does nothing else: no file
    is written, no hook installed, the token is never read and no connection is opened. Routed BEFORE the settings:
    the rules block (``agents_md.SNIPPETS``) reads no setting at all; a client target (``client_fragments.KEYS``,
    C4) reads them here (URL, token FILE, ops folder) and prints the fragment for THIS machine, where to paste it
    going to standard error. A refusal is one line on standard error, nothing on standard output, exit 2."""
    from .agents_md import SNIPPETS

    if args.target in SNIPPETS:
        sys.stdout.write(SNIPPETS[args.target])
        return 0
    from . import client_fragments
    from .clients import normalize_platform

    try:
        s = OpsSettings.from_env()
    except ValueError:          # MEMORY_V4_URL: a fixed message, never the exception (urlsplit may quote the value)
        print(f"refused: settings_invalid: {URL_RULE}; nothing printed", file=sys.stderr)
        return 2
    platform = normalize_platform()
    try:
        text = client_fragments.render(args.target, s, python=_absolute_python(), platform=platform)
    except client_fragments.FragmentError as exc:
        print(client_fragments.refusal_text(exc), file=sys.stderr)
        return 2
    sys.stdout.write(text)
    sys.stderr.write(client_fragments.help_text(args.target, platform))
    return 0


def _export_project(value: str) -> str:
    from .export_md import valid_project

    if not valid_project(value):
        raise argparse.ArgumentTypeError("a project label of 1 to 512 characters, without control characters, not "
                                         "'*' (every project: --all-projects)")
    return value


def cmd_export_md(args, s: OpsSettings) -> int:
    """4.4.0 (Lot 4, E1-E5): one-way, read-only Markdown export of a SQLite store (``ops/export_md.py``); a preview
    unless ``--apply``. One JSON report on stdout (counts and digests, never a memory text); exit 0, 1 (a refusal)
    or 2 (invalid usage)."""
    from .export_md import exit_status, export

    report = export(s, output=args.output, project=args.project, all_projects=args.all_projects, at=args.at,
                    apply=args.apply, replace=args.replace)
    _print_json(report)
    return exit_status(report)


def cmd_token(args, s: OpsSettings) -> int:
    from .auth import create_token

    try:
        created = create_token(s.token_file)
    except (ValueError, OSError) as exc:  # unsafe/malformed existing file: never overwritten, never printed
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"{'created' if created else 'exists and is valid'}: {s.token_file} (mode 0600, content never printed)")
    return 0


def cmd_backup_key(args, s: OpsSettings) -> int:
    """4.2.0 (D4): create the SQLite backup key explicitly (never as a side effect of a backup)."""
    from .auth import SecretFileError
    from .backup import create_backup_key

    try:
        created, key_id = create_backup_key(s.backup_key)
    except (SecretFileError, ValueError, OSError) as exc:  # unsafe/malformed existing file: never overwritten
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    state = "created" if created else "exists and is valid"
    print(f"{state}: {s.backup_key} (mode 0600, content never printed; key id {key_id})")
    print("Copy this key off this machine now: without it, no backup archive can ever be restored "
          "(compare the key id of the copy with: memory-os-admin backup-key create).")
    return 0


def _provision_onnx(args) -> int:
    from . import provision_onnx
    from .provision import ProvisionError
    try:
        if args.table_path is not None:
            raise ProvisionError("--table-path does not apply to granite-onnx")
        preview = provision_onnx.plan(cache_dir=args.cache_dir)
        result = provision_onnx.apply(preview, download_approved=args.download_approved) if args.apply else preview
        _print_json(result)
        return 0 if result["ok"] else 1
    except (OSError, ValueError, ProvisionError) as exc:
        _print_json({"ok": False, "code": "provision_refused",
                     "error": str(exc) if isinstance(exc, ProvisionError) else type(exc).__name__})
        return 1


def cmd_provision(args, s: OpsSettings) -> int:
    from .provision import ProvisionError, apply, plan
    if args.resources == "granite-onnx":         # 4.5.0: the experimental ONNX encoder, its own set of files
        return _provision_onnx(args)
    try:
        preview = plan(resources=tuple(args.resources.split(",")), cache_dir=args.cache_dir,
                       table_path=args.table_path, local_reuse=True)
        result = apply(preview, download_approved=args.download_approved) if args.apply else preview
        _print_json(result)
        return 0 if result["ok"] else 1
    except (OSError, ValueError, ProvisionError) as exc:
        _print_json({"ok": False, "code": "provision_refused",
                     "error": str(exc) if isinstance(exc, ProvisionError) else type(exc).__name__})
        return 1


def cmd_quickstart(args, s: OpsSettings) -> int:
    from . import quickstart
    from .provision import ProvisionError
    plan = None
    try:
        if args.undo:
            result = quickstart.undo(args.undo, home=Path.home(), with_service=bool(getattr(args, 'with_service', False)))
            if _winfs.WINDOWS:          # 4.5.0 (Lot 7): the undo does not touch the logon task, and says so
                from .service_windows import notice
                kept = notice(s)
                result = {**result, **({'logon_task': kept} if kept else {})}
            _print_json(result)
            restored = all(r['undo'] in {'restored', 'nothing-to-undo'} for r in result['results'])
            return 0 if restored and result.get('ok', True) else 1
        chosen = quickstart.parse_clients_arg(args.clients)
        s, backend = quickstart.settings_for_install(s, backend=args.backend)
        consent = getattr(args, 'replace_existing', None)
        plan = quickstart.prepare(s, clients=chosen, backend=backend, profile=getattr(args, 'profile', None),
                                  replace_existing=tuple(consent.split(',')) if consent else ())
        if args.apply:
            expected = getattr(args, 'expect_plan', None)  # 4.1.3: passed only when given (unchanged call otherwise)
            result = quickstart.apply_install(plan, s, download_approved=args.download_approved, demo=args.demo,
                                              **({'expected_plan': expected} if expected is not None else {}))
            if args.report:
                result = {**quickstart.report(plan), 'ok': result['ok'], 'stage': result['stage'],
                          'stamp': result['stamp'], 'elapsed_s': result['elapsed_s'],
                          'configured': [r['client'] for r in result.get('clients', {}).get('records', [])
                                         if r['status'] in {'applied', 'unchanged'}],
                          'relay_connected': result.get('relay', {}).get('connected', False),
                          'real_client_usage': 'unmeasured',
                          **({'sqlite_attestation': quickstart.attestation_summary(result['sqlite_attestation'])}
                             if result.get('sqlite_attestation') else {})}
        else:
            result = {**quickstart.report(plan), 'ok': plan['ok'], 'stage': 'preview',
                      'writes': 'none', 'blockers': plan['blockers'],
                      'blocker_codes': plan.get('blocker_codes', [])} if args.report else {
                **plan, 'plan_digest': quickstart.plan_digest(plan)}
        _print_json(result)
        return 0 if result['ok'] else 1
    except Exception as exc:
        # Only our own messages are printed; a foreign exception is reduced to a listed class name (§8).
        from .diagnostics import exception_label
        ours = isinstance(exc, (quickstart.QuickstartError, ProvisionError))
        # 4.1.1 §3: a refusal raised after the preflight still reports both SQLite read-back values.
        attested = quickstart.attestation_summary((plan or {}).get('sqlite_attestation'))
        if attested is None and not args.undo:
            # ``prepare`` itself failed: the report still says what THIS interpreter reads back
            # (in-memory check, no process, no write); the target and the server are not known.
            try:
                from . import sqlite_runtime
                attested = quickstart.attestation_summary(
                    sqlite_runtime.attestation(sqlite_runtime.inspect(), python=sys.executable))
            except Exception:
                attested = None
        _print_json({'ok': False, 'code': getattr(exc, 'code', None) if isinstance(exc, quickstart.QuickstartError)
                     else 'quickstart_refused', 'error': str(exc) if ours else exception_label(exc),
                     **({'sqlite_attestation': attested} if attested else {})})
        return 1


def cmd_uninstall(args, s: OpsSettings) -> int:
    """Preview by default; ``--apply`` removes OUR entries and OUR service. Data is never deleted."""
    import subprocess

    from . import uninstall
    from .provision import ProvisionError
    from .quickstart import parse_clients_arg
    try:
        home = Path.home()
        s = uninstall.settings_from_service(s, home)
        chosen = parse_clients_arg(args.clients, None)
        consent = tuple(args.remove_existing.split(',')) if args.remove_existing else ()
        plan = uninstall.plan(s, home=home, python=str(Path(sys.executable).absolute()), run=subprocess.run,
                              clients=chosen, remove_existing=consent)
        result = uninstall.apply(plan, s, home=home, run=subprocess.run) if args.apply else plan
        _print_json(result)
        return 0 if result['ok'] else 1
    except Exception as exc:
        from .diagnostics import exception_label
        from .quickstart import QuickstartError
        ours = isinstance(exc, (uninstall.UninstallError, QuickstartError, ProvisionError))
        _print_json({'ok': False, 'code': getattr(exc, 'code', None) if ours and hasattr(exc, 'code') else 'uninstall_refused',
                     'error': str(exc) if ours else exception_label(exc)})
        return 1


def cmd_health(args, s: OpsSettings) -> int:
    from .health import notify, render, report

    r = report(s, confined=True if args.confined else None)
    print(render(r), end="")
    notify(r)
    return 1 if r["anomalies"] else 0


def cmd_store_doctor(args, s: OpsSettings) -> int:
    import sqlite3
    from .health import scan_store
    try:
        _print_json(scan_store(s.store_dir))
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        _print_json({"ok": False, "error": str(exc)})
        return 1


def cmd_audit_naive_times(args, s: OpsSettings) -> int:
    """4.1.3 D1-c: read-only list of instants a pre-4.1.3 server may have stored from a naive date."""
    import sqlite3
    from .naive_times_audit import audit
    try:
        report = audit(s.store_dir, args.tz)
    except (OSError, sqlite3.Error) as exc:
        report = {"ok": False, "code": "store_unreadable", "error": str(exc)}
    _print_json(report)
    return 0 if report.get("ok") and report.get("complete") else 1   # an incomplete audit is never a success


def cmd_backup(args, s: OpsSettings) -> int:
    if args.backend == "sqlite":
        from .sqlite_backup import backup as sqlite_backup
        if not args.online or args.no_stop:
            _print_json({"ok": False, "code": "invalid_options", "error": "SQLite requires --online, never --no-stop"})
            return 2
        r = sqlite_backup(s, apply=args.apply)
        _print_json(r)
        return 0 if r["ok"] else 1
    if args.online or args.apply:
        _print_json({"ok": False, "code": "invalid_options", "error": "--online/--apply require SQLite S4"})
        return 2
    from .backup import backup

    r = backup(s, stop_service=not args.no_stop)
    _print_json(r)
    return 0 if r["ok"] else 1


def cmd_restore_drill(args, s: OpsSettings) -> int:
    if args.backend == "sqlite":
        from .sqlite_backup import restore_drill as sqlite_drill
        r = sqlite_drill(s, Path(args.archive) if args.archive else None,
                         apply=args.apply, start_server=not args.no_server, reconcile=args.reconcile_forgets)
        _print_json(r)
        return 0 if r["ok"] else 1
    if args.apply or args.reconcile_forgets:
        _print_json({"ok": False, "code": "invalid_options", "error": "--apply requires SQLite S4"})
        return 2
    from .backup import restore_drill

    r = restore_drill(s, Path(args.archive) if args.archive else None, start_server=not args.no_server)
    _print_json(r)
    return 0 if r["ok"] else 1


def cmd_hook(args, s: OpsSettings) -> int:
    from .hooks import HOOKS

    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    try:
        out = HOOKS[args.name](payload, s)
    except Exception:
        return 0  # a hook must never break the client session
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


def _plist(
    label: str,
    argv: list[str],
    *,
    env: dict | None = None,
    keepalive: bool = False,
    hour: int | None = None,
    minute: int = 0,
    weekday: int | None = None,
    nice: int | None = None,
    log: Path,
) -> str:
    def esc(x: str) -> str:
        return x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    parts = [
        f"<key>Label</key><string>{label}</string>",
        "<key>ProgramArguments</key><array>"
        + "".join(f"<string>{esc(a)}</string>" for a in argv)
        + "</array>",
    ]
    if env:
        parts.append(
            "<key>EnvironmentVariables</key><dict>"
            + "".join(f"<key>{esc(k)}</key><string>{esc(v)}</string>" for k, v in env.items())
            + "</dict>"
        )
    if keepalive:
        parts.append("<key>KeepAlive</key><true/><key>RunAtLoad</key><true/>")
    if hour is not None:
        parts.append(
            f"<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hour}</integer>"
            f"<key>Minute</key><integer>{minute}</integer>"
            + (f"<key>Weekday</key><integer>{weekday}</integer>" if weekday is not None else "")
            + "</dict>"
        )
    if nice is not None:
        parts.append(f"<key>Nice</key><integer>{nice}</integer>")
    parts.append(f"<key>StandardErrorPath</key><string>{esc(str(log))}</string>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>\n '
        + "\n ".join(parts)
        + "\n</dict></plist>\n"
    )


def cmd_setup(args, s: OpsSettings) -> int:
    from .auth import create_token
    from .clients import is_macos, normalize_platform, platform_clients, snippet

    macos = is_macos()
    write_launchd = getattr(args, "write_launchd", None)
    if write_launchd and not macos:
        print(
            "refused: --write-launchd is macOS-only (launchd is not available on this OS; "
            "on Linux use `memory-os-admin quickstart --profile lexical` for systemd --user); nothing written",
            file=sys.stderr,
        )
        return 2

    sqlite_jobs = getattr(args, 'sqlite_s4_jobs', False)
    if sqlite_jobs:
        import re
        from ..config import Config
        from ..readiness import build_identity
        try:
            cfg = Config.from_env()
            from .sqlite_limits import configured
            from .storage import policy
            configured()
            policy(0, sqlite=True)
            declared = build_identity()
        except ValueError:
            _print_json({'ok': False, 'code': 'sqlite_s4_not_configured',
                         'error': 'Invalid SQLite backend/build identity configuration; token unchanged'})
            return 2
        commit = declared.get('commit') or ''
        if cfg.store_backend != 'sqlite_s1' or declared.get('source_dirty') or not re.fullmatch(r'[0-9a-f]{40}', commit):
            _print_json({'ok': False, 'code': 'sqlite_s4_not_configured',
                         'error': 'Inactive SQLite templates require explicit sqlite_s1 and qualified build commit; token unchanged'})
            return 2

    from . import provision
    try:
        model_cache, cache_source = provision.model_cache_setting()
    except provision.ProvisionError as exc:
        print(f"refused: {exc}; token unchanged, nothing written", file=sys.stderr)
        return 2
    try:  # one-command installation: the token is created when missing (never printed, never overwritten)
        created = create_token(s.token_file)
    except (ValueError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"# token: {'created' if created else 'exists and is valid'} — {s.token_file} (0600, never printed)")
    py = sys.executable
    # Every NON-secret setting is propagated; the token stays in its 0600 file (only its path is written).
    env = {
        "MEMORY_V4_DIR": str(s.store_dir),
        "MEMORY_V4_URL": s.url,
        "MEMORY_V4_TOKEN_FILE": str(s.token_file),
        "MEMORY_V4_BACKUP_DIR": str(s.backup_dir),
        "MEMORY_V4_BACKUP_KEY": str(s.backup_key),
        "MEMORY_V4_OPS_DIR": str(s.ops_dir),
        "HF_HUB_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
    }
    if sqlite_jobs:
        env.update(MEMORY_V4_STORE_BACKEND='sqlite_s1', MEMORY_V4_BUILD_COMMIT=commit,
                   MEMORY_V4_EMBED_MODEL=cfg.embed_model, MEMORY_V4_DEVICE=cfg.device,
                   MEMORY_V4_HASH_DIM=str(cfg.hash_dim), MEMORY_V4_EMBED_DTYPE=cfg.embed_dtype,
                   MEMORY_V4_EMBED_BATCH_SIZE=str(cfg.embed_batch_size),
                   MEMORY_V4_EMBED_MAX_SEQ_LENGTH=str(cfg.embed_max_seq_length),
                   MEMORY_V4_SQLITE_EMBEDDING_NAMESPACE=cfg.sqlite_embedding_namespace,
                   MEMORY_V4_BM25_PROFILE=cfg.bm25_profile,
                   MEMORY_V4_LEXICAL_GUARD_K=str(cfg.lexical_guard_k))
        for option in ('MEMORY_V4_SQLITE_BACKUP_MAX_BYTES','MEMORY_V4_SQLITE_STORAGE_POLICY'):
            if option in os.environ:
                env[option] = os.environ[option]
    label = s.service_label or "local.memory-os-v4"
    host = urlsplit(s.url).hostname or "127.0.0.1"
    try:
        from ..readiness import build_identity

        identity = build_identity()
    except Exception as exc:  # pragma: no cover - defensive
        identity = {"commit": None, "error": type(exc).__name__}
    qualified_build = bool(identity.get("commit")) and not identity.get("source_dirty")
    if qualified_build and identity.get("identity_source") == "embedded_descriptor":
        env.pop("MEMORY_V4_BUILD_COMMIT", None)
        print("# Qualified embedded descriptor: MEMORY_V4_BUILD_COMMIT is unnecessary (remove old declarations).")
    elif qualified_build:
        env["MEMORY_V4_BUILD_COMMIT"] = identity["commit"]  # non-secret; launchd does not inherit this process env
    else:
        print("# WARNING: no qualified build identity (commit unknown or modified checkout). The generated server "
              "job is NOT qualified: /ready will answer 503 build_unqualified. Install a qualified artifact; "
              "MEMORY_V4_BUILD_COMMIT is only a declarative option for source checkouts.")
    table = os.environ.get("MEMORY_V4_CL100K_PATH")
    if table:
        env["MEMORY_V4_CL100K_PATH"] = table
    # The model cache is always written out, absolute: the service never depends on a default, nor on a cache shared
    # with other projects (HF_HOME only says where the operator's OTHER models are).
    if os.environ.get("HF_HOME"):
        env["HF_HOME"] = os.environ["HF_HOME"]
    env.update(provision._cache_env(model_cache, cache_source))
    state = provision.cache_state(model_cache)
    print(f"# model cache (HF_HUB_CACHE): {model_cache} — "
          + ("ready" if state == "ready" else
             f"{state}: before starting a semantic service run `{provision.PROVISION_COMMAND}` (it copies a verified "
             "local model; add --download-approved to allow the download)"))
    relay_env = {k: env[k] for k in ("MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE")}
    hook_env = "env " + " ".join(
        shlex.quote(f"{k}={env[k]}") for k in ("MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR")
    )
    print("# 1. Connect each AI client through the relay (the relay reads the token file; no secret in configs):")
    os_kind = normalize_platform()
    for client in platform_clients(os_kind):
        if os_kind == "win32":   # 4.3.0, W5 (clients.WINDOWS_OS): the documented windows_path, or the named refusal
            from .clients import windows_setup_text
            print("\n" + windows_setup_text(client, py, relay_env))
            continue
        note = f" — {client.note}" if client.note else ""
        if not client.supported_on(os_kind):
            print(f"\n## {client.name} — not supported on {os_kind} (no path guessed; configure manually)")
            continue
        if os_kind == "linux" and client.xdg_subpath:
            shown_path = f"$XDG_CONFIG_HOME/{client.xdg_subpath} (default ~/{client.linux_path})"
        else:
            shown_path = f"~/{client.path if macos else client.linux_path}"
        print(f"\n## {client.name} ({shown_path}){note}")
        print(snippet(client, py, relay_env))
    # 4.4.0 (C5): the clients configured by hand (client_fragments, C1), with the 3 relay settings of quickstart and the
    # absolute Python; a refusal is shown in its block, never raised. Nothing else is added to the output of setup.
    from . import client_fragments
    print(client_fragments.setup_section(s, python=_absolute_python(), platform=os_kind), end="")
    print("\n# 2. Claude Code hooks (~/.claude/settings.json, merge into 'hooks'):")
    _print_json(
        {
            "SessionStart": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "timeout": 15,
                            "command": f"{hook_env} {shlex.quote(py)} -m memory_os_v4.ops.cli hook session-start",
                        }
                    ]
                }
            ],
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "timeout": 10,
                            "command": f"{hook_env} {shlex.quote(py)} -m memory_os_v4.ops.cli hook stop-nudge",
                        }
                    ]
                }
            ],
        }
    )
    if macos:
        jobs = {
            label: _plist(
                label,
                [
                    py,
                    "-m",
                    "memory_os_v4.server",
                    "--transport",
                    "http",
                    "--host",
                    host,
                    "--port",
                    str(s.port),
                    "--warm",
                ],
                env=env,
                keepalive=True,
                log=s.store_dir / "server.log",
            ),
            f"{label}.backup": _plist(
                f"{label}.backup",
                [py, "-m", "memory_os_v4.ops.cli", "backup"],
                hour=4,
                env={**env, "MEMORY_V4_SERVICE_LABEL": label},
                log=s.ops_dir / "logs/backup.err",
            ),
            f"{label}.health": _plist(
                f"{label}.health",
                [py, "-m", "memory_os_v4.ops.cli", "health"],
                hour=8,
                minute=30,
                env=env,
                log=s.ops_dir / "logs/health.err",
            ),
        }
        if getattr(args, "sqlite_s4_jobs", False):
            jobs[f"{label}.backup"] = _plist(f"{label}.backup",
                [py, "-m", "memory_os_v4.ops.cli", "backup", "--backend", "sqlite", "--online", "--apply"],
                hour=4, nice=15, env=env, log=s.ops_dir / "logs/backup.err")
            jobs[f"{label}.restore-drill"] = _plist(f"{label}.restore-drill",
                [py, "-m", "memory_os_v4.ops.cli", "restore-drill", "--backend", "sqlite", "--apply", "--reconcile-forgets"],
                hour=3, minute=30, weekday=1, nice=15, env=env, log=s.ops_dir / "logs/restore-drill.err")
            print("# SQLite S4 templates only: no activation/migration. Weekly private drill requires current "
                  "authority, qualified build commit and existing offline encoder; no production promotion.")
        if write_launchd:
            out = Path(write_launchd).expanduser()
            out.mkdir(parents=True, exist_ok=True)
            for name, xml in jobs.items():
                (out / f"{name}.plist").write_text(xml)
            print(
                f"\n# 3. launchd jobs written to {out} — copy to ~/Library/LaunchAgents, then "
                f"`launchctl bootstrap gui/$(id -u) <plist>` (after editing a plist: bootout + bootstrap)."
            )
        else:
            print(f"\n# 3. launchd jobs: rerun with --write-launchd DIR ({', '.join(jobs)})")
    else:
        print("\n# 3. service: launchd jobs are macOS-only; on Ubuntu 24.04 arm64 use "
              "`memory-os-admin quickstart --profile lexical` (systemd --user)")
    print("\n# 4. Then check everything: memory-os-admin doctor")
    return 0


def cmd_doctor(args, s: OpsSettings) -> int:
    from dataclasses import asdict

    from .doctor import render, run

    if args.store_only:
        return cmd_store_doctor(args, s)
    checks = run(s)
    if args.json:
        _print_json([asdict(c) for c in checks])
    else:
        print(render(checks))
    return 1 if any(c.status == "FAIL" for c in checks) else 0


def cmd_journal_prune(args, s: OpsSettings) -> int:
    from ..config import Config
    from ..memory import MemoryV4
    from ..changes import prune
    from ..temporal import parse_iso
    try:
        cfg=Config.from_env()
        if cfg.store_backend!='sqlite_s1':
            raise ValueError('SQLite journal required; no implicit backend change')
        cfg.data_dir=str(s.store_dir)
        from .sqlite_backup import readonly
        from ..sqlite_store import SCHEMA_VERSION
        con=readonly(s.store_dir/'store.sqlite3')
        try:
            if con.execute('PRAGMA user_version').fetchone()[0]!=SCHEMA_VERSION:
                raise ValueError('Journal schema not active; qualify an upgrade separately')
        finally:
            con.close()
        at=parse_iso(args.before)
        if at is None:
            raise ValueError('Absolute retention cut required')
        # Existing writer lease refuses an active server; offline operator only.
        with MemoryV4(config=cfg,defer_retrieval=True) as engine:
            if args.apply:
                result=engine.execute_request('journal_prune','operator:journal',{'before':at},args.request_id,
                                              lambda:prune(engine,before=at,dry_run=False))
            else:
                result=prune(engine,before=at,dry_run=True)
            _print_json(result)
        return 0
    except (OSError,ValueError,RuntimeError,PermissionError) as exc:
        _print_json({'ok':False,'code':'journal_prune_refused','error':str(exc)})
        return 2


def _add_purge_parser(sub) -> None:
    p = sub.add_parser("purge", allow_abbrev=False,
                       help="physical erasure in a SQLite store, server stopped: preview by default; --apply --confirm")
    scope = p.add_mutually_exclusive_group(required=True)
    scope.add_argument("--item", metavar="ID", help="one item, its source episodes and their summaries")
    scope.add_argument("--project", metavar="LABEL", help="everything of one project ('*' is refused)")
    scope.add_argument("--resume", action="store_true",
                       help="apply the purges this store does not contain yet (an older copy put back, or a cut purge)")
    p.add_argument("--include", metavar="ID", action="append", default=[],
                   help="with --item: also purge this item of the same project (repeatable)")
    p.add_argument("--keep", metavar="ID", action="append", default=[],
                   help="with --item: keep this source or summary (repeatable)")
    p.add_argument("--exact-label", action="store_true",
                   help="with --project: this label alone, whatever a project registry says of its other names")
    p.add_argument("--apply", action="store_true", help="purge; needs --confirm, nice 15 and the backup key")
    p.add_argument("--confirm", metavar="SHA256", help="the 'confirm' digest of the preview")


def cmd_purge(args, s: OpsSettings) -> int:
    """4.5.0 (Lot 5): physical purge, operator only, server stopped (``ops/purge.py``); exit 0, or 2 (refused)."""
    from .purge import command
    code, report = command(args, s)
    _print_json(report)
    return code


def cmd_bridge(args, fragment_keys) -> int:
    """4.4.0 (Lot 5, P8, D13, D14): ``bridge prepare|verify`` (``ops/ssh_bridge.py``). Routed BEFORE the settings, like
    ``snippet``: on Windows the refusal comes before any setting, file or socket is read (D14); the module reads the
    settings and the relay timing variables itself (a refusal is a JSON report, exit 2). One JSON object on stdout;
    exit 0, 1 (a refusal of the tunnel or of the server) or 2 (usage, platform, settings, arguments). Nothing is
    started or written here; the token it reads is never printed (declared limit: ``SSH_BRIDGE_v1.md``, section 2).
    ``fragment_keys``: the clients configured by hand
    (``client_fragments.KEYS``), named in the next steps of a verified tunnel."""
    from .diagnostics import exception_label
    try:
        from .ssh_bridge import main
        code, report = main(args, fragment_keys=fragment_keys)
    except Exception as exc:  # noqa: BLE001 - never a traceback or the message of a foreign exception
        code, report = 1, {"ok": False, "code": "bridge_failed", "step": "internal", "error": exception_label(exc)}
    _print_json(report)
    return code


def main(argv: list[str] | None = None) -> int:
    if _winfs.WINDOWS:
        # 4.3.0, W4: a text report (doctor, health) never fails on a character the code page of a redirected stream
        # cannot encode: it is written escaped (backslashreplace) instead of raising UnicodeEncodeError.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="backslashreplace")
    from .agents_md import SNIPPETS
    from .client_fragments import KEYS as FRAGMENT_KEYS

    p = argparse.ArgumentParser(
        prog="memory-os-admin", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    jp=sub.add_parser('journal-prune',help='offline operator maintenance; preview by default, no automatic purge')
    jp.add_argument('--before',required=True)
    jp.add_argument('--apply',action='store_true')
    jp.add_argument('--request-id',default=None)
    _add_purge_parser(sub)
    qs = sub.add_parser('quickstart', help='onboarding (macOS launchd or Linux systemd --user): preview by default; explicit apply/download/demo')
    qs.add_argument('--clients', help='comma-separated chosen clients (default: claude-code,codex)')
    qs.add_argument('--backend', choices=('sqlite', 'jsonl'), default=None,
                    help='new installs: sqlite + tasks by default; existing backend is preserved; never migrates')
    qs.add_argument('--profile', choices=('lexical', 'semantic'), default=None,
                    help='required for a new install (no default); an existing install keeps its own profile')
    qs.add_argument('--replace-existing', metavar='CLIENTS',
                    help='comma-separated clients whose existing memory-os-ai entry may be replaced (named consent, '
                         'per client; never Codex TOML)')
    mode = qs.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--undo', metavar='STAMP')
    qs.add_argument('--with-service', action='store_true',
                    help='with --undo: also stop the service THAT install created (confirmed stop, launchd plist or '
                         'systemd unit moved into its journal); data is never touched')
    qs.add_argument('--download-approved', action='store_true')
    qs.add_argument('--expect-plan', metavar='SHA256',
                    help='with --apply: refuse before any write unless the plan has this digest (plan_digest of a preview)')
    qs.add_argument('--demo', action='store_true', help='opt-in save/search through relay in a unique demo project')
    qs.add_argument('--report', action='store_true', help='anonymized diagnostic summary')
    un = sub.add_parser('uninstall', allow_abbrev=False,
                        help='remove OUR client entries and OUR service; preview by default; never deletes data')
    un.add_argument('--clients', help='comma-separated clients (default: the whole registry)')
    un.add_argument('--remove-existing', metavar='CLIENTS',
                    help='comma-separated clients whose unproven relay entry may be removed (named consent)')
    un.add_argument('--apply', action='store_true')
    pv = sub.add_parser("provision", help="preview pinned resources; no download without two explicit flags")
    pv.add_argument("--resources", default="granite,cl100k",
                    help="granite,cl100k (default), or granite-onnx alone: the experimental ONNX encoder")
    pv.add_argument("--cache-dir", type=Path)
    pv.add_argument("--table-path", type=Path)
    pv.add_argument("--apply", action="store_true")
    pv.add_argument("--download-approved", action="store_true")
    t = sub.add_parser("token")
    t.add_argument("action", choices=["create"])
    bk = sub.add_parser("backup-key", help="create the SQLite backup key (0600, never overwritten, never printed)")
    bk.add_argument("action", choices=["create"])
    h = sub.add_parser("health")
    h.add_argument("--confined", action="store_true", help="Deprecated: no longer a mutation control; explicit-only policy is enforced by the engine")
    b = sub.add_parser("backup")
    b.add_argument("--backend", choices=("jsonl", "sqlite"), default="jsonl")
    b.add_argument("--online", action="store_true")
    b.add_argument("--apply", action="store_true", help="SQLite only: execute rather than simulate")
    b.add_argument(
        "--no-stop", action="store_true", help="copy without stopping the service (not consistent)"
    )
    r = sub.add_parser("restore-drill")
    r.add_argument("--backend", choices=("jsonl", "sqlite"), default="jsonl")
    r.add_argument("--apply", action="store_true", help="SQLite only: execute a quarantined file drill")
    r.add_argument("--reconcile-forgets", action="store_true", help="SQLite only: current-authority reconciliation and new copy identity; required for private server")
    r.add_argument("--archive")
    r.add_argument("--no-server", action="store_true")
    k = sub.add_parser("hook")
    k.add_argument("name", choices=["session-start", "stop-nudge"])
    an = sub.add_parser("audit-naive-times",
                        help="read-only: items a pre-4.1.3 server may have dated from a naive date in its local zone")
    an.add_argument("--tz", metavar="ZONE", default=None,
                    help="IANA zone the server ran in when the items were written (default: the system zone)")
    dr = sub.add_parser("doctor", help="read-only check of the whole installation and of every AI client")
    dr.add_argument("--json", action="store_true")
    dr.add_argument("--store-only", action="store_true", help="local store counters only (no HTTP or client reads)")
    sv = sub.add_parser("serve", help="run the shared service in the foreground (no launchd/systemd); loopback only")
    sv.add_argument("--profile", choices=["lexical", "semantic"], default=None,
                    help="install profile (required when no service definition records one)")
    sv.add_argument("--allow-unqualified-platform", action="store_true",
                    help="unretained platform (other Linux, WSL2, macOS Intel): lexical only, explicit warning")
    sv.add_argument("--dry-run", action="store_true", help="print the resolved command and environment, start nothing")
    sv.add_argument("--container-listen-all", action="store_true",
                    help="inside a container only: listen on 0.0.0.0 (publish 127.0.0.1:PORT:PORT on the host)")
    lt = sub.add_parser("logon-task", allow_abbrev=False,
                        help="Windows only, experimental (not qualified): start the server at this user's logon with a Task "
                             "Scheduler task; every change is a preview without --apply")
    lt.add_argument("action", choices=("create", "status", "start", "stop", "restart", "remove"))
    lt.add_argument("--profile", choices=["lexical", "semantic"], default=None, help="with create: as for serve")
    lt.add_argument("--apply", action="store_true", help="do it (create, start, stop, restart, remove)")
    lt.add_argument("--expect-plan", metavar="SHA256",
                    help="with create --apply: refuse unless the plan has this digest (plan_digest of a preview)")
    ui = sub.add_parser("ui", allow_abbrev=False,
                        help="local dashboard on 127.0.0.1 only (one-time link; the token never reaches the browser)")
    ui.add_argument("--no-open", action="store_true", help="never open a browser: the one-time link is printed only")
    ui.add_argument("--project", type=_ui_project, default=None, help="project shown first (default: the service's)")
    st = sub.add_parser("setup")
    st.add_argument("--write-launchd", metavar="DIR")
    st.add_argument("--sqlite-s4-jobs", action="store_true", help="Generate inactive SQLite backup + weekly file-drill templates")
    # 4.4.0 (Lot 4, N1): ONE parser for every text to paste, the rules block and the client fragments (two registries).
    sn = sub.add_parser("snippet", allow_abbrev=False,
                        help="print a text to paste on stdout; writes nothing, installs no hook, never the token")
    sn.add_argument("target", choices=(*SNIPPETS, *FRAGMENT_KEYS),
                    help="agents-md: the shared-memory rules for a project's AGENTS.md (reads no setting); "
                         + "|".join(FRAGMENT_KEYS) + ": the MCP fragment of a client configured by hand, for this "
                         "machine (where to paste it goes to standard error)")
    em = sub.add_parser("export-md", allow_abbrev=False,
                        help="one-way, read-only Markdown export of a SQLite store; preview by default, --apply writes")
    scope = em.add_mutually_exclusive_group(required=True)
    scope.add_argument("--project", metavar="LABEL", type=_export_project,
                       help="one project (an alias is resolved by MEMORY_V4_PROJECT_REGISTRY when configured)")
    scope.add_argument("--all-projects", action="store_true", help="every project that has something to export")
    em.add_argument("--output", metavar="PATH", required=True,
                    help="the Markdown file (e.g. MEMORY.md); its directory must exist; there is no default")
    em.add_argument("--at", metavar="ISO", default=None,
                    help="instant at which a fact is active (ISO 8601, a naive value is UTC; default: now)")
    em.add_argument("--apply", action="store_true",
                    help="write the file (created exclusively, 0600); without it, a preview that writes nothing")
    em.add_argument("--replace", action="store_true",
                    help="with --apply: replace a previous export only (its line 1 is the export marker)")
    # 4.4.0 (Lot 5, P8, D13, D14): the SSH bridge; the port is checked by the module (a refusal in JSON, exit 2).
    br = sub.add_parser("bridge", allow_abbrev=False,
                        help="SSH tunnel to a memory server on another machine (macOS and Linux): print the ssh "
                             "command, verify the tunnel; runs nothing, writes nothing, never prints the token it reads "
                             "(declared limit: SSH_BRIDGE_v1.md, section 2)")
    bs = br.add_subparsers(dest="bridge_cmd", required=True, metavar="{prepare,verify}")
    bp = bs.add_parser("prepare", allow_abbrev=False,
                       help="print the exact ssh command (-N, ExitOnForwardFailure, ServerAlive*, loopback, the same "
                            "port on both ends) and the steps; starts nothing")
    bp.add_argument("--ssh", required=True, metavar="DEST",
                    help="host or user@host (an alias of your ssh configuration is best; never an option or a URL)")
    bp.add_argument("--server-on", required=True, choices=("remote", "local"),
                    help="remote: the server is on DEST (ssh -L); local: the server is on this machine (ssh -R)")
    bp.add_argument("--port", type=int, default=None, metavar="N",
                    help="the SAME port on both ends (default: the port of MEMORY_V4_URL; 8766 if 8765 is taken)")
    bv = bs.add_parser("verify", allow_abbrev=False,
                       help="on the machine of the clients: token file, /health, server identity through the port")
    bv.add_argument("--expect-store-instance-id", metavar="ID", default=None,
                    help="the store_instance_id a verify printed on the machine of the store (refused if it differs)")
    args = p.parse_args(argv)
    if args.cmd == 'quickstart' and (args.download_approved or args.demo) and not args.apply:
        p.error('--download-approved/--demo require --apply')
    if args.cmd == 'quickstart' and args.expect_plan is not None and (
            not args.apply or re.fullmatch(r'[0-9a-f]{64}', args.expect_plan) is None):
        p.error('--expect-plan takes the 64-hex plan_digest of a preview and requires --apply')
    if args.cmd == 'quickstart' and args.with_service and not args.undo:
        p.error('--with-service requires --undo STAMP')
    if args.cmd == "logon-task" and (args.profile or args.expect_plan) and args.action != "create":
        lt.error("--profile and --expect-plan go with create")
    if args.cmd == "logon-task" and args.expect_plan is not None and (
            not args.apply or re.fullmatch(r"[0-9a-f]{64}", args.expect_plan) is None):
        lt.error("--expect-plan takes the 64-hex plan_digest of a preview and requires --apply")
    if args.cmd == "export-md" and args.replace and not args.apply:
        em.error("--replace requires --apply (it replaces a previous export only)")
    if args.cmd == "snippet":   # N1: before the settings (agents-md reads none; a client target reads them itself)
        return cmd_snippet(args)
    if args.cmd == "bridge":    # Lot 5 (P8, D14): before the settings, so that Windows is refused before any read
        return cmd_bridge(args, FRAGMENT_KEYS)
    try:
        s = OpsSettings.from_env()
    except ValueError:
        if args.cmd != "export-md":
            raise
        # export-md answers in JSON on stdout (never a traceback), with a fixed message (never the value).
        from .export_md import ExportRefused, exit_status

        report = ExportRefused("settings_invalid").report()
        _print_json(report)
        return exit_status(report)
    handler = {
        "journal-prune": cmd_journal_prune,
        "purge": cmd_purge,
        "provision": cmd_provision,
        "quickstart": cmd_quickstart,
        "uninstall": cmd_uninstall,
        "token": cmd_token,
        "health": cmd_health,
        "backup": cmd_backup,
        "backup-key": cmd_backup_key,
        "restore-drill": cmd_restore_drill,
        "hook": cmd_hook,
        "setup": cmd_setup,
        "doctor": cmd_doctor,
        "serve": cmd_serve,
        "logon-task": cmd_logon_task,
        "audit-naive-times": cmd_audit_naive_times,
        "ui": cmd_ui,
        "export-md": cmd_export_md,
    }[args.cmd]
    return handler(args, s)


if __name__ == "__main__":
    sys.exit(main())
