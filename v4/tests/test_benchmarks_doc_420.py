"""4.2.0 (Lot 3, D22, D28): BENCHMARKS.md agrees with its hashed public summary, the summary tool publishes only a
closed, typed schema without any path, and the licence and claim debts stay closed (no LoCoMo text, no unattested
figure presented as a measurement). Every check works from a git checkout and from the sdist."""
from __future__ import annotations

import copy
from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = ROOT / "v4/bench/results/beam_h2_410_summary.json"
DOC = (ROOT / "BENCHMARKS.md").read_text(encoding="utf-8")
LOCOMO_SPEAKERS = ("Caroline", "Melanie", "Gina", "Joanna", "Nate", "Audrey", "Deborah", "Jolene", "Calvin",
                   "Samantha")
LOCOMO_PHRASES = ("Smoky Mountains", "LGBTQ support group", "charity race", "named it Ned", "pursue counseling")


def load_tool():
    spec = importlib.util.spec_from_file_location("beam_h2_public_summary", ROOT / "scripts/beam_h2_public_summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def summary() -> dict:
    return json.loads(SUMMARY.read_text(encoding="utf-8"))


def tracked_files() -> list[str]:
    """Git's tracked files in a checkout; every file of the tree in an sdist (no .git)."""
    if (ROOT / ".git").exists():
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True)
        return out.stdout.splitlines()
    # In an sdist: every file of the tree, except the bytecode caches that running the tests generates (never
    # distributed: the sealed inventory excludes them). Codex Lot 3 r3 (point 2).
    return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
            if p.is_file() and not ("__pycache__" in p.parts and p.suffix in (".pyc", ".pyo"))]


# ---------------------------------------------------------------- the page and its summary
def test_the_page_cites_the_exact_bytes_of_its_summary():
    digest = hashlib.sha256(SUMMARY.read_bytes()).hexdigest()
    assert DOC.count(digest) >= 2                                   # header and hash table
    s = summary()
    assert s["format"] == "memory-os-beam-h2-public-summary-v2" and s["plan_withheld"] == ["spec.model_cache"]
    for key in ("source_commit", "manifest_sha256", "plan_sha256", "dataset_sha256", "questions_sha256",
                "private_result_sha256"):
        assert s[key] in DOC, key
    assert s["private_plan_sha256"] == s["plan_sha256"]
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
    point = lexical >= semantic - Fraction(s["threshold"]["point_margin"])
    ci = low >= -Fraction(s["threshold"]["ci_lower_margin"])
    assert (point, ci, point and ci) == (s["point_criterion_met"], s["ci_criterion_met"], s["threshold_met"]) == (
        True, False, False)
    assert (s["executed"], s["expected"], s["failed"], s["scored"], s["clusters"]) == (400, 400, 0, 355, 20)


def test_the_resolved_configurations_are_published_and_differ_in_two_fields_only():
    configs = summary()["plan_public"]["arms"]
    assert len(configs["lexical"]) == len(configs["semantic"]) == 61
    assert {k for k in configs["lexical"] if configs["lexical"][k] != configs["semantic"][k]} == {
        "use_dense", "retrieval_profile"}
    for key, value in (("fusion", "cc"), ("w_bm25", 1.5), ("candidates", 100), ("bm25_profile", "scoped_literal")):
        assert configs["semantic"][key] == value, key                       # Codex Lot 3 r2 (point 3): no "or"
        assert str(value) in DOC, key


def test_nothing_is_claimed_for_4_2_0_without_a_replay():
    section = DOC.split("## 6. Results on 4.2.0")[1].split("## 7.")[0]
    assert "**Empty.**" in section and not re.search(r"\b0\.\d{3,}", section)
    assert "H2 is therefore not claimed for 4.2.0" in DOC


def test_every_relative_link_of_the_page_resolves():
    links = re.findall(r"\]\(([^)#]+)\)", DOC)
    relative = [link for link in links if not re.match(r"https?://", link)]
    assert relative, links
    missing = [link for link in relative if not (ROOT / link).is_file()]
    assert not missing, missing


def test_the_public_summary_holds_no_local_path():
    tool = load_tool()
    text = SUMMARY.read_text(encoding="utf-8")
    assert "/Users/" not in text and "engine_file" not in text and "sys_path" not in text
    assert "model_cache\"" not in text.replace('"spec.model_cache"', "")

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                assert not tool.PATH_LIKE.search(key)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            assert not tool.PATH_LIKE.search(value), value
    walk(summary())


