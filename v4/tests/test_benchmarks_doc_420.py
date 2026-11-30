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
# 4.3.0 (Lot 0.3): the replay R1 of H2 on the frozen 4.2.0 commit, published as data (its reviewed record and its
# summary, byte-identical to the assets of the GitHub Release v4.2.0).
SUMMARY_R1 = ROOT / "v4/bench/results/beam_h2_420_r1_summary.json"
RECORD_R1 = ROOT / "v4/bench/results/approvals/beam_h2_420_r1_v1.json"
COMMIT_420 = "ec1933147c4ee2e71e084efdedc32727b15561e2"
DOC = (ROOT / "BENCHMARKS.md").read_text(encoding="utf-8")
LOCOMO_SPEAKERS = ("Caroline", "Melanie", "Gina", "Joanna", "Nate", "Audrey", "Deborah", "Jolene", "Calvin",
                   "Samantha")
LOCOMO_PHRASES = ("Smoky Mountains", "LGBTQ support group", "charity race", "named it Ned", "pursue counseling")


def load_tool():
    spec = importlib.util.spec_from_file_location("beam_h2_public_summary", ROOT / "scripts/beam_h2_public_summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reviewed_record(tool=None, path=SUMMARY) -> dict:
    """The reviewed approval record of a published summary (by default the H2 one,
    v4/bench/results/approvals/beam_h2_410_v3.json), as the tool loads it."""
    tool = tool or load_tool()
    s = summary(path)
    return tool.load_approvals()[(s["private_result_sha256"], s["private_plan_sha256"])]


def summary(path=SUMMARY) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def section(title: str) -> str:
    """The text of one numbered section of BENCHMARKS.md, from its heading to the next ``## `` heading."""
    assert DOC.count(title) == 1, title
    return DOC.split(title)[1].split("\n## ")[0]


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


def test_the_4_1_0_numbers_are_not_transferred_and_nothing_is_claimed_for_4_3_0():
    """4.3.0 (Lot 0.3): H2 belongs to 4.1.0, R1 to 4.2.0; no number is claimed for 4.3.0 without a new run."""
    assert "**H2 was therefore not transferred to 4.2.0**" in section("## 5. Results on 4.1.0")
    assert "| Measured on 4.3.0 | **nothing**" in DOC and "**Nothing is claimed for 4.3.0**" in DOC
    assert "Results on 4.3.0" not in DOC and "**Empty.**" not in DOC


# ---------------------------------------------------------------- R1 (H2 replayed on 4.2.0), published in 4.3.0
def test_the_r1_files_are_the_bytes_published_with_v4_2_0_and_the_page_cites_them():
    record_sha = hashlib.sha256(RECORD_R1.read_bytes()).hexdigest()
    summary_sha = hashlib.sha256(SUMMARY_R1.read_bytes()).hexdigest()
    assert (summary_sha, record_sha) == ("dfd17c145ea256d6d4e2da522f013af12fbef1d526fcf05b4553da54c6680a5b",
                                         "e6e069f96d8c75ddd8db36f2ec63f08f646e09ebf658791f2a664cd31d9f4bde")
    assert DOC.count(summary_sha) >= 2 and DOC.count(record_sha) >= 2   # header and table; record in §6 and table
    s = summary(SUMMARY_R1)
    assert s["format"] == "memory-os-beam-h2-public-summary-v2" and s["plan_withheld"] == ["spec.model_cache"]
    assert s["source_commit"] == COMMIT_420 and s["synthetic"] is False and s["complete"] is True
    for key in ("source_commit", "manifest_sha256", "plan_sha256", "dataset_sha256", "questions_sha256",
                "private_result_sha256"):
        assert s[key] in DOC, key
    assert s["private_plan_sha256"] == s["plan_sha256"]
    for arm in ("lexical", "semantic"):
        assert s["rankings_sha256"][arm] in DOC and s["arms"][arm]["engine_version"] == "4.2.0", arm
    assert s["arms"]["lexical"]["runtime_sha256"] in section("## 6. Results on 4.2.0")


def test_the_r1_summary_is_the_pair_its_committed_record_reviewed():
    tool, s = load_tool(), summary(SUMMARY_R1)
    record = json.loads(RECORD_R1.read_text(encoding="utf-8"))
    assert record["run"] == "beam_h2_420_r1_v1" and record["inputs"] == {
        "result_sha256": s["private_result_sha256"], "plan_sha256": s["private_plan_sha256"]}
    approvals = tool.load_approvals()
    assert approvals[(s["private_result_sha256"], s["private_plan_sha256"])]["run"] == "beam_h2_420_r1_v1"
    assert {v["run"] for v in approvals.values()} == {"beam_h2_410_v3", "beam_h2_420_r1_v1"}


def test_the_r1_numbers_of_section_6_are_the_exact_fractions_of_its_summary():
    s, text = summary(SUMMARY_R1), section("## 6. Results on 4.2.0")
    lexical = Fraction(s["recall_at_10"]["lexical"]["exact"])
    semantic = Fraction(s["recall_at_10"]["semantic"]["exact"])
    delta = Fraction(s["paired_delta"]["exact"])
    low, high = (Fraction(x) for x in s["paired_delta"]["ci95_exact"])
    assert delta == lexical - semantic
    assert f"**{float(lexical):.5f}** ({s['recall_at_10']['lexical']['exact']})" in text
    assert f"**{float(semantic):.5f}** ({s['recall_at_10']['semantic']['exact']})" in text
    assert f"−{abs(float(delta)) * 100:.3f} points" in text
    assert f"[−{abs(float(low)) * 100:.3f}, +{float(high) * 100:.3f}]" in text
    point = lexical >= semantic - Fraction(s["threshold"]["point_margin"])
    ci = low >= -Fraction(s["threshold"]["ci_lower_margin"])
    assert (point, ci, point and ci) == (s["point_criterion_met"], s["ci_criterion_met"], s["threshold_met"]) == (
        True, False, False)
    assert "**The joint threshold is\n  not met.**" in text
    assert (s["executed"], s["expected"], s["failed"], s["scored"], s["clusters"]) == (400, 400, 0, 355, 20)
    assert s["decision"] == "semantic_stays_recommended_lexical_light_profile_gap_published"
    for arm, shown in (("lexical", "18.0 s"), ("semantic", "951.9 s")):
        assert f"{s['arms'][arm]['seconds']:.1f} s" == shown and shown in text, arm
    assert f"{s['arms']['semantic']['usage']['encoder_calls']:,} encoder calls" in text
    # Codex 4.3.0 Lot 0 r1 (point 3): the counts, the decision and the run date as the page writes them
    assert f"Recall@10 ({s['scored']} scored questions, {s['clusters']} conversations)" in text
    assert f"{s['executed']} of {s['expected']} questions were executed in each arm, with {s['failed']} failures" in text
    assert "**Decision (unchanged):** the semantic profile stays the recommended one; the lexical profile is offered as" \
           " the\n  light profile, with this gap published." in text
    assert f"on the frozen 4.2.0\ncommit `{s['source_commit']}`" in text and s["run_id"] == "h2-lexical-parity-v1"
    # the summary holds no date: the run date (2026-11-29, retrieve of plan d672894b…) is the one of the 4.2.0
    # contract journal; it is pinned here so that a change of the page is a reviewed change
    assert "## 6. Results on 4.2.0 (R1, 29 November 2026)" in DOC
    # the same exact fractions as H2 on 4.1.0, as the page says
    h2 = summary()
    assert s["recall_at_10"] == h2["recall_at_10"] and s["paired_delta"]["exact"] == h2["paired_delta"]["exact"]


def _glob(pattern: str) -> re.Pattern:
    """A MANIFEST.in glob as setuptools reads it: ``*`` and ``?`` never cross ``/`` (Codex 4.3.0 Lot 0 r2, point 1).
    Character classes are not supported here and refuse, rather than being matched approximately."""
    if "[" in pattern or "]" in pattern:
        raise ValueError(f"unsupported MANIFEST.in pattern: {pattern}")
    return re.compile("".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in pattern) + r"\Z")


