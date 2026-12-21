"""4.5.0, Lot 5: a purge killed (SIGKILL) at every boundary. Starts Python sub-processes; no port, no ML package."""
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.sqlite_store import MIN_SQLITE, SQLiteStore

pytestmark = [pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old"),
              pytest.mark.skipif(os.name == "nt", reason="SIGKILL")]

WORKER = """
import os, pathlib, signal, sys
sys.path.insert(0, sys.argv[1])
import purge_fixture_450 as fx
from memory_os_v4.ops import purge, sqlite_backup
class NoBudget:
    def __init__(self, settings): pass
    def check(self): pass
sqlite_backup.Budget = NoBudget
point = sys.argv[4]
def fault(name):
    if name == point:
        os.kill(os.getpid(), signal.SIGKILL)
purge.purge(fx.ops_settings(pathlib.Path(sys.argv[2])), project=fx.TARGET, apply=True, confirm=sys.argv[3], fault=fault)
"""


def store_at(root):
    root.mkdir()
    settings = fx.ops_settings(root)
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.add_episode(fx.MARK, project=fx.TARGET)
        engine.blocks.set("b", fx.MARK, project=fx.TARGET)
        engine.add_episode("kept", project=fx.OTHER, item_id="kept")
    return settings


def test_sigkill_at_every_boundary_is_before_or_after_never_between(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    monkeypatch.delenv("MEMORY_V4_OPS_DIR", raising=False)
    points = []
    assert fx.apply(store_at(tmp_path / "trace"), project=fx.TARGET, fault=points.append)["ok"]
    swap = points.index("after_swap")
    for label in dict.fromkeys(points):
        settings = store_at(tmp_path / label)
        before = fx.inventory(settings)
        confirm = fx.preview(settings, project=fx.TARGET)["confirm"]
        killed = subprocess.run([sys.executable, "-B", "-c", WORKER, str(Path(__file__).parent),
                                 str(tmp_path / label), confirm, label], capture_output=True, timeout=60)
        assert killed.returncode == -signal.SIGKILL, (label, killed.stderr.decode()[-800:])
        if points.index(label) < swap:
            SQLiteStore(settings.store_dir).close()                # recovers the live WAL, as the server does
            after = fx.inventory(settings)
            assert after == before, label
            again = purge_mod.purge(settings, project=fx.TARGET, apply=True, confirm=confirm)        # the same command
            assert again["ok"] and again["store_modified"], (label, again)
        else:
            again = purge_mod.purge(settings, project=fx.TARGET, apply=True, confirm=confirm)
            assert again["ok"] and again["already_purged"], label
        assert fx.holders(settings.store_dir, fx.forms(fx.MARK)) == [], label
        assert not list(settings.store_dir.glob(purge_mod.STAGE + "*")), label
        (path,) = (settings.ops_dir / "purge-registry").glob("*.json")
        assert len(registry_mod.load(path).entries) == 1, label
        assert not again.get("clear_copies_left") and not list(settings.ops_dir.rglob("*.tmp")), label
        assert [r[0] for r in fx.query(settings.store_dir / s4.DB, "SELECT id FROM items")] == ["kept"]