# ---------------------------------------------------------------- the tool (synthetic inputs)
def _inputs():
    tool = load_tool()
    s = summary()
    config = dict(s["plan_public"]["arms"]["lexical"])
    plan = copy.deepcopy(s["plan_public"])
    plan["spec"]["model_cache"] = "/Users/someone/.cache/huggingface/hub/models--x"
    plan["attested_paths"] = ["/Users/someone/plan"]
    plan["arms"] = {"lexical": config, "semantic": dict(config, use_dense=True, retrieval_profile="semantic")}
    plan_bytes = json.dumps(plan).encode()
    result = {key: copy.deepcopy(s[key]) for key in tool.RESULT if key != "arms"}
    result["plan_sha256"] = hashlib.sha256(plan_bytes).hexdigest()
    result["supervisor"] = {"isolation": {"path": "/Users/someone/x"}}
    result["arms"] = {}
    for name in ("lexical", "semantic"):
        arm = copy.deepcopy(s["arms"][name])
        arm.update(engine_file="/Users/someone/src/memory_os_v4/__init__.py", sys_path=["/Users/someone/x"])
        if arm["encoder"] is not None:
            arm["encoder"]["cache"] = "/Users/someone/.cache"
        if arm["usage"] is None:
            del arm["usage"]
        result["arms"][name] = arm
    return tool, result, plan, hashlib.sha256(plan_bytes).hexdigest()


def test_the_tool_keeps_the_closed_schema_and_withholds_the_private_fields():
    tool, result, plan, plan_sha = _inputs()
    out = tool.summarize(result, plan, "ab" * 32, plan_sha)
    text = json.dumps(out)
    assert "/Users/" not in text and "engine_file" not in text and "supervisor" not in out
    assert "attested_paths" not in text and out["plan_withheld"] == ["spec.model_cache"]
    assert "cache" not in out["arms"]["semantic"]["encoder"] and out["arms"]["lexical"]["usage"] is None


@pytest.mark.parametrize("claim", [
    "see /srv/alice/run", "see C:/Users/alice/run", "see C:\\Users\\alice", "see \\\\server\\share",
    "see ~alice/run", "see ~/run", "see ../alice/run", "see ./alice", "see file:///x", "see /home",
    # Codex Lot 3 r2 (point 1): no space before the path
    "voir `/srv/alice/run`", "voir(/srv/x)", "see:/srv/x", "~alice", "//srv/alice/run", "x=//srv", "[/home]",
    # Codex Lot 3 r3 (point 1): an underscore is not a word boundary (markdown emphasis)
    "voir _/srv/alice/run_", "_~alice_", "_./alice_", "*~/x*", "voir _C:/Users/alice_", "see _file:///x_",
    # Codex Lot 3 r4: ASCII only, a Unicode "letter" is no boundary
    "\u212a~alice", "\u0130/srv/x", "\u017f~/x",
    # Codex Lot 3 r5: a name of any characters after the opening separator
    "voir /équipe/run", "voir ./équipe/run", "voir /@cache/run", "~équipe", "~~/secret/x~~", "(../x)", "C:\\x", "~_www/x", "~.cache/x"])
def test_every_path_form_in_a_kept_field_refuses(claim):
    tool, result, plan, plan_sha = _inputs()
    result["claim"] = claim
    with pytest.raises(ValueError, match="path-like"):
        tool.summarize(result, plan, "00" * 32, plan_sha)


@pytest.mark.parametrize("claim", ["threshold 2/100", "and/or", "see v4/docs/H2_RUN_v3.md", "8677261/19681200",
                                  "Recall@10 >= 0.45", "lexical − semantic",
                                  # Codex Lot 3 r3 (point 1): no false refusal
                                  "retrieval profile: semantic", "profile:semantic", "lexical_first: false",
                                  "e.g. 4/5 of the arms", "read_write/read_only", "v1.2/v1.3",
                                  # Codex Lot 3 r4: separators and labels hold no path
                                  "Recall@10 lexical / semantic", "input_file: absent", "a / b", "ratio ~ 0.5",
                                  "x ~= y", "end with a slash /",
                                  # Codex Lot 3 r5: approximations and Markdown strike-through
                                  "Recall@10 ~0.45", "~~obsolete~~", "about ~5 s", "e.g./i.e. forms", "4/5 ~ 80 %"])
def test_ordinary_text_is_not_mistaken_for_a_path(claim):
    tool, result, plan, plan_sha = _inputs()
    result["claim"] = claim
    assert tool.summarize(result, plan, "00" * 32, plan_sha)["claim"] == claim


@pytest.mark.parametrize("key, value", [("candidates", "alice"), ("candidates", 1.5), ("use_dense", 1),
                                        ("data_dir", "/Users/alice/store"), ("data_dir", "store"),
                                        ("embed_dtype", "fp8"), ("fusion", "Has Space"), ("project_registry", "x"),
                                        ("embed_model", "not a model"), ("w_bm25", float("inf"))])
