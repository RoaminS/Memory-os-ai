"""A synthetic ONNX set and fake onnxruntime/tokenizers modules for the 4.5.0 tests: no ML package, no network."""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.metadata
import io
import json
import os
from pathlib import Path
import re
import sys
from types import ModuleType, SimpleNamespace

import numpy as np

from memory_os_v4 import onnx_embed
from memory_os_v4.ops import provision, provision_onnx

DIM = 4
REAL_VERSION = importlib.metadata.version
REAL = json.loads(provision_onnx.CATALOG.read_text(encoding="utf-8"))
WEIGHTS = REAL["encoder"]["file"]
FOLDER = "models--" + REAL["model_id"].replace("/", "--")
FILES = {
    "1_Pooling/config.json": {"word_embedding_dimension": DIM, "pooling_mode_cls_token": True,
                              "pooling_mode_mean_tokens": False, "include_prompt": False},
    "README.md": {},
    "config.json": {"hidden_size": DIM},
    "config_sentence_transformers.json": {"prompts": {"query": "", "document": ""}},
    "modules.json": [{"type": "sentence_transformers.models." + name} for name in ("Transformer", "Pooling", "Normalize")],
    "sentence_bert_config.json": {"max_seq_length": 32768, "do_lower_case": False},
    "tokenizer.json": {"fake": "tokenizer"},
    "tokenizer_config.json": {"truncation_side": "right", "truncation_strategy": "longest_first"},
    WEIGHTS: {"fake": "weights"},
}


def contents(**changed) -> dict[str, bytes]:
    return {name: json.dumps({**FILES, **changed}[name]).encode() for name in FILES}


def use_catalogue(monkeypatch, root: Path, data: dict[str, bytes]) -> dict:
    """The real catalogue (model, revision, paths), with the sizes and digests of ``data``."""
    record = {**REAL, "files": [{**item, "bytes": len(data[item["path"]]),
                                 "sha256": hashlib.sha256(data[item["path"]]).hexdigest(),
                                 "upstream_blob": hashlib.sha256(data[item["path"]]).hexdigest()}
                                for item in REAL["files"]]}
    path = root / "provision_onnx_test.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(provision_onnx, "CATALOG", path)
    return record


def install(cache: Path, data: dict[str, bytes]) -> Path:
    """The set as ``provision_onnx.apply`` leaves it; returns the snapshot folder."""
    model = cache / provision_onnx.SUBFOLDER / FOLDER
    snapshot = model / "snapshots" / REAL["revision"]
    for name, raw in data.items():
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    (model / "refs").mkdir(parents=True, exist_ok=True)
    (model / "refs/main").write_bytes(REAL["revision"].encode("ascii"))
    return snapshot


class FakeTokenizer:
    """One token per word WITH the spaces around it (like a real tokenizer, so a missing ``strip`` shows), between a first
    and a last special token; truncation keeps both."""

    @classmethod
    def from_buffer(cls, raw):
        json.loads(raw)
        self = cls()
        self.limit, self.padding = 32768, True
        return self

    def no_padding(self):
        self.padding = False

    def enable_truncation(self, limit, *, stride, strategy, direction):
        assert (stride, strategy, direction) == (0, "longest_first", "right")
        self.limit = limit

    def encode(self, text):
        assert not self.padding
        words = [2 + int(hashlib.sha256(word.encode()).hexdigest()[:6], 16) for word in re.findall(r"\s*\S+|\s+$", text)]
        return SimpleNamespace(ids=[0, *words[:self.limit - 2], 1])


def token_ids(text, limit=512) -> list[int]:
    """The tokens the encoder gives ``text``, computed here and not by the module."""
    tokens = FakeTokenizer.from_buffer(b"{}")
    tokens.no_padding()
    tokens.enable_truncation(limit, stride=0, strategy="longest_first", direction="right")
    return tokens.encode(text.strip()).ids


def hidden_states(ids, machine="") -> np.ndarray:
    """What the fake network returns for one row of tokens: another vector at every position."""
    seed = int(hashlib.sha256(np.asarray(ids, dtype=np.int64).tobytes() + machine.encode()).hexdigest()[:8], 16)
    return np.random.default_rng(seed).normal(size=(len(ids), DIM)).astype(np.float32)


def expected_vector(ids) -> np.ndarray:
    """The normalised vector of the FIRST token, computed here and not by the module."""
    first = hidden_states(ids)[0].astype(np.float64)
    return first / np.sqrt((first ** 2).sum())


