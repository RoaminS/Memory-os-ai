"""Deployed server facts, never claims about remote client installations."""

from __future__ import annotations

from functools import lru_cache
import os

from . import __version__, mcp_app, secret_guard


@lru_cache(maxsize=1)
def _detected_cell() -> tuple:
    from .ops.cell import detect
    report = detect()
    return report.get("cell_id"), report.get("label")


def platform_status() -> dict:
    """4.1.3 (D7): the platform cell of THIS server. ``unqualified`` when started by ``memory-os-admin serve
    --allow-unqualified-platform``: no qualification claim is made for it."""
    cell_id, label = _detected_cell()
    if os.environ.get("MEMORY_V4_PLATFORM_UNQUALIFIED") == "1":
        return {"cell": "unqualified", "label": label, "qualification_claim": None}
    return {"cell": cell_id or "unretained", "label": label, "qualification_claim": "retained-cell" if cell_id else None}


def deployed(engine, build: dict) -> dict:
    import sqlite3  # 4.3.0 (W1): an import statement, not __import__ (the E2 guard refuses that name); same module

    from .brief_tokens import status
    from .ops.qualified_runtime import inspect_current
    from .config import LEXICAL_MARKER, LEXICAL_POLICY, PROFILE_LEXICAL, inert_cos_settings
    from . import onnx_embed
    from .fact_updates import mutation_policy

    cfg = engine.config
    lexical = cfg.retrieval_profile == PROFILE_LEXICAL
    if lexical:
        # Encoder absent by choice of profile: a normal state, distinct from a missing dependency
        # or a drift, which only the runtime inspection below can report.
        encoding = {"state": "absent_by_profile", "model": None, "profile": None, "loaded": False}
    else:
        encoding = {
            "model": cfg.embed_model,
            "requested_device": cfg.device,
            "profile": engine._compute_profile(),
            "loaded": engine._retrieval_ready,
            "profile_source": "loaded_encoder" if engine._retrieval_ready else "historical_store_metadata",
        }
        if onnx_embed.selected(cfg.embed_model):
            encoding.update(backend=onnx_embed.BACKEND, status="experimental")
    return {
        "schema_version": 1,
        "platform": platform_status(),
        "retrieval_profile": dict(LEXICAL_MARKER) if lexical else {"name": cfg.retrieval_profile, "policy": None},
        "runtime": inspect_current(profile=onnx_embed.runtime_catalog(cfg.embed_model, cfg.retrieval_profile),
                                   extras=('ops', 'brief')),
        "engine": {"name": "memory-os-v4", "version": __version__, **build},
        "store": {
            "backend": cfg.store_backend,
            "instance_id": engine.store.meta.get("store_instance_id"),
            "atomic_mutations": cfg.store_backend == "sqlite_s1",
            "sqlite_version": sqlite3.sqlite_version,  # library loaded by THIS server process
        },
        "encoding": encoding,
        "policies": {
            "maintenance": engine.maintenance_status(),
            "writes": engine.write_status(),
            "write_mode": cfg.write_mode,
            "bm25_profile": cfg.bm25_profile,
            "lexical_guard_k": cfg.lexical_guard_k,
            "fusion": cfg.fusion,
            "ranking_policy": LEXICAL_POLICY if lexical else None,
            "request_receipts": "l3-v2",
            "automatic_mutation_replay": False,
            "mutations": mutation_policy(),
            "deprecated_inert_settings": inert_cos_settings(),
        },
        "projects": {
            "registry_enabled": engine.projects.document is not None,
            "registry_sha256": engine.projects.sha256,
            "unknown_labels": "refused" if engine.projects.document is not None else "literal",
            "automatic_merge": False,
        },
        "brief": {
            "default_mode": "compact",
            "compact": True,
            "wire_formats": ["legacy", "compact_v2"],
            "negotiation": "tool_input_schema",
            "compact_budget_tokens_range": [200, 1500],
            "whole_units": True,
            "value_ranking": "brief-v5-pa-v1",
            "caller_identity": "relay_clientInfo_declarative",
            "coverage": "scoped_candidates_v1",
            "unit_layout": "body_spans_v1",
            "initial_section_shares": {"blocks": .30, "tasks": .20},
            "candidate_limits": {"memory": 40, "blocks": 16, "tasks": 10},
            "max_envelope_bytes": 6000,
            "max_envelope_tokens": 1500,
            "tokenizer": status(),
            "detailed": True,
            "expansion": True,
        },
        "fact_corrections": {
            "contract": "b2-v1", "controlled": cfg.store_backend == 'sqlite_s1',
            "fast_apply": "one_explicit_impact_with_revision_reason_request_id",
            "legacy": "correction_unverified", "legacy_max_impacts": 3,
            "caller_identity": "declarative_not_authenticated",
        },
        "change_journal": {"available": cfg.store_backend == "sqlite_s1", "coverage": "prospective", "automatic_purge": False, "alert_bytes": 10*1024*1024},
        "readiness_audit": {"max_reuse_seconds": 1.0,
                            "sqlite_invalidation": "writer_generation_sql_changes_data_version_file_stat",
                            "live_checks_every_request": True,
                            "untracked_memory_fault_detection_seconds": 1.0},
        "retrieval_ready": engine._retrieval_ready,
        "client_relays": "unknown_to_server",
        "work_state": cfg.store_backend == 'sqlite_s1' and cfg.work_state,
        "block_cas": cfg.store_backend == 'sqlite_s1' and cfg.work_state,
        # 4.4.0 (D10, arbitrage S6): additive. A 4.3.x server has no such key: its writes are not guarded.
        "write_guards": {"secret_guard": secret_guard.CATALOG_ID},
        # 4.4.0 (Lot 3, A24): additive, constants only (no file read). A 4.3.x server has no such key: no MCP App.
        "mcp_app": mcp_app.deployed(),
    }


def readiness_snapshot(engine, build):
    from .readiness import engine_readiness

    if engine is None:
        return False, "engine_not_loaded", None
    if not engine._lock.acquire(blocking=False):
        return False, "engine_busy", None
    try:
        ok, reason = engine_readiness(engine)
        return ok, reason, deployed(engine, build) if ok else None
    finally:
        engine._lock.release()
