"""EXPERIMENTAL ONNX encoder of the semantic profile: the quint8 export of the pinned Granite revision, on the CPU.

Chosen explicitly, never deduced from what is installed: ``MEMORY_V4_EMBED_MODEL`` (``Config.embed_model``) set to
``MODEL_NAME``. It needs ``memory-os-ai[onnx]`` (onnxruntime and tokenizers; neither torch nor transformers) and its own
files (``ops/provision_onnx.py``, ``resources/provision_onnx_v1.json``). No fallback in either direction.

Same text preparation as ``embed.py`` through sentence-transformers: ``strip``, the tokenizer of the model, truncation
on the right to ``max_seq_length`` tokens with the special tokens kept, vector of the first token (CLS), L2
normalisation. The pooling and the normalisation are read from the model's own files and refused if they ask for
anything else.

ONE TEXT PER INFERENCE, whatever the batch size: the model is quantized dynamically, per tensor. In a batch, the scale of
every activation would depend on the OTHER texts (and on the padding), so the vector of a text would depend on its
neighbours. ``embed_batch_size`` therefore changes nothing here.

Never the vectors of another encoder: the encoding profile, which enters the key of the vector cache and the metadata of
the store, names the backend, the SHA-256 of the model and of the tokenizer, the versions of onnxruntime, tokenizers and
numpy, the execution provider, the platform, the SHA-256 of this module, and ``witness_sha256``: the SHA-256 of what THIS
process computes for EVERY token of the fixed ``WITNESSES`` when it loads the model, and of their normalised vectors. Two
processors whose kernels round differently have the same version and the same platform; their witnesses differ, so the
store is encoded again. Every token, not the first alone: the quantization absorbs most small differences and amplifies a
few, so they are rare but large. A witness shows a difference; equal witnesses do not prove that every other text is equal.
So no stored ONNX vector is served by another process than the one that computed it (``reused_across_sessions``): at every
start the whole store is encoded again, and a SQLite row is kept only when this process gives the same bytes
(``SQLiteEmbeddings.encode(reverify=True)``). A store written with PyTorch is encoded again when it is opened with ONNX,
and conversely; the SQLite cache keeps both sets of rows.

Offline: every file is read once, its size and SHA-256 are checked, and the session and the tokenizer are built from THOSE
bytes: no path is handed to a library, nothing can be downloaded, an external-data file would not be found.

No telemetry: the official builds of onnxruntime (Linux, macOS, Windows) send events to Microsoft by default and write a
persistent device identifier below the HOME, as soon as the library is imported. ``ORT_DISABLE_TELEMETRY=1`` prevents the
uploader, the events and the identifier, but only when it is set before the import: ``_onnxruntime`` sets it, whatever the
user's environment says, and refuses a process where something else imported onnxruntime first. This was checked with
onnxruntime 1.32.0, so no other version is accepted: check its telemetry again before changing ``VERSIONS``.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sys

import numpy as np
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

from .config import ProfileError
from .model_loading import ModelPathRefused

MODEL_NAME = "ibm-granite/granite-embedding-97m-multilingual-r2#onnx-quint8"
BACKEND = "onnx"
PROVIDER = "CPUExecutionProvider"
OUTPUT = "last_hidden_state"
MODULES = ("faiss", "onnxruntime", "tokenizers")
MAX_THREADS = 4
_RUNTIME = ("onnxruntime", "tokenizers", "numpy")
# Same versions as the ``onnx`` extra of pyproject.toml: a distribution installed by hand is checked too.
VERSIONS = {"onnxruntime": "==1.32.0", "tokenizers": ">=0.22.2,<1"}
WHY = {"onnxruntime": " (onnxruntime sends telemetry by default, and only this version was checked to stay silent)"}
NO_TELEMETRY = "ORT_DISABLE_TELEMETRY"
# Encoded at every load, and never changed without changing the identity (this module's SHA-256 is in it): a short text,
# accents, code, other scripts, and one that is truncated at the default length.
WITNESSES = ("backup key", "Où est rangée la clé du serveur de sauvegarde ? Noémie l'a déplacée le 4 novembre.",
             "def f(x: int) -> str:\n    return f\"{x!r}\"  # 2026-12-17", "🎉 日本語のテキスト الذاكرة المحلية",
             "Une décision datée, avec sa raison et son auteur, remplace la précédente. " * 60)
_POOLING = "pooling_mode_"
_SESSIONS: dict[tuple[str, int, int], "_Loaded"] = {}
_ORT = None                           # the onnxruntime imported by this module, without telemetry
_ORT_FAILURE: str | None = None       # why that import failed; a second attempt gives the same reason


def selected(model_name) -> bool:
    return model_name == MODEL_NAME


def named(model_name) -> bool:
    """``<model>#<variant>``: the form of this encoder's name. No other model name holds a ``#`` (an absolute path may)."""
    return isinstance(model_name, str) and "#" in model_name and not os.path.isabs(model_name)


