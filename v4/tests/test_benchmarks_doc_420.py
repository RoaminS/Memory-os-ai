"""4.2.0 (Lot 3, D22, D28): BENCHMARKS.md agrees with its hashed public summary, the summary tool never publishes a
local path, and the licence debts stay closed (no LoCoMo-derived file, no unattested table in v4/README.md)."""
from __future__ import annotations

from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = ROOT / "v4/bench/results/beam_h2_410_summary.json"
DOC = (ROOT / "BENCHMARKS.md").read_text(encoding="utf-8")


def load_tool():
    spec = importlib.util.spec_from_file_location("beam_h2_public_summary", ROOT / "scripts/beam_h2_public_summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def summary() -> dict:
    return json.loads(SUMMARY.read_text(encoding="utf-8"))


def test_the_page_cites_the_exact_bytes_of_its_summary():
    digest = hashlib.sha256(SUMMARY.read_bytes()).hexdigest()
    assert DOC.count(digest) >= 2                                   # header and hash table
    s = summary()
    for key in ("source_commit", "manifest_sha256", "plan_sha256", "dataset_sha256", "questions_sha256",
                "private_result_sha256"):
        assert s[key] in DOC, key
    for arm in ("lexical", "semantic"):
        assert s["rankings_sha256"][arm] in DOC, arm


def test_the_published_numbers_are_the_exact_fractions_of_the_summary():
    s = summary()
    lexical = Fraction(s["recall_at_10"]["lexical"]["exact"])
    semantic = Fraction(s["recall_at_10"]["semantic"]["exact"])
    delta = Fraction(s["paired_delta"]["exact"])
    low, high = (Fraction(x) for x in s["paired_delta"]["ci95_exact"])
    assert delta == lexical - semantic
    assert f"{float(lexical):.5f}" == "0.44089" and f"{float(semantic):.5f}" == "0.45764"
    assert s["recall_at_10"]["lexical"]["exact"] in DOC and s["recall_at_10"]["semantic"]["exact"] in DOC
    assert f"−{abs(float(delta)) * 100:.3f} points" in DOC
    assert f"[−{abs(float(low)) * 100:.3f}, +{float(high) * 100:.3f}]" in DOC
    # the pre-registered rule, recomputed in exact arithmetic
    point = lexical >= semantic - Fraction(s["threshold"]["point_margin"])
    ci = low >= -Fraction(s["threshold"]["ci_lower_margin"])
    assert (point, ci, point and ci) == (s["point_criterion_met"], s["ci_criterion_met"], s["threshold_met"]) == (
        True, False, False)
    assert (s["executed"], s["expected"], s["failed"], s["scored"], s["clusters"]) == (400, 400, 0, 355, 20)


def test_nothing_is_claimed_for_4_2_0_without_a_replay():
    section = DOC.split("## 6. Results on 4.2.0")[1].split("## 7.")[0]
    assert "**Empty.**" in section and not re.search(r"\b0\.\d{3,}", section)
    assert "H2 is therefore not claimed for 4.2.0" in DOC


def test_the_public_summary_holds_no_local_path():
    text = SUMMARY.read_text(encoding="utf-8")
    assert not load_tool().FORBIDDEN.search(text)
    assert "/Users/" not in text and "engine_file" not in text and "sys_path" not in text


def _result(**changes) -> dict:
    base = {key: None for key in load_tool().TOP}
    base.update(synthetic=False, complete=True, claim="retrieval only",
                arms={"lexical": {"arm": "lexical", "engine_file": "/Users/someone/src/memory_os_v4/__init__.py",
                                  "sys_path": ["/Users/someone/x"], "encoder": None},
                      "semantic": {"arm": "semantic", "encoder": {"model": "m", "cache": "/Users/someone/.cache"},
                                   "usage": {"encoder_calls": 3, "path": "/Users/someone/u"}}})
    base.update(changes)
    return base


def test_the_tool_keeps_a_closed_list_and_drops_every_path():
    tool = load_tool()
    out = tool.summarize(_result(), "ab" * 32)
    assert out["private_result_sha256"] == "ab" * 32 and out["format"] == "memory-os-beam-h2-public-summary-v1"
    assert "engine_file" not in out["arms"]["lexical"] and "sys_path" not in out["arms"]["lexical"]
    assert "cache" not in out["arms"]["semantic"]["encoder"] and "path" not in out["arms"]["semantic"]["usage"]
    assert "/Users/" not in json.dumps(out)


@pytest.mark.parametrize("bad", [{"claim": "see /Users/someone/run"}, {"claim": "C:\\Users\\x"},
                                 {"claim": "under ~/memory"}, {"synthetic": True}, {"complete": False}])
def test_the_tool_refuses_a_path_left_in_a_kept_field_or_a_partial_run(bad):
    with pytest.raises(ValueError):
        load_tool().summarize(_result(**bad), "00" * 32)


def test_the_tool_refuses_a_file_that_is_not_an_h2_result():
    with pytest.raises(ValueError, match="not an H2 result"):
        load_tool().summarize({"run_id": "x"}, "00" * 32)


def test_the_tool_output_is_deterministic(tmp_path):
    tool = load_tool()
    source = tmp_path / "result.json"
    source.write_text(json.dumps(_result()))
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    assert tool.main([str(source), str(first)]) == 0 and tool.main([str(source), str(second)]) == 0
    assert first.read_bytes() == second.read_bytes() and first.read_bytes().endswith(b"}\n")


# ---------------------------------------------------------------- D28: licence and claim debts stay closed
def test_no_locomo_derived_file_and_no_verbatim_longmemeval_extract():
    enrich = ROOT / "v4/bench/data/enrich"
    if enrich.is_dir():
        names = {p.name for p in enrich.iterdir()}
        assert not {n for n in names if n.startswith("locomo_")}, names
        assert not names & {"lme_facets_in", "lme_questions", "ENRICH_LOG.md"}, names
    ignore = (ROOT / "v4/bench/data/.gitignore").read_text() if (ROOT / "v4/bench/data/.gitignore").is_file() else None
    if ignore is not None:
        for pattern in ("enrich/locomo_*/", "enrich/lme_facets_in/", "enrich/lme_questions/"):
            assert pattern in ignore, pattern


def test_the_unattested_table_and_the_a_mem_comparison_are_gone_from_the_v4_readme():
    readme = (ROOT / "v4/README.md").read_text(encoding="utf-8")
    assert "arXiv:2606.24775" not in readme and "0.859" not in readme              # the A-Mem comparison itself
    assert "0.538" not in readme and "0.815" not in readme
    assert "## Results (2026-09-13" not in readme and "../BENCHMARKS.md" in readme


def test_the_three_datasets_are_attributed():
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for needle in ("Mohammadta/BEAM", "CC BY-SA 4.0", "xiaowu0162/LongMemEval", "Copyright (c) 2024 Di Wu",
                   "snap-research/locomo", "CC BY-NC 4.0", "never shipped in the wheel or the sdist"):
        assert needle in notices, needle
