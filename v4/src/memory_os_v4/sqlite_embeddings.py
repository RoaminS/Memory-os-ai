"""Disposable, fingerprinted float32 corpus-vector cache; queries stay uncached.

4.5.0 (Lot 3, Codex r1 B6): a read writes nothing. The vectors encoded during a read (an engine whose encoder is
loaded by its first search, over an incomplete cache) wait in memory (``deferred``) and are written by the next
mutation, in its own transaction (``save_deferred``), like the access counts; a sudden stop only costs encoding them
again.
"""

from __future__ import annotations

import hashlib

import numpy as np

from .opening import each
from .sqlite_store import _json


class SQLiteEmbeddings:
    def __init__(self, store):
        self.store = store
        self.hits = self.misses = 0
        self.legacy_hits = 0
        # 4.5.0 (Lot 6): key -> SHA-256 of the vector THIS cache encoded or checked; see ``encode(reverify=True)``.
        self.established: dict[str, str] = {}
        # Snapshot before a cold task mutation updates meta.version. Adopt only
        # the store's declared release; never pick another release's vectors.
        self.legacy_release = store.meta.get("version")
        self.deferred: dict[str, np.ndarray] = {}   # 4.5.0 (Lot 3): cache key -> vector, encoded during a read
        self._saving: dict[str, np.ndarray] = {}    # written by the mutation under way, until it commits

    def _read_vectors(self, keys, dim):
        vectors = {}
        for start in each(range(0, len(keys), 500)):
            batch = keys[start : start + 500]
            rows = self.store._connection.execute(
                f"SELECT cache_key,dim,vector,vector_sha256 FROM embedding_cache WHERE cache_key IN ({','.join('?' * len(batch))})",  # noqa: S608 - only ``?`` marks are built
                batch,
            )
            for key, saved_dim, blob, checksum in each(rows):
                if (saved_dim != dim or len(blob) != dim * 4
                        or hashlib.sha256(blob).hexdigest() != checksum):
                    continue
                vec = np.frombuffer(blob, dtype="<f4")
                if np.isfinite(vec).all():
                    vectors[key] = vec
        return vectors

    def _legacy_profile(self, profile):
        # These two releases used the same cache serializer and float32 codec.
        # Lookup still hashes the CURRENT complete encoder attestation + text;
        # meta's historical compute profile never licenses adoption by itself.
        attestation = profile.get("attestation") or {}
        attested = (attestation.get("encoder_source_sha256") is not None
                    or (profile.get("model") == "hash"
                        and attestation.get("model_revision") == "hash-v1"))
        if (self.legacy_release not in {"4.0.5", "4.0.6"}
                or profile.get("cache_schema") != 2 or not attested
                or not attestation.get("model_revision")
                or "unattested_revision_nonce" in attestation):
            return None
        return {**{k: v for k, v in profile.items() if k != "cache_schema"},
                "implementation": self.legacy_release}

    def _unchecked(self, key, vector) -> bool:
        return self.established.get(key) != hashlib.sha256(vector.tobytes()).hexdigest()

    def _known(self, texts, dim, profile, reverify=False):
        """Under the SQL lock: the cache keys of ``texts``, the vectors already there, those adopted from an older key,
        and (``reverify``) the stored vectors set aside to be checked, which are not in the second."""
        prefix = _json(profile).encode() + b"\0"
        keys = [hashlib.sha256(prefix + text.encode()).hexdigest() for text in each(texts)]
        unique = list(dict.fromkeys(keys))
        vectors = self._read_vectors(unique, dim)
        stored = {key: vectors.pop(key) for key in each(list(vectors)) if reverify and self._unchecked(key, vectors[key])}
        for key in each(unique):
            vec = vectors.get(key)
            if vec is None and (vec := self._saving.get(key, self.deferred.get(key))) is not None:
                vectors[key] = vec
                stored.pop(key, None)           # encoded by this process during a read: the older row is not asked again
        adopted = {}
        legacy_profile = None if reverify else self._legacy_profile(profile)
        if legacy_profile is not None:
            legacy_prefix = _json(legacy_profile).encode() + b"\0"
            legacy_keys = {key: hashlib.sha256(legacy_prefix + text.encode()).hexdigest()
                           for key, text in each(zip(keys, texts)) if key not in vectors}
            old = self._read_vectors(list(dict.fromkeys(legacy_keys.values())), dim)
            adopted = {key: old[old_key] for key, old_key in each(legacy_keys.items()) if old_key in old}
            vectors.update(adopted)
        return keys, vectors, adopted, stored

    def missing(self, texts, dim, profile, *, reverify=False) -> list[str]:
        """4.5.0 (Lot 2): the texts :meth:`encode` would hand to its encoder now, in the same order; nothing written."""
        with self.store._sql_lock:
            keys, vectors, _, _ = self._known(texts, dim, profile, reverify)
        return list({key: text for key, text in each(zip(keys, texts)) if key not in vectors}.values())

    def encode(self, texts, encoder, dim, profile, *, reverify=False, persist=True):
        """The vectors of ``texts``, from the cache or ``encoder``. ``persist=False`` (a read): what was not in the
        cache is kept in ``deferred``, never written here. ``reverify`` (4.5.0, Lot 6, the experimental ONNX encoder): a
        stored vector that this cache did not encode or check itself is encoded again, kept when the bytes are the same
        (a hit) and replaced otherwise (a miss). Nothing written by another process is served, whatever its key says; no
        older key is adopted."""
        if not texts:
            return np.empty((0, dim), dtype=np.float32)
        with self.store._sql_lock:
            keys, vectors, adopted, stored = self._known(texts, dim, profile, reverify)
            missing = {key: text for key, text in each(zip(keys, texts)) if key not in vectors}
            # Requested hits count real cache lookups, not duplicate misses.
            self.hits += sum(key in vectors for key in each(keys))
            self.legacy_hits += sum(key in adopted for key in each(keys))
            self.misses += len(missing)
            pending = dict(adopted)
            if missing:
                encoded = np.asarray(encoder(list(missing.values())), dtype="<f4")
                if encoded.shape != (len(missing), dim) or not np.isfinite(encoded).all():
                    raise ValueError("Invalid encoded vectors; cache write refused")
                pending.update({key: vec for key, vec in each(zip(missing, encoded))})
                same = {key for key in each(stored) if pending[key].tobytes() == stored[key].tobytes()}
                for key in each(same):              # checked: the row stays as it is, nothing is written
                    vectors[key] = pending.pop(key)
                self.hits += sum(key in same for key in each(keys))
                self.misses -= len(same)
            if pending and not persist:
                self.deferred.update(pending)
                vectors.update(pending)
            elif pending:
                # If an engine transaction exists, cache inserts join it. Otherwise
                # warming derived state commits separately without a business receipt.
                # Keep all legacy rows byte-identical for rollback. Alias copies
                # and newly encoded vectors commit together, or neither does.
                with self.store.transaction():
                    for key, vec in each(pending.items()):
                        self._insert(key, dim, vec)
                        vectors[key] = vec
            if reverify:
                self.established.update((key, hashlib.sha256(vectors[key].tobytes()).hexdigest()) for key in each(set(keys)))
            return np.stack([vectors[key] for key in each(keys)]).astype(np.float32, copy=False)

    def _insert(self, key, dim, vec):
        blob = vec.tobytes()
        self.store.write(
            "embedding_cache",
            "INSERT INTO embedding_cache VALUES(?,?,?,?) "
            "ON CONFLICT(cache_key) DO UPDATE SET dim=excluded.dim,vector=excluded.vector,"
            "vector_sha256=excluded.vector_sha256",
            (key, dim, blob, hashlib.sha256(blob).hexdigest()),
        )

    def save_deferred(self):
        """In the transaction of a mutation (``MemoryV4._flush_sql_sources``): the vectors encoded during reads. They
        stay readable until that mutation commits (:meth:`committed`), and wait again if it rolls back
        (:meth:`rolled_back`)."""
        if not self.deferred:
            return
        with self.store.transaction():
            for key, vec in self.deferred.items():
                self._insert(key, len(vec), vec)
        self._saving.update(self.deferred)
        self.deferred.clear()

    def committed(self):
        self._saving.clear()

    def rolled_back(self):
        self.deferred = {**self._saving, **self.deferred}
        self._saving.clear()
