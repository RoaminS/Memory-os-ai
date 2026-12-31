"""4.3.1, D4 option A (GHSA-jhr6-gm9c-rqjv): the semantic model is loaded from a verified ABSOLUTE path only.

No real model, no network, no real Hugging Face cache: every test builds a synthetic hub cache under ``tmp_path``
(``HF_HUB_CACHE``), runs from an empty current directory, and replaces the library class by a spy. The only test
that reads the real cache, ``test_granite_embeddings_identical_old_and_new_path``, is ``slow`` AND opt-in
(``MEMORY_V4_D4A_REAL_MODEL=1``); it is written, not run, by this change.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import pickle
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from memory_os_v4 import embed, memory, model_loading, retrieval
from memory_os_v4.config import Config
from memory_os_v4.embed import Embedder
from memory_os_v4.model_loading import (ModelPathRefused, VerifiedCrossEncoderReranker, VerifiedEmbedder,
                                        resolve_model_path)
from memory_os_v4.ops import provision

REAL_CATALOGUE = json.loads(provision.CATALOG.read_text(encoding="utf-8"))
GRANITE = REAL_CATALOGUE["model_id"]
PINNED = REAL_CATALOGUE["revision"]
OTHER_REVISION = "0" * 40
MINILM = "sentence-transformers/all-MiniLM-L6-v2"
MINILM_REVISION = "1" * 40
ST_MODULES = json.dumps([{"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"},
                         {"idx": 1, "name": "1", "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"}])
EMBED_SHA256 = "c2c335c468d7dedf7cff0ca2ce281c83d7c12fc9c65fd2c5b93adbbfcc5d60a7"


def _fake_bytes(path: str) -> bytes:
    return ST_MODULES.encode() if path == "modules.json" else f"synthetic {path}\n".encode()


GRANITE_FILES = {item["path"]: _fake_bytes(item["path"]) for item in REAL_CATALOGUE["files"]}


# ---------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def isolated(request, tmp_path, monkeypatch):
    """Synthetic hub cache and an empty current directory; never the real cache (except the opt-in slow proof)."""
    if request.node.get_closest_marker("slow"):
        yield None
        return
    cache = tmp_path / "hub"
    cache.mkdir()
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf-home"))
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    monkeypatch.delenv("MEMORY_V4_MODEL_CACHE", raising=False)      # 4.5.0: it would come before the synthetic cache
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(embed, "_MODEL_CACHE", {})
    monkeypatch.setattr(model_loading, "_VERIFIED_MODELS", {})
    record = {**REAL_CATALOGUE, "files": [
        {**item, "bytes": len(GRANITE_FILES[item["path"]]),
         "sha256": hashlib.sha256(GRANITE_FILES[item["path"]]).hexdigest()} for item in REAL_CATALOGUE["files"]]}
    monkeypatch.setattr(provision, "catalog", lambda: record)
    yield SimpleNamespace(cache=cache, cwd=cwd, root=tmp_path, record=record)


def _snapshot(cache: Path, model_id: str, revision: str, files: dict, *, ref: str | None = None) -> Path:
    """Hugging Face layout: snapshots/<rev>/<f> -> ../../blobs/<sha256> (relative links), refs/main."""
    model = cache / ("models--" + model_id.replace("/", "--"))
    (model / "blobs").mkdir(parents=True, exist_ok=True)
    (model / "refs").mkdir(exist_ok=True)
    (model / "refs/main").write_bytes((revision if ref is None else ref).encode("ascii"))
    snapshot = model / "snapshots" / revision
    for relative, data in files.items():
        blob = model / "blobs" / hashlib.sha256(data).hexdigest()
        blob.write_bytes(data)
        target = snapshot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(os.path.relpath(blob, target.parent))
    return snapshot


def _granite(env) -> Path:
    return _snapshot(env.cache, GRANITE, PINNED, GRANITE_FILES)


def _minilm(env, modules=ST_MODULES) -> Path:
    return _snapshot(env.cache, MINILM, MINILM_REVISION,
                     {"modules.json": modules.encode(), "config.json": b"{}", "model.safetensors": b"w"})


def _trap(env, name: str = GRANITE) -> tuple[Path, Path]:
    """A model folder under ``name`` in the CURRENT directory whose modules.json names a class that writes a witness."""
    folder = env.cwd / name
    folder.mkdir(parents=True)
    witness = env.root / "witness-trap-executed"
    (folder / "modules.json").write_text(json.dumps([{"idx": 0, "name": "0", "path": "",
                                                      "type": "trap_module_431.Trap"}]))
    (folder / "trap_module_431.py").write_text(f"from pathlib import Path\nPath({str(witness)!r}).write_text('ran')\n"
                                               "class Trap:\n    pass\n")
    (folder / "config.json").write_text("{}")
    return folder, witness


def _commit_hash(name: str) -> str | None:
    """What transformers 5.2.0 records (``extract_commit_hash``): the snapshots/<rev>/ segment of the resolved file."""
    if not os.path.exists(name):  # hub id: resolved by the hub client through refs/main in the cache
        model = Path(os.environ["HF_HUB_CACHE"]) / ("models--" + name.replace("/", "--"))
        if not (model / "refs/main").is_file():
            return None
        name = str(model / "snapshots" / (model / "refs/main").read_text())
    found = re.search(r"snapshots/([^/]+)/", Path(name, "config.json").as_posix())
    return found.group(1) if found else None


class _Parameter:
    dtype = "torch.float32"
    device = SimpleNamespace(type="cpu")


class _SpyModel:
    """Stands in for SentenceTransformer. Emulates GHSA-jhr6: a name that exists as a path is loaded as a local model,
    and a class of its modules.json outside sentence_transformers is imported FROM that folder (the trap runs)."""

    calls: list = []

    def __init__(self, name, device="cpu", **kwargs):
        _SpyModel.calls.append({"name": name, "device": device, "kwargs": kwargs,
                                "offline": (os.environ.get("HF_HUB_OFFLINE"), os.environ.get("TRANSFORMERS_OFFLINE"))})
        if os.path.exists(name) and os.path.isfile(os.path.join(name, "modules.json")):
            for entry in json.loads(Path(name, "modules.json").read_text()):
                if not entry["type"].startswith("sentence_transformers."):
                    sys.path.insert(0, os.path.abspath(name))
                    try:
                        importlib.import_module(entry["type"].rsplit(".", 1)[0])
                    finally:
                        sys.path.pop(0)
        self.revision = _commit_hash(name)
        self.max_seq_length = -1

    def __getitem__(self, index):
        return SimpleNamespace(auto_model=SimpleNamespace(config=SimpleNamespace(_commit_hash=self.revision)))

    def parameters(self):
        yield _Parameter()

    def get_sentence_embedding_dimension(self):
        return 4

    def encode(self, texts, **kwargs):
        rows = [np.frombuffer(hashlib.sha256(t.encode()).digest()[:16], dtype=np.uint32).astype(np.float32)
                for t in texts]
        out = np.asarray(rows, dtype=np.float32).reshape(len(texts), 4)
        return out / np.linalg.norm(out, axis=1, keepdims=True)


@pytest.fixture
def spy(monkeypatch):
    pytest.importorskip("torch")
    sentence_transformers = pytest.importorskip("sentence_transformers")
    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", _SpyModel)
    for variable in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):  # absent, and restored after the test
        monkeypatch.setenv(variable, "sentinel")
        monkeypatch.delenv(variable)
    _SpyModel.calls = []
    sys.modules.pop("trap_module_431", None)
    yield _SpyModel
    sys.modules.pop("trap_module_431", None)


def _refused(name, match=None):
    with pytest.raises(ModelPathRefused, match=match):
        resolve_model_path(name)


# ---------------------------------------------------------------- (i) Granite, catalogue: verified snapshot


def test_conformant_granite_cache_resolves_to_the_absolute_real_snapshot(isolated):
    snapshot = _granite(isolated)
    path = resolve_model_path(GRANITE)
    assert os.path.isabs(path) and Path(path) == snapshot.resolve() and Path(path).name == PINNED


def test_loader_hands_the_absolute_snapshot_to_the_library_offline(isolated, spy):
    snapshot = _granite(isolated)
    encoder = VerifiedEmbedder(GRANITE, device="cpu")
    encoder._ensure_model()
    assert spy.calls == [{"name": str(snapshot.resolve()), "device": "cpu", "kwargs": {}, "offline": ("1", "1")}]
    assert "trust_remote_code" not in spy.calls[0]["kwargs"]
    assert encoder.model_name == GRANITE and encoder.dim == 4 and encoder._model.max_seq_length == 512
    VerifiedEmbedder(GRANITE, device="cpu")._ensure_model()  # verified once, then reused: no second load
    assert len(spy.calls) == 1


@pytest.mark.parametrize("damage", ["no_cache", "no_ref", "other_ref", "missing_file", "size", "sha256",
                                    "link_out", "broken_link", "linked_folder", "linked_snapshot",
                                    "other_revision_only", "relative_cache"])
def test_granite_refused_before_any_load(isolated, spy, monkeypatch, damage):
    if damage != "no_cache":
        snapshot = _granite(isolated)
        model = snapshot.parents[1]
        weights = snapshot / "model.safetensors"
        if damage == "no_ref":
            (model / "refs/main").unlink()
        elif damage == "other_ref":
            (model / "refs/main").write_bytes(OTHER_REVISION.encode())
        elif damage == "missing_file":
            weights.unlink()
        elif damage == "size":
            weights.unlink()
            weights.write_bytes(GRANITE_FILES["model.safetensors"] + b"x")
        elif damage == "sha256":
            data = bytearray(GRANITE_FILES["model.safetensors"])
            data[0] ^= 1
            weights.unlink()
            weights.write_bytes(bytes(data))
        elif damage == "link_out":  # identical bytes OUTSIDE the model folder: the hashes would match, the link may not
            outside = isolated.root / "elsewhere.safetensors"
            outside.write_bytes(GRANITE_FILES["model.safetensors"])
            weights.unlink()
            weights.symlink_to(outside)
        elif damage == "broken_link":
            weights.unlink()
            weights.symlink_to("../../blobs/absent")
        elif damage == "linked_folder":
            (snapshot / "extra").symlink_to(isolated.root, target_is_directory=True)
        elif damage == "linked_snapshot":
            real = model / "snapshots" / "real"
            snapshot.rename(real)
            snapshot.symlink_to(real, target_is_directory=True)
        elif damage == "other_revision_only":
            snapshot.rename(snapshot.parent / OTHER_REVISION)
            (model / "refs/main").write_bytes(OTHER_REVISION.encode())
        elif damage == "relative_cache":
            monkeypatch.setenv("HF_HUB_CACHE", "hub")
    with pytest.raises(ModelPathRefused):
        VerifiedEmbedder(GRANITE, device="cpu")._ensure_model()
    assert spy.calls == []


def test_refusal_messages_do_not_disclose_cache_paths(isolated):
    snapshot = _granite(isolated)
    (snapshot / "model.safetensors").unlink()
    with pytest.raises(ModelPathRefused) as caught:
        resolve_model_path(GRANITE)
    assert str(isolated.root) not in str(caught.value) and "model.safetensors" in str(caught.value)


# ---------------------------------------------------------------- (iv) trap in the current directory


def test_trap_fixture_is_armed_against_a_relative_name(isolated, spy):
    """Control: given the relative id, the GHSA-jhr6 emulation loads the cwd folder and runs its class."""
    _folder, witness = _trap(isolated)
    spy(GRANITE, device="cpu")
    assert witness.read_text() == "ran"


@pytest.mark.parametrize("with_cache", [True, False])
def test_trap_in_cwd_is_never_loaded_nor_imported(isolated, spy, with_cache):
    if with_cache:
        _granite(isolated)
    _folder, witness = _trap(isolated)
    with pytest.raises(ModelPathRefused, match="relative to the current directory"):
        VerifiedEmbedder(GRANITE, device="cpu")._ensure_model()
    assert spy.calls == [] and not witness.exists() and "trap_module_431" not in sys.modules


def test_trap_in_cwd_refused_without_ml_stack(isolated):
    """Same refusal where torch / sentence-transformers are absent (lexical environments)."""
    _granite(isolated)
    _folder, witness = _trap(isolated)
    _refused(GRANITE, "relative to the current directory")
    _minilm(isolated)
    _trap(isolated, MINILM)
    _refused(MINILM, "relative to the current directory")
    assert not witness.exists()


# ---------------------------------------------------------------- (ii) other org/name, (iii) absolute, relative


def test_other_hub_id_resolves_to_its_absolute_cached_snapshot_without_hashes(isolated):
    snapshot = _minilm(isolated)
    assert resolve_model_path(MINILM) == str(snapshot.resolve())


@pytest.mark.parametrize("damage", ["absent", "bad_ref", "link_out", "foreign_class"])
def test_other_hub_id_refusals(isolated, damage):
    if damage != "absent":
        snapshot = _minilm(isolated, modules=json.dumps([{"type": "evil.Module", "path": ""}])
                           if damage == "foreign_class" else ST_MODULES)
        if damage == "bad_ref":
            (snapshot.parents[1] / "refs/main").write_text("main")
        elif damage == "link_out":
            outside = isolated.root / "outside.json"
            outside.write_text("{}")
            (snapshot / "config.json").unlink()
            (snapshot / "config.json").symlink_to(outside)
    _refused(MINILM)


# Codex r1, blocker 1: nested models and module paths (another org/name id, no hash)
NESTED = "other/nested-model"


def _modules_case(env, case: str) -> Path | None:
    """A cached org/name snapshot whose modules.json tries one escape; returns the trap witness when there is one."""
    witness = env.root / "witness-nested-trap"
    files = {"config.json": b"{}", "model.safetensors": b"w"}
    if case == "nested_sentence_transformer":  # SentenceTransformer loads sub/ with its own, unguarded modules.json
        modules = [{"idx": 0, "name": "0", "path": "sub", "type": "sentence_transformers.SentenceTransformer"}]
        files["sub/modules.json"] = json.dumps([{"idx": 0, "name": "0", "path": "",
                                                  "type": "nested_trap_431.Trap"}]).encode()
        files["sub/nested_trap_431.py"] = (f"from pathlib import Path\nPath({str(witness)!r}).write_text('ran')\n"
                                           "class Trap:\n    pass\n").encode()
    elif case == "cross_encoder":
        modules = [{"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.cross_encoder.CrossEncoder"}]
    elif case == "router":
        modules = [{"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Router"}]
    elif case == "dotdot":
        modules = [{"idx": 0, "name": "0", "path": "../../../elsewhere", "type": "sentence_transformers.models.Pooling"}]
    elif case == "dotdot_inside":
        modules = [{"idx": 0, "name": "0", "path": "a/../..", "type": "sentence_transformers.models.Pooling"}]
    elif case == "absolute":
        modules = [{"idx": 0, "name": "0", "path": str(env.root), "type": "sentence_transformers.models.Pooling"}]
    elif case == "backslash":
        modules = [{"idx": 0, "name": "0", "path": "..\\x", "type": "sentence_transformers.models.Pooling"}]
    elif case == "dense_activation":
        modules = [{"idx": 0, "name": "0", "path": "2_Dense", "type": "sentence_transformers.models.Dense"}]
        files["2_Dense/config.json"] = json.dumps({"activation_function": "os.system"}).encode()
    else:
        raise AssertionError(case)
    files["modules.json"] = json.dumps(modules).encode()
    _snapshot(env.cache, NESTED, MINILM_REVISION, files)
    return witness


@pytest.mark.parametrize("case", ["nested_sentence_transformer", "cross_encoder", "router", "dotdot", "dotdot_inside",
                                  "absolute", "backslash", "dense_activation"])
def test_other_hub_id_modules_guard(isolated, spy, case):
    witness = _modules_case(isolated, case)
    with pytest.raises(ModelPathRefused, match="modules.json|Dense"):
        VerifiedEmbedder(NESTED, device="cpu")._ensure_model()
    assert spy.calls == [] and not witness.exists() and "nested_trap_431" not in sys.modules


def test_nested_trap_fixture_is_armed(isolated, spy):
    """Control: the emulated loader, pointed at the nested sub-model, runs its class."""
    witness = _modules_case(isolated, "nested_sentence_transformer")
    snapshot = isolated.cache / ("models--" + NESTED.replace("/", "--")) / "snapshots" / MINILM_REVISION
    spy(str(snapshot / "sub"), device="cpu")
    assert witness.read_text() == "ran"
    sys.modules.pop("nested_trap_431", None)


def test_allowed_leaf_modules_and_torch_dense_activation_pass(isolated):
    modules = [{"idx": i, "name": str(i), "path": path, "type": "sentence_transformers.models." + kind}
               for i, (kind, path) in enumerate([("Transformer", ""), ("Pooling", "1_Pooling"), ("Dense", "2_Dense"),
                                                 ("Normalize", "3_Normalize")])]
    snapshot = _snapshot(isolated.cache, NESTED, MINILM_REVISION, {
        "modules.json": json.dumps(modules).encode(), "1_Pooling/config.json": b"{}", "model.safetensors": b"w",
        "sentence_bert_config.json": json.dumps({"max_seq_length": 256, "do_lower_case": False,
                                                 "model_args": {"torch_dtype": "float32"},
                                                 "tokenizer_args": {"model_max_length": 256}}).encode(),
        "2_Dense/config.json": json.dumps({"activation_function": "torch.nn.modules.activation.Tanh"}).encode()})
    assert resolve_model_path(NESTED) == str(snapshot.resolve())
    assert model_loading.LEAF_MODULES.isdisjoint({"sentence_transformers.SentenceTransformer",
                                                  "sentence_transformers.models.Router",
                                                  "sentence_transformers.models.Asym",
                                                  "sentence_transformers.cross_encoder.CrossEncoder"})


# Codex r2, blocker 1: what the Transformer module hands to AutoModel / AutoConfig / AutoTokenizer

TRANSFORMER_ONLY = [{"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"}]


class _PickleTrap:
    def __init__(self, witness):
        self.code = f"open({str(witness)!r}, 'w').write('ran')"

    def __reduce__(self):
        return exec, (self.code,)


def _transformer_case(env, case: str) -> Path:
    """A cached org/name snapshot whose Transformer settings or weights try to reach a pickle checkpoint."""
    witness = env.root / "witness-pickle-executed"
    files = {"config.json": b"{}", "model.safetensors": b"w", "modules.json": json.dumps(TRANSFORMER_ONLY).encode(),
             "pytorch_model.bin": pickle.dumps(_PickleTrap(witness))}
    settings = {
        "weights_only_off": ("sentence_bert_config.json", {"model_args": {"weights_only": False,
                                                                          "use_safetensors": False}}),
        "trust_remote_code": ("sentence_bert_config.json", {"config_args": {"trust_remote_code": True}}),
        "code_revision": ("sentence_bert_config.json", {"model_args": {"code_revision": "main"}}),
        "tokenizer_redirect": ("sentence_bert_config.json", {"tokenizer_name_or_path": "other/tokenizer"}),
        "dtype_auto": ("sentence_bert_config.json", {"model_args": {"dtype": "auto"}}),
        "unknown_key": ("sentence_bert_config.json", {"backend": "onnx"}),
        "args_not_object": ("sentence_bert_config.json", {"model_args": ["weights_only"]}),
        "config_not_object": ("sentence_bert_config.json", ["model_args"]),
        "roberta_variant": ("sentence_roberta_config.json", {"model_args": {"weights_only": False}}),
    }
    # Codex r3: an EMPTY first file is skipped by the library, which then applies the next one (Transformer.load_config)
    empty_first = {"sentence_bert_config.json": {},
                   "sentence_roberta_config.json": {"model_args": {"weights_only": False, "use_safetensors": False,
                                                                   "dtype": "auto"}}}
    if case == "bin_only":
        del files["model.safetensors"]
    elif case == "root_without_modules_json":
        del files["modules.json"]
        files["sentence_bert_config.json"] = json.dumps({"model_args": {"use_safetensors": False}}).encode()
    elif case == "empty_first_config":
        files.update((name, json.dumps(config).encode()) for name, config in empty_first.items())
    else:
        name, config = settings[case]
        files[name] = json.dumps(config).encode()
    _snapshot(env.cache, NESTED, MINILM_REVISION, files)
    return witness


TRANSFORMER_CASES = ["weights_only_off", "bin_only", "trust_remote_code", "code_revision", "tokenizer_redirect",
                     "dtype_auto", "unknown_key", "args_not_object", "config_not_object", "roberta_variant",
                     "root_without_modules_json", "empty_first_config"]


def test_pickle_trap_fixture_is_armed(isolated):
    """Control: unpickling the planted checkpoint (what torch.load(weights_only=False) does) runs its code."""
    witness = _transformer_case(isolated, "bin_only")
    snapshot = isolated.cache / ("models--" + NESTED.replace("/", "--")) / "snapshots" / MINILM_REVISION
    pickle.loads((snapshot / "pytorch_model.bin").read_bytes())
    assert witness.read_text() == "ran"


@pytest.mark.parametrize("case", TRANSFORMER_CASES)
def test_transformer_settings_and_pickle_weights_refused(isolated, spy, case):
    witness = _transformer_case(isolated, case)
    with pytest.raises(ModelPathRefused, match="safetensors|not allowed|not an object|invalid|config"):
        VerifiedEmbedder(NESTED, device="cpu")._ensure_model()
    assert spy.calls == [] and not witness.exists()


def test_empty_first_config_fixture_is_armed(isolated):
    """Control (semantic profile): the library skips the empty sentence_bert_config.json and applies the forbidden
    settings of sentence_roberta_config.json; the guard must therefore check every present file."""
    pytest.importorskip("sentence_transformers")
    from sentence_transformers.models import Transformer
    _transformer_case(isolated, "empty_first_config")
    snapshot = isolated.cache / ("models--" + NESTED.replace("/", "--")) / "snapshots" / MINILM_REVISION
    config = Transformer.load_config(str(snapshot), local_files_only=True)
    assert config["model_args"] == {"weights_only": False, "use_safetensors": False, "dtype": "auto"}


@pytest.mark.parametrize("case", ["weights_only_off", "bin_only", "root_without_modules_json", "empty_first_config"])
def test_transformer_refusals_import_no_ml_module(isolated, case):
    witness = _transformer_case(isolated, case)
    assert _cold(isolated, [NESTED]) == {NESTED: REFUSED_COLD}
    assert not witness.exists()


# Codex r2, blocker 2: malformed modules.json -> ModelPathRefused; the optional reranker stays non-fatal

MALFORMED_MODULES = {
    "type_list": b'[{"type": [], "path": ""}]',
    "type_object": b'[{"type": {"a": 1}, "path": ""}]',
    "path_list": b'[{"type": "sentence_transformers.models.Pooling", "path": []}]',
    "type_missing": b'[{"path": ""}]',
    "root_object": b'{"type": "sentence_transformers.models.Pooling", "path": ""}',
    "entry_number": b"[1]",
    "invalid_json": b"[{not json",
}


def _malformed(env, case):
    _snapshot(env.cache, NESTED, MINILM_REVISION, {"modules.json": MALFORMED_MODULES[case], "config.json": b"{}",
                                                   "model.safetensors": b"w"})


@pytest.mark.parametrize("case", sorted(MALFORMED_MODULES))
def test_malformed_modules_json_refuses_the_encoder_cleanly(isolated, case):
    _malformed(isolated, case)
    with pytest.raises(ModelPathRefused, match="modules.json"):
        VerifiedEmbedder(NESTED, device="cpu")
    with pytest.raises(ModelPathRefused, match="modules.json"):
        resolve_model_path(NESTED)


def _search_with_reranker(root):
    pytest.importorskip("faiss")  # the semantic engine (hash encoder) needs faiss; the reranker part runs everywhere
    config = Config(embed_model="hash", data_dir=str(root / "store"), rerank_model=NESTED, rerank_device="auto",
                    rerank_top_n=10)
    with memory.MemoryV4(config=config) as engine:
        engine.add_episode("We chose FAISS FlatL2 for the vector index.", project="p")
        engine.add_episode("The weather was nice today.", project="p")
        hits = engine.search("vector index choice FAISS", top_k=5, rerank=True)
        reranker = engine.retriever._reranker
    return hits, reranker


@pytest.mark.parametrize("case", sorted(MALFORMED_MODULES))
def test_malformed_modules_json_disables_the_reranker_and_search_completes(isolated, case):
    _malformed(isolated, case)
    reranker = VerifiedCrossEncoderReranker(NESTED, device="auto")
    assert reranker.available() is False and reranker.score("q", ["a"]) is None
    hits, used = _search_with_reranker(isolated.root)
    assert hits and "FAISS" in hits[0].item.text and "rerank" not in hits[0].signals
    assert isinstance(used, VerifiedCrossEncoderReranker) and used.available() is False


def test_any_reranker_validation_error_stays_non_fatal(isolated, monkeypatch):
    def broken(name):
        raise TypeError("unexpected validation failure")

    monkeypatch.setattr(model_loading, "resolve_model_path", broken)
    reranker = VerifiedCrossEncoderReranker(NESTED, device="auto")
    assert reranker.available() is False
    hits, _used = _search_with_reranker(isolated.root)
    assert hits and "FAISS" in hits[0].item.text


# Codex r1, blocker 2: spellings of the catalogue id


@pytest.mark.parametrize("variant", ["IBM-GRANITE/granite-embedding-97m-multilingual-r2",
                                     "ibm-granite/Granite-Embedding-97m-Multilingual-R2",
                                     "IBM-Granite/GRANITE-EMBEDDING-97M-MULTILINGUAL-R2"])
def test_catalogue_id_spelling_variants_are_refused(isolated, spy, variant):
    """Altered weights and another refs/main under the variant: without this refusal the (ii) branch (no hash, no
    pinned revision) would load them; on a case-insensitive volume the variant designates the Granite folder."""
    snapshot = _granite(isolated)
    model = snapshot.parents[1]
    altered = {**GRANITE_FILES, "model.safetensors": b"altered weights"}
    _snapshot(isolated.cache, variant, OTHER_REVISION, altered)  # same folder on a case-insensitive volume
    (model / "refs/main").write_bytes(OTHER_REVISION.encode())
    with pytest.raises(ModelPathRefused, match="another spelling|catalogue"):
        VerifiedEmbedder(variant, device="cpu")._ensure_model()
    assert spy.calls == []


def test_other_id_aliasing_the_catalogue_folder_is_refused(isolated):
    snapshot = _granite(isolated)
    alias = isolated.cache / "models--other--alias"
    alias.symlink_to(snapshot.parents[1], target_is_directory=True)
    _refused("other/alias", "cache folder of the catalogue model")


def test_explicit_absolute_path_is_admitted_as_is(isolated):
    path = str(isolated.root / "operator-chosen-model")
    assert resolve_model_path(path) == path


@pytest.mark.parametrize("name", ["model", "./model", "../model", "a/b/c", "org/../x", "org--x/y", "", "~/model"])
def test_relative_names_are_refused(isolated, name):
    _refused(name)


# ---------------------------------------------------------------- reported identity, vector cache, status


def test_encoding_profile_identical_old_and_new_path(isolated, spy):
    _granite(isolated)
    old = Embedder(GRANITE, device="cpu")  # 4.3.0 path: relative id, resolved by the hub client
    new = VerifiedEmbedder(GRANITE, device="cpu")
    assert old.encoding_profile() == new.encoding_profile()
    profile = new.encoding_profile()
    assert profile["model_revision"] == PINNED and profile["encoder_source_sha256"] == EMBED_SHA256
    assert [call["name"] for call in spy.calls] == [GRANITE, str(model_loading.resolve_model_path(GRANITE))]


def test_embed_py_is_untouched():
    assert hashlib.sha256(Path(embed.__file__).read_bytes()).hexdigest() == EMBED_SHA256


def test_vector_cache_keys_and_status_identical_old_and_new_path(isolated, spy, monkeypatch):
    pytest.importorskip("faiss")
    _granite(isolated)
    texts = ["Alice adopted a grey cat named Pixel.", "Le budget est revu jeudi après-midi."]

    def run(folder, factory):
        monkeypatch.setattr(memory, "_make_embedder", factory)
        monkeypatch.setattr(embed, "_MODEL_CACHE", {})
        config = Config(data_dir=str(isolated.root / folder), store_backend="sqlite_s1", embed_model=GRANITE,
                        device="cpu")
        with memory.MemoryV4(config=config) as engine:
            for text in texts:
                engine.add_episode(text, project="p")
            keys = engine.store._connection.execute(
                "SELECT cache_key,vector FROM embedding_cache ORDER BY cache_key").fetchall()
            status = engine.status()
        for volatile in ("data_dir", "receipts", "change_journal"):
            status.pop(volatile, None)
        return keys, status

    original = memory._make_embedder
    old = run("old", lambda c: Embedder(c.embed_model, c.device, c.embed_max_seq_length, c.embed_batch_size,
                                        c.embed_dtype))
    new = run("new", original)
    assert new == old
    assert new[1]["embed_model"] == GRANITE and new[1]["encoding_profile"]["model_revision"] == PINNED
    assert isinstance(original(Config(embed_model=GRANITE, device="cpu")), VerifiedEmbedder)


def test_hash_model_is_unchanged():
    assert type(memory._make_embedder(Config(embed_model="hash"))).__name__ == "HashEmbedder"


def test_slow_minilm_integration_is_collected_and_goes_through_the_verified_loader(isolated, monkeypatch):
    for variable in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):  # its import sets them by default: restored after
        monkeypatch.setenv(variable, "1")
    spec = importlib.util.spec_from_file_location("slow_integration_431_probe",
                                                  Path(__file__).with_name("test_core_slow_integration.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    test = module.test_real_embedder_semantic_search_and_supersession
    assert any(mark.name == "slow" for mark in getattr(test, "pytestmark", []))
    snapshot = _minilm(isolated)
    encoder = memory._make_embedder(Config(embed_model=MINILM, device="cpu"))
    assert isinstance(encoder, VerifiedEmbedder) and encoder.model_name == MINILM
    assert encoder._verified_path == str(snapshot.resolve())


def test_loader_module_imports_no_ml_stack():
    src = Path(model_loading.__file__).resolve().parents[1]
    code = ("import sys; sys.path.insert(0, %r); import memory_os_v4.model_loading, memory_os_v4.memory; "
            "print(sorted(m for m in ('torch', 'sentence_transformers', 'transformers') if m in sys.modules))" % str(src))
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120, check=True)
    assert out.stdout.strip() == "[]"


# Codex r1, blocker 3: every refusal happens before any import of the ML stack, device="auto" included

_COLD_SCRIPT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
BLOCKED = ("torch", "sentence_transformers", "transformers")
attempts = []


class Blocker:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            attempts.append(name)
            raise ImportError("blocked by the test: " + name)
        return None


sys.meta_path.insert(0, Blocker())
from memory_os_v4.ops import provision
record = json.loads(sys.argv[2])
provision.catalog = lambda: record
from memory_os_v4.model_loading import ModelPathRefused, VerifiedCrossEncoderReranker, VerifiedEmbedder
results = {}
for name in json.loads(sys.argv[3]):
    attempts.clear()
    try:
        VerifiedEmbedder(name, device="auto")._ensure_model()
        outcome = "loaded"
    except ModelPathRefused:
        outcome = "refused"
    except Exception as exc:
        outcome = type(exc).__name__
    embedder = [outcome, sorted(set(attempts))]
    attempts.clear()
    reranker = VerifiedCrossEncoderReranker(name, device="auto")
    results[name] = {"embedder": embedder, "reranker": [reranker.available(), reranker.score("q", ["a"]),
                                                         sorted(set(attempts))]}
print(json.dumps(results))
"""