def test_each_configuration_field_has_its_own_type(key, value):
    """Codex Lot 3 r2 (point 2): a value of the wrong type in BOTH arms (plan hash updated) still refuses."""
    tool, result, plan, plan_sha = _inputs()
    for arm in ("lexical", "semantic"):
        plan["arms"][arm][key] = value
    plan_sha = result["plan_sha256"] = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
    with pytest.raises(ValueError):
        tool.summarize(result, plan, "00" * 32, plan_sha)


@pytest.mark.parametrize("field, value", [("exact", "1/0"), ("exact", "-3/00"), ("mean", float("inf")),
                                          ("mean", float("nan")), ("mean", "1e309")])
def test_numbers_must_be_finite_and_fractions_well_formed(field, value):
    tool, result, plan, plan_sha = _inputs()
    result["paired_delta"][field] = value
    with pytest.raises(ValueError):
        tool.summarize(result, plan, "00" * 32, plan_sha)


def test_an_infinity_parsed_from_json_refuses(tmp_path):
    tool, result, plan, _ = _inputs()
    plan_file, source = tmp_path / "plan.json", tmp_path / "result.json"
    plan_file.write_bytes(json.dumps(plan).encode())
    result["plan_sha256"] = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    text = json.dumps(result).replace(json.dumps(result["paired_delta"]["mean"]), "1e309", 1)
    source.write_text(text)
    with pytest.raises(ValueError):
        tool.main([str(source), str(plan_file), str(tmp_path / "out.json")])


@pytest.mark.parametrize("where", ["threshold", "bootstrap", "encoder_runtime", "config", "spec", "paired_delta"])
def test_an_extra_field_inside_a_closed_block_refuses(where):
    tool, result, plan, plan_sha = _inputs()
    target = {"threshold": result["threshold"], "bootstrap": result["bootstrap"],
              "encoder_runtime": result["arms"]["semantic"]["encoder"]["runtime"],
              "config": plan["arms"]["semantic"], "spec": plan["spec"], "paired_delta": result["paired_delta"]}[where]
    target["username"] = "alice"
    if where in ("config", "spec"):
        plan_sha = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
        result["plan_sha256"] = plan_sha
    with pytest.raises(ValueError, match="closed schema"):
        tool.summarize(result, plan, "00" * 32, plan_sha)


@pytest.mark.parametrize("damage", ["plan_mismatch", "arm_names", "arm_diff", "patch", "synthetic", "incomplete",
                                    "bad_sha", "bad_fraction"])
def test_inconsistent_inputs_refuse(damage):
    tool, result, plan, plan_sha = _inputs()
    if damage == "plan_mismatch":
        plan_sha = "11" * 32
    elif damage == "arm_names":
        result["arms"] = {"lexical": result["arms"]["lexical"], "other": result["arms"]["semantic"]}
    elif damage == "arm_diff":
        plan["arms"]["semantic"]["candidates"] = 50
        plan_sha = result["plan_sha256"] = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
    elif damage == "patch":
        result["arms"]["lexical"]["config_patch"] = {"candidates": 50}
    elif damage == "synthetic":
        result["synthetic"] = True
    elif damage == "incomplete":
        result["complete"] = False
    elif damage == "bad_sha":
        result["dataset_sha256"] = "not-a-hash"
    else:
        result["paired_delta"]["exact"] = "one third"
    with pytest.raises(ValueError):
        tool.summarize(result, plan, "00" * 32, plan_sha)


def test_the_tool_output_is_deterministic(tmp_path):
    tool, result, plan, _ = _inputs()
    source, plan_file = tmp_path / "result.json", tmp_path / "plan.json"
    plan_file.write_bytes(json.dumps(plan).encode())
    result["plan_sha256"] = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    source.write_text(json.dumps(result))
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    assert tool.main([str(source), str(plan_file), str(first)]) == 0
    assert tool.main([str(source), str(plan_file), str(second)]) == 0
    assert first.read_bytes() == second.read_bytes() and first.read_bytes().endswith(b"}\n")


# ---------------------------------------------------------------- D28: licence and claim debts stay closed
def test_no_locomo_derived_file_and_no_verbatim_longmemeval_extract_is_tracked():
    files = tracked_files()
    enrich = [f for f in files if f.startswith("v4/bench/data/enrich/")]
    assert not [f for f in enrich if f.split("/")[4].startswith("locomo_")], enrich
    assert not [f for f in enrich if f.split("/")[4] in ("lme_facets_in", "lme_questions", "ENRICH_LOG.md")]
    ignore = ROOT / "v4/bench/data/.gitignore"
    if ignore.is_file():
        for pattern in ("enrich/locomo_*/", "enrich/lme_facets_in/", "enrich/lme_questions/"):
            assert pattern in ignore.read_text(), pattern


BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".icns", ".webp", ".pdf", ".gz", ".zip", ".whl", ".tar",
                   ".sqlite3", ".db", ".npy", ".bin", ".parquet")


def test_no_locomo_text_in_any_tracked_file():
    """Codex 4.2.0 Lot 3 r1 (point 1) and r2 (point 4): EVERY tracked file is read, whatever its extension, and
    searched without regard to case for the speakers and quoted turns of LoCoMo (CC BY-NC 4.0). A file that cannot be
    decoded as UTF-8 is listed, and must be a known binary type; the only allowed mentions are this test's lists."""
    words = re.compile(r"\b(" + "|".join(LOCOMO_SPEAKERS) + r")\b", re.I)
    phrases = [phrase.lower() for phrase in LOCOMO_PHRASES]
    found, undecodable = [], []
    for name in tracked_files():
        if name == "v4/tests/test_benchmarks_doc_420.py":
            continue
        try:
            text = (ROOT / name).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            undecodable.append(name)
            continue
        if words.search(text) or any(phrase in text.lower() for phrase in phrases):
            found.append(name)
    assert not found, found
    assert all(name.lower().endswith(BINARY_SUFFIXES) for name in undecodable), undecodable


def test_the_unattested_table_and_the_a_mem_comparison_are_gone_from_the_v4_readme():
    readme = (ROOT / "v4/README.md").read_text(encoding="utf-8")
    assert "arXiv:2606.24775" not in readme and "0.859" not in readme              # the A-Mem comparison itself
    assert "0.538" not in readme and "0.815" not in readme
    assert "## Results (2026-09-13" not in readme and "../BENCHMARKS.md" in readme


@pytest.mark.parametrize("name", ["v4/RESULTS.md", "v4/docs/ROADMAP.md", "v4/docs/IDEAS.md", "v4/docs/ABLATIONS.md"])
def test_every_exploratory_history_document_carries_its_status(name):
    """Codex 4.2.0 Lot 3 r1 (point 4): the shipped documents that hold the old figures say they are not attested."""
    head = (ROOT / name).read_text(encoding="utf-8")[:1200]
    assert "BENCHMARKS.md" in head and ("non attesté" in head or "not attested" in head or "not a measurement" in head)
    assert "Point de départ mesuré" not in (ROOT / name).read_text(encoding="utf-8")


def test_the_three_datasets_are_attributed():
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for needle in ("Mohammadta/BEAM", "CC BY-SA 4.0", "xiaowu0162/LongMemEval", "Copyright (c) 2024 Di Wu",
                   "snap-research/locomo", "CC BY-NC 4.0", "never shipped in the wheel or the sdist"):
        assert needle in notices, needle


PREFIXES = ("", " ", "(", "[", "`", "_", "*", "=", ":", ",", '"', "'", "<", "{", "|", "!", "?", ";", "\u00a0", "\u212a",
            "voir ", "x=")
PATH_FORMS = ("/a", "/é", "/@x", "//x", "/-x", "/.x", "/_x", "/~x", "~a", "~é", "~/x", "~_www/x", "~.cache", "./a",
              "../a", "./é", ".//x", "C:/x", "C:\\x", "\\\\srv", "/1x")
ORDINARY = ("km/h", "TCP/IP", "1/2", "I/O", "and/or", "v4/docs/X.md", "Recall@10 ~0.45", "~~obsolete~~", "x ~= y",
            "a / b", "end /", "e.g./i.e.", "read_write/read_only", "v1.2/v1.3", "8677261/19681200", "input_file: absent",
            "profile:semantic", "ratio ~ 0.5", "about ~5 s", "2/100", "~", "/", "50 % / 50 %", "foo.bar/baz", "(4/5)",
            "`a/b`", "_a/b_", "x~y", "~-1")


def test_the_path_filter_grid_refuses_every_prefixed_path_and_keeps_ordinary_text():
    """Codex Lot 3 r1 to r5: every path form behind every prefix refuses, whatever its name is made of; ordinary
    separators, fractions, approximations and Markdown stay allowed."""
    pattern = load_tool().PATH_LIKE
    missed = [(prefix, form) for prefix in PREFIXES for form in PATH_FORMS if not pattern.search(prefix + form + " x")]
    assert not missed, missed
    refused = [text for text in ORDINARY if pattern.search(text)]
    assert not refused, refused
