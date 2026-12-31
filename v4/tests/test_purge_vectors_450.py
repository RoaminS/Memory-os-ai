"""4.5.0, Lot 5: the purge of a store that has vectors (hash encoder: FAISS, no model) and was migrated from JSONL.

The last two tests open ephemeral loopback ports (``sqlite_probe``, in a sub-process; the HTTP server of this one)."""
import json
import sqlite3

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4
from memory_os_v4.idempotency import RequestPurgedError
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.ops.auth import write_secret_file
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.sqlite_store import MIN_SQLITE
from test_purge_startup_450 import served
from test_startup_450 import WAIT_S, environment, held, serving  # noqa: F401 - fixtures

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")
TARGET, OTHER = fx.TARGET, fx.OTHER


@pytest.fixture
def store(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    for name in ("MEMORY_V4_OPS_DIR", "MEMORY_V4_WRITE_MODE", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    return fx.build(tmp_path, monkeypatch, vectors=True)


def test_the_marker_leaves_vectors_and_migrated_files_too(store):
    settings, _ = store
    fx.check_project_purge(settings, vectors=True)
    with MemoryV4(config=fx.config(settings.store_dir, vectors=True)) as engine:
        uncertain = engine.requests.records[(json.dumps(["project", TARGET]), "legacy-open")]
        assert uncertain["state"] == "pending" and uncertain["fingerprint"] == ""
        for request_id in ("legacy-open", "legacy-done"):
            with pytest.raises(RequestPurgedError):
                engine.requests.lookup(json.dumps(["project", TARGET]), request_id, "memory_block_set", {})
        assert engine._embedding_cache.misses and engine.search("message kept", project=OTHER)


def test_an_older_archive_comes_back_without_the_marker(store, tmp_path):
    fx.check_older_archive(store[0], tmp_path, vectors=True)


def test_legacy_files_stay_when_they_do_not_hold_the_item(store):
    settings, ids = store
    fact = ids[TARGET]["save"]["facts"]["added"][0]
    assert fx.preview(settings, item=fact)["counts"]["legacy_files"] == 0
    seen = fx.preview(settings, item="old-target")
    assert seen["counts"]["legacy_files"] and "legacy_archive" in seen
    assert fx.apply(settings, item=fact)["ok"]
    assert fx.query(settings.store_dir / s4.DB, "SELECT count(*) FROM legacy_files")[0][0]


@pytest.mark.parametrize("label,holds", [("a", False), ("user", False), ("cibl", False), ("episode", False), (TARGET, True)])
def test_migrated_files_go_only_for_a_whole_project_label(store, label, holds):
    """v1 looked for a substring: purging ``a``, which never was in the JSONL store, removed the archive of everybody."""
    settings, _ = store
    with MemoryV4(config=fx.config(settings.store_dir, vectors=True)) as engine:
        engine.add_episode("a small project", project=label)
    seen = fx.preview(settings, project=label)
    assert bool(seen["counts"]["legacy_files"]) is holds and ("legacy_archive" in seen) is holds


def test_a_migrated_record_without_a_project_belongs_to_default(tmp_path, monkeypatch):
    from memory_os_v4 import purge_rows as rows
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE legacy_files(path TEXT, contents BLOB, sha256 TEXT)")
    con.execute("CREATE TABLE legacy_request_log(ordinal INTEGER, record_json TEXT, record_sha256 TEXT)")
    con.execute("INSERT INTO legacy_files VALUES('items.jsonl',?,'')", (b'{"id":"x","text":"other words"}\n',))
    assert rows.legacy_holds(con, rows.Selection(projects={"default"}))
    assert rows.legacy_holds(con, rows.Selection(items={"x"}))
    assert not rows.legacy_holds(con, rows.Selection(projects={"words"}))
    con.close()


def test_the_private_reopening_of_an_older_archive_is_qualified_after_a_purge(tmp_path, monkeypatch):
    """The registry empties the vector cache of the restored copy: the probe accepts that its vectors are computed again."""
    fx.no_machine_guard(monkeypatch)
    monkeypatch.delenv("MEMORY_V4_OPS_DIR", raising=False)
    monkeypatch.setenv("MEMORY_V4_BUILD_COMMIT", "0" * 40)
    settings = fx.ops_settings(tmp_path)
    with MemoryV4(config=fx.config(settings.store_dir, vectors=True)) as engine:
        engine.add_episode(fx.MARK, project=TARGET)
        engine.add_episode("kept", project=OTHER, item_id="kept")
    done = fx.apply(settings, project=TARGET)
    with MemoryV4(config=fx.config(settings.store_dir, vectors=True)):
        drill = s4.restore_drill(settings, settings.backup_dir / done["backup"]["archive"], apply=True, reconcile=True,
                                 start_server=True)
    assert drill["ok"], drill["error"]
    assert drill["private_reopen_verified"] and drill["server_check"]["corpus_reencodings"] == 1
    assert drill["server_check"]["witnesses"] == ["kept"]


def test_a_purged_request_is_refused_for_good_even_while_the_model_loads(environment, held, monkeypatch):  # noqa: F811
    """Lot 2 gives a recorded result back while the encoder loads; a purged receipt has none: final, not "unknown"."""
    fx.no_machine_guard(monkeypatch)
    settings = OpsSettings.from_env()
    if not settings.backup_key.exists():
        write_secret_file(settings.backup_key, b"k" * 32)
    held.release.set()
    arguments = {p: {"facts": [{"text": f"fact of {p}"}], "project": p, "request_id": "same"} for p in (TARGET, OTHER)}
    with serving() as running:
        served(running)
        first = {p: running.call("memory_add_facts", a) for p, a in arguments.items()}
    assert fx.apply(settings, project=TARGET)["ok"]
    held.release.clear()
    held.entered.clear()
    with serving() as running:
        assert held.entered.wait(WAIT_S)
        assert running.call("memory_add_facts", arguments[OTHER]) == first[OTHER]
        refused = running.call("memory_add_facts", arguments[TARGET])
        assert (refused["code"], refused["outcome"]) == ("request_purged", "not_started") and "retryable" not in refused
        new = running.call("memory_add_facts", {**arguments[TARGET], "request_id": "another"})
        assert new["code"] == "engine_initializing"
        held.release.set()
