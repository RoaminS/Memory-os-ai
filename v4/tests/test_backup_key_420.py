"""4.2.0 (D4, option A; D7): the SQLite backup key and the values kept out of the server logs."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import stat

import pytest

from memory_os_v4.ops import backup, cli, doctor, quickstart as qs
from memory_os_v4.ops.auth import SecretFileError
from setup_fixture_410 import install, prepare, setup_context


# Mode 0000 stops only a non-root user, and a link created by root is owned by root: these cases need a non-root
# uid; the root cases are simulated explicitly below (Codex 4.2.0 r3).
# W7-P1: os.geteuid exists on POSIX only; without it (Windows) no process is root, as for a non-root uid.
nonroot = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                             reason="needs a non-root uid (root bypasses modes)")


@pytest.fixture
def c(tmp_path, monkeypatch):
    return setup_context(tmp_path, monkeypatch)


# ---------------------------------------------------------------- backup-key create
@pytest.mark.posix_only("posix-modes")
def test_create_backup_key_is_exclusive_private_and_idempotent(tmp_path):
    path = tmp_path / "cfg" / "backup.key"
    created, key_id = backup.create_backup_key(path)
    assert created is True and len(key_id) == 16 and int(key_id, 16) >= 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_size == 32
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    first = path.read_bytes()
    assert backup.create_backup_key(path) == (False, key_id)          # validated, never overwritten
    assert path.read_bytes() == first and backup.backup_key_id(first) == key_id
    assert key_id not in first.hex()                                   # an id, not a prefix of the key


@pytest.mark.parametrize("damage", ["mode", "size", "symlink"])
def test_an_unsafe_existing_key_is_refused_and_kept(tmp_path, damage):
    path = tmp_path / "backup.key"
    if damage == "symlink":
        (tmp_path / "elsewhere").write_bytes(os.urandom(32))
        path.symlink_to(tmp_path / "elsewhere")
    else:
        path.write_bytes(os.urandom(32 if damage == "mode" else 31))
        path.chmod(0o644 if damage == "mode" else 0o600)
    before = path.read_bytes()
    with pytest.raises(SecretFileError):
        backup.create_backup_key(path)
    assert path.read_bytes() == before


@pytest.mark.posix_only("posix-modes")
def test_the_cli_prints_the_path_and_id_never_the_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_V4_BACKUP_KEY", str(tmp_path / "k" / "backup.key"))
    assert cli.main(["backup-key", "create"]) == 0
    out = capsys.readouterr().out
    key = (tmp_path / "k" / "backup.key").read_bytes()
    assert "created:" in out and "key id " + backup.backup_key_id(key) in out and "Copy this key off" in out
    assert key.hex() not in out and key.hex()[:8] not in out
    assert cli.main(["backup-key", "create"]) == 0 and "exists and is valid" in capsys.readouterr().out
    (tmp_path / "k" / "backup.key").chmod(0o644)
    assert cli.main(["backup-key", "create"]) == 1 and "refused" in capsys.readouterr().err


def test_doctor_advises_the_explicit_command():
    source = doctor.__file__ and open(doctor.__file__, encoding="utf-8").read()
    assert "memory-os-admin backup-key create" in source and "memory-os-admin backup creates it" not in source


# ---------------------------------------------------------------- the JSONL backup on a SQLite store
def test_jsonl_backup_on_a_sqlite_store_refuses_before_any_key_or_stop(tmp_path, monkeypatch):
    from memory_os_v4.ops.settings import OpsSettings
    store = tmp_path / "store"
    store.mkdir()
    (store / "store.sqlite3").write_bytes(b"SQLite format 3\0")
    settings = OpsSettings("http://127.0.0.1:9/mcp/", tmp_path / "http.token", store, tmp_path / "backups",
                           tmp_path / "cfg" / "backup.key", tmp_path / "ops", "local.memory-os-test")
    monkeypatch.setattr(backup, "_manager", lambda: pytest.fail("no service may be inspected or stopped"))
    monkeypatch.setattr(backup, "_service_stop", lambda *a: pytest.fail("no service may be stopped"))
    result = backup.backup(settings)
    assert result["ok"] is False and result["code"] == "sqlite_store_needs_s4"
    assert result["sqlite_entries"] == ["store.sqlite3"] and "--backend sqlite --online --apply" in result["error"]
    assert not (tmp_path / "cfg").exists() and not (tmp_path / "backups").exists()


# ---------------------------------------------------------------- quickstart --apply (option A)
@pytest.mark.posix_only("launchd-sim")
def test_the_plan_announces_the_key_and_its_digest_binds_it(c):
    plan = prepare(c, profile="lexical")
    assert plan["backup_key"] == {"path": str(c.settings.backup_key), "state": "absent", "action": "create"}
    assert plan["write_targets"]["backup_key"] is None
    changed = json.loads(json.dumps(plan))
    changed["backup_key"]["action"] = "reuse"
    assert qs.plan_digest(changed) != qs.plan_digest(plan)


@pytest.mark.posix_only("launchd-sim")
def test_a_new_sqlite_install_creates_the_key_and_undo_keeps_it(c):
    result = install(c, profile="lexical")
    key = c.settings.backup_key
    assert result["ok"] is True and key.is_file() and stat.S_IMODE(key.stat().st_mode) == 0o600
    journal = json.loads((c.home / qs.JOURNAL_SUBDIR / result["stamp"] / "install.json").read_text())
    step = journal["steps"]["backup-key"]
    assert step["created"] is True and step["key_id"] == backup.backup_key_id(key.read_bytes())
    assert "backup-key" in journal["retained_on_undo"]
    content = key.read_bytes()
    out = qs.undo(result["stamp"], home=c.home, run=c.system, with_service=True)
    assert key.read_bytes() == content and "backup-key" in {item["kind"] for item in out["retained"]}


@pytest.mark.posix_only("launchd-sim")
def test_an_existing_valid_key_is_reused_and_an_unsafe_one_blocks_the_preview(c):
    created, key_id = backup.create_backup_key(c.settings.backup_key)
    assert prepare(c, profile="lexical")["backup_key"]["action"] == "reuse"
    c.settings.backup_key.chmod(0o640)
    plan = prepare(c, profile="lexical")
    assert plan["backup_key"]["action"] == "refuse" and "backup_key_unsafe" in plan["blocker_codes"]
    assert plan["ok"] is False


def test_backup_key_plan_for_jsonl_is_none(c):
    assert qs.backup_key_plan(c.settings, "jsonl")["action"] == "none"


# ---------------------------------------------------------------- Codex 4.2.0 r1: points 7, 8, 9
@pytest.mark.posix_only("posix-modes")
@nonroot
def test_an_uninspectable_store_refuses_before_any_key_or_stop(tmp_path, monkeypatch):
    from memory_os_v4.ops.settings import OpsSettings
    store = tmp_path / "store"
    (store / "locked").mkdir(parents=True)
    (store / "items.jsonl").write_text("")
    (store / "locked").chmod(0)
    settings = OpsSettings("http://127.0.0.1:9/mcp/", tmp_path / "http.token", store, tmp_path / "backups",
                           tmp_path / "cfg" / "backup.key", tmp_path / "ops", "local.memory-os-test")
    monkeypatch.setattr(backup, "_manager", lambda: pytest.fail("no service may be inspected or stopped"))
    try:
        result = backup.backup(settings)
    finally:
        (store / "locked").chmod(0o700)
    assert result["ok"] is False and result["code"] == "store_inspection_failed"
    assert not (tmp_path / "cfg").exists()


@pytest.mark.posix_only("posix-modes")
@nonroot
def test_a_store_behind_an_untraversable_directory_is_never_absent(tmp_path, monkeypatch):
    """Codex 4.2.0 r2 (point 2): lstat fails with EACCES, not ENOENT: refused before any key or service stop."""
    from memory_os_v4.ops.settings import OpsSettings
    gate = tmp_path / "gate"
    (gate / "store").mkdir(parents=True)
    (gate / "store" / "store.sqlite3").write_bytes(b"")
    gate.chmod(0)
    settings = OpsSettings("http://127.0.0.1:9/mcp/", tmp_path / "http.token", gate / "store", tmp_path / "backups",
                           tmp_path / "cfg" / "backup.key", tmp_path / "ops", "local.memory-os-test")
    monkeypatch.setattr(backup, "_manager", lambda: pytest.fail("no service may be inspected or stopped"))
    try:
        assert os.path.lexists(gate / "store") is False                 # what the r2 code mistook for absence
        result = backup.backup(settings)
    finally:
        gate.chmod(0o700)
    assert result["ok"] is False and result["code"] == "store_inspection_failed"
    assert not (tmp_path / "cfg").exists()


@nonroot
@pytest.mark.parametrize("layout", ["linked-ancestor", "missing-parent-in-shared", "shared-sticky-not-root"])
def test_unsafe_ancestors_of_the_key_are_refused_before_creation(tmp_path, layout):
    """Codex 4.2.0 r2 (point 3): every existing directory on the path is checked, not only the parent."""
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    if layout == "linked-ancestor":                 # alias -> real, then a genuine private directory below it
        (tmp_path / "alias").symlink_to(real, target_is_directory=True)
        (real / "private").mkdir(mode=0o700)
        path = tmp_path / "alias" / "private" / "backup.key"
    else:
        real.chmod(0o777 if layout == "missing-parent-in-shared" else 0o1777)
        path = real / "missing" / "backup.key"     # its parent would be created inside the shared directory
    with pytest.raises(SecretFileError, match="backup key"):
        backup.create_backup_key(path)
    real.chmod(0o700)
    assert sorted(p.name for p in real.rglob("*")) == (["private"] if layout == "linked-ancestor" else [])


@pytest.mark.posix_only("posix-modes")
@pytest.mark.parametrize("umask", [0o022, 0o002, 0o000])
def test_safe_missing_parents_are_created_private(tmp_path, umask):
    """Codex 4.2.0 r3 (point 2): EVERY missing directory is created 0700, whatever the umask (restored after)."""
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path = home / ".config" / "memory-os" / "keys" / "backup.key"
    previous = os.umask(umask)
    try:
        assert backup.create_backup_key(path)[0] is True
    finally:
        os.umask(previous)
    for directory in (home / ".config", home / ".config" / "memory-os", path.parent):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700, directory
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("path", ["relative/backup.key", "{tmp}/cfg/../cfg/backup.key"])   # pathlib drops "."
def test_a_key_path_with_dots_or_relative_is_refused(tmp_path, path):
    """Codex 4.2.0 r3 (point 1): ``safe/alias/../cfg`` would be checked lexically and written physically elsewhere."""
    with pytest.raises(SecretFileError, match="absolute, without"):
        backup.create_backup_key(Path(path.format(tmp=tmp_path)))
    assert list(tmp_path.iterdir()) == []


def test_the_dotdot_counter_example_writes_nothing_elsewhere(tmp_path):
    safe, shared = tmp_path / "safe", tmp_path / "shared"
    safe.mkdir(mode=0o700)
    (shared / "sub").mkdir(parents=True)
    shared.chmod(0o777)
    (safe / "alias").symlink_to(shared / "sub", target_is_directory=True)
    with pytest.raises(SecretFileError):
        backup.create_backup_key(Path(f"{safe}/alias/../cfg/backup.key"))
    shared.chmod(0o700)
    assert sorted(p.name for p in shared.iterdir()) == ["sub"] and not (safe / "cfg").exists()


def _as_root_owned(monkeypatch, *links):
    """Simulate links owned by root (a test cannot chown): os.lstat of those paths reports uid 0."""
    real_lstat, wanted = os.lstat, {str(link) for link in links}

    def lstat(path, *args, **kwargs):
        status = real_lstat(path, *args, **kwargs)
        if str(path) in wanted:
            from types import SimpleNamespace
            return SimpleNamespace(st_mode=status.st_mode, st_uid=0)
        return status
    monkeypatch.setattr(backup.os, "lstat", lstat)


@pytest.mark.posix_only("posix-root-link")
def test_a_root_link_to_a_shared_directory_is_refused(tmp_path, monkeypatch):
    """Codex 4.2.0 r3 (point 1): a root-owned link is followed, and the PHYSICAL chain of its target is checked."""
    safe, shared = tmp_path / "safe", tmp_path / "shared"
    safe.mkdir(mode=0o700)
    (shared / "private").mkdir(parents=True, mode=0o700)
    shared.chmod(0o777)
    (safe / "alias").symlink_to(shared, target_is_directory=True)
    _as_root_owned(monkeypatch, safe / "alias")
    try:
        with pytest.raises(SecretFileError, match="may be changed by another user"):
            backup.create_backup_key(safe / "alias" / "private" / "backup.key")
    finally:
        shared.chmod(0o700)
    assert list((shared / "private").iterdir()) == []


@pytest.mark.posix_only("posix-root-link")
@nonroot
def test_a_root_link_inside_a_shared_directory_is_refused(tmp_path, monkeypatch):
    """Codex 4.2.0 r4, counter-example A: ``shared`` (0777, not sticky) holds a root link to a safe directory; a third
    party could replace the link, so the walk refuses ``shared`` even though it vanishes from the realpath."""
    shared, target = tmp_path / "shared", tmp_path / "target"
    shared.mkdir()
    target.mkdir(mode=0o700)
    (shared / "alias").symlink_to(target, target_is_directory=True)
    shared.chmod(0o777)
    _as_root_owned(monkeypatch, shared / "alias")
    try:
        with pytest.raises(SecretFileError, match="may be changed by another user"):
            backup.create_backup_key(shared / "alias" / "cfg" / "backup.key")
    finally:
        shared.chmod(0o700)
    assert list(target.iterdir()) == []


@pytest.mark.posix_only("posix-root-link")
@nonroot                                  # under root, hop itself is a root link (Codex r5, non-blocking)
@pytest.mark.parametrize("shared_mode", [0o700, 0o777])
def test_a_user_link_inside_the_target_of_a_root_link_is_refused(tmp_path, monkeypatch, shared_mode):
    """Codex 4.2.0 r4, counter-example B: a root link in a safe directory points to ``shared/hop``, a USER link to a
    safe target: the target of the root link is walked too, so ``hop`` (and a writable ``shared``) are refused."""
    safe, shared, target = tmp_path / "safe", tmp_path / "shared", tmp_path / "target"
    safe.mkdir(mode=0o700)
    shared.mkdir()
    target.mkdir(mode=0o700)
    (shared / "hop").symlink_to(target, target_is_directory=True)
    (safe / "alias").symlink_to(shared / "hop", target_is_directory=True)
    shared.chmod(shared_mode)
    _as_root_owned(monkeypatch, safe / "alias")
    try:
        with pytest.raises(SecretFileError, match="link not owned by root|may be changed by another user"):
            backup.create_backup_key(safe / "alias" / "cfg" / "backup.key")
    finally:
        shared.chmod(0o700)
    assert list(target.iterdir()) == []


@pytest.mark.posix_only("posix-root-link")
def test_a_relative_root_link_with_dotdot_is_walked(tmp_path, monkeypatch):
    """A relative target with ``..`` is walked from the directory holding the link (its parent was checked)."""
    safe, target = tmp_path / "safe", tmp_path / "target"
    safe.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    (safe / "alias").symlink_to(Path("..") / "target", target_is_directory=True)
    _as_root_owned(monkeypatch, safe / "alias")
    assert backup.create_backup_key(safe / "alias" / "backup.key")[0] is True
    assert (target / "backup.key").is_file()


@pytest.mark.posix_only("posix-modes")
@pytest.mark.parametrize("umask", [0o022, 0o002, 0o000])
def test_the_token_parents_are_created_private_too(tmp_path, umask):
    """Codex 4.2.0 r4 (non-blocking): the token goes through the same private creation of every parent."""
    from memory_os_v4.ops.auth import create_token
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    token = home / ".config" / "memory-os" / "deep" / "http.token"
    previous = os.umask(umask)
    try:
        assert create_token(token) is True
    finally:
        os.umask(previous)
    for directory in (home / ".config", home / ".config" / "memory-os", token.parent):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700, directory
    assert stat.S_IMODE(token.stat().st_mode) == 0o600


@pytest.mark.posix_only("posix-root-link")
def test_a_root_link_to_a_safe_directory_is_accepted(tmp_path, monkeypatch):
    safe, target = tmp_path / "safe", tmp_path / "target"
    safe.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    (safe / "alias").symlink_to(target, target_is_directory=True)
    _as_root_owned(monkeypatch, safe / "alias")
    assert backup.create_backup_key(safe / "alias" / "cfg" / "backup.key")[0] is True
    assert (target / "cfg" / "backup.key").is_file()


def test_new_key_never_replaces_and_reuse_never_creates(tmp_path):
    path = tmp_path / "cfg" / "backup.key"
    with pytest.raises(SecretFileError, match="missing"):
        backup.existing_backup_key_id(path)
    assert not path.exists()
    key_id = backup.new_backup_key(path)
    with pytest.raises(FileExistsError):
        backup.new_backup_key(path)
    assert backup.existing_backup_key_id(path) == key_id


@pytest.mark.posix_only("portable-natif-windows")
def test_a_key_lost_after_the_preview_stops_the_apply(c):
    """Codex 4.2.0 r2 (point 4): a reconfiguration planned as ``reuse`` never creates a key; the revalidation
    sees the change, and the apply step itself refuses a missing key."""
    backup.create_backup_key(c.settings.backup_key)
    plan = prepare(c, profile="lexical")
    assert plan["backup_key"]["action"] == "reuse"
    c.settings.backup_key.unlink()
    with pytest.raises(qs.QuickstartError) as refused:
        qs.apply_install(plan, c.settings, home=c.home, run=c.system, clock=c.clock)
    assert refused.value.code == "preflight_changed" and not c.settings.backup_key.exists()


@pytest.mark.posix_only("portable-natif-windows")
def test_the_reuse_step_refuses_a_key_gone_after_the_revalidation(c, monkeypatch):
    from memory_os_v4.ops import auth
    backup.create_backup_key(c.settings.backup_key)
    real_create_token = auth.create_token

    def create_token_then_lose_the_key(path):          # between the revalidation and the backup-key step
        created = real_create_token(path)
        c.settings.backup_key.unlink()
        return created
    monkeypatch.setattr(auth, "create_token", create_token_then_lose_the_key)
    result = install(c, profile="lexical")              # previewed as ``reuse``
    assert result["ok"] is False and result["code"] == "backup_key_failed"
    assert "backup-key" not in result["steps"] or "created" not in result["steps"]["backup-key"]
    assert not c.settings.backup_key.exists()


@pytest.mark.posix_only("portable-natif-windows")
def test_the_reuse_step_refuses_a_key_replaced_after_the_revalidation(c, monkeypatch):
    """Codex 4.2.0 r3 (point 3): another VALID key put in place after the revalidation is refused by the step."""
    from memory_os_v4.ops import auth
    backup.create_backup_key(c.settings.backup_key)
    real_create_token = auth.create_token
    replaced = {}

    def create_token_then_replace_the_key(path):
        created = real_create_token(path)
        c.settings.backup_key.unlink()
        replaced["id"] = backup.create_backup_key(c.settings.backup_key)[1]
        return created
    monkeypatch.setattr(auth, "create_token", create_token_then_replace_the_key)
    result = install(c, profile="lexical")              # previewed as ``reuse`` of the first key
    assert result["ok"] is False and result["code"] == "backup_key_failed"
    assert result["stage"] != "complete" and "service" not in result["steps"]
    assert backup.existing_backup_key_id(c.settings.backup_key) == replaced["id"]     # left as found, not used


def test_existing_key_identity_is_checked_on_the_opened_file(tmp_path):
    from memory_os_v4.ops.quickstart import target_identity
    path = tmp_path / "cfg" / "backup.key"
    key_id = backup.new_backup_key(path)
    recorded = target_identity(path)
    assert backup.existing_backup_key_id(path, expected_identity=recorded) == key_id
    path.unlink()
    backup.new_backup_key(path)
    with pytest.raises(SecretFileError, match="not the file that was checked"):
        backup.existing_backup_key_id(path, expected_identity=recorded)


@pytest.mark.posix_only("portable-natif-windows")
def test_the_revalidation_sees_a_replaced_key(c):
    backup.create_backup_key(c.settings.backup_key)
    plan = prepare(c, profile="lexical")
    c.settings.backup_key.unlink()
    backup.create_backup_key(c.settings.backup_key)              # another valid key: same state, other identity
    with pytest.raises(qs.QuickstartError) as refused:
        qs.apply_install(plan, c.settings, home=c.home, run=c.system, clock=c.clock)
    assert refused.value.code == "preflight_changed"


@nonroot
@pytest.mark.parametrize("damage", ["link", "group-writable"])
def test_an_unsafe_key_directory_is_refused_before_creation(tmp_path, damage):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    if damage == "link":
        (tmp_path / "cfg").symlink_to(real, target_is_directory=True)
        parent = tmp_path / "cfg"
    else:
        real.chmod(0o770)
        parent = real
    with pytest.raises(SecretFileError, match="directory of the backup key"):
        backup.create_backup_key(parent / "backup.key")
    assert list(real.iterdir()) == []


@pytest.mark.posix_only("launchd-sim")
def test_a_reconfiguration_never_creates_a_key_for_an_existing_install(c):
    result = install(c, profile="lexical")
    assert result["ok"] is True and c.settings.backup_key.is_file()
    c.settings.backup_key.unlink()                               # an existing install that lost (or never had) its key
    plan = prepare(c, profile="lexical")
    assert plan["service"]["state"] == "owned"
    assert plan["backup_key"] == {"path": str(c.settings.backup_key), "state": "absent", "action": "none"}
    assert any(n.startswith("backup_key_missing:") for n in plan["notices"])
    assert qs.backup_key_plan(c.settings, "sqlite", new_install=True)["action"] == "create"


# ---------------------------------------------------------------- D7: no value in the server logs
def test_logsafe_keeps_only_declared_names_types_and_frames():
    from pydantic import ValidationError
    from memory_os_v4 import logsafe, models
    marker = "SECRET-MARKER-9a2e"
    try:
        models.AddFactsIn(facts=[{"text": "x"}], expected_revisions={marker: "not-a-digest"}, **{marker + "x": 1})
    except ValidationError as exc:
        fields = logsafe.validation_fields(exc, models.AddFactsIn)
    assert marker not in repr(fields)
    assert {"loc": "expected_revisions.<key>", "type": "string_pattern_mismatch"} in fields
    assert {"loc": "<undeclared field>", "type": "extra_forbidden"} in fields
    try:
        try:
            raise KeyError(marker)
        except KeyError as inner:
            raise ValueError("outer " + marker) from inner
    except ValueError as exc:
        summary = logsafe.exception_summary(exc)
    assert marker not in summary and "builtins.ValueError (message withheld)" in summary
    assert "builtins.KeyError (message withheld)" in summary and "test_backup_key_420.py" in summary


def test_validation_errors_and_forget_reasons_are_not_logged(tmp_path, monkeypatch, caplog):
    """Lexical engine (no ML, no faiss): runs in every P1 cell (Codex 4.2.0 r1, point 3)."""
    from memory_os_v4 import server
    from memory_os_v4.config import Config
    from memory_os_v4.memory import MemoryV4
    marker = "SECRET-MARKER-4f1c"
    caplog.set_level(logging.DEBUG)
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"))) as engine:
        monkeypatch.setattr(server, "get_engine", lambda: engine)
        assert server.local_call("memory_search", {"query": marker, "top_k": "not-a-number-" + marker})["ok"] is False
        assert server.local_call("memory_add_facts", {"facts": [{"text": "x"}], marker: 1})["ok"] is False
        assert server.local_call("memory_block_set", {"name": marker, "text": "y" * 5000}) is not None
        item = engine.add_episode("a memory to forget", item_id=marker + "-id")     # caller-chosen id (Codex r2)
        assert server.local_call("memory_forget", {"item_id": item.id, "reason": marker})["forgotten"] == [item.id]
        missing_log = Path(os.environ["HOME"]) / marker / "log.jsonl"        # under HOME, absent: the not-found path
        assert server.local_call("memory_migrate_v3", {"log_path": str(missing_log)}) is not None
        monkeypatch.setattr(engine, "status", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom " + marker)))
        assert server.local_call("memory_status", {})["ok"] is False
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "validation error for tool memory_search" in logged and "top_k" in logged
    assert "<undeclared field>" in logged and "reason: 18 characters" in logged
    assert "memory_forget: 1 item(s) marked deleted (ids withheld" in logged
    assert "v3 log not found (path withheld from the log)" in logged
    assert "tool memory_status failed: builtins.RuntimeError (message withheld)" in logged
    assert marker not in logged and all(record.exc_info is None for record in caplog.records)


def test_a_truncated_jsonl_block_is_logged_without_its_name(tmp_path, caplog):
    from memory_os_v4.blocks import BlockStore
    marker = "SECRET-MARKER-b10c"
    caplog.set_level(logging.DEBUG)
    store = BlockStore(tmp_path / "blocks.jsonl", char_limit=10)
    store.set(marker, "z" * 50)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "a block exceeds the char limit (50 > 10 characters); truncating" in logged and marker not in logged


def test_engine_warnings_never_quote_an_exception_message(tmp_path, monkeypatch, caplog):
    """Codex 4.2.0 r2 (point 5): rerank, store and LLM failures log the exception TYPES only."""
    from memory_os_v4 import llm, rerank
    from memory_os_v4.store import Store
    marker = "SECRET-MARKER-77e2"
    caplog.set_level(logging.DEBUG)

    def boom(*args, **kwargs):
        raise ValueError("query or text " + marker)
    unavailable = rerank.CrossEncoderReranker("model", device="cpu")
    monkeypatch.setattr(unavailable, "_load", boom)
    assert unavailable.score(marker, [marker]) is None
    failing = rerank.CrossEncoderReranker("model", device="cpu")
    monkeypatch.setattr(failing, "_load", lambda device: object())
    monkeypatch.setattr(failing, "_predict", boom)
    assert failing.score(marker, [marker]) is None
    fallback = rerank.CrossEncoderReranker("model", device="cpu")
    loads = iter([object()])
    monkeypatch.setattr(fallback, "_load", lambda device: next(loads) if device != "cpu" else boom())
    monkeypatch.setattr(fallback, "_predict", lambda pairs: [float("nan")])
    assert fallback.score(marker, [marker]) is None
    client = llm.LLMClient(base_url="http://127.0.0.1:9/v1")
    client._available_cache = True
    monkeypatch.setattr(llm.urllib.request, "urlopen", boom)
    assert client.extract_facts(marker) == []
    (tmp_path / "items.jsonl").write_text(json.dumps({"id": "x", marker: 1}) + "\n")
    Store(tmp_path).load()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert logged.count("builtins.ValueError (message withheld)") >= 4
    assert "skipping malformed items.jsonl line: builtins.TypeError" in logged
    assert marker not in logged and all(record.exc_info is None for record in caplog.records)
