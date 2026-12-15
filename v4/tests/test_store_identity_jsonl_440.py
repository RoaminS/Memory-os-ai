"""4.4.0, Lot 5 (contract Chantier 4; critique MA10, MA15): the ``store_instance_id`` of a JSONL store (semantic profile
with the ``hash`` embedder: no model, no network), unchanged in 4.4.0.

D1: enrolled once in ``meta.json``, stable across reopenings. D2: a backup copy (``snapshot``, ``build_archive``,
AES-GCM, ``extract``) carries the SAME id: a copy is the same lineage (rule "one store, one authority": never serve a
copy in parallel). The fail-closed refusal of an unreadable ``meta.json`` is deferred to 4.5.0 (MA15, documented
limit): not tested here.

Needs the semantic closure (FAISS, as every JSONL store): declared in ``lexicale.ignore`` by the qualkit delta of Lot 5
(``plan/orchestration-440/lot5/delta-qualkit-a-prevoir.md``), never by a marker. Portable, independent of the time zone.
"""
from __future__ import annotations

import json
import os
import re

from memory_os_v4 import Config, MemoryV4, capabilities
from memory_os_v4.ops import backup
from memory_os_v4.ops.relay import valid_store_id


def semantic_hash(path):
    return Config(data_dir=str(path), embed_model="hash", hash_dim=16, store_backend="jsonl")


def meta(path) -> dict:
    return json.loads((path / "meta.json").read_text(encoding="utf-8"))


def test_jsonl_identity_is_enrolled_once_in_meta_json_and_stable(tmp_path):
    store = tmp_path / "store"
    with MemoryV4(config=semantic_hash(store)) as engine:
        engine.add_episodes_bulk([{"text": "Alice Martin adopted a grey cat.", "item_id": "j1", "project": "p"}])
        engine.flush()
        identity = engine.store.meta["store_instance_id"]
        assert capabilities.deployed(engine, {})["store"]["instance_id"] == identity
    assert valid_store_id(identity) and re.fullmatch(r"[0-9a-f]{32}", identity)
    assert meta(store)["store_instance_id"] == identity
    for _ in range(2):
        with MemoryV4(config=semantic_hash(store)) as engine:
            engine.add_episodes_bulk([{"text": "Another episode.", "project": "p"}])
            engine.flush()
            assert engine.store.meta["store_instance_id"] == identity
    assert meta(store)["store_instance_id"] == identity


def test_a_backup_copy_keeps_the_same_lineage(tmp_path):
    store = tmp_path / "store"
    with MemoryV4(config=semantic_hash(store)) as engine:
        engine.add_episodes_bulk([{"text": "Bruno Keller maintains the scripts.", "item_id": "j2", "project": "p"}])
        engine.flush()
        identity = engine.store.meta["store_instance_id"]
    files = backup.snapshot(store)
    assert json.loads(files["meta.json"])["store_instance_id"] == identity
    key = os.urandom(32)                                   # a throwaway key, never written anywhere
    archive = tmp_path / "copy.mosbak"
    archive.write_bytes(backup.encrypt(backup.build_archive(files, {"format": "identity-test"}), key))
    root = backup.extract(archive, key, tmp_path / "extracted")
    assert meta(root)["store_instance_id"] == identity
    with MemoryV4(config=semantic_hash(root)) as engine:
        assert engine.store.meta["store_instance_id"] == identity