def _manifest_covers(relative: str, text: str | None = None) -> bool:
    """Whether MANIFEST.in, read rule by rule in order, leaves a path in the sdist. Every directive of the
    setuptools manifest template is handled (include, exclude, recursive-include, recursive-exclude, global-include,
    global-exclude, graft, prune); any other line refuses (Codex 4.3.0 Lot 0 r2, point 1)."""
    text = (ROOT / "MANIFEST.in").read_text(encoding="utf-8") if text is None else text
    name = relative.rsplit("/", 1)[-1]

    def under(directory: str) -> bool:
        return relative.startswith(directory.rstrip("/") + "/")

    covered = False
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        verb, args = words[0], words[1:]
        if verb in ("include", "exclude"):
            hit = any(_glob(p).match(relative) for p in args)
        elif verb in ("recursive-include", "recursive-exclude"):
            hit = len(args) >= 2 and under(args[0]) and any(_glob(p).match(name) for p in args[1:])
        elif verb in ("global-include", "global-exclude"):
            hit = any(_glob(p).match(name) for p in args)
        elif verb in ("graft", "prune"):
            hit = len(args) == 1 and under(args[0])
        else:
            raise ValueError(f"unsupported MANIFEST.in line: {line}")
        if hit:
            covered = verb in ("include", "recursive-include", "global-include", "graft")
    return covered


