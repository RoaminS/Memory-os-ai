"""4.2.0, replay R1 tooling (contract §3 Lot 3 point 4; Romain's GO of 2026-11-29): production paths refused, the
two downloads pinned and verified by construction, the dedicated runtime built offline from the hashed lock, and the
H2 entry points without any production default. Nothing here touches the network: every fetch is injected."""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys

import pytest

from bench.e2e import beam, beam_h2, guard, r1_acquire, r1_guard, r1_runtime, r1_verify
from bench.e2e.guard import ResourceStop
from operator_account_450 import fake_account

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def system_account(tmp_path_factory):
    """4.5.0 (Lot 0): the guard protects a FAKE account; the operator's own directories are never looked at."""
    with pytest.MonkeyPatch.context() as patch:              # its own patch: a test may undo the other one
        yield fake_account(patch, tmp_path_factory)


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
                                      ".cache/huggingface/hub/models--x", ".CACHE/HuggingFace/hub",
                                      ".local/share/memory-os/models/hf-cache/models--x", ".local/share/memory-os/store",
                                      ".LOCAL/Share/Memory-OS/Models/HF-Cache"])
def test_every_production_root_is_refused_whatever_the_case(tmp_path, relative):
    with pytest.raises(ValueError, match="production path"):
        r1_guard.refuse_production(tmp_path / relative, what="x", home=tmp_path)


def test_the_owned_model_cache_is_the_one_the_product_uses_and_is_protected(tmp_path):
    from memory_os_v4.ops import provision
    owned = provision.private_cache(tmp_path)
    with pytest.raises(ValueError, match="production path"):
        r1_guard.refuse_production(owned / "models--x", what="x", home=tmp_path)
    with pytest.raises(ValueError, match="contains the production path"):
        r1_guard.refuse_tree_containing_production(tmp_path / ".local/share", what="x", home=tmp_path)
    assert r1_guard.refuse_production(tmp_path / ".local/share/other", what="x", home=tmp_path)


def test_the_roots_are_compared_by_folder_names_on_windows_paths_too():
    root = PureWindowsPath(r"C:\Users\me") / ".local/share/memory-os"
    assert r1_guard._under(PureWindowsPath(r"c:\users\ME\.LOCAL\Share\memory-os\models\hf-cache"), root)
    assert not r1_guard._under(PureWindowsPath(r"C:\Users\me\.local\share\memory-os-other"), root)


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


@pytest.mark.parametrize("given", ["safe/link/../data", "../x", "a/../../b"])
def test_a_dotdot_component_is_refused_whatever_follows(tmp_path, given, monkeypatch):
    (tmp_path / ".memory-os-v4" / "sub").mkdir(parents=True)
    (tmp_path / "safe").mkdir()
    (tmp_path / "safe" / "link").symlink_to(tmp_path / ".memory-os-v4" / "sub", target_is_directory=True)
    monkeypatch.chdir(tmp_path)          # "safe/link/../data" really is ~/.memory-os-v4/data
    with pytest.raises(ValueError, match=r"'\.\.' component"):
        r1_guard.refuse_production(given, what="x", home=tmp_path)


def test_confined_files_and_trees_hold_no_link_at_all(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "beam.jsonl").write_text("{}")
    assert r1_guard.confined_file(tmp_path / "data" / "beam.jsonl", what="x", home=tmp_path).name == "beam.jsonl"
    assert r1_guard.confined_tree(tmp_path / "data", what="x", home=tmp_path) == tmp_path / "data"
    (tmp_path / "elsewhere.json").write_text("{}")
    (tmp_path / "data" / "PROVENANCE.json").symlink_to(tmp_path / "elsewhere.json")
    with pytest.raises(ValueError, match="symbolic link"):
        r1_guard.confined_file(tmp_path / "data" / "PROVENANCE.json", what="x", home=tmp_path)
    with pytest.raises(ValueError, match="link or a special file"):
        r1_guard.confined_tree(tmp_path / "data", what="x", home=tmp_path)
    (tmp_path / "alias").symlink_to(tmp_path / "data", target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic link"):
        r1_guard.confined_file(tmp_path / "alias" / "beam.jsonl", what="x", home=tmp_path)


def test_a_private_home_never_hides_the_real_production_roots(tmp_path, monkeypatch, system_account):
    """Whatever HOME says (private, empty, absent, the account itself): the roots of the system account stay protected."""
    real = r1_guard.operator_home()
    assert real == system_account and not system_account.is_relative_to(tmp_path) and system_account != Path.home()
    for said in (str(tmp_path), "", None, "relative", str(system_account)):
        if said is None:
            monkeypatch.delenv("HOME")
        else:
            monkeypatch.setenv("HOME", said)
        assert r1_guard.operator_home() == real
        for home in (tmp_path, "", None):
            roots = r1_guard.production_roots(home)
            assert {real / root for root in r1_guard.PRODUCTION_ROOTS} <= set(roots), (said, home)
            with pytest.raises(ValueError, match="production path"):
                r1_guard.refuse_production(real / ".cache" / "huggingface" / "hub", what="x", home=home)
        assert tmp_path / ".memory-os-v4" in r1_guard.production_roots(tmp_path)


def test_the_launcher_never_uses_an_inherited_tmpdir():
    text = (ROOT / "scripts/run_beam_h2.sh").read_text()
    assert 'mktemp -d /tmp/h2-pycache.XXXXXXXX' in text and "TMPDIR" not in text.split("pycache=")[1].split("\n")[0]


def test_a_dedicated_directory_is_accepted_and_resources_use_its_volume(tmp_path, monkeypatch):
    target = tmp_path / "memory-os-local" / "r1" / "data"
    assert r1_guard.refuse_production(target, what="x", home=tmp_path) == target
    seen = []
    monkeypatch.setattr(guard, "sample", lambda path, limits: seen.append(path) or {"ok": True})
    assert r1_guard.check_resources(target) == {"ok": True} and seen == [tmp_path]


# ---------------------------------------------------------------- BEAM 100K
PARQUET = b"synthetic parquet bytes"
ROWS = [{"conversation_id": str(i)} for i in range(r1_acquire.CONVERSATIONS)]
JSONL = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in ROWS).encode()


def fake_converter(parquet: Path, jsonl: Path, tick) -> int:
    assert parquet.read_bytes() == PARQUET
    for _ in ROWS:
        tick()                                  # the real converter checks the thresholds before every row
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
        kwargs["converter"] = lambda parquet, jsonl, tick: jsonl.write_bytes(JSONL) and 19
    else:
        kwargs["resources"] = Recorder(fail_after=1)
    destination = tmp_path / "r1" / "beam_100k"
    with pytest.raises((ValueError, ResourceStop)):
        beam_call(tmp_path, destination=destination, **kwargs)
    assert not destination.exists()
    leftovers = [p.name for p in destination.parent.iterdir()]
    assert all(".rejected-" in name for name in leftovers), leftovers   # evidence kept, never at the destination


def test_a_threshold_breach_during_the_conversion_stops_it_and_publishes_nothing(tmp_path):
    resources = Recorder(fail_after=4)          # before the listing, before and during the download, then row 1
    destination = tmp_path / "r1" / "beam_100k"
    with pytest.raises(ResourceStop):
        beam_call(tmp_path, destination=destination, resources=resources)
    assert not destination.exists() and len(resources.calls) == 5