def _cold(env, names):
    src = str(Path(model_loading.__file__).resolve().parents[1])
    run_env = {key: value for key, value in os.environ.items() if key not in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
    out = subprocess.run([sys.executable, "-I", "-c", _COLD_SCRIPT, src, json.dumps(env.record), json.dumps(names)],
                         capture_output=True, text=True, timeout=120, check=True, cwd=env.cwd, env=run_env)
    return json.loads(out.stdout.splitlines()[-1])


REFUSED_COLD = {"embedder": ["refused", []], "reranker": [False, None, []]}


def test_refusals_with_device_auto_import_no_ml_module(isolated):
    _granite(isolated)
    _minilm(isolated)
    for case in ("nested_sentence_transformer", "dotdot", "absolute"):
        _modules_case(isolated, case)
        names = ["IBM-GRANITE/granite-embedding-97m-multilingual-r2", "relative-model", "./x", "absent/model",
                 NESTED]
        assert _cold(isolated, names) == {name: REFUSED_COLD for name in names}, case
        shutil.rmtree(isolated.cache / ("models--" + NESTED.replace("/", "--")))
    conformant = _cold(isolated, [GRANITE, MINILM])
    for name in (GRANITE, MINILM):  # unchanged behaviour: verified, then the ML stack is imported as before
        assert conformant[name]["embedder"][1] and conformant[name]["embedder"][1][0].startswith("torch"), name
        assert conformant[name]["reranker"][0] is False and conformant[name]["reranker"][2], name


@pytest.mark.parametrize("damage", ["sha256", "trap_in_cwd", "other_ref", "no_cache"])
def test_granite_refusals_with_device_auto_import_no_ml_module(isolated, damage):
    if damage != "no_cache":
        snapshot = _granite(isolated)
        if damage == "sha256":
            data = bytearray(GRANITE_FILES["model.safetensors"])
            data[0] ^= 1
            (snapshot / "model.safetensors").unlink()
            (snapshot / "model.safetensors").write_bytes(bytes(data))
        elif damage == "trap_in_cwd":
            _trap(isolated)
        elif damage == "other_ref":
            (snapshot.parents[1] / "refs/main").write_bytes(OTHER_REVISION.encode())
    assert _cold(isolated, [GRANITE]) == {GRANITE: REFUSED_COLD}


# ---------------------------------------------------------------- reranker


class _SpyCrossEncoder:
    calls: list = []

    def __init__(self, name, device="cpu"):
        _SpyCrossEncoder.calls.append((name, device))

    def predict(self, pairs):
        return [1.0] * len(pairs)


def test_reranker_is_verified_in_retrieval():
    config = SimpleNamespace(rerank_model=MINILM, rerank_device="cpu")
    owner = SimpleNamespace(config=config, _reranker=None)
    assert isinstance(retrieval.HybridRetriever._get_reranker(owner), VerifiedCrossEncoderReranker)


def test_reranker_loads_the_absolute_snapshot(isolated, monkeypatch):
    sentence_transformers = pytest.importorskip("sentence_transformers")
    monkeypatch.setattr(sentence_transformers, "CrossEncoder", _SpyCrossEncoder)
    _SpyCrossEncoder.calls = []
    snapshot = _minilm(isolated)
    reranker = VerifiedCrossEncoderReranker(MINILM, device="cpu")
    assert reranker.available() and _SpyCrossEncoder.calls == [(str(snapshot.resolve()), "cpu")]
    assert reranker.model_name == MINILM


@pytest.mark.parametrize("case", ["absent", "trap", "relative"])
def test_reranker_refusal_disables_rerank_without_loading(isolated, monkeypatch, case):
    witness = None
    if case == "trap":
        _minilm(isolated)
        _folder, witness = _trap(isolated, MINILM)
    name = "relative-model" if case == "relative" else MINILM
    module = SimpleNamespace(CrossEncoder=lambda *a, **k: pytest.fail("never loaded"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    reranker = VerifiedCrossEncoderReranker(name, device="cpu")
    assert reranker.available() is False and reranker.score("q", ["a"]) is None
    assert witness is None or not witness.exists()


# ---------------------------------------------------------------- real-model proof: written, NOT run here


@pytest.mark.slow
@pytest.mark.skipif(os.environ.get("MEMORY_V4_D4A_REAL_MODEL") != "1",
                    reason="opt-in: reads the real Hugging Face cache and runs Granite (coordinator decision)")
@pytest.mark.parametrize("device", ["cpu", "auto"])
def test_granite_embeddings_identical_old_and_new_path(tmp_path, monkeypatch, device):
    """Bit-for-bit: 4.3.0 loader (relative id resolved by the hub client) vs the verified absolute snapshot."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    monkeypatch.chdir(tmp_path)  # empty: nothing can shadow the id
    monkeypatch.setattr(model_loading, "_VERIFIED_MODELS", {})
    texts = ["Alice Martin adopted a grey cat named Pixel.", "Le budget est revu jeudi après-midi.",
             "Bruno Keller maintient les scripts de migration SQLite.", "x", "Été 2026 : réunion à Paris, café ☕.",
             "a " * 600]
    results = []
    for factory in (Embedder, VerifiedEmbedder):
        monkeypatch.setattr(embed, "_MODEL_CACHE", {})  # two independent loads
        encoder = factory(GRANITE, device=device, max_seq_length=512, batch_size=32)
        batch = encoder.encode(texts)
        single = np.concatenate([encoder.encode([text]) for text in texts])
        results.append((batch.tobytes(), single.tobytes(), encoder.dim, encoder.encoding_profile(), encoder.model_name))
    assert results[0] == results[1]
    assert results[1][3]["model_revision"] == PINNED and results[1][4] == GRANITE