@pytest.mark.parametrize("rules, path, expected", [
    ("include v4/bench/*.json", "v4/bench/results/beam_h2_420_r1_summary.json", False),   # * never crosses /
    ("include v4/bench/results/*.json", "v4/bench/results/beam_h2_420_r1_summary.json", True),
    ("recursive-include v4/bench *.json", "v4/bench/results/beam_h2_420_r1_summary.json", True),
    ("recursive-include v4/bench *.json\nrecursive-exclude v4/bench/results *.json",
     "v4/bench/results/beam_h2_420_r1_summary.json", False),
    ("include BENCHMARKS.md\nglobal-exclude *.md", "BENCHMARKS.md", False),
    ("graft v4/bench\nprune v4/bench/results", "v4/bench/results/x.json", False),
    ("include a.json\nexclude a.json\ninclude a.json", "a.json", True),                    # order matters
    ("include x.json", "y/x.json", False),
])
def test_the_manifest_matcher_follows_the_setuptools_rules(rules, path, expected):
    assert _manifest_covers(path, rules) is expected


@pytest.mark.parametrize("rules", ["include v4/[ab].json", "unknown-directive x"])
def test_the_manifest_matcher_refuses_what_it_does_not_read(rules):
    with pytest.raises(ValueError, match="unsupported"):
        _manifest_covers("v4/a.json", rules)


def test_every_file_the_page_links_to_or_its_tests_read_travels_with_the_sdist():
    """Codex 4.3.0 Lot 0 r1 (point 1): a file added for the page (the R1 summary) must be covered by MANIFEST.in,
    or the page and these tests break in the sdist."""
    links = [link for link in re.findall(r"\]\(([^)#]+)\)", DOC) if not re.match(r"https?://", link)]
    read = [str(p.relative_to(ROOT)) for p in (SUMMARY, SUMMARY_R1, RECORD_R1, ROOT / "BENCHMARKS.md",
                                               ROOT / "scripts/beam_h2_public_summary.py")]
    missing = [path for path in links + read if not _manifest_covers(path)]
    assert not missing, missing


def test_every_relative_link_of_the_page_resolves():
    links = re.findall(r"\]\(([^)#]+)\)", DOC)
    relative = [link for link in links if not re.match(r"https?://", link)]
    assert relative, links
    missing = [link for link in relative if not (ROOT / link).is_file()]
    assert not missing, missing


