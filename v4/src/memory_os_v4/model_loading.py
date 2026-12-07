"""Semantic model loading by verified ABSOLUTE path only (4.3.1, D4 option A; GHSA-jhr6-gm9c-rqjv).

sentence-transformers 5.2.3 loads ``SentenceTransformer(<relative id>)`` from a sub-directory of the CURRENT
directory when one exists under that name, and may then run the code of a class declared in its ``modules.json``
despite ``trust_remote_code=False``. The library is not upgraded (the qualified embeddings stay identical): instead
the engine never hands it a relative name. ``resolve_model_path`` turns the configured name into an absolute path,
or refuses BEFORE any model import or load, never falling back to another location:

(i)   the catalogue model (``resources/provision_v1.json``, Granite): only its pinned snapshot in the hub cache that
      provision uses, ``refs/main`` equal to the pinned revision (``provision.checked_ref``), every catalogue file
      with its size and sha256 (``provision.matches``), every link of the snapshot resolving INSIDE the model's own
      cache folder, no linked directory;
(ii)  another ``org/name`` id: its snapshot in the same hub cache, through ``refs/main`` (a 40-hex revision), links
      contained as in (i), no hash (the catalogue has none), and every ``modules.json`` class under
      ``sentence_transformers.`` (a local path would otherwise lift the library's guard on other classes);
(iii) an explicit absolute path: used as is. That is the operator's choice: nothing is verified, so never point
      ``MEMORY_V4_EMBED_MODEL`` / ``MEMORY_V4_RERANK_MODEL`` at a folder you do not trust;
(iv)  anything else, any name that exists as a path relative to the current directory, or a relative hub cache
      setting: refused.

``"hash"`` never reaches this module (``memory._make_embedder``). Everything stays offline: no download, and
``trust_remote_code`` is never passed.

``embed.py`` is byte-frozen (its sha256 is the ``encoder_source_sha256`` of every encoding profile and enters the
corpus-vector cache key), so the loader lives here, in a subclass that replaces only the load step:
``model_name`` and ``encoding_profile()`` are unchanged. Limit: ``encoder_source_sha256`` attests the encoding code
(``embed.py``), not this loading module. The files are verified, then opened by the library: a concurrent writer of
the cache between the two is outside this guard (the cache belongs to the operator's account).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

from .embed import Embedder
from .rerank import CrossEncoderReranker

_HUB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_REVISION = re.compile(r"[0-9a-f]{40}")


class ModelPathRefused(RuntimeError):
    """The configured model cannot be loaded from a verified absolute path; nothing was loaded."""


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _contained_snapshot(model: Path, revision: str, model_id: str) -> Path:
    """The real snapshot folder; every entry of it is a regular file or a link resolving inside the model folder."""
    from . import _winfs

    snapshot = model / "snapshots" / revision
    for part in (model, model / "snapshots", snapshot):
        if _winfs.is_link(part) or not part.is_dir():
            raise ModelPathRefused(f"Model {model_id}: snapshot {revision} missing from the Hugging Face cache, or "
                                   "a linked folder; provision it (offline: nothing is downloaded)")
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


def _verified_catalogue_snapshot(record: dict) -> Path:
    from .ops import provision

    model_id, revision = record["model_id"], record["revision"]
    model = provision.model_dir(_hub_cache(), model_id)
    try:
        pinned = provision.checked_ref(model / "refs/main", revision)
    except provision.ProvisionError as exc:
        raise ModelPathRefused(f"Model {model_id}: {exc}") from None
    if not pinned:
        raise ModelPathRefused(f"Model {model_id}: refs/main missing from the Hugging Face cache; provision it")
    snapshot = _contained_snapshot(model, revision, model_id)
    for item in record["files"]:
        if not provision.matches(snapshot / item["path"], item):
            raise ModelPathRefused(f"Model {model_id}: {item['path']} missing or differs from the pinned manifest "
                                   "(size/sha256); preserve the cache and investigate")
    return snapshot


def _cached_hub_snapshot(model_id: str) -> Path:
    from . import _winfs
    from .ops import provision

    model = provision.model_dir(_hub_cache(), model_id)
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
    modules = snapshot / "modules.json"
    if modules.exists():
        try:
            declared = [entry["type"] for entry in json.loads(modules.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError, KeyError):
            raise ModelPathRefused(f"Model {model_id}: unreadable modules.json") from None
        if not all(isinstance(kind, str) and kind.startswith("sentence_transformers.") for kind in declared):
            raise ModelPathRefused(f"Model {model_id}: modules.json declares a class outside sentence_transformers; "
                                   "custom code is never loaded")
    return snapshot


def resolve_model_path(name: str) -> str:
    """The absolute path to hand to sentence-transformers for ``name``, or ``ModelPathRefused`` (see module doc)."""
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
    return str(_cached_hub_snapshot(name))  # (ii)


_VERIFIED_MODELS: dict[tuple[str, str, int, str], object] = {}


class VerifiedEmbedder(Embedder):
    """``Embedder`` loading only from ``resolve_model_path``; ``model_name`` stays the configured id.

    The load itself is ``Embedder._ensure_model`` of a helper bound to the absolute path (offline defaults, threads,
    dtype, max_seq_length, warm-up: same code, same bytes of ``embed.py``). Only verified loads are memoised here.
    """

    def _ensure_model(self):
        if self._model is None:
            key = (self.model_name, self.device, self.max_seq_length, self.dtype)
            model = _VERIFIED_MODELS.get(key)
            if model is None:
                path = resolve_model_path(self.model_name)  # refuses before any import of the ML stack
                model = Embedder(path, self.device, self.max_seq_length, self.batch_size, self.dtype)._ensure_model()
                _VERIFIED_MODELS[key] = model
            self._model = model
            self._dim = int(model.get_sentence_embedding_dimension())
        return self._model


class VerifiedCrossEncoderReranker(CrossEncoderReranker):
    """``CrossEncoderReranker`` loading only from ``resolve_model_path``; a refusal disables reranking (logged)."""

    def _load(self, device: str):
        return CrossEncoderReranker(resolve_model_path(self.model_name), self.device)._load(device)