class FakeRuntime(ModuleType):
    """Enough of onnxruntime for ``onnx_embed``; records the sessions and the calls. ``machine``: another processor, whose
    kernels round differently under the same version and platform. ``nudge``: one coordinate of the LAST token of every text
    moves by one unit in the last place, and no first token does. ``moved``: texts whose vector (first token) moves by one
    unit in the last place, and nothing else does: the witnesses stay the same. ``broken``: what the import raises."""

    def __init__(self, providers=None, outputs=("last_hidden_state",), inputs=("input_ids", "attention_mask"), value=None,
                 machine="", extra_dim=0, nudge=False, moved=(), broken=None):
        super().__init__("onnxruntime")
        self.sessions, self.runs, self.telemetry, self.environment = [], [], True, "never imported"
        runtime = self
        self.broken = broken
        moved = {tuple(token_ids(text)) for text in moved}

        class SessionOptions:
            def __init__(self):
                self.entries = {}

            def add_session_config_entry(self, key, entry):
                self.entries[key] = entry

        class InferenceSession:
            def __init__(self, model, options, providers):
                assert isinstance(model, bytes), "a path would let the library read unverified files"
                assert runtime.telemetry is False
                self.options, self.asked = options, providers
                runtime.sessions.append(self)

            def get_providers(self):
                return providers or self.asked

            def get_inputs(self):
                return [SimpleNamespace(name=name) for name in inputs]

            def get_outputs(self):
                return [SimpleNamespace(name=name) for name in outputs]

            def run(self, names, feeds):
                ids = feeds["input_ids"]
                runtime.runs.append(ids)
                assert ids.dtype == np.int64 and (feeds["attention_mask"] == 1).all()
                hidden = np.stack([hidden_states(tokens, machine) for tokens in ids])
                if nudge:
                    hidden[:, -1, 0] = np.nextafter(hidden[:, -1, 0], np.float32(np.inf))
                for row, tokens in enumerate(ids):
                    if tuple(tokens.tolist()) in moved:
                        hidden[row, 0, 0] = np.nextafter(hidden[row, 0, 0], np.float32(np.inf))
                if extra_dim:
                    hidden = np.concatenate([hidden, hidden[..., :extra_dim]], axis=-1)
                return [hidden if value is None else np.full_like(hidden, value)]

        self.SessionOptions, self.InferenceSession = SessionOptions, InferenceSession
        self.ExecutionMode = SimpleNamespace(ORT_SEQUENTIAL="sequential")

    def disable_telemetry_events(self):
        self.telemetry = False


class FakePackages:
    """A finder: ``import onnxruntime`` really runs, and what the library would read at that moment is recorded."""

    def __init__(self, modules):
        self.modules = modules

    def find_spec(self, name, path=None, target=None):
        return importlib.machinery.ModuleSpec(name, self) if name in self.modules else None

    def create_module(self, spec):
        return self.modules[spec.name]

    def exec_module(self, module):
        if isinstance(module, FakeRuntime):
            module.environment = os.environ.get("ORT_DISABLE_TELEMETRY")
            if module.broken:
                raise module.broken


def forget_runtime(monkeypatch) -> None:
    """A new process: nothing imported, nothing loaded. What was there is put back after the test, and nothing else."""
    present = [name for name in sys.modules if name.split(".")[0] in ("onnxruntime", "tokenizers")]
    for name in {*present, "onnxruntime", "tokenizers"}:
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name))
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(onnx_embed, "_ORT", None)
    monkeypatch.setattr(onnx_embed, "_ORT_FAILURE", None)
    monkeypatch.setattr(onnx_embed, "_SESSIONS", {})


def use_runtime(monkeypatch, runtime=None, versions=None) -> FakeRuntime:
    """A new process with the fakes in place of the real packages, and the versions ``importlib.metadata`` reports."""
    runtime = runtime or FakeRuntime()
    tokenizers = ModuleType("tokenizers")
    tokenizers.Tokenizer = FakeTokenizer
    forget_runtime(monkeypatch)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")                    # what a user could have set: never obeyed
    others = [finder for finder in sys.meta_path if not isinstance(finder, FakePackages)]
    monkeypatch.setattr(sys, "meta_path", [FakePackages({"onnxruntime": runtime, "tokenizers": tokenizers}), *others])
    known = {"onnxruntime": "1.32.0", "tokenizers": "0.22.2", **(versions or {})}
    runtime.__version__ = known["onnxruntime"]

    def version(name):
        if name not in known:
            return REAL_VERSION(name)
        if known[name] is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return known[name]
    monkeypatch.setattr(onnx_embed.importlib.metadata, "version", version)
    return runtime


def use_machine(monkeypatch, root: Path) -> Path:
    """An empty HOME and no cache variable; returns the model cache of Memory OS AI."""
    home = root / "home"
    home.mkdir(exist_ok=True)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in ("HF_HOME", "HF_HUB_CACHE", "MEMORY_V4_MODEL_CACHE", "MEMORY_V4_EMBED_MODEL", "MEMORY_V4_RETRIEVAL_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(provision, "guard", lambda *a: None)
    monkeypatch.setattr(provision, "resource_gate", lambda *a: None)
    return provision.private_cache()


class Upstream:
    """The only network of the tests: huggingface.co answering for the synthetic catalogue."""

    def __init__(self, record, data, *, host="https://huggingface.co"):
        self.record, self.data, self.host, self.calls = record, data, host, []

    def open(self, url, timeout):
        self.calls.append(url)
        if "/api/models/" in url:
            raw = json.dumps({"sha": self.record["revision"], "cardData": {"license": "apache-2.0"}, "siblings": [
                {"rfilename": item["path"], "size": item["bytes"], "lfs": {"sha256": item["upstream_blob"]}}
                for item in self.record["files"]]}).encode()
        else:
            raw = self.data[url.split(f"/resolve/{self.record['revision']}/", 1)[1]]
        answer = io.BytesIO(raw)
        answer.headers = {"Content-Length": str(len(raw))}
        answer.geturl = lambda: self.host + "/x"
        return answer