@pytest.mark.parametrize("path", [SUMMARY, SUMMARY_R1], ids=["h2-410", "r1-420"])
def test_the_public_summary_holds_no_local_path(path):
    """Codex Lot 3 r6: no heuristic. Every published string is either a reviewed prose text pinned in the tool, or a
    typed token that cannot hold a path (an identifier, a version, a Hub model id "org/name", a hash, a fraction)."""
    tool = load_tool()
    text = Path(path).read_text(encoding="utf-8")
    assert "/Users/" not in text and "engine_file" not in text and "sys_path" not in text
    typed = (tool.IDENT, tool.MODEL_ID, tool.PYVERSION, tool.PLACEHOLDER, tool.SHA256, tool.HEX40, tool.FRACTION,
             tool.VERSION)
    strays = []

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value not in reviewed_record(tool, path)["reviewed_text"] \
                and value != "spec.model_cache" \
                and value != tool.FORMAT and not any(pattern.fullmatch(value) for pattern in typed):
            strays.append(value)
    walk(summary(path))
    assert not strays, strays
    for value in reviewed_record(tool, path)["reviewed_text"]:   # the reviewed prose itself holds no local path
        assert "/Users" not in value and "\\" not in value and "~/" not in value and not value.startswith("/")


# ---------------------------------------------------------------- the tool (synthetic inputs)
def run(tool, result, plan, result_sha, plan_sha):
    """The schema checks on SYNTHETIC inputs: their own pair is declared approved for this call only (the command
    line always loads the reviewed records of APPROVALS_DIR)."""
    return tool.summarize(result, plan, result_sha, plan_sha, approvals={(result_sha, plan_sha): reviewed_record(tool)})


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
    out = run(tool, result, plan, "ab" * 32, plan_sha)
    text = json.dumps(out)
    assert "/Users/" not in text and "engine_file" not in text and "supervisor" not in out
    assert "attested_paths" not in text and out["plan_withheld"] == ["spec.model_cache"]
    assert "cache" not in out["arms"]["semantic"]["encoder"] and out["arms"]["lexical"]["usage"] is None


LEAKS = ("/srv/alice/run", "/ secret/alice", "./ secret/alice", "../ secret/alice", "C:private/report.txt",
         "C:\\Users\\alice", "\\\\server\\share", "~alice", "~/run", "~_www/x", "/équipe/run", "./équipe/run",
         "/@cache/run", "file:///x", "`/srv/x`", "_/srv/x_", "\u212a~alice")


@pytest.mark.parametrize("claim", [f"see {leak}" for leak in LEAKS] + [
    # Codex Lot 3 r6: ordinary prose is refused too, by POLICY (not reviewed), never by a guess about paths
    "rapport qualité/coût", "résumé/abstract", "π/2", "Recall@10 ~.45", "retrieval profile: semantic"])
def test_prose_that_was_not_reviewed_refuses_whatever_it_contains(claim):
    tool, result, plan, plan_sha = _inputs()
    result["claim"] = claim
    with pytest.raises(ValueError, match="not a text"):
        run(tool, result, plan, "00" * 32, plan_sha)


def test_reviewed_prose_is_published_exactly():
    tool, result, plan, plan_sha = _inputs()
    out = run(tool, result, plan, "00" * 32, plan_sha)
    assert out["claim"] == summary()["claim"] and out["claim"] in reviewed_record(tool)["reviewed_text"]
    assert len(reviewed_record(tool)["reviewed_text"]) == 15


@pytest.mark.parametrize("where, value", [
    ("model", "secret/alice"), ("run_id", "client-alice-confidentiel"), ("data_dir", "<dossier medical alice>"),
    ("device", "cuda"), ("engine_version", "9.9.9"), ("python", "3.11.99 (main, Jan  1 2030, 00:00:00) [Clang 1.0]"),
    ("claim_from_another_field", None), ("decision_met_as_not_met", None)])
