"""4.5.0, Lot 5: the feasibility point. Schema 8 is enough for a physical purge.

On a real schema 8 store made by the code: the immutability triggers are dropped, rows are deleted, and the triggers
are created again, byte for byte, in ONE transaction; the integrity check of the product and the schema probe of the
backup then accept the store, and the triggers protect it again. No test here opens a port or starts a process."""
import sqlite3

import pytest

from memory_os_v4 import Config, MemoryV4
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.sqlite_store import MIN_SQLITE, SCHEMA_VERSION, SQLiteStore

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")


@pytest.fixture
def directory(tmp_path):
    with MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"))) as engine:
        engine.add_episodes_bulk([{"item_id": "keep", "text": "synthetic kept", "project": "p"},
                                  {"item_id": "gone", "text": "synthetic PURGE-MARKER-450", "project": "p"}])
        engine.forget("gone", project="p")
    return tmp_path / "store"


def test_drop_delete_recreate_triggers_in_one_transaction_keeps_schema_8(directory):
    store = SQLiteStore(directory)
    try:
        con = store._connection
        schema = s4._schema(con)
        assert schema == s4._expected_schema() and con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        with pytest.raises(sqlite3.IntegrityError, match="immutable version"):
            con.execute("DELETE FROM item_versions WHERE item_id='gone'")
        triggers = con.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall()
        with store.transaction():
            for name, _ in triggers:
                con.execute(f'DROP TRIGGER "{name}"')
            con.execute("DELETE FROM items WHERE id='gone'")
            con.execute("DELETE FROM item_versions WHERE item_id='gone'")
            for _, sql in triggers:
                con.execute(sql)
        store.load()
        assert s4._schema(con) == schema
        assert store.check_integrity()
        assert s4.inventory(con)["tables"]["items"]["rows"] == 1
        with pytest.raises(sqlite3.IntegrityError, match="immutable version"):
            con.execute("DELETE FROM item_versions WHERE item_id='keep'")
        con.execute("VACUUM")
        assert s4._schema(con) == schema and store.check_integrity()
    finally:
        store.close()


def test_a_rolled_back_transaction_restores_triggers_and_rows(directory):
    store = SQLiteStore(directory)
    try:
        con = store._connection
        before = s4.inventory(con)
        with pytest.raises(RuntimeError, match="cut"):
            with store.transaction():
                for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
                    con.execute(f'DROP TRIGGER "{name}"')
                con.execute("DELETE FROM items WHERE id='gone'")
                con.execute("DELETE FROM item_versions WHERE item_id='gone'")
                raise RuntimeError("cut")
        assert s4.inventory(con) == before and store.check_integrity()
    finally:
        store.close()