def require(config, available) -> None:
    """Before any file of the store: the exact name, the options, the packages (``available(module)``), their versions."""
    if not selected(config.embed_model):
        raise ProfileError("onnx_model_unknown", f"Unknown encoder name {config.embed_model!r}; the only ONNX encoder is "
                           f"{MODEL_NAME!r}, exactly; there is no automatic fallback")
    conflicts = option_conflicts(config)
    if conflicts:
        raise ProfileError("onnx_option_conflict", "Options incompatible with the ONNX encoder: " + "; ".join(conflicts))
    missing = [name for name in MODULES if not available(name)]
    if missing:
        raise ProfileError(
            "semantic_dependency_missing", "The ONNX encoder needs packages that are not installed ("
            + ", ".join(missing) + "). Install memory-os-ai[onnx], or choose another encoder or profile explicitly; "
            "there is no automatic fallback")
    wrong = version_conflicts(runtime_versions())
    if wrong:
        raise ProfileError("onnx_runtime_version", "The ONNX encoder refuses the installed packages: " + "; ".join(wrong)
                           + ". Install memory-os-ai[onnx]")


def runtime_versions() -> dict:
    found = {}
    for name in _RUNTIME:
        try:
            found[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            found[name] = None
    return found


def version_conflicts(found: dict) -> list[str]:
    """Another version (pre-releases and local builds included), or an unknown one: a build under another distribution
    name (``onnxruntime-gpu``) has no version here, so a later change of it could not be seen."""
    conflicts = []
    for name, wanted in VERSIONS.items():
        try:
            version = Version(found[name] or "")
            fits = version.local is None and SpecifierSet(wanted).contains(version, prereleases=False)
        except InvalidVersion:
            fits = False
        if not fits:
            conflicts.append(f"{name} {found[name] or 'of unknown version'}, expected {wanted}{WHY.get(name, '')}")
    return conflicts


def option_conflicts(config) -> list[str]:
    """Options of the semantic profile that this encoder cannot honour; refused, never ignored."""
    conflicts = []
    if config.device not in ("auto", "cpu"):
        conflicts.append("device must be 'auto' or 'cpu'")
    if config.embed_dtype != "native":
        conflicts.append("embed_dtype must be 'native' (the weights are quint8)")
    length = config.embed_max_seq_length
    if type(length) is not int or not 3 <= length <= 32768:
        conflicts.append("embed_max_seq_length must be an integer in [3, 32768]")
    return conflicts


def default_threads() -> int:
    return max(1, min(MAX_THREADS, os.cpu_count() or 1))


def _refuse(message: str):
    raise ModelPathRefused(f"ONNX encoder: {message}")


def _json(files: dict[str, bytes], name: str, kind):
    try:
        value = json.loads(files[name].decode("utf-8"))
    except (KeyError, ValueError):
        _refuse(f"{name} missing or unreadable")
    if not isinstance(value, kind):
        _refuse(f"{name} malformed")
    return value


def _checked_dim(files: dict[str, bytes], max_seq_length: int) -> int:
    """The dimension of the vectors, once the files ask for exactly what this module does."""
    kinds = [str(entry.get("type", "")).rsplit(".", 1)[-1] if isinstance(entry, dict) else ""
             for entry in _json(files, "modules.json", list)]
    if kinds != ["Transformer", "Pooling", "Normalize"]:
        _refuse("modules.json is not Transformer, Pooling, Normalize")
    pooling = _json(files, "1_Pooling/config.json", dict)
    if [key for key, value in pooling.items() if key.startswith(_POOLING) and value] != [_POOLING + "cls_token"]:
        _refuse("the pooling of the model is not CLS only")
    text = _json(files, "sentence_bert_config.json", dict)
    if text.get("do_lower_case") is not False or not max_seq_length <= text.get("max_seq_length", 0):
        _refuse("sentence_bert_config.json: lower case, or a shorter maximum length")
    if any(_json(files, "config_sentence_transformers.json", dict).get("prompts", {}).values()):
        _refuse("the model declares prompts, which the PyTorch encoder would add")
    tokenizer = _json(files, "tokenizer_config.json", dict)
    if (tokenizer.get("truncation_side"), tokenizer.get("truncation_strategy")) != ("right", "longest_first"):
        _refuse("tokenizer_config.json: unexpected truncation")
    dim = _json(files, "config.json", dict).get("hidden_size")
    if type(dim) is not int or dim <= 0 or pooling.get("word_embedding_dimension") != dim:
        _refuse("inconsistent dimension in the model files")
    return dim


def _onnxruntime():
    """onnxruntime, imported here and nowhere else, with its telemetry off on every system (see the module doc)."""
    global _ORT, _ORT_FAILURE
    if _ORT_FAILURE is not None:
        _refuse(_ORT_FAILURE)
    if _ORT is None:
        if any(name.split(".")[0] == "onnxruntime" for name in sys.modules):
            _refuse("onnxruntime was already imported in this process, possibly with its telemetry on")
        os.environ[NO_TELEMETRY] = "1"          # overwritten, never a default: it is read when the library initialises
        try:
            import onnxruntime
        except Exception as exc:
            _ORT_FAILURE = f"onnxruntime could not be imported ({type(exc).__name__})"
            raise ModelPathRefused(f"ONNX encoder: {_ORT_FAILURE}") from exc
        onnxruntime.disable_telemetry_events()  # the older Windows channel does not read that variable
        if onnxruntime.__version__ != runtime_versions()["onnxruntime"]:
            _ORT_FAILURE = "the version of onnxruntime that was loaded is not the installed one"
            _refuse(_ORT_FAILURE)
        _ORT = onnxruntime
    return _ORT


class _Loaded:
    """A verified model: one tokenizer and one session, built from the bytes that were verified."""

    def __init__(self, files: dict[str, bytes], record: dict, max_seq_length: int, threads: int) -> None:
        wrong = version_conflicts(runtime_versions())
        if wrong:
            _refuse("; ".join(wrong))
        from tokenizers import Tokenizer

        self.dim = _checked_dim(files, max_seq_length)
        self.revision = record["revision"]
        self.model_file = record["encoder"]["file"]
        self.parameter_dtype = record["encoder"]["parameter_dtype"]
        digests = {item["path"]: item["sha256"] for item in record["files"]}
        self.model_sha256, self.tokenizer_sha256 = digests[self.model_file], digests["tokenizer.json"]
        self.tokenizer = Tokenizer.from_buffer(files["tokenizer.json"])
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(max_seq_length, stride=0, strategy="longest_first", direction="right")
        ort = _onnxruntime()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.enable_mem_pattern = False                    # the length changes at every call
        options.log_severity_level = 3
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")    # an idle server stays idle
        self.session = ort.InferenceSession(files[self.model_file], options, providers=[PROVIDER])
        if self.session.get_providers() != [PROVIDER]:
            _refuse(f"another execution provider than {PROVIDER} was selected")
        if ({item.name for item in self.session.get_inputs()} != {"input_ids", "attention_mask"}
                or OUTPUT not in {item.name for item in self.session.get_outputs()}):
            _refuse("unexpected inputs or outputs of the graph")
        self.witness_sha256 = hashlib.sha256(b"".join(                 # every token, then the vector as it is served
            hidden.astype("<f4").tobytes() + self.normalised(hidden[0]).astype("<f4").tobytes()
            for hidden in map(self.hidden, WITNESSES))).hexdigest()

    def token_ids(self, text: str) -> list[int]:
        return self.tokenizer.encode(str(text).strip()).ids

    def hidden(self, text: str) -> np.ndarray:
        """One vector per token of one text, alone in its inference."""
        ids = np.asarray([self.token_ids(text)], dtype=np.int64)
        hidden = self.session.run([OUTPUT], {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0]
        if hidden.shape != (*ids.shape, self.dim):
            _refuse("unexpected shape of the encoder output")
        return hidden[0]

    def encode_one(self, text: str) -> np.ndarray:
        return self.normalised(self.hidden(text)[0])

    @staticmethod
    def normalised(first: np.ndarray) -> np.ndarray:
        vector = np.asarray(first, dtype=np.float32)
        if not np.isfinite(vector).all():
            raise ValueError("ONNX encoder: non-finite vector")
        return vector / max(float(np.linalg.norm(vector)), 1e-12)


class OnnxEmbedder:
    """The interface of ``embed.Embedder`` (``dim``, ``encode``, ``encoding_profile``, ``_model``)."""

    def __init__(self, model_name: str = MODEL_NAME, device: str = "auto", max_seq_length: int = 512,
                 batch_size: int = 32, dtype: str = "native", *, threads: int | None = None) -> None:
        if not selected(model_name) or device not in ("auto", "cpu") or dtype != "native":
            _refuse("only the pinned quint8 model, on the CPU")
        self.model_name, self.device, self.dtype = model_name, "cpu", dtype
        self.max_seq_length, self.batch_size = max_seq_length, batch_size
        self.threads = default_threads() if threads is None else threads
        self._model: _Loaded | None = None

    def _ensure_model(self) -> _Loaded:
        if self._model is None:
            from .ops import provision_onnx

            snapshot = provision_onnx.located()
            key = (str(snapshot), self.max_seq_length, self.threads)
            loaded = _SESSIONS.get(key)
            if loaded is None:
                record = provision_onnx.catalog()
                loaded = _Loaded(provision_onnx.verified_files(snapshot, record), record, self.max_seq_length,
                                 self.threads)
                _SESSIONS[key] = loaded
            self._model = loaded
        return self._model

    @property
    def dim(self) -> int:
        return self._ensure_model().dim

    def encode(self, texts: list[str]) -> np.ndarray:
        model = self._ensure_model()
        if not texts:
            return np.zeros((0, model.dim), dtype=np.float32)
        return np.stack([model.encode_one(text) for text in texts]).astype(np.float32, copy=False)

    def encoding_profile(self) -> dict:
        """What the vectors depend on; every field enters the identity of the vectors."""
        model, runtime = self._ensure_model(), runtime_versions()
        return {"backend": BACKEND, "model_revision": model.revision,
                "model_file": model.model_file, "model_sha256": model.model_sha256,
                "tokenizer_sha256": model.tokenizer_sha256, "parameter_dtypes": [model.parameter_dtype],
                "parameter_devices": ["cpu"], "execution_provider": PROVIDER, "platform": host_platform(),
                "runtime": runtime, "texts_per_inference": 1, "witness_sha256": model.witness_sha256,
                "encoder_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "normalized": True, "output_dtype": "float32"}


def host_platform() -> str:
    """System and architecture of THIS process (under Rosetta, x86_64): quantized kernels differ between them."""
    return f"{sys.platform}-{platform.machine().lower()}"


def is_onnx_profile(profile) -> bool:
    return isinstance(profile, dict) and profile.get("backend") == BACKEND


def reused_across_sessions(profile) -> bool:
    """May vectors stored under ``profile`` by another process be served without being encoded again? Not ONNX ones, as
    long as the equivalence of two executions cannot be established (equal identities and witnesses do not establish it)."""
    return not is_onnx_profile(profile)


def runtime_catalog(model_name, profile: str) -> str:
    """The qualified package lock an installation can be compared with. The ONNX packages have none (experimental):
    only the core shared with the lexical profile is attested."""
    return "lexical" if profile == "semantic" and selected(model_name) else profile