def test_a_well_formed_value_that_was_not_reviewed_for_its_field_refuses(where, value):
    """Codex Lot 3 r7: syntax is not confidentiality. Every published string must be one of the values reviewed for
    ITS field (APPROVED), so a valid-looking private value, or a reviewed text moved to another field, refuses."""
    tool, result, plan, plan_sha = _inputs()
    if where == "model":
        result["arms"]["semantic"]["encoder"]["model"] = value
    elif where == "run_id":
        result["run_id"] = value
    elif where == "device":
        result["arms"]["semantic"]["encoder"]["device"] = value
    elif where == "engine_version":
        result["arms"]["lexical"]["engine_version"] = value
    elif where == "python":
        result["arms"]["lexical"]["python"] = value
    elif where == "claim_from_another_field":
        result["claim"] = plan["decision"]["met"]                  # a reviewed text, but not reviewed as a claim
    elif where == "decision_met_as_not_met":
        plan["decision"]["not_met"] = plan["decision"]["met"]
        plan_sha = result["plan_sha256"] = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
    else:
        for arm in ("lexical", "semantic"):
            plan["arms"][arm]["data_dir"] = value
        plan_sha = result["plan_sha256"] = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
    with pytest.raises(ValueError, match="approved value|not a text|not a"):
        run(tool, result, plan, "00" * 32, plan_sha)


@pytest.mark.parametrize("path", [SUMMARY, SUMMARY_R1], ids=["h2-410", "r1-420"])
def test_every_published_string_is_an_approved_value_of_its_field(path):
    tool = load_tool()
    s = summary(path)
    free = []

    def walk(value, where):
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{where}.{key}")
        elif isinstance(value, list):
            for item in value:
                walk(item, f"{where}[]")
        elif isinstance(value, str):
            field = where.replace("$s.plan_public", "$plan").replace("$s", "$result")
            if value not in reviewed_record(tool, path)["values"].get(field, ()):
                free.append((field, value))
    walk({k: s[k] for k in tool.RESULT}, "$s")
    walk(s["plan_public"], "$s.plan_public")
    hashes = [(f, v) for f, v in free if tool.SHA256.fullmatch(v) or tool.HEX40.fullmatch(v) or tool.FRACTION.fullmatch(v)]
    assert free == hashes, [item for item in free if item not in hashes]


@pytest.mark.parametrize("leak", LEAKS + ("a/b/c", "a b", "UPPER", ""))
@pytest.mark.parametrize("where", ["run_id", "decision", "engine", "device", "python", "model", "kinds", "data_dir"])
def test_a_typed_field_cannot_hold_a_path(where, leak):
    tool, result, plan, plan_sha = _inputs()
    if where in ("run_id", "decision"):
        result[where] = leak
    elif where == "engine":
        result["arms"]["lexical"]["engine"] = leak
    elif where == "device":
        result["arms"]["semantic"]["encoder"]["device"] = leak
    elif where == "python":
        result["arms"]["lexical"]["python"] = leak
    elif where == "model":
        result["arms"]["semantic"]["encoder"]["model"] = leak
    else:
        if where == "kinds":
            plan["search"]["kinds"] = [leak]
        else:
            for arm in ("lexical", "semantic"):
                plan["arms"][arm]["data_dir"] = leak
        plan_sha = result["plan_sha256"] = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
    with pytest.raises(ValueError):
        run(tool, result, plan, "00" * 32, plan_sha)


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
        run(tool, result, plan, "00" * 32, plan_sha)


@pytest.mark.parametrize("field, value", [("exact", "1/0"), ("exact", "-3/00"), ("mean", float("inf")),
                                          ("mean", float("nan")), ("mean", "1e309")])
def test_numbers_must_be_finite_and_fractions_well_formed(field, value):
    tool, result, plan, plan_sha = _inputs()
    result["paired_delta"][field] = value
    with pytest.raises(ValueError):
        run(tool, result, plan, "00" * 32, plan_sha)


def test_an_infinity_parsed_from_json_refuses():
    tool, result, plan, plan_sha = _inputs()
    parsed = json.loads(json.dumps(result).replace(json.dumps(result["paired_delta"]["mean"]), "1e309", 1))
    with pytest.raises(ValueError):
        run(tool, parsed, plan, "00" * 32, plan_sha)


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
        run(tool, result, plan, "00" * 32, plan_sha)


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
        run(tool, result, plan, "00" * 32, plan_sha)


