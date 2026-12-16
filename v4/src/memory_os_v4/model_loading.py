"""Semantic model loading by verified ABSOLUTE path only (4.3.1, D4 option A; GHSA-jhr6-gm9c-rqjv).

sentence-transformers 5.2.3 loads ``SentenceTransformer(<relative id>)`` from a sub-directory of the CURRENT
directory when one exists under that name, and may then run the code of a class declared in its ``modules.json``
despite ``trust_remote_code=False``. The library is not upgraded (the qualified embeddings stay identical): instead
the engine never hands it a relative name. ``resolve_model_path`` turns the configured name into an absolute path,
or refuses BEFORE any import of the ML stack (torch, transformers, sentence-transformers) and any load, never
falling back to another location:

(i)   the catalogue model (``resources/provision_v1.json``, Granite), under its EXACT catalogue spelling only: its
      pinned snapshot in the model cache that provision uses (``provision.model_cache_setting``: owned by Memory OS AI
      by default; ``HF_HUB_CACHE`` and the Hugging Face default are read by the installations up to 4.4.1, same checks:
      ``_catalogue_cache``), ``refs/main`` equal to the pinned revision
      (``provision.checked_ref``), every catalogue file with its size and sha256 (``provision.matches``), every link
      of the snapshot resolving INSIDE the model's own cache folder, no linked directory. Any other spelling of the
      catalogue id (case, Unicode normalisation) is refused, and so is any other id whose cache folder is the
      catalogue model's folder (same file, e.g. on a case-insensitive volume);
(ii)  another ``org/name`` id: its snapshot in the Hugging Face cache (``provision.hub_cache_setting``), through ``refs/main`` (a 40-hex revision), links
      contained as in (i), no hash (the catalogue has none). Its ``modules.json`` may only name LEAF module classes
      of an explicit allow-list (``LEAF_MODULES``: never ``SentenceTransformer``, ``CrossEncoder``, ``Router`` or
      any other loader of nested models), each with a relative ``path`` inside the snapshot, and a ``Dense``
      activation only from ``torch.nn``; a local path would otherwise lift the library's guard on other classes.
      Every ``Transformer`` module (the root one when there is no ``modules.json``) must provide safetensors
      weights, and its ``sentence_*_config.json`` may only carry allow-listed keys and loading arguments
      (never ``weights_only``, ``use_safetensors``, ``trust_remote_code``, ``tokenizer_name_or_path``...);
      malformed JSON or JSON types are refused (``ModelPathRefused``, never a ``TypeError``);
(iii) an explicit absolute path: used as is. That is the operator's choice: nothing is verified, so never point
      ``MEMORY_V4_EMBED_MODEL`` / ``MEMORY_V4_RERANK_MODEL`` at a folder you do not trust;
(iv)  anything else, any name that exists as a path relative to the current directory, or a relative hub cache
      setting: refused.

``"hash"`` never reaches this module (``memory._make_embedder``). Everything stays offline: no download, and
``trust_remote_code`` is never passed.

``embed.py`` is byte-frozen (its sha256 is the ``encoder_source_sha256`` of every encoding profile and enters the
corpus-vector cache key), and ``rerank.py`` is kept as is, so the loader lives here, in subclasses that validate
the name BEFORE the inherited device resolution (``device="auto"`` imports torch) and replace only the load step:
``model_name`` and ``encoding_profile()`` are unchanged. Limit: ``encoder_source_sha256`` attests the encoding code
(``embed.py``), not this loading module. The files are verified, then opened by the library: a concurrent writer of
the cache between the two is outside this guard (the cache belongs to the operator's account).
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import unicodedata

from .embed import Embedder
from .logsafe import exception_types
from .rerank import CrossEncoderReranker

logger = logging.getLogger("memory_os_v4")

_HUB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_REVISION = re.compile(r"[0-9a-f]{40}")
# Leaf modules only: none of them loads a nested model or a class named by the model files (Dense: see below).
LEAF_MODULES = frozenset("sentence_transformers.models." + name for name in (
    "Transformer", "Pooling", "Normalize", "Dense", "Dropout", "LayerNorm", "WeightedLayerPooling"))
_DENSE = "sentence_transformers.models.Dense"
_TRANSFORMER = "sentence_transformers.models.Transformer"
# Codex r2: what a Transformer module hands to AutoModel / AutoConfig / AutoTokenizer comes from these files (the
# library takes the first NON-EMPTY one, skipping empty ones: Codex r3, so EVERY present file is checked). ALLOW-list
# of keys and values; anything else (weights_only, use_safetensors, gguf_file,
# trust_remote_code, code_revision, tokenizer_name_or_path, dtype "auto", custom loaders...) is refused.
_TRANSFORMER_CONFIGS = ("sentence_bert_config.json", "sentence_roberta_config.json", "sentence_distilbert_config.json",
                        "sentence_camembert_config.json", "sentence_albert_config.json",
                        "sentence_xlm-roberta_config.json", "sentence_xlnet_config.json")
_DTYPES = frozenset({"float32", "float16", "bfloat16"})


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


_TRANSFORMER_ARGS = {
    "model_args": {"torch_dtype": lambda v: v in _DTYPES, "dtype": lambda v: v in _DTYPES},
    "tokenizer_args": {"model_max_length": _is_int, "do_lower_case": lambda v: isinstance(v, bool)},
    "config_args": {},
}
_TRANSFORMER_TOP = {"max_seq_length": lambda v: v is None or _is_int(v), "do_lower_case": lambda v: isinstance(v, bool)}
_SAFETENSORS = ("model.safetensors", "model.safetensors.index.json")


class ModelPathRefused(RuntimeError):
    """The configured model cannot be loaded from a verified absolute path; nothing was loaded."""


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _folded(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def _contained_snapshot(model: Path, revision: str, model_id: str) -> Path:
    """The real snapshot folder; every entry of it is a regular file or a link resolving inside the model folder."""
    from . import _winfs

    snapshot = model / "snapshots" / revision
    for part in (model, model / "snapshots", snapshot):
        if _winfs.is_link(part) or not part.is_dir():
            raise ModelPathRefused(f"Model {model_id}: snapshot {revision} missing from the model cache, or a "
                                   "linked folder; provision it (memory-os-admin doctor shows the exact command; "
                                   "offline: nothing is downloaded)")
    root = model.resolve(strict=True)
    real = root / "snapshots" / revision
    for folder, dirs, files in os.walk(real, followlinks=False):
        for name in dirs + files:
            entry = Path(folder) / name
            relative = entry.relative_to(real).as_posix()
            if _winfs.is_link(entry):
                if name in dirs:
                    raise ModelPathRefused(f"Model {model_id}: linked folder in the snapshot: {relative}")
                try:
                    target = entry.resolve(strict=True)
                except (OSError, RuntimeError):
                    raise ModelPathRefused(f"Model {model_id}: broken link in the snapshot: {relative}") from None
                if not _inside(target, root) or not target.is_file():
                    raise ModelPathRefused(f"Model {model_id}: link leaving the model cache folder: {relative}")
            elif name in files and not entry.is_file():
                raise ModelPathRefused(f"Model {model_id}: not a regular file in the snapshot: {relative}")
    return real


def _hub_cache() -> Path:
    from .ops import provision

    setting = provision.hub_cache_setting()
    if not setting.is_absolute():
        raise ModelPathRefused("HF_HUB_CACHE / HF_HOME must be absolute: no model is resolved against the current "
                               "directory")
    return setting


def _catalogue_cache(record: dict) -> Path:
    """The cache to load the catalogue model from; the caller verifies it entirely. Read only.

    A chosen cache (``MEMORY_V4_MODEL_CACHE``) is the only one ever used. Else the owned one; while it is not in place,
    the Hugging Face cache of the installations up to 4.4.1; and when it is in place but damaged, the cache that the
    service itself declares in ``HF_HUB_CACHE``, if that one is intact. With a warning: others may empty it."""
    from .ops import provision

    try:
        cache, source = provision.model_cache_setting()
        if source != "private":
            return cache
        declared = provision.declared_hub()
        if declared is not None and provision.same_path(declared, cache):
            declared = None
        if not provision.in_place(cache, record):
            other = provision.legacy_cache(record) or declared
        elif (declared is not None and provision.cache_state(cache, record) != "ready"
                and provision.cache_state(declared, record) == "ready"):
            other = declared
        else:
            other = None
    except provision.ProvisionError as exc:
        raise ModelPathRefused(str(exc)) from None
    if other is not None:
        logger.warning("Model %s is loaded from a Hugging Face cache that other projects may empty or change at any "
                       "time; give Memory OS AI its own copy: %s", record["model_id"], provision.PROVISION_COMMAND)
    return other or cache


def _verified_catalogue_snapshot(record: dict) -> Path:
    from .ops import provision

    model_id, revision = record["model_id"], record["revision"]
    model = provision.model_dir(_catalogue_cache(record), model_id)
    try:
        pinned = provision.checked_ref(model / "refs/main", revision)
    except provision.ProvisionError as exc:
        raise ModelPathRefused(f"Model {model_id}: {exc}") from None
    if not pinned:
        raise ModelPathRefused(f"Model {model_id}: refs/main missing from the model cache; provision it (memory-os-admin "
                               "doctor shows the exact command)")
    snapshot = _contained_snapshot(model, revision, model_id)
    for item in record["files"]:
        try:
            intact = provision.matches(snapshot / item["path"], item)
        except OSError:                                   # unreadable: refused like any other unfit file
            intact = False
        if not intact:
            raise ModelPathRefused(f"Model {model_id}: {item['path']} missing or differs from the pinned manifest "
                                   "(size/sha256); preserve the cache and investigate")
    return snapshot


def _same_folder(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists() and os.path.samefile(a, b):
            return True
    except OSError:
        return True  # undecidable: treated as the catalogue folder (refused)
    return os.path.realpath(a) == os.path.realpath(b) or _folded(os.path.realpath(a)) == _folded(os.path.realpath(b))


def _module_folder(snapshot: Path, raw, model_id: str) -> Path:
    if not isinstance(raw, str) or "\\" in raw or ":" in raw or "\0" in raw:
        raise ModelPathRefused(f"Model {model_id}: invalid module path in modules.json")
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or os.path.isabs(raw):
        raise ModelPathRefused(f"Model {model_id}: module path outside the snapshot in modules.json")
    folder = snapshot.joinpath(*path.parts)
    if not _inside(Path(os.path.realpath(folder)), snapshot):
        raise ModelPathRefused(f"Model {model_id}: module path outside the snapshot in modules.json")
    return folder


def _checked_transformer(folder: Path, model_id: str) -> None:
    """Weights in safetensors, and only allow-listed loading arguments (read before any import of the ML stack)."""
    if not any((folder / name).is_file() for name in _SAFETENSORS):
        raise ModelPathRefused(f"Model {model_id}: Transformer weights not provided as safetensors; pickle "
                               "checkpoints (pytorch_model.bin) are never loaded outside the catalogue")
    for name in _TRANSFORMER_CONFIGS:
        path = folder / name
        if not path.exists():
            continue
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ModelPathRefused(f"Model {model_id}: unreadable {name}") from None
        if not isinstance(config, dict):
            raise ModelPathRefused(f"Model {model_id}: {name} is not an object")
        for key, value in config.items():
            if key in _TRANSFORMER_TOP:
                if not _TRANSFORMER_TOP[key](value):
                    raise ModelPathRefused(f"Model {model_id}: {name}: invalid {key}")
            elif key in _TRANSFORMER_ARGS:
                allowed = _TRANSFORMER_ARGS[key]
                if not isinstance(value, dict):
                    raise ModelPathRefused(f"Model {model_id}: {name}: {key} is not an object")
                for arg, setting in value.items():
                    if arg not in allowed or not allowed[arg](setting):
                        raise ModelPathRefused(f"Model {model_id}: {name}: {key} setting not allowed: {arg!s:.40}")
            else:
                raise ModelPathRefused(f"Model {model_id}: {name}: key not allowed: {key!s:.40}")
        # no early return (Codex r3): an empty file is skipped by the library, which then reads the next one


def _checked_modules(snapshot: Path, model_id: str) -> None:
    """Leaf modules of the allow-list, relative paths inside the snapshot; ``Dense`` activations from torch.nn;
    ``Transformer`` weights in safetensors and allow-listed loading arguments. Every JSON type is checked."""
    modules = snapshot / "modules.json"
    if not modules.exists():
        _checked_transformer(snapshot, model_id)  # the library then builds Transformer (root) + mean Pooling itself
        return
    try:
        declared = json.loads(modules.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ModelPathRefused(f"Model {model_id}: unreadable modules.json") from None
    if not isinstance(declared, list) or not all(
            isinstance(entry, dict) and isinstance(entry.get("type"), str) and isinstance(entry.get("path"), str)
            for entry in declared):
        raise ModelPathRefused(f"Model {model_id}: malformed modules.json (a list of objects with string type and "
                               "path)")
    for kind, raw in ((entry["type"], entry["path"]) for entry in declared):
        if kind not in LEAF_MODULES:
            raise ModelPathRefused(f"Model {model_id}: modules.json declares a module outside the allowed leaf "
                                   "modules; nested models and custom code are never loaded")
        folder = _module_folder(snapshot, raw, model_id)
        if kind == _DENSE:
            try:
                activation = json.loads((folder / "config.json").read_text(encoding="utf-8")).get(
                    "activation_function", "torch.nn.modules.activation.Tanh")
            except (OSError, ValueError, AttributeError):
                raise ModelPathRefused(f"Model {model_id}: unreadable Dense configuration") from None
            if not isinstance(activation, str) or not activation.startswith("torch.nn."):
                raise ModelPathRefused(f"Model {model_id}: Dense activation outside torch.nn")
        elif kind == _TRANSFORMER:
            _checked_transformer(folder, model_id)


def _cached_hub_snapshot(model_id: str, record: dict) -> Path:
    from . import _winfs
    from .ops import provision

    cache = _hub_cache()
    model = provision.model_dir(cache, model_id)
    if _same_folder(model, provision.model_dir(cache, record["model_id"])):
        raise ModelPathRefused(f"Model {model_id} designates the cache folder of the catalogue model: only its exact "
                               "catalogue id, with all its checks, loads it")
    ref = model / "refs/main"
    try:
        if _winfs.is_link(ref) or not ref.is_file():
            raise ModelPathRefused(f"Model {model_id} is not in the Hugging Face cache (refs/main missing, or a "
                                   "link); offline: nothing is downloaded")
        revision = ref.read_bytes().decode("ascii")
    except (OSError, UnicodeDecodeError):
        raise ModelPathRefused(f"Model {model_id}: refs/main unreadable") from None
    if not _REVISION.fullmatch(revision):
        raise ModelPathRefused(f"Model {model_id}: refs/main is not a commit revision")
    snapshot = _contained_snapshot(model, revision, model_id)
    _checked_modules(snapshot, model_id)
    return snapshot


def resolve_model_path(name: str) -> str:
    """The absolute path to hand to sentence-transformers for ``name``, or ``ModelPathRefused`` (see module doc).

    Imports nothing from the ML stack.
    """
    from .ops import provision

    if not isinstance(name, str) or not name or "\0" in name:
        raise ModelPathRefused("Invalid model name")
    if os.path.isabs(name):
        return name  # (iii) explicit operator choice, used as is
    if os.path.lexists(name):
        raise ModelPathRefused(f"Model {name}: a path of that name exists relative to the current directory; it is "
                               "never loaded: start from another directory or name an absolute path")
    if not _HUB_ID.fullmatch(name) or ".." in name or "--" in name:
        raise ModelPathRefused(f"Model {name}: neither org/name nor an absolute path; relative paths are refused")
    record = provision.catalog()
    if name == record["model_id"]:
        return str(_verified_catalogue_snapshot(record))  # (i)
    if _folded(name) == _folded(record["model_id"]):
        raise ModelPathRefused(f"Model {name}: another spelling of the catalogue model; use exactly "
                               f"{record['model_id']}")
    return str(_cached_hub_snapshot(name, record))  # (ii)


_VERIFIED_MODELS: dict[tuple[str, str, int, str], object] = {}


def _loaded(name: str) -> bool:
    return any(key[0] == name for key in _VERIFIED_MODELS)


class VerifiedEmbedder(Embedder):
    """``Embedder`` loading only from ``resolve_model_path``; ``model_name`` stays the configured id.

    The name is verified in the constructor, BEFORE ``Embedder.__init__`` resolves the device (``auto`` imports
    torch); a model already loaded verified in this process is not re-hashed. The load itself is
    ``Embedder._ensure_model`` of a helper bound to the absolute path (offline defaults, threads, dtype,
    max_seq_length, warm-up: same code, same bytes of ``embed.py``). Only verified loads are memoised here.
    """

    def __init__(self, model_name: str, device: str = "auto", max_seq_length: int = 512, batch_size: int = 32,
                 dtype: str = "native") -> None:
        self._verified_path = None if _loaded(model_name) else resolve_model_path(model_name)
        super().__init__(model_name, device, max_seq_length, batch_size, dtype)

    def _ensure_model(self):
        if self._model is None:
            key = (self.model_name, self.device, self.max_seq_length, self.dtype)
            model = _VERIFIED_MODELS.get(key)
            if model is None:
                path = self._verified_path or resolve_model_path(self.model_name)
                model = Embedder(path, self.device, self.max_seq_length, self.batch_size, self.dtype)._ensure_model()
                _VERIFIED_MODELS[key] = model
            self._model = model
            self._dim = int(model.get_sentence_embedding_dimension())
        return self._model


class VerifiedCrossEncoderReranker(CrossEncoderReranker):
    """``CrossEncoderReranker`` loading only from ``resolve_model_path``; never raises.

    The name is verified in the constructor: a refusal (or any other validation error) marks the reranker failed,
    logged once as an unavailable model, before ``_ensure`` could resolve the device (``auto`` imports torch), so
    reranking is simply skipped and the search continues, as before 4.3.1.
    """

    def __init__(self, model_name: str, device: str = "auto") -> None:
        super().__init__(model_name, device)
        self._verified_path = None
        try:
            self._verified_path = resolve_model_path(model_name)
        except Exception as exc:  # noqa: BLE001 - optional reranker: any validation failure is non-fatal
            self._failed = self._warned = True
            logger.warning("cross-encoder %s unavailable (%s); continuing without rerank", model_name,
                           exception_types(exc))

    def _load(self, device: str):
        if self._verified_path is None:
            raise ModelPathRefused("Reranker model refused")
        return CrossEncoderReranker(self._verified_path, self.device)._load(device)