class FakeBatch:
    def __init__(self, row):
        self.row = row

    def to_pylist(self):
        return [self.row]


def fake_pyarrow(monkeypatch, rows):
    """A stand-in ``pyarrow.parquet`` (pyarrow is not in the test runtime): the REAL converter loop runs on it."""
    import types
    parquet_module = types.ModuleType("pyarrow.parquet")

    class ParquetFile:
        def __init__(self, path):
            assert Path(path).read_bytes() == PARQUET

        def iter_batches(self, batch_size):
            assert batch_size == 1
            return (FakeBatch(row) for row in rows)
    parquet_module.ParquetFile = ParquetFile
    package = types.ModuleType("pyarrow")
    package.parquet = parquet_module
    monkeypatch.setitem(sys.modules, "pyarrow", package)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", parquet_module)


def test_the_real_converter_checks_the_thresholds_before_every_row(tmp_path, monkeypatch):
    fake_pyarrow(monkeypatch, ROWS)
    (tmp_path / "in.parquet").write_bytes(PARQUET)
    ticks = []
    rows = r1_acquire.convert_with_pyarrow(tmp_path / "in.parquet", tmp_path / "out.jsonl", lambda: ticks.append(1))
    assert rows == len(ROWS) == len(ticks) and (tmp_path / "out.jsonl").read_bytes() == JSONL
    calls = []

    def breach():
        calls.append(1)
        if len(calls) == 3:
            raise ResourceStop("swap 9000000000 > 8500000000 bytes")
    with pytest.raises(ResourceStop):
        r1_acquire.convert_with_pyarrow(tmp_path / "in.parquet", tmp_path / "out2.jsonl", breach)
    assert len(calls) == 3 and (tmp_path / "out2.jsonl").read_text().count("\n") == 2   # stopped at the 3rd row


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


class FakeProcess:
    def __init__(self, polls):
        self.polls, self.returncode, self.killed = polls, None, False

    def poll(self):
        if self.polls:
            self.polls -= 1
            return None
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True

    def wait(self):
        return self.returncode


def fake_base(root: Path, script: str = "#!/bin/sh\nexit 0\n") -> Path:
    """A base CPython 3.11 installation as the verifier sees it: bin/python3.11 and lib/python3.11/os.py."""
    (root / "bin").mkdir(parents=True)
    (root / "lib" / "python3.11").mkdir(parents=True)
    (root / "lib" / "python3.11" / "os.py").write_text("# stdlib\n")
    (root / "lib" / "python3.11" / "site-packages").mkdir()
    executable = root / "bin" / "python3.11"
    executable.write_text(script)
    executable.chmod(0o755)
    return executable


def make_venv(runtime: Path, executable: Path, *, system_site="false", version_key="version") -> Path:
    (runtime / "bin").mkdir(parents=True, exist_ok=True)
    (runtime / "bin" / "python").symlink_to(executable)
    (runtime / "pyvenv.cfg").write_text(f"home = {executable.parent}\ninclude-system-site-packages = {system_site}\n"
                                        f"{version_key} = 3.11.14\n")
    return runtime / "bin" / "python"


def no_macho(path):
    raise AssertionError(f"{path}: no Mach-O expected in these synthetic trees")


class FakeUv:
    """``Popen`` stand-in: the base interpreter's standard venv makes the venv (bin/python -> that base), uv pip
    install drops one file, the probe prints the installed distributions. Nothing is installed for real."""

    def __init__(self, installed, polls=0):
        self.installed, self.polls, self.calls, self.processes = installed, polls, [], []

    def __call__(self, argv, env, stdout, stderr, stdin):
        self.calls.append(argv)
        assert env["UV_OFFLINE"] == "1" and env["UV_NO_CACHE"] == "1" and env["UV_PYTHON_DOWNLOADS"] == "never"
        if argv[1:6] == ["-I", "-B", "-m", "venv", "--without-pip"]:
            assert len(argv) == 7                  # the base interpreter itself, then only the staging directory
            make_venv(Path(argv[-1]), Path(argv[0]))
        elif "install" in argv:
            assert {"--offline", "--no-index", "--require-hashes", "--no-deps"} <= set(argv)
            site = Path(argv[argv.index("--python") + 1]).parent.parent / "lib" / "python3.11" / "site-packages"
            site.mkdir(parents=True)
            (site / "alpha.py").write_text("VALUE = 1\n")
        else:
            stdout.write(json.dumps({"python": "3.11.14", "dists": self.installed}).encode())
        process = FakeProcess(self.polls)
        self.processes.append(process)
        return process


def build_call(tmp_path, installed, *, uv=None, resources=None, **kwargs):
    lock, house, lock_sha = synthetic_lock(tmp_path, WHEELS)
    base = fake_base(tmp_path / "base")
    uv = uv or FakeUv(installed)
    destination = tmp_path / "r1" / "runtime"
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = r1_runtime.build(destination, lock, house, base, "/usr/bin/true", kwargs.get("go", "GO"),
                              popen=uv, resources=resources or Recorder(),
                              expected_sha256=kwargs.get("lock_sha", lock_sha), counts=kwargs.get("counts", (2, 3)),
                              home=tmp_path, interval=0, inspect=no_macho)
    return result, destination, uv


def test_the_runtime_is_built_offline_with_exactly_the_locked_distributions(tmp_path):
    result, destination, uv = build_call(tmp_path, [["alpha", "1.0"], ["beta-pkg", "2.0"]])
    receipt = json.loads((destination / "R1_RUNTIME.json").read_text())
    assert receipt["packages"] == 2 and receipt["wheels"] == 3 and receipt["network"] == "none"
    assert receipt["format"] == r1_verify.RECEIPT_FORMAT
    assert uv.calls[0][0] == str(tmp_path / "base" / "bin" / "python3.11") and uv.calls[0][1:5] == ["-I", "-B", "-m", "venv"]
    assert uv.calls[1][:2] == ["/usr/bin/true", "pip"]
    assert all(c[1] != "venv" for c in uv.calls)                     # never `uv venv`
    # every auxiliary file lives INSIDE the private staging directory, now the runtime
    requirements = (destination / ".r1-build" / "requirements.txt").read_text()
    assert requirements.count("--hash=sha256:") == 3 and "beta-pkg==2.0" in requirements
    assert str(destination.parent / ".runtime.staging-") in str(uv.calls[1])
    # the closure the builder computed is exactly what the independent verifier recomputes on the final path
    recomputed = r1_verify.closure(destination, destination / "bin" / "python", home=tmp_path, inspect=no_macho)
    assert receipt["closure"] == recomputed == result["record_to_review"]["closure"]
    assert result["record_to_review"]["format"] == r1_verify.RECORD_FORMAT and not result["record_to_review"]["reviewed_by"]
    assert sorted(p.name for p in destination.parent.iterdir()) == ["runtime"]


