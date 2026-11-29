"""4.2.0, replay R1 tooling (contract §3 Lot 3 point 4; Romain's GO of 2026-11-29): production paths refused, the
two downloads pinned and verified by construction, the dedicated runtime built offline from the hashed lock, and the
H2 entry points without any production default. Nothing here touches the network: every fetch is injected."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys

import pytest

from bench.e2e import beam, beam_h2, r1_acquire, r1_guard, r1_runtime
from bench.e2e.guard import ResourceStop

ROOT = Path(__file__).resolve().parents[2]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Recorder:
    def __init__(self, fail_after=None):
        self.calls, self.fail_after = [], fail_after

    def __call__(self, path):
        self.calls.append(Path(path))
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise ResourceStop("swap 9000000000 > 8500000000 bytes")
        return {"swap_bytes": 0, "free_bytes": 10**12}


def opener_for(payloads: dict):
    def opener(url):
        for name in sorted(payloads, key=len, reverse=True):     # exact file names: "config.json" never answers
            if url.endswith(name if name.startswith(".") else "/" + name):   # for "1_Pooling/config.json"
                return io.BytesIO(payloads[name])
        raise AssertionError(f"unexpected URL {url}")
    return opener


# ---------------------------------------------------------------- production paths
@pytest.mark.parametrize("relative", [".memory-os-v4/store", "Memory-os-ai/v4/bench/data", "memory-os-ai/x",
                                      ".memory-os-runtime/venv-4.0.8/bin/python", ".config/memory-os/http.token",
                                      ".local/state/memory-os/x", "Library/LaunchAgents/x.plist",
                                      ".cache/huggingface/hub/models--x", ".CACHE/HuggingFace/hub"])
def test_every_production_root_is_refused_whatever_the_case(tmp_path, relative):
    with pytest.raises(ValueError, match="production path"):
        r1_guard.refuse_production(tmp_path / relative, what="x", home=tmp_path)


def test_a_link_into_production_is_refused(tmp_path):
    (tmp_path / ".memory-os-v4").mkdir()
    (tmp_path / "innocent").symlink_to(tmp_path / ".memory-os-v4", target_is_directory=True)
    with pytest.raises(ValueError, match="production path"):
        r1_guard.refuse_production(tmp_path / "innocent" / "data", what="x", home=tmp_path)


def test_a_link_in_the_middle_of_the_path_is_refused_even_when_the_end_links_out(tmp_path):
    venv_bin = tmp_path / ".memory-os-runtime" / "venv-4.0.8" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to(sys.executable)          # a venv python resolves to the base interpreter
    (tmp_path / "innocent").symlink_to(tmp_path / ".memory-os-runtime", target_is_directory=True)
    with pytest.raises(ValueError, match="production path"):
        r1_guard.refuse_production(tmp_path / "innocent" / "venv-4.0.8" / "bin" / "python", what="x", home=tmp_path)


def test_an_empty_home_never_makes_the_roots_relative(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".memory-os-v4").mkdir()
    assert r1_guard.refuse_production(tmp_path / "elsewhere", what="x", home="") == tmp_path / "elsewhere"
    assert all(root.is_absolute() for root in r1_guard.production_roots(None))


def test_a_dedicated_directory_is_accepted_and_resources_use_its_volume(tmp_path, monkeypatch):
    target = tmp_path / "memory-os-local" / "r1" / "data"
    assert r1_guard.refuse_production(target, what="x", home=tmp_path) == target
    seen = []
    monkeypatch.setattr(r1_guard, "sample", lambda path, limits: seen.append(path) or {"ok": True})
    assert r1_guard.check_resources(target) == {"ok": True} and seen == [tmp_path]


# ---------------------------------------------------------------- BEAM 100K
PARQUET = b"synthetic parquet bytes"
ROWS = [{"conversation_id": str(i)} for i in range(r1_acquire.CONVERSATIONS)]
JSONL = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ROWS).encode()


def fake_converter(parquet: Path, jsonl: Path) -> int:
    assert parquet.read_bytes() == PARQUET
    jsonl.write_bytes(JSONL)
    return len(ROWS)


def listing(*entries):
    return lambda url: [{"path": "data/README.md"}, *entries]


def beam_call(tmp_path, *, entries=None, payload=PARQUET, converter=fake_converter, data_sha=None, resources=None,
              go="GO Romain 2026-11-30", arrow="23.0.0", destination=None):
    entries = entries if entries is not None else [{"path": "data/100K-00000-of-00001.parquet", "size": len(PARQUET),
                                                     "lfs": {"oid": sha(PARQUET)}}]
    fetched = []

    def fetch_json(url):
        fetched.append(url)
        return listing(*entries)(url)
    destination = destination or tmp_path / "r1" / "beam_100k"
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = r1_acquire.acquire_beam(destination, go, fetch_json=fetch_json,
                                     opener=opener_for({".parquet": payload}), converter=converter,
                                     arrow_version=lambda: arrow, resources=resources or Recorder(),
                                     parquet_sha=sha(PARQUET), data_sha=data_sha or sha(JSONL), home=tmp_path)
    return result, destination, fetched


def test_beam_acquisition_writes_the_frozen_corpus_only_after_every_check(tmp_path):
    resources = Recorder()
    result, destination, fetched = beam_call(tmp_path, resources=resources)
    assert sorted(p.name for p in destination.iterdir()) == ["PROVENANCE.json", "beam_100k.jsonl", "beam_100k.parquet"]
    provenance = json.loads((destination / "PROVENANCE.json").read_text())
    # the keys beam.audit and beam_h2.inventory require
    assert provenance["revision"] == beam.REVISION and provenance["license"] == "cc-by-sa-4.0"
    assert provenance["sha256"] == sha(PARQUET) and provenance["derived_jsonl"]["sha256"] == sha(JSONL)
    assert provenance["romain_download_go"] == "GO Romain 2026-11-30" and provenance["inference_calls"] == 0
    assert fetched == [f"https://huggingface.co/api/datasets/{r1_acquire.DATASET}/tree/{beam.REVISION}/data"]
    assert len(resources.calls) >= 2                                     # before the network, then during it
    assert not [p for p in destination.parent.iterdir() if p.name.startswith(".")]


def test_the_frozen_digests_are_the_h2_ones():
    assert beam.PARQUET_SHA.startswith("c0519be2") and beam.DATA_SHA.startswith("613b85b9")
    assert beam.REVISION == "3205395e897e7318c7b094ef4e6047b9b82dbb03" and r1_acquire.PYARROW_VERSION == "23.0.0"


@pytest.mark.parametrize("case", ["no_go", "exists", "production", "arrow"])
def test_beam_refusals_before_any_network(tmp_path, case):
    kwargs, destination = {}, tmp_path / "r1" / "beam_100k"
    if case == "no_go":
        kwargs["go"] = "  "
    elif case == "exists":
        destination.mkdir(parents=True)
    elif case == "production":
        destination = tmp_path / ".memory-os-v4" / "beam"
    else:
        kwargs.update(arrow="24.0.0", converter=r1_acquire.convert_with_pyarrow)
    fetched = []

    def fetch_json(url):
        fetched.append(url)
        return []
    destination.parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError):
        r1_acquire.acquire_beam(destination, kwargs.get("go", "GO"), fetch_json=fetch_json, opener=opener_for({}),
                                converter=kwargs.get("converter", fake_converter),
                                arrow_version=lambda: kwargs.get("arrow", "23.0.0"), resources=Recorder(),
                                home=tmp_path)
    assert fetched == []


@pytest.mark.parametrize("damage", ["no_match", "two_matches", "too_big", "wrong_bytes", "wrong_jsonl",
                                    "wrong_rows", "resources"])
def test_beam_refusals_never_create_the_destination(tmp_path, damage):
    entry = {"path": "data/100K-00000-of-00001.parquet", "size": len(PARQUET), "lfs": {"oid": sha(PARQUET)}}
    kwargs = {}
    if damage == "no_match":
        kwargs["entries"] = [dict(entry, lfs={"oid": "0" * 64})]
    elif damage == "two_matches":
        kwargs["entries"] = [entry, dict(entry, path="data/copy.parquet")]
    elif damage == "too_big":
        kwargs["entries"] = [dict(entry, size=r1_acquire.PARQUET_CAP + 1)]
    elif damage == "wrong_bytes":
        kwargs["payload"] = b"synthetic parquet BYTES"
    elif damage == "wrong_jsonl":
        kwargs["data_sha"] = "1" * 64
    elif damage == "wrong_rows":
        kwargs["converter"] = lambda parquet, jsonl: jsonl.write_bytes(JSONL) and 19
    else:
        kwargs["resources"] = Recorder(fail_after=1)
    destination = tmp_path / "r1" / "beam_100k"
    with pytest.raises((ValueError, ResourceStop)):
        beam_call(tmp_path, destination=destination, **kwargs)
    assert not destination.exists()
    leftovers = [p.name for p in destination.parent.iterdir()]
    assert all(".rejected-" in name for name in leftovers), leftovers   # evidence kept, never at the destination


def test_the_beam_command_line_without_go_only_prints_the_plan(tmp_path):
    done = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/acquire_beam_100k.py"),
                           "--data-dir", str(tmp_path / "beam")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    plan = json.loads(done.stdout)
    assert plan["plan_only"] is True and plan["jsonl_sha256"] == beam.DATA_SHA and not (tmp_path / "beam").exists()


# ---------------------------------------------------------------- Granite
def synthetic_record(files: dict) -> dict:
    hashes = {name: sha(data) for name, data in files.items()}
    return {"model": "ibm-granite/granite-embedding-97m-multilingual-r2", "revision": "a" * 40,
            "bytes": sum(len(d) for d in files.values()), "files": hashes,
            "files_sha256": sha(json.dumps(hashes, sort_keys=True).encode())}


GRANITE_FILES = {"config.json": b'{"x": 1}', "model.safetensors": b"weights", "1_Pooling/config.json": b"{}"}


def test_granite_acquisition_builds_the_hub_layout_from_reviewed_digests(tmp_path):
    root = tmp_path / "r1-hub"
    root.mkdir()
    record = synthetic_record(GRANITE_FILES)
    result = r1_acquire.acquire_granite(root, "GO Romain 2026-11-30", record=record, home=tmp_path,
                                        opener=opener_for(GRANITE_FILES), resources=Recorder())
    model = root / "models--ibm-granite--granite-embedding-97m-multilingual-r2"
    assert result["destination"] == str(model) and (model / "refs/main").read_text() == "a" * 40
    snapshot = model / "snapshots" / ("a" * 40)
    assert {str(p.relative_to(snapshot)) for p in snapshot.rglob("*") if p.is_file()} == set(GRANITE_FILES)


@pytest.mark.parametrize("damage", ["wrong_file", "wrong_size", "unsafe_name", "production", "shared_cache"])
def test_granite_refusals_never_create_the_model_directory(tmp_path, damage):
    root, files = tmp_path / "r1-hub", dict(GRANITE_FILES)
    record = synthetic_record(files)
    if damage == "wrong_file":
        files["model.safetensors"] = b"WEIGHTS"
    elif damage == "wrong_size":
        record["bytes"] += 1
    elif damage == "unsafe_name":
        record["files"]["../escape"] = sha(b"x")
        files["../escape"] = b"x"
    elif damage == "production":
        root = tmp_path / ".memory-os-v4" / "hub"
    else:
        root = tmp_path / ".cache" / "huggingface" / "hub"
    root.mkdir(parents=True)
    with pytest.raises(ValueError):
        r1_acquire.acquire_granite(root, "GO", record=record, home=tmp_path, opener=opener_for(files),
                                   resources=Recorder())
    assert not (root / "models--ibm-granite--granite-embedding-97m-multilingual-r2").exists()


def test_the_reviewed_granite_record_is_the_h2_snapshot():
    record = r1_acquire.granite_record()
    assert record["revision"] == beam_h2.GRANITE_REVISION and record["model"] == beam_h2.GRANITE
    assert record["bytes"] == 220_227_876 and len(record["files"]) == 10
    assert record["files_sha256"].startswith("8efecb58")
    assert any(name.endswith(".safetensors") for name in record["files"])


# ---------------------------------------------------------------- dedicated runtime
def synthetic_lock(tmp_path, wheels: dict) -> tuple[Path, Path, str]:
    house = tmp_path / "wheelhouse"
    house.mkdir()
    lines = ['lock-version = "1.0"', 'created-by = "uv"', ""]
    for (name, version), files in wheels.items():
        entries = []
        for file, data in files.items():
            (house / file).write_bytes(data)
            entries.append(f'{{ url = "https://files.pythonhosted.org/x/{file}", size = {len(data)}, '
                           f'hashes = {{ sha256 = "{sha(data)}" }} }}')
        lines += ["[[packages]]", f'name = "{name}"', f'version = "{version}"', f"wheels = [{', '.join(entries)}]", ""]
    lock = tmp_path / "pylock.toml"
    lock.write_text("\n".join(lines))
    return lock, house, sha(lock.read_bytes())


WHEELS = {("alpha", "1.0"): {"alpha-1.0-py3-none-any.whl": b"A"},
          ("beta-pkg", "2.0"): {"beta_pkg-2.0-a.whl": b"B1", "beta_pkg-2.0-b.whl": b"B2"}}


def fake_uv(installed):
    calls = []

    def run(argv, env, capture_output, text, timeout):
        calls.append(argv)
        assert env["UV_OFFLINE"] == "1" and env["UV_NO_CACHE"] == "1" and env["UV_PYTHON_DOWNLOADS"] == "never"
        if argv[1] == "venv":
            (Path(argv[-1]) / "bin").mkdir(parents=True)
        if "install" in argv:
            assert {"--offline", "--no-index", "--require-hashes", "--no-deps"} <= set(argv)
        out = json.dumps({"python": "3.11.14", "dists": installed}) if argv[0].endswith("python") else ""
        return subprocess.CompletedProcess(argv, 0, out, "")
    return run, calls


def build_call(tmp_path, installed, **kwargs):
    lock, house, lock_sha = synthetic_lock(tmp_path, WHEELS)
    run, calls = fake_uv(installed)
    destination = tmp_path / "r1" / "runtime"
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = r1_runtime.build(destination, lock, house, sys.executable, "/usr/bin/true", kwargs.get("go", "GO"),
                              run=run, resources=Recorder(), expected_sha256=kwargs.get("lock_sha", lock_sha),
                              counts=kwargs.get("counts", (2, 3)), home=tmp_path)
    return result, destination, calls


def test_the_runtime_is_built_offline_with_exactly_the_locked_distributions(tmp_path):
    result, destination, calls = build_call(tmp_path, [["alpha", "1.0"], ["beta-pkg", "2.0"]])
    receipt = json.loads((destination / "R1_RUNTIME.json").read_text())
    assert receipt["packages"] == 2 and receipt["wheels"] == 3 and receipt["network"] == "none"
    assert [c[1] for c in calls[:2]] == ["venv", "pip"]
    requirements = next(Path(a) for a in calls[1] if str(a).endswith("-requirements.txt")).read_text()
    assert requirements.count("--hash=sha256:") == 3 and "beta-pkg==2.0" in requirements


@pytest.mark.parametrize("damage", ["extra", "missing", "lock_sha", "counts", "no_go"])
def test_runtime_refusals_never_create_the_destination(tmp_path, damage):
    installed = [["alpha", "1.0"], ["beta-pkg", "2.0"]]
    kwargs = {}
    if damage == "extra":
        installed = installed + [["intruder", "0.1"]]
    elif damage == "missing":
        installed = installed[:1]
    elif damage == "lock_sha":
        kwargs["lock_sha"] = "0" * 64
    elif damage == "counts":
        kwargs["counts"] = (65, 71)
    else:
        kwargs["go"] = ""
    with pytest.raises(ValueError):
        build_call(tmp_path, installed, **kwargs)
    assert not (tmp_path / "r1" / "runtime").exists()


def test_a_wheel_that_is_not_the_locked_file_refuses_before_any_install(tmp_path):
    lock, house, lock_sha = synthetic_lock(tmp_path, WHEELS)
    (house / "alpha-1.0-py3-none-any.whl").write_bytes(b"X")
    run, calls = fake_uv([])
    (tmp_path / "r1").mkdir()
    with pytest.raises(ValueError, match="not the locked file"):
        r1_runtime.build(tmp_path / "r1" / "runtime", lock, house, sys.executable, "/usr/bin/true", "GO", run=run,
                         resources=Recorder(), expected_sha256=lock_sha, counts=(2, 3), home=tmp_path)
    assert calls == []


OPERATOR_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)       # the test harness replaces HOME
REAL_LOCK = OPERATOR_HOME / "memory-os-local/tools/411/locks-figes-20261124/pylock.semantic-macos-arm64-py311.toml"


@pytest.mark.skipif(not REAL_LOCK.is_file(), reason="the operator's frozen semantic lock is not on this machine")
def test_the_frozen_semantic_lock_has_the_pinned_digest_and_counts():
    packages = r1_runtime.locked(REAL_LOCK)
    assert (len(packages), sum(len(p["wheels"]) for p in packages)) == (r1_runtime.PACKAGES, r1_runtime.WHEELS)
    versions = {p["name"]: p["version"] for p in packages}
    assert versions["torch"] == "2.10.0" and versions["sentence-transformers"] == "5.2.3"


def fake_runtime(base: Path, receipt=None) -> Path:
    (base / "bin").mkdir(parents=True)
    (base / "bin" / "python").symlink_to(sys.executable)
    receipt = receipt if receipt is not None else {"format": r1_runtime.RECEIPT_FORMAT, "pylock_sha256":
                                                   r1_runtime.PYLOCK_SHA256, "packages": r1_runtime.PACKAGES,
                                                   "wheels": r1_runtime.WHEELS}
    if receipt is not False:
        (base / r1_runtime.RECEIPT).write_text(json.dumps(receipt))
    return base / "bin" / "python"


def test_only_a_receipted_runtime_outside_production_is_admitted(tmp_path):
    python = fake_runtime(tmp_path / "r1" / "runtime")
    assert r1_runtime.verify_receipt(tmp_path / "r1" / "runtime", python, home=tmp_path)["format"] == \
        r1_runtime.RECEIPT_FORMAT
    for name, receipt in (("none", False), ("other", {"format": r1_runtime.RECEIPT_FORMAT, "pylock_sha256": "0" * 64,
                                                      "packages": 65, "wheels": 71}), ("junk", [])):
        python = fake_runtime(tmp_path / name, receipt)
        with pytest.raises(ValueError):
            r1_runtime.verify_receipt(tmp_path / name, python, home=tmp_path)
    with pytest.raises(ValueError, match="bin/python of the R1 runtime"):
        r1_runtime.verify_receipt(tmp_path / "r1", python, home=tmp_path)
    production = fake_runtime(tmp_path / ".memory-os-runtime" / "venv-r1")
    with pytest.raises(ValueError, match="production path"):
        r1_runtime.verify_receipt(production.parent.parent, production, home=tmp_path)


# ---------------------------------------------------------------- H2 entry points without production defaults
def test_prepare_and_selfcheck_require_a_dedicated_model_cache(tmp_path, capsys):
    with pytest.raises(SystemExit):
        beam_h2.main(["selfcheck", "--plan-dir", str(tmp_path / "p"), "--source-commit", "a" * 40])
    assert "--model-cache required" in capsys.readouterr().err
    shared = Path.home() / ".cache/huggingface/hub/models--ibm-granite--granite-embedding-97m-multilingual-r2"
    assert beam_h2.main(["selfcheck", "--plan-dir", str(tmp_path / "p"), "--source-commit", "a" * 40,
                         "--model-cache", str(shared)]) == 2
    assert "production path" in capsys.readouterr().err


def launch(env, *args):
    return subprocess.run(["/bin/bash", str(ROOT / "scripts/run_beam_h2.sh"), *args], env=env, capture_output=True,
                          text=True, timeout=120)


def test_the_launcher_has_no_default_interpreter_and_runs_only_a_receipted_one(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    done = launch(env, "--help")
    assert done.returncode == 2 and "MEMORY_EVAL_PYTHON must name" in done.stderr
    plain = tmp_path / "plain" / "bin"                        # an interpreter without the builder's receipt
    plain.mkdir(parents=True)
    (plain / "python").write_text("#!/bin/sh\necho EXECUTED >&2\nexit 0\n")
    (plain / "python").chmod(0o755)
    done = launch({**env, "MEMORY_EVAL_PYTHON": str(plain / "python")}, "--help")
    assert done.returncode == 2 and "not bin/python of a runtime built" in done.stderr
    assert "EXECUTED" not in done.stderr                      # never started
    production = fake_runtime(tmp_path / ".memory-os-runtime" / "venv-4.0.8")
    done = launch({**env, "MEMORY_EVAL_PYTHON": str(production)}, "--help")
    assert done.returncode == 2 and "production path" in done.stderr
    dedicated = fake_runtime(tmp_path / "r1" / "runtime")
    done = launch({**env, "MEMORY_EVAL_PYTHON": str(dedicated)}, "--help")
    assert done.returncode == 0 and "selfcheck" in done.stdout, done.stderr


# ---------------------------------------------------------------- approvals are reviewed DATA, refused when malformed
def summary_tool():
    spec = importlib.util.spec_from_file_location("beam_h2_public_summary_r1",
                                                  ROOT / "scripts/beam_h2_public_summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def good_record(run="beam_h2_r1_v1"):
    return {"format": "memory-os-beam-h2-approval-v1", "run": run, "reviewed_by": "Codex round 1, Romain GO",
            "inputs": {"result_sha256": "a" * 64, "plan_sha256": "b" * 64},
            "values": {"$result.verdict": ["kept"], "$plan.note": ["a reviewed sentence."]},
            "reviewed_text": ["a reviewed sentence."]}


MALFORMED = {
    "extra_key": lambda r: r.update(extra=1),
    "missing_key": lambda r: r.pop("reviewed_by"),
    "format": lambda r: r.update(format="memory-os-beam-h2-approval-v2"),
    "run_not_stem": lambda r: r.update(run="other_run"),
    "reviewer": lambda r: r.update(reviewed_by=" "),
    "input_not_sha": lambda r: r["inputs"].update(plan_sha256="B" * 64),
    "input_keys": lambda r: r["inputs"].update(source="x"),
    "field_prefix": lambda r: r["values"].update({"result.verdict": ["kept"]}),
    "empty_values": lambda r: r["values"].update({"$result.verdict": []}),
    "duplicate_value": lambda r: r["values"].update({"$result.verdict": ["kept", "kept"]}),
    "non_string": lambda r: r["values"].update({"$result.verdict": [1]}),
    "text_not_value": lambda r: r.update(reviewed_text=["unreviewed prose"]),
}


@pytest.mark.parametrize("damage", sorted(MALFORMED))
def test_a_malformed_approval_record_refuses_every_publication(tmp_path, damage):
    tool, record = summary_tool(), good_record()
    (tmp_path / "beam_h2_r1_v1.json").write_text(json.dumps(record))
    assert set(tool.load_approvals(tmp_path)) == {("a" * 64, "b" * 64)}
    MALFORMED[damage](record)
    (tmp_path / "beam_h2_r1_v1.json").write_text(json.dumps(record))
    with pytest.raises(ValueError):
        tool.load_approvals(tmp_path)


def test_one_input_pair_cannot_be_approved_twice(tmp_path):
    tool = summary_tool()
    for run in ("beam_h2_r1_v1", "beam_h2_r1_v2"):
        (tmp_path / f"{run}.json").write_text(json.dumps(good_record(run)))
    with pytest.raises(ValueError, match="approved twice"):
        tool.load_approvals(tmp_path)


def test_an_unknown_pair_is_refused_even_with_valid_records():
    tool = summary_tool()
    with pytest.raises(ValueError, match="no approval record"):
        tool.summarize({}, {}, "c" * 64, "d" * 64)