def test_the_tool_output_is_deterministic(tmp_path):
    tool, result, plan, plan_sha = _inputs()
    first = json.dumps(run(tool, result, plan, "ab" * 32, plan_sha), indent=1, sort_keys=True, ensure_ascii=False)
    second = json.dumps(run(tool, result, plan, "ab" * 32, plan_sha), indent=1, sort_keys=True, ensure_ascii=False)
    assert first == second


def test_the_command_line_publishes_only_the_reviewed_pair_of_files(tmp_path):
    """Codex Lot 3 r8: a private value may be all digits or hex. Changing one number, one fraction or one hash of a
    valid result changes its SHA-256, and the command line (reviewed records only) refuses before writing."""
    tool, result, plan, _ = _inputs()
    plan_file = tmp_path / "plan.json"
    plan_file.write_bytes(json.dumps(plan).encode())
    result["plan_sha256"] = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    for change in ("seed", "fraction", "hash", "none"):
        variant = copy.deepcopy(result)
        if change == "seed":
            variant["bootstrap"]["seed"] = 33612345678                  # a phone number, all digits
        elif change == "fraction":
            variant["paired_delta"]["exact"] = "-33612345/678"
        elif change == "hash":
            variant["dataset_sha256"] = "5ec7e7" * 10 + "abcd"           # a 64-hex secret
        source, out = tmp_path / f"{change}.json", tmp_path / f"{change}-out.json"
        source.write_text(json.dumps(variant))
        with pytest.raises(ValueError, match="reviewed pair"):
            tool.main([str(source), str(plan_file), str(out)])
        assert not out.exists()


def test_the_approved_pair_is_the_one_the_published_summary_names():
    tool, s = load_tool(), summary()
    approvals = tool.load_approvals()          # other runs (R1) add their own records; this pair stays approved
    assert approvals[(s["private_result_sha256"], s["private_plan_sha256"])]["run"] == "beam_h2_410_v3"


def test_an_infinity_or_a_changed_number_never_reaches_the_schema_through_the_command_line(tmp_path):
    tool, result, plan, _ = _inputs()
    plan_file, source = tmp_path / "plan.json", tmp_path / "result.json"
    plan_file.write_bytes(json.dumps(plan).encode())
    result["plan_sha256"] = hashlib.sha256(plan_file.read_bytes()).hexdigest()
    source.write_text(json.dumps(result).replace(json.dumps(result["paired_delta"]["mean"]), "1e309", 1))
    with pytest.raises(ValueError):
        tool.main([str(source), str(plan_file), str(tmp_path / "out.json")])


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



def test_each_input_digest_is_checked_on_its_own():
    """Codex Lot 3 r9 (non-blocking): the approved pair, and only it, passes; changing the result digest alone or the
    plan digest alone refuses."""
    tool, result, plan, plan_sha = _inputs()
    result_sha = "ab" * 32
    approved = {(result_sha, plan_sha): reviewed_record(tool)}
    assert tool.summarize(result, plan, result_sha, plan_sha, approvals=approved)["run_id"] == result["run_id"]
    with pytest.raises(ValueError, match="reviewed pair"):
        tool.summarize(result, plan, "cd" * 32, plan_sha, approvals=approved)                # result digest only
    with pytest.raises(ValueError, match="reviewed pair"):
        tool.summarize(result, plan, result_sha, "ef" * 32, approvals=approved)              # plan digest only
    with pytest.raises(ValueError, match="reviewed pair"):
        tool.summarize(result, plan, result_sha, plan_sha)                                  # the CLI's default pair


def test_an_approved_field_that_the_schema_never_publishes_refuses():
    """Codex R1 tooling r1 (non-blocking): a reviewed record naming a field the publication never consults is a mistake
    in the record (a typo would silently approve nothing), so it refuses instead of being ignored."""
    tool, result, plan, plan_sha = _inputs()
    record = reviewed_record(tool)
    assert run(tool, result, plan, "a" * 64, plan_sha)["format"] == "memory-os-beam-h2-public-summary-v2"
    record = {**record, "values": {**record["values"], "$result.not_a_field": frozenset({"x"})}}
    with pytest.raises(ValueError, match="not published"):
        tool.summarize(result, plan, "a" * 64, plan_sha, approvals={("a" * 64, plan_sha): record})