def test_the_venv_step_writes_no_bytecode_into_the_base_installation(tmp_path):
    """Codex 4.2.0 r10: the venv step's interpreter flags, run for real, mean isolated AND no bytecode written; and a
    real interpreter started with them leaves no ``__pycache__`` beside a module it imports."""
    argv = r1_runtime.venv_argv(Path(sys.executable), tmp_path / "staging")
    flags = argv[1:argv.index("-m")]
    assert flags == ["-I", "-B"]
    lib = tmp_path / "base-lib"
    lib.mkdir()
    (lib / "probe_mod_r10.py").write_text("VALUE = 1\n")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import probe_mod_r10; "
            "assert sys.flags.isolated and sys.flags.dont_write_bytecode")
    done = subprocess.run([sys.executable, *flags, "-c", code, str(lib)], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert done.returncode == 0, done.stderr
    assert not (lib / "__pycache__").exists()


def test_a_venv_written_by_uv_venv_is_refused_by_the_unchanged_rule(tmp_path):
    """R1 build of 2026-11-29: uv venv 0.13.9 writes ``version_info`` and not ``version``; the verifier's rule is NOT
    relaxed (Romain, option A), so such a venv is refused and the builder uses the standard venv instead."""
    executable = fake_base(tmp_path / "base")
    runtime = tmp_path / "runtime"
    python = make_venv(runtime, executable, version_key="version_info")
    with pytest.raises(r1_verify.RuntimeRefused, match="name the base interpreter's version"):
        r1_verify.closure(runtime, python, home=tmp_path, inspect=no_macho)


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


def test_a_threshold_breach_during_a_step_kills_it_and_publishes_nothing(tmp_path):
    uv = FakeUv([["alpha", "1.0"], ["beta-pkg", "2.0"]], polls=5)
    resources = Recorder(fail_after=3)          # before the build, before step 1, then during step 1
    with pytest.raises(ResourceStop):
        build_call(tmp_path, None, uv=uv, resources=resources)
    assert uv.processes[-1].killed and len(uv.calls) == 1
    assert not (tmp_path / "r1" / "runtime").exists()
    assert [p.name.split("-")[0] for p in (tmp_path / "r1").iterdir()] == [".runtime.rejected"]


def test_thresholds_are_checked_before_during_and_after_every_step_and_before_the_rename(tmp_path):
    resources = Recorder()
    build_call(tmp_path, None, uv=FakeUv([["alpha", "1.0"], ["beta-pkg", "2.0"]], polls=2), resources=resources)
    # 1 before the build + 3 steps x (before + 2 polls + after) + 1 before the rename
    assert len(resources.calls) == 1 + 3 * 4 + 1


def test_a_staging_name_taken_by_a_link_refuses_without_creating_the_destination(tmp_path):
    (tmp_path / "r1").mkdir()
    (tmp_path / "r1" / f".runtime.staging-{os.getpid()}").symlink_to(tmp_path / "r1" / "runtime")
    with pytest.raises(FileExistsError):
        build_call(tmp_path, [["alpha", "1.0"], ["beta-pkg", "2.0"]])
    assert not os.path.lexists(tmp_path / "r1" / "runtime")


def test_a_wheel_that_is_not_the_locked_file_refuses_before_any_install(tmp_path):
    lock, house, lock_sha = synthetic_lock(tmp_path, WHEELS)
    (house / "alpha-1.0-py3-none-any.whl").write_bytes(b"X")
    uv = FakeUv([])
    (tmp_path / "r1").mkdir()
    with pytest.raises(ValueError, match="not the locked file"):
        r1_runtime.build(tmp_path / "r1" / "runtime", lock, house, fake_base(tmp_path / "base"), "/usr/bin/true", "GO",
                         popen=uv, resources=Recorder(), expected_sha256=lock_sha, counts=(2, 3), home=tmp_path)
    assert uv.calls == []


OPERATOR_HOME = r1_guard.operator_home()                     # the test harness replaces HOME
REAL_LOCK = OPERATOR_HOME / "memory-os-local/tools/411/locks-figes-20261124/pylock.semantic-macos-arm64-py311.toml"


@pytest.mark.skipif(not REAL_LOCK.is_file(), reason="the operator's frozen semantic lock is not on this machine")
def test_the_frozen_semantic_lock_has_the_pinned_digest_and_counts():
    packages = r1_runtime.locked(REAL_LOCK)
    assert (len(packages), sum(len(p["wheels"]) for p in packages)) == (r1_runtime.PACKAGES, r1_runtime.WHEELS)
    versions = {p["name"]: p["version"] for p in packages}
    assert versions["torch"] == "2.10.0" and versions["sentence-transformers"] == "5.2.3"


# ---------------------------------------------------------------- the independent runtime verifier
def runtime_with_record(tmp_path, name="runtime", *, base_script="#!/bin/sh\nexit 0\n", records=None):
    base = fake_base(tmp_path / f"base-{name}", base_script)
    runtime = tmp_path / "r1" / name
    python = make_venv(runtime, base)
    (runtime / "lib" / "python3.11" / "site-packages").mkdir(parents=True)
    (runtime / "lib" / "python3.11" / "site-packages" / "module.py").write_text("X = 1\n")
    records = records or tmp_path / "records"
    records.mkdir(exist_ok=True)
    computed = r1_verify.closure(runtime, python, home=tmp_path, inspect=no_macho)
    (records / f"{name}.json").write_text(json.dumps({"format": r1_verify.RECORD_FORMAT, "name": name,
                                                       "reviewed_by": "Codex + Romain (test)",
                                                       "pylock_sha256": r1_verify.PYLOCK_SHA256,
                                                       "closure": computed}))
    return runtime, python, base, records


def verify(runtime, python, tmp_path, records):
    return r1_verify.verify(runtime, python, home=tmp_path, records_dir=records, inspect=no_macho)


def test_only_a_runtime_whose_closure_is_a_reviewed_record_is_admitted(tmp_path):
    site = Path("lib/python3.11/site-packages")
    changes = {"runtime file changed": lambda runtime, base: (runtime / site / "module.py").write_text("X = 2\n"),
               "runtime file added": lambda runtime, base: (runtime / site / "sitecustomize.py").write_text(""),
               "stdlib changed": lambda runtime, base: (base.parent.parent / "lib/python3.11/os.py").write_text("#\n"),
               "base interpreter changed": lambda runtime, base: base.write_text("#!/bin/sh\nexit 1\n")}
    for index, (what, change) in enumerate(changes.items()):
        root = tmp_path / str(index)
        runtime, python, base, records = runtime_with_record(root)
        assert verify(runtime, python, root, records)["name"] == "runtime"
        change(runtime, base)
        with pytest.raises(ValueError, match="not a reviewed R1 runtime record"):
            verify(runtime, python, root, records)


def test_a_coherent_receipt_planted_next_to_a_foreign_interpreter_admits_nothing(tmp_path):
    """Codex round 2, point 1: the anchor is the reviewed record in the repository, never what the runtime carries."""
    base = fake_base(tmp_path / "base")
    runtime = tmp_path / "r1" / "planted"
    python = make_venv(runtime, base)
    computed = r1_verify.closure(runtime, python, home=tmp_path, inspect=no_macho)
    (runtime / r1_verify.RECEIPT).write_text(json.dumps({"format": r1_verify.RECEIPT_FORMAT, "closure": computed}))
    (tmp_path / "records").mkdir()
    with pytest.raises(ValueError, match="not a reviewed R1 runtime record"):
        verify(runtime, python, tmp_path, tmp_path / "records")
    # the repository admits exactly the reviewed R1 runtime, never the planted one
    records = r1_verify.load_records(r1_verify.RECORDS_DIR)
    assert [r["name"] for r in records] == ["runtime-r1"] and all(r["closure"] != computed for r in records)


@pytest.mark.parametrize("damage", ["system_site", "home", "link_out", "not_a_link", "production", "dotdot",
                                    "base_link_out", "record_keys", "record_duplicate", "record_lock"])
def test_the_verifier_refusals(tmp_path, damage):
    runtime, python, base, records = runtime_with_record(tmp_path)
    record_file = records / "runtime.json"
    if damage == "system_site":
        (runtime / "pyvenv.cfg").write_text((runtime / "pyvenv.cfg").read_text().replace("= false", "= true"))
    elif damage == "home":
        (runtime / "pyvenv.cfg").write_text((runtime / "pyvenv.cfg").read_text().replace(str(base.parent), "/usr/bin"))
    elif damage == "link_out":
        (runtime / "lib" / "python3.11" / "site-packages" / "evil.py").symlink_to(tmp_path / "elsewhere.py")
    elif damage == "not_a_link":
        python.unlink()
        python.write_text("#!/bin/sh\n")
    elif damage == "production":
        runtime, python, base, records = runtime_with_record(tmp_path / ".memory-os-runtime")
    elif damage == "dotdot":
        runtime = runtime / "lib" / ".."
    elif damage == "base_link_out":
        (base.parent.parent / "lib" / "python3.11" / "evil.py").symlink_to(tmp_path / "elsewhere.py")
    elif damage == "record_keys":
        record_file.write_text(json.dumps({**json.loads(record_file.read_text()), "extra": 1}))
    elif damage == "record_duplicate":
        record_file.write_text(record_file.read_text()[:-1] + ', "name": "runtime"}')
    else:
        record_file.write_text(json.dumps({**json.loads(record_file.read_text()), "pylock_sha256": "0" * 64}))
    with pytest.raises(ValueError):
        verify(runtime, python, tmp_path, records)


def macho_bytes(cputype: int, tag: bytes, subtype: int = 0) -> bytes:
    """A thin 64-bit little-endian Mach-O header for ``cputype`` (enough for the verifier's slice reading)."""
    import struct
    return b"\xcf\xfa\xed\xfe" + struct.pack("<iI", cputype, subtype) + tag


def arm64(tag: bytes) -> bytes:
    return macho_bytes(r1_verify.CPU_TYPE_ARM64, tag)


def x86_64(tag: bytes) -> bytes:
    return macho_bytes(0x01000007, tag)


def macho_world(tmp_path):
    """Trees and libraries for the dependency resolution, with a fake ``otool``."""
    tree = tmp_path / "tree"
    (tree / "lib").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    table = {}

    def inspect(path):
        return table[Path(path)]
    return tree, outside, table, inspect


def test_dependency_resolution_hashes_non_os_libraries_and_follows_them(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    ext, ssl, crypto = tree / "lib" / "_ssl.so", outside / "libssl.dylib", outside / "libcrypto.dylib"
    for path in (ext, ssl, crypto):
        path.write_bytes(arm64(path.name.encode()))
    table[ext] = ([str(ssl), "/usr/lib/libSystem.B.dylib", "/System/Library/Frameworks/X.framework/X"], [])
    table[ssl] = (["@loader_path/libcrypto.dylib"], [])
    table[crypto] = ([], [])
    libraries = r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
    assert libraries == {str(ssl): sha(arm64(b"libssl.dylib")), str(crypto): sha(arm64(b"libcrypto.dylib"))}


@pytest.mark.parametrize("case", ["missing_absolute", "missing_loader", "rpath_nowhere", "rpath_first_outside",
                                  "production_library"])
def test_dependency_locations_that_could_be_planted_later_refuse(tmp_path, case):
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    (tree / "lib" / "inner").mkdir()
    if case == "missing_absolute":
        table[ext] = ([str(outside / "absent.dylib")], [])
    elif case == "missing_loader":
        table[ext] = (["@loader_path/absent.dylib"], [])
    elif case == "rpath_nowhere":
        table[ext] = (["@rpath/libz.dylib"], ["@loader_path/inner"])
    elif case == "rpath_first_outside":
        (tree / "lib" / "inner" / "libz.dylib").write_bytes(arm64(b"z"))
        table[tree / "lib" / "inner" / "libz.dylib"] = ([], [])
        table[ext] = (["@rpath/libz.dylib"], [str(outside), "@loader_path/inner"])
    else:
        library = Path.home() / ".memory-os-runtime" / "lib" / "libz.dylib"
        library.parent.mkdir(parents=True, exist_ok=True)
        library.write_bytes(arm64(b"z"))
        table[ext] = ([str(library)], [])
        table[library] = ([], [])
    with pytest.raises(ValueError):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


def test_an_rpath_resolved_inside_the_trees_first_is_admitted(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    (tree / "lib" / "inner").mkdir()
    (tree / "lib" / "inner" / "libz.dylib").write_bytes(arm64(b"z"))
    table[ext] = (["@rpath/libz.dylib"], ["@loader_path/inner", "@loader_path/absent-dir", str(outside)])
    table[tree / "lib" / "inner" / "libz.dylib"] = ([], [])
    assert r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect) == {}


def test_a_link_to_content_the_digest_does_not_cover_refuses(tmp_path):
    """Codex round 3, point 1: ``module.py -> __pycache__/payload.py`` would let an uncovered file be loaded."""
    runtime, python, base, records = runtime_with_record(tmp_path)
    site = runtime / "lib" / "python3.11" / "site-packages"
    (site / "__pycache__").mkdir()
    (site / "__pycache__" / "payload.py").write_text("X = 3\n")
    (site / "module.py").unlink()
    (site / "module.py").symlink_to(site / "__pycache__" / "payload.py")
    with pytest.raises(ValueError, match="does not cover"):
        verify(runtime, python, tmp_path, records)


def test_the_receipt_is_excluded_from_the_digest_and_therefore_never_covered(tmp_path):
    """Codex round 4, point 1: one exclusion rule for hashing and coverage; a link or a native dependency to the
    (unhashed) receipt is not covered content."""
    runtime, python, base, records = runtime_with_record(tmp_path)
    (runtime / r1_verify.RECEIPT).write_bytes(arm64(b"{}"))
    site = runtime / "lib" / "python3.11" / "site-packages"
    (site / "module.py").unlink()
    (site / "module.py").symlink_to(runtime / r1_verify.RECEIPT)
    with pytest.raises(ValueError, match="does not cover"):
        verify(runtime, python, tmp_path, records)
    (site / "module.py").unlink()
    (site / "module.py").write_text("X = 1\n")
    trees = [(runtime, ()), (base.parent.parent, ("lib/python3.11/site-packages",))]   # bin/python -> the base
    assert not r1_verify.index_of(trees).file_covered(runtime / r1_verify.RECEIPT)
    ext = site / "_x.so"
    ext.write_bytes(arm64(b"x"))
    table = {ext: ([str(runtime / r1_verify.RECEIPT)], []), Path(os.path.realpath(runtime / r1_verify.RECEIPT)): ([], [])}
    libraries = r1_verify.library_closure([ext], trees, runtime / "bin" / "python",
                                          inspect=lambda path: table[Path(path)])
    assert libraries == {str(Path(os.path.realpath(runtime / r1_verify.RECEIPT))): sha(arm64(b"{}"))}


@pytest.mark.parametrize("path, system", [("/usr/lib/libSystem.B.dylib", True),
                                          ("/System/Library/Frameworks/Accelerate.framework/Accelerate", True),
                                          ("/usr/lib/../../tmp/r1/libx.dylib", False), ("/usr/lib/./libx.dylib", False),
                                          ("/usr/lib//libx.dylib", False), ("/System/Volumes/Data/Users/x/libz.dylib", False),
                                          ("/usr/local/lib/libz.dylib", False), ("@rpath/libz.dylib", False)])
def test_only_sip_protected_locations_are_system_libraries(path, system):
    assert r1_verify.is_system(path) is system


def test_a_disguised_system_path_is_resolved_hashed_and_checked(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    ext, lib = tree / "lib" / "_x.so", outside / "libx.dylib"
    ext.write_bytes(arm64(b"x"))
    lib.write_bytes(arm64(b"libx"))
    real = Path(os.path.realpath(lib))
    disguised = "/usr/lib/" + "../" * 2 + str(real).lstrip("/")
    data_volume = "/System/Volumes/Data" + str(real)                    # the data volume's firmlink (macOS only)
    for dep in (disguised, data_volume) if sys.platform == "darwin" else (disguised,):
        table[ext] = ([dep], [])
        table[real] = ([], [])
        table[Path(os.path.realpath(dep))] = ([], [])
        libraries = r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
        assert list(libraries.values()) == [sha(arm64(b"libx"))], dep
    table[ext] = (["/usr/lib/../../" + str(Path.home() / ".memory-os-v4" / "libz.dylib").lstrip("/")], [])
    (Path.home() / ".memory-os-v4").mkdir(exist_ok=True)            # the harness HOME is shared by the tests
    (Path.home() / ".memory-os-v4" / "libz.dylib").write_bytes(arm64(b"z"))
    with pytest.raises(ValueError, match="production path"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


def test_a_receipt_shaped_directory_is_not_covered(tmp_path):
    """Codex round 5, point 1: ``R1_RUNTIME.json/payload.py`` is excluded with its parent: never covered."""
    runtime, python, base, records = runtime_with_record(tmp_path)
    (runtime / r1_verify.RECEIPT).mkdir()
    (runtime / r1_verify.RECEIPT / "payload.py").write_text("X = 3\n")
    site = runtime / "lib" / "python3.11" / "site-packages"
    (site / "module.py").unlink()
    (site / "module.py").symlink_to(runtime / r1_verify.RECEIPT / "payload.py")
    with pytest.raises(ValueError, match="does not cover"):
        verify(runtime, python, tmp_path, records)


def case_insensitive(directory: Path) -> bool:
    probe = directory / "CaseProbe"
    probe.write_text("")
    try:
        return (directory / "caseprobe").exists()
    finally:
        probe.unlink()


def test_a_case_variant_of_the_receipt_is_not_covered(tmp_path):
    """On a case-insensitive volume (APFS default), ``r1_runtime.json`` IS the unhashed receipt: identity decides."""
    runtime, python, base, records = runtime_with_record(tmp_path)
    if not case_insensitive(runtime):
        pytest.skip("case-sensitive volume: the variant is another (hashed) file")
    (runtime / r1_verify.RECEIPT).write_bytes(arm64(b"{}"))
    site = runtime / "lib" / "python3.11" / "site-packages"
    (site / "module.py").unlink()
    (site / "module.py").symlink_to(runtime / r1_verify.RECEIPT.lower())
    with pytest.raises(ValueError, match="does not cover"):
        verify(runtime, python, tmp_path, records)


@pytest.mark.parametrize("first", ["R1_RUNTIME.json/libz.dylib", "r1_runtime.json", "__PYCACHE__/libz.dylib",
                                   "lib/absent/libz.dylib"])
def test_any_absent_candidate_searched_before_the_resolving_one_refuses(tmp_path, first):
    """Codex round 6, point 1 (rule 4): no location rule any more; an absent earlier candidate refuses, here with a
    SECOND candidate really present, so the refusal cannot come from 'resolves nowhere'."""
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    (tree / "lib" / "libz.dylib").write_bytes(arm64(b"z"))
    table[tree / "lib" / "libz.dylib"] = ([], [])
    folder, name = (str(tree / first).rsplit("/", 1))
    table[ext] = ([f"@rpath/{name}"], [folder, "@loader_path"])
    if name != "libz.dylib":                                       # the second candidate must exist too
        (tree / "lib" / name).write_bytes(arm64(b"z"))
        table[tree / "lib" / name] = ([], [])
    with pytest.raises(ValueError, match="does not exist"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
    table[ext] = ([f"@rpath/{name}"], ["@loader_path"])            # the same dependency, first candidate present
    assert r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect) == {}


@pytest.mark.parametrize("kind", ["regular file", "link to a regular file"])
def test_a_component_after_a_non_directory_does_not_resolve(tmp_path, kind):
    """Codex round 6, point 2: ``<tree>/file/../libx.dylib`` fails with ENOTDIR in the kernel; it is never taken
    for ``<tree>/libx.dylib`` (which would hide the next rpath, possibly in production)."""
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    (tree / "lib" / "libx.dylib").write_bytes(arm64(b"x"))
    (tree / "lib" / "plain").write_text("")
    if kind == "link to a regular file":
        (tree / "lib" / "alias").symlink_to(tree / "lib" / "plain")
    middle = "plain" if kind == "regular file" else "alias"
    with pytest.raises(ValueError, match="not a directory"):
        r1_verify.resolve(f"{tree}/lib/{middle}/../libx.dylib")
    with pytest.raises(ValueError, match="not a directory"):
        r1_verify.resolve(f"{tree}/lib/{middle}/./libx.dylib")
    table[ext] = (["@rpath/libx.dylib"], [f"{tree}/lib/{middle}/..", str(outside)])
    with pytest.raises(ValueError, match="not a directory"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


def test_dotdot_after_a_link_is_resolved_as_the_kernel_does(tmp_path):
    """Codex round 5, point 2: ``/outside/link/../libx.dylib`` with ``link -> ~/.memory-os-v4/sub`` designates
    ``~/.memory-os-v4/libx.dylib``; a lexical normalization would have checked ``/outside/libx.dylib``."""
    tree, outside, table, inspect = macho_world(tmp_path)
    production = Path.home() / ".memory-os-v4" / "r5"
    (production / "sub").mkdir(parents=True, exist_ok=True)
    (production / "libx.dylib").write_bytes(arm64(b"production"))
    (outside / "libx.dylib").write_bytes(arm64(b"decoy"))
    (outside / "link").symlink_to(production / "sub", target_is_directory=True)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    for deps, rpaths in (([f"{outside}/link/../libx.dylib"], []),                       # a direct dependency
                         (["@rpath/libx.dylib"], [f"{outside}/link/.."])):               # an rpath
        table[ext] = (deps, rpaths)
        table[Path(os.path.realpath(production / "libx.dylib"))] = ([], [])
        with pytest.raises(ValueError, match="production path"):
            r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
    assert r1_verify.resolve(f"{outside}/link/../libx.dylib") == (os.path.realpath(production / "libx.dylib"), [])


def test_a_dangling_link_on_the_way_refuses(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    (outside / "gone").symlink_to(outside / "not-yet")
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    table[ext] = ([f"{outside}/gone/libx.dylib"], [])
    with pytest.raises(ValueError, match="dangling"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


def test_a_dependency_inside_an_excluded_part_is_hashed_not_trusted(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    site = tree / "lib" / "site-packages"
    site.mkdir()
    ext, hidden = tree / "lib" / "_x.so", site / "libhidden.dylib"
    ext.write_bytes(arm64(b"x"))
    hidden.write_bytes(arm64(b"hidden"))
    table[ext] = ([str(hidden)], [])
    table[hidden] = ([], [])
    libraries = r1_verify.library_closure([ext], [(tree, ("lib/site-packages",))], tree / "bin" / "python",
                                          inspect=inspect)
    assert libraries == {str(hidden): sha(arm64(b"hidden"))}
    table[ext] = (["@rpath/libz.dylib"], [str(site), "@loader_path"])          # first candidate: excluded part
    (tree / "lib" / "libz.dylib").write_bytes(arm64(b"z"))
    table[tree / "lib" / "libz.dylib"] = ([], [])
    with pytest.raises(ValueError, match="does not exist"):
        r1_verify.library_closure([ext], [(tree, ("lib/site-packages",))], tree / "bin" / "python", inspect=inspect)


def test_a_pyvenv_cfg_linked_into_production_is_refused_without_being_opened(tmp_path):
    runtime, python, base, records = runtime_with_record(tmp_path)
    secret = Path.home() / ".config" / "memory-os" / "pyvenv.cfg"               # production, under the test HOME
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text((runtime / "pyvenv.cfg").read_text())
    secret.chmod(0)                                                             # opening it would raise PermissionError
    (runtime / "pyvenv.cfg").unlink()
    (runtime / "pyvenv.cfg").symlink_to(secret)
    try:
        with pytest.raises(r1_verify.RuntimeRefused, match="does not cover"):
            verify(runtime, python, tmp_path, records)
    finally:
        secret.chmod(0o600)


def test_a_dependency_cycle_terminates_and_keeps_the_resolution_order(tmp_path):
    tree, outside, table, inspect = macho_world(tmp_path)
    a, b = outside / "liba.dylib", outside / "libb.dylib"
    root = tree / "lib" / "_x.so"
    for path in (a, b, root):
        path.write_bytes(arm64(path.name.encode()))
    table[root] = ([str(a)], [])
    table[a] = (["@rpath/libb.dylib"], [str(outside)])
    table[b] = (["@rpath/liba.dylib"], [str(outside)])                         # A -> B -> A, each with an rpath
    libraries = r1_verify.library_closure([root], [tree], tree / "bin" / "python", inspect=inspect)
    assert libraries == {str(a): sha(arm64(b"liba.dylib")), str(b): sha(arm64(b"libb.dylib"))}


def test_the_traversal_is_bounded(tmp_path, monkeypatch):
    tree, outside, table, inspect = macho_world(tmp_path)
    images = [outside / f"lib{i}.dylib" for i in range(5)]
    for index, image in enumerate(images):
        image.write_bytes(arm64(str(index).encode()))
        table[image] = ([str(images[index + 1])] if index + 1 < len(images) else [], [])
    root = tree / "lib" / "_x.so"
    root.write_bytes(arm64(b"x"))
    table[root] = ([str(images[0])], [])
    monkeypatch.setattr(r1_verify, "MAX_IMAGES", 3)
    with pytest.raises(ValueError, match="refused, not truncated"):
        r1_verify.library_closure([root], [tree], tree / "bin" / "python", inspect=inspect)


@pytest.mark.parametrize("second", ["outside", "production"])
def test_a_first_candidate_dyld_would_skip_refuses(tmp_path, second):
    """Codex round 7: an x86_64 first candidate would be skipped by an arm64 dyld, which would load the second; the
    verifier never takes the skipped file for the loaded one."""
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"ext"))
    first = outside / "first"
    first.mkdir()
    (first / "libx.dylib").write_bytes(x86_64(b"intel"))
    other = (outside / "second") if second == "outside" else (Path.home() / ".memory-os-v4" / "r7")
    other.mkdir(parents=True, exist_ok=True)
    (other / "libx.dylib").write_bytes(arm64(b"apple"))
    table[ext] = (["@rpath/libx.dylib"], [str(first), str(other)])
    # a production second candidate is refused even before the architecture check (guard first, round 8)
    with pytest.raises(ValueError, match="no arm64 slice" if second == "outside" else "production path"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


def test_every_existing_candidate_enters_the_closure(tmp_path):
    """Positive control: an arm64 first candidate is admitted, and the second existing one is hashed too; a second
    one in production refuses (dyld could still fall back to it)."""
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"ext"))
    first, second = outside / "first", outside / "second"
    for folder, tag in ((first, b"one"), (second, b"two")):
        folder.mkdir()
        (folder / "libx.dylib").write_bytes(arm64(tag))
        table[Path(os.path.realpath(folder / "libx.dylib"))] = ([], [])
    table[ext] = (["@rpath/libx.dylib"], [str(first), str(second)])
    libraries = r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
    assert set(libraries.values()) == {sha(arm64(b"one")), sha(arm64(b"two"))}
    production = Path.home() / ".memory-os-v4" / "r7b"
    production.mkdir(parents=True, exist_ok=True)
    (production / "libx.dylib").write_bytes(arm64(b"prod"))
    table[ext] = (["@rpath/libx.dylib"], [str(first), str(production)])
    with pytest.raises(ValueError, match="production path"):
        r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)


@pytest.mark.parametrize("content, expected", [("arm64", True), ("x86_64", False), ("arm64e", False), ("fat", True),
                                               ("text", False)])
def test_the_slice_reader(tmp_path, content, expected):
    import struct
    data = {"arm64": arm64(b""), "x86_64": x86_64(b""), "arm64e": macho_bytes(r1_verify.CPU_TYPE_ARM64, b"", 2),
            "fat": b"\xca\xfe\xba\xbe" + struct.pack(">I", 2) + struct.pack(">iIIII", 0x01000007, 3, 0, 0, 0)
            + struct.pack(">iIIII", r1_verify.CPU_TYPE_ARM64, 0, 0, 0, 0), "text": b"#!/bin/sh\n"}[content]
    (tmp_path / "f").write_bytes(data)
    assert r1_verify.loadable(tmp_path / "f") is expected


def fat64_arm64(tag: bytes) -> bytes:
    import struct
    return (b"\xca\xfe\xba\xbf" + struct.pack(">I", 1)
            + struct.pack(">iIQQII", r1_verify.CPU_TYPE_ARM64, 0, 64, len(tag), 0, 0) + tag)


def test_a_fat64_extension_is_a_root_of_the_full_closure(tmp_path):
    """Codex round 8, point 1: one format table; a FAT64 extension is inspected, its external dependency hashed,
    a change of it changes the closure, and the same dependency in production refuses."""
    base = fake_base(tmp_path / "base")
    runtime = tmp_path / "r1" / "runtime"
    python = make_venv(runtime, base)
    site = runtime / "lib" / "python3.11" / "site-packages"
    site.mkdir(parents=True)
    ext = site / "_fat.so"
    ext.write_bytes(fat64_arm64(b"extension"))
    assert r1_verify.is_macho(ext) and r1_verify.loadable(ext)
    lib = tmp_path / "outside" / "libdep.dylib"
    lib.parent.mkdir()
    lib.write_bytes(arm64(b"v1"))
    table = {ext: ([str(lib)], []), Path(os.path.realpath(lib)): ([], [])}
    inspect = lambda path: table[Path(path)]  # noqa: E731
    first = r1_verify.closure(runtime, python, home=tmp_path, inspect=inspect)
    assert first["libraries"] == {os.path.realpath(lib): sha(arm64(b"v1"))}
    lib.write_bytes(arm64(b"v2"))
    assert r1_verify.closure(runtime, python, home=tmp_path, inspect=inspect)["libraries"] != first["libraries"]
    production = tmp_path / ".memory-os-v4" / "libdep.dylib"
    production.parent.mkdir()
    production.write_bytes(arm64(b"prod"))
    table[ext] = ([str(production)], [])
    with pytest.raises(ValueError, match="production path"):
        r1_verify.closure(runtime, python, home=tmp_path, inspect=inspect)


def test_a_production_library_is_refused_without_ever_being_opened(tmp_path):
    """Codex round 8, point 2: the guard runs BEFORE any open; a mode-000 file would raise PermissionError."""
    tree, outside, table, inspect = macho_world(tmp_path)
    ext = tree / "lib" / "_x.so"
    ext.write_bytes(arm64(b"x"))
    production = Path.home() / ".memory-os-v4" / "r8"
    production.mkdir(parents=True, exist_ok=True)
    (production / "libz.dylib").write_bytes(arm64(b"z"))
    (production / "libz.dylib").chmod(0)
    try:
        for deps, rpaths in (([str(production / "libz.dylib")], []), (["@rpath/libz.dylib"], [str(production)])):
            table[ext] = (deps, rpaths)
            with pytest.raises(r1_guard.ConfinementRefused, match="production path"):
                r1_verify.library_closure([ext], [tree], tree / "bin" / "python", inspect=inspect)
    finally:
        (production / "libz.dylib").chmod(0o600)


def test_a_tree_that_contains_production_is_refused_before_it_is_walked(tmp_path):
    """Codex round 8, point 3: a base interpreter in ``~/bin`` makes the prefix ``~``; it contains production, so it
    is refused before any listing (an unreadable production file would otherwise raise PermissionError)."""
    home = tmp_path / "home"
    secret = home / ".memory-os-v4" / "store.db"
    secret.parent.mkdir(parents=True)
    secret.write_bytes(b"production")
    secret.chmod(0)
    try:
        executable = fake_base(home)                     # ~/bin/python3.11, prefix = ~
        runtime = tmp_path / "r1" / "runtime"
        python = make_venv(runtime, executable)
        with pytest.raises(r1_guard.ConfinementRefused, match="contains the production path"):
            r1_verify.closure(runtime, python, home=home, inspect=no_macho)
        with pytest.raises(r1_guard.ConfinementRefused, match="contains the production path"):
            r1_guard.confined_tree(home, what="x", home=home)
        assert r1_guard.refuse_tree_containing_production(tmp_path / "r1", what="x", home=home) == tmp_path / "r1"
    finally:
        secret.chmod(0o600)


BASE_PYTHON = Path(os.path.realpath(sys.executable))


@pytest.mark.skipif(sys.platform != "darwin" or not os.access(r1_verify.OTOOL, os.X_OK),
                    reason="the closure of a real interpreter is read with the system otool (macOS)")
def test_the_closure_of_the_real_base_interpreter_is_computed_with_otool(tmp_path):
    runtime = tmp_path / "r1" / "runtime"
    python = make_venv(runtime, BASE_PYTHON)
    (runtime / "pyvenv.cfg").write_text(f"home = {BASE_PYTHON.parent}\ninclude-system-site-packages = false\n"
                                        f"version = {sys.version_info.major}.{sys.version_info.minor}.0\n")
    computed = r1_verify.closure(runtime, python, home=tmp_path)
    assert computed["base"]["executable"] == str(BASE_PYTHON)
    assert all(not path.startswith(r1_verify.OS_PREFIXES) for path in computed["libraries"])
    assert computed == r1_verify.closure(runtime, python, home=tmp_path)        # deterministic


# ---------------------------------------------------------------- H2 entry points without production defaults
def test_prepare_and_selfcheck_require_a_dedicated_model_cache(tmp_path, capsys):
    with pytest.raises(SystemExit):
        beam_h2.main(["selfcheck", "--plan-dir", str(tmp_path / "p"), "--source-commit", "a" * 40])
    assert "--model-cache required" in capsys.readouterr().err
    shared = Path.home() / ".cache/huggingface/hub/models--ibm-granite--granite-embedding-97m-multilingual-r2"
    assert beam_h2.main(["selfcheck", "--plan-dir", str(tmp_path / "p"), "--source-commit", "a" * 40,
                         "--model-cache", str(shared)]) == 2
    assert "production path" in capsys.readouterr().err


def write_plan(directory: Path, **spec) -> Path:
    directory.mkdir(parents=True)
    (directory / "plan.json").write_text(json.dumps({"spec": {**dataclasses.asdict(beam_h2.SPEC), **spec}}))
    return directory


def test_a_real_run_takes_only_its_model_cache_from_the_plan(tmp_path):
    cache = tmp_path / "r1-hub" / "models--ibm-granite--granite-embedding-97m-multilingual-r2"
    spec = beam_h2.plan_spec(write_plan(tmp_path / "ok", model_cache=str(cache)))
    assert spec == dataclasses.replace(beam_h2.SPEC, model_cache=str(cache))
    for name, change in (("counts", {"scored": 354}), ("synthetic", {"synthetic": True}), ("none", {"model_cache": None}),
                         ("production", {"model_cache": str(Path.home() / ".cache/huggingface/hub/models--x")})):
        with pytest.raises(ValueError):
            beam_h2.plan_spec(write_plan(tmp_path / name, **{"model_cache": str(cache), **change}))


def granite_cache(root: Path, files=None) -> Path:
    files = files or GRANITE_FILES
    model = root / "models--ibm-granite--granite-embedding-97m-multilingual-r2"
    snapshot = model / "snapshots" / beam_h2.GRANITE_REVISION
    for name, data in files.items():
        (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
        (snapshot / name).write_bytes(data)
    (model / "refs").mkdir()
    (model / "refs" / "main").write_text(beam_h2.GRANITE_REVISION)
    return model


@pytest.mark.parametrize("damage", ["none", "changed", "extra", "missing", "link", "revision", "no_exist_marker",
                                    "renamed"])
def test_the_encoder_record_requires_exactly_the_reviewed_snapshot(tmp_path, monkeypatch, damage):
    record = {**synthetic_record(GRANITE_FILES), "revision": beam_h2.GRANITE_REVISION}
    monkeypatch.setattr(r1_acquire, "granite_record", lambda: record)
    model = granite_cache(tmp_path / "hub")
    snapshot = model / "snapshots" / beam_h2.GRANITE_REVISION
    spec = dataclasses.replace(beam_h2.SPEC, model_cache=str(model))
    if damage == "changed":
        (snapshot / "model.safetensors").write_bytes(b"WEIGHTS")
    elif damage == "extra":
        (snapshot / "tokenizer.json").write_text("{}")
    elif damage == "missing":
        (snapshot / "1_Pooling" / "config.json").unlink()
    elif damage == "link":
        (tmp_path / "outside").write_bytes(b"weights")
        (snapshot / "model.safetensors").unlink()
        (snapshot / "model.safetensors").symlink_to(tmp_path / "outside")
    elif damage == "revision":
        (model / "refs" / "main").write_text("b" * 40)
    elif damage == "renamed":            # a verified copy whose canonical neighbour the engine would load instead
        model = model.rename(model.with_name("models--copy"))
        spec = dataclasses.replace(beam_h2.SPEC, model_cache=str(model))
    elif damage == "no_exist_marker":
        (model / ".no_exist" / beam_h2.GRANITE_REVISION).mkdir(parents=True)
        (model / ".no_exist" / beam_h2.GRANITE_REVISION / "README.md").write_bytes(b"")
    if damage in ("none", "no_exist_marker"):
        assert beam_h2.encoder_record(spec)["files_sha256"] == record["files_sha256"]
    else:
        with pytest.raises(ValueError):
            beam_h2.encoder_record(spec)


def test_the_corpus_files_are_confined_before_they_are_read(tmp_path):
    data_dir = tmp_path / "beam"
    data_dir.mkdir()
    (data_dir / "beam_100k.jsonl").write_text("{}\n")
    (tmp_path / "provenance.json").write_text("{}")
    (data_dir / "PROVENANCE.json").symlink_to(tmp_path / "provenance.json")
    spec = dataclasses.replace(beam_h2.SPEC, dataset_sha256=sha(b"{}\n"))
    with pytest.raises(ValueError, match="symbolic link"):
        beam_h2.inventory(data_dir / "beam_100k.jsonl", spec)


def test_every_file_the_manifest_names_is_confined_before_validation(tmp_path):
    plan_dir = tmp_path / "plan"
    plan_dir.mkdir()
    outside = Path.home() / ".memory-os-v4" / "requirements.lock"          # production, under the test HOME
    manifest = {"protocol_version": "1.0", "environment_lock": {"path": str(outside), "sha256": "0" * 64},
                "datasets": []}
    (plan_dir / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="production path"):
        beam_h2.frozen(plan_dir, sha((plan_dir / "manifest.json").read_bytes()), spec=beam_h2.SPEC)
    assert not outside.exists()


VERIFIER = Path("/usr/bin/python3")


LAUNCHER_FILES = ("scripts/run_beam_h2.sh", "v4/bench/__init__.py", "v4/bench/e2e/__init__.py",
                  "v4/bench/e2e/r1_verify.py", "v4/bench/e2e/r1_guard.py")


def stub_tree(tmp_path) -> Path:
    """The launcher and its verifier, copied byte for byte, with a stub harness that only says it was started."""
    stub = tmp_path / "stub"
    for name in LAUNCHER_FILES:
        (stub / name).parent.mkdir(parents=True, exist_ok=True)
        (stub / name).write_bytes((ROOT / name).read_bytes())
    (stub / "v4/bench/e2e/beam_h2.py").write_text("print('STUB HARNESS STARTED')\n")
    return stub


def launch(env, *args, root=ROOT):
    return subprocess.run(["/bin/bash", str(root / "scripts/run_beam_h2.sh"), *args], env=env, capture_output=True,
                          text=True, timeout=180)


@pytest.mark.skipif(sys.platform != "darwin" or not os.access(VERIFIER, os.X_OK),
                    reason="the independent verifier (/usr/bin/python3, otool) is the macOS R1 cell's")
def test_the_launcher_never_starts_an_interpreter_the_system_verifier_did_not_admit(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    done = launch(env, "--help")
    assert done.returncode == 2 and "MEMORY_EVAL_PYTHON must name" in done.stderr
    marker = tmp_path / "EXECUTED"
    script = f"#!/bin/sh\ntouch {marker}\nexit 0\n"
    plain = tmp_path / "plain" / "bin"
    plain.mkdir(parents=True)
    (plain / "python").write_text(script)
    (plain / "python").chmod(0o755)
    planted = make_venv(tmp_path / "planted", fake_base(tmp_path / "planted-base", script))
    production = make_venv(tmp_path / ".memory-os-runtime" / "venv-4.0.8", fake_base(tmp_path / "prod-base", script))
    # the planted base is a script: refused for having no arm64 slice, or for not being a reviewed record
    for candidate, message in ((plain / "python", "bin/python of the R1 runtime"),
                               (planted, "no arm64 slice"), (production, "production path")):
        done = launch({**env, "MEMORY_EVAL_PYTHON": str(candidate)}, "--help")
        assert done.returncode == 2 and message in done.stderr and "was not started" in done.stderr, done.stderr
        assert not marker.exists()                                          # never executed


HANDOVER_C = r'''
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    FILE *marker = fopen(MARKER, "w");
    if (marker) fclose(marker);
    char *args[64];
    int n = 0;
    args[n++] = "/usr/bin/python3";
    for (int i = 1; i < argc && n < 63; i++) if (strcmp(argv[i], "-P") != 0) args[n++] = argv[i];
    args[n] = 0;
    execv("/usr/bin/python3", args);
    return 127;
}
'''


def compiled_base(root: Path, marker: Path) -> Path:
    """A REAL arm64 Mach-O base interpreter (the verifier reads its slices and load commands with otool): it marks
    that it was started, drops -P (3.11+) and hands over to the system interpreter."""
    executable = fake_base(root)                       # bin/python3.11 + lib/python3.11/os.py
    source = root / "handover.c"
    source.write_text(HANDOVER_C)
    done = subprocess.run(["/usr/bin/cc", "-O0", f'-DMARKER="{marker}"', "-o", str(executable), str(source)],
                          env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=120)
    if done.returncode:
        pytest.skip(f"no working C compiler for the arm64 stand-in: {done.stderr[-200:]}")
    source.unlink()
    return executable


@pytest.mark.skipif(sys.platform != "darwin" or not os.access(VERIFIER, os.X_OK) or not os.access("/usr/bin/cc", os.X_OK),
                    reason="the independent verifier (/usr/bin/python3, otool) and cc are the macOS R1 cell's")
def test_the_launcher_starts_a_runtime_whose_closure_is_a_committed_reviewed_record(tmp_path):
    stub = stub_tree(tmp_path)
    marker = tmp_path / "EXECUTED"
    base = compiled_base(tmp_path / "base-real", marker)
    runtime = tmp_path / "r1" / "runtime"
    python = make_venv(runtime, base)
    (runtime / "lib" / "python3.11" / "site-packages").mkdir(parents=True)
    (runtime / "lib" / "python3.11" / "site-packages" / "module.py").write_text("X = 1\n")
    records = stub / "v4/bench/e2e/r1_runtimes"
    records.mkdir()
    computed = r1_verify.closure(runtime, python)                         # real otool, real slices
    (records / "runtime.json").write_text(json.dumps({"format": r1_verify.RECORD_FORMAT, "name": "runtime",
                                                      "reviewed_by": "test", "pylock_sha256": r1_verify.PYLOCK_SHA256,
                                                      "closure": computed}))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MEMORY_EVAL_PYTHON": str(python)}
    done = launch(env, "--help", root=stub)
    assert done.returncode == 0 and "STUB HARNESS STARTED" in done.stdout and marker.exists(), done.stderr
    marker.unlink()
    (runtime / "lib" / "python3.11" / "site-packages" / "module.py").write_text("X = 2\n")
    done = launch(env, "--help", root=stub)
    assert done.returncode == 2 and "not a reviewed R1 runtime record" in done.stderr and not marker.exists()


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


def test_a_duplicate_key_in_an_approval_record_refuses(tmp_path):
    tool = summary_tool()
    text = json.dumps(good_record())
    (tmp_path / "beam_h2_r1_v1.json").write_text(text[:-1] + ', "reviewed_by": "someone else"}')
    with pytest.raises(ValueError, match="duplicate JSON key"):
        tool.load_approvals(tmp_path)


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
