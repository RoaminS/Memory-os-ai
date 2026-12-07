"""4.3.0, W7 (contract 4.3.0 D18): the worker of P8-B-W, run by an INSTALLED artifact, never by the checkout.

* ``create``: run by the published 4.3.0 wheel (Linux, ``p8bw_create.py``): a brand-new lexical store on the FIXED
  data of P6 (``p6_worker.LEXICAL_FACTS`` / ``LEXICAL_QUERIES``), closed, reopened, its rankings, facts and identity
  recorded. The store is made on Linux (D18, kept: in 4.3.0 the base 4.2.0 refused Windows): the SQLite format
  is portable.
* ``check``: run by the candidate (Windows, ``windows_cell.py`` gate P8BW) on a COPY of that store: opened by the
  engine (writer: the read-only open stays refused on Windows until P6-W is green, D10), same rankings, same facts,
  same store identity; then backed up online, restore drill, archive verified into a fresh directory, and the restored
  store gives the same rankings, facts and identity.

One JSON file (``--output``); every failure is reported, never a bare traceback. No network: any IP connection
raises. The fixed literals come from ``p6_worker.py`` (same directory, loaded by path: ``-I`` leaves the script
directory out of ``sys.path``).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys


def _p6():
    spec = importlib.util.spec_from_file_location("qualify413_p6_worker", Path(__file__).resolve().parent / "p6_worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _denied(*args, **kwargs):
    raise RuntimeError("IP network forbidden in the P8-B-W worker")


def observe(engine, p6) -> dict:
    """Rankings of the frozen queries, the live facts (id, text, project) and their digest, the store identity."""
    rankings = {}
    for query in p6.LEXICAL_QUERIES:
        hits = engine.search(query, top_k=10, project=p6.LEXICAL_PROJECT, at_time=p6.LEXICAL_AT_TIME, rerank=False)
        rankings[query] = [hit.item.text for hit in hits]
    facts = sorted([item.id, item.text, item.project] for item in engine.store.items.values()
                   if item.kind == "fact" and not item.deleted)
    return {"rankings": rankings, "facts": len(facts),
            "facts_sha256": hashlib.sha256(json.dumps(facts, ensure_ascii=True).encode()).hexdigest(),
            "store_instance_id": engine.store.meta.get("store_instance_id"),
            "marker": engine.store.meta.get("retrieval_profile")}


def create(args, p6) -> dict:
    import memory_os_v4
    from memory_os_v4 import Config, MemoryV4
    store = Path(args.store)
    if store.exists():
        raise ValueError("brand-new store required")
    report = {"command": "create", "version": memory_os_v4.__version__,
              "package_path": str(Path(memory_os_v4.__file__).resolve()),
              "fixed_data_sha256": p6.fixed_data_sha256()}
    if Path(sys.executable).parent.parent not in Path(memory_os_v4.__file__).resolve().parents:
        raise ValueError("installed package required, never the checkout")
    with MemoryV4(config=Config.lexical(data_dir=str(store))) as engine:
        added = engine.add_facts([{"text": text} for text in p6.LEXICAL_FACTS], project=p6.LEXICAL_PROJECT,
                                 event_time=p6.LEXICAL_EVENT_TIME)
        report["added"] = len(added["added"])
    with MemoryV4(config=Config.lexical(data_dir=str(store))) as engine:
        report["created"] = observe(engine, p6)
    report["files"] = sorted(path.name for path in store.iterdir())
    report["ok"] = report["added"] == len(p6.LEXICAL_FACTS)
    return report


def check(args, p6) -> dict:
    from contextlib import closing
    import memory_os_v4
    from memory_os_v4 import Config, MemoryV4
    from memory_os_v4.ops import sqlite_backup as s4
    from memory_os_v4.ops.backup import load_or_create_key
    from memory_os_v4.ops.provision import guard
    from memory_os_v4.ops.settings import OpsSettings
    from memory_os_v4.sqlite_store import SQLiteStore

    store = Path(args.store)
    expected = json.loads(Path(args.created).read_text(encoding="utf-8"))
    if Path(sys.executable).parent.parent not in Path(memory_os_v4.__file__).resolve().parents:
        raise ValueError("installed package required, never the checkout")
    if os.environ.get("MEMORY_V4_DIR") != str(store):
        raise ValueError("the backup settings must target the copied store")
    report = {"command": "check", "version": memory_os_v4.__version__,
              "package_path": str(Path(memory_os_v4.__file__).resolve()),
              "created_by": expected.get("version")}
    with MemoryV4(config=Config.lexical(data_dir=str(store))) as engine:
        report["opened"] = observe(engine, p6)
    settings = OpsSettings.from_env()
    load_or_create_key(settings.backup_key)
    root = store.parent
    with closing(SQLiteStore(store)):
        backup = s4.backup(settings, apply=True)
        if not backup.get("ok"):
            raise RuntimeError(backup)
        drill = s4.restore_drill(settings, archive=settings.backup_dir / backup["archive"], apply=True)
    report["backup"], report["restore"] = backup, drill
    if not drill.get("ok"):
        raise RuntimeError(drill)
    restored = root / "restored"
    s4.verify_archive(settings.backup_dir / backup["archive"], s4.load_key(settings.backup_key), restored,
                      lambda: guard(root))
    with MemoryV4(config=Config.lexical(data_dir=str(restored))) as engine:
        report["restored"] = observe(engine, p6)
    created = expected["created"]
    report["same"] = {moment: {key: report[moment][key] == created[key]
                               for key in ("rankings", "facts", "facts_sha256", "store_instance_id", "marker")}
                      for moment in ("opened", "restored")}
    report["ok"] = all(all(values.values()) for values in report["same"].values())
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("create", "check"))
    parser.add_argument("--store", required=True)
    parser.add_argument("--created", help="check: the JSON written by create")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    socket.create_connection = _denied
    socket.socket.connect = _denied
    try:
        p6 = _p6()
        report = create(args, p6) if args.command == "create" else check(args, p6)
    except Exception as exc:
        report = {"command": args.command, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:2000]}
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
