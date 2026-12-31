"""4.5.0: a store opened with the ONNX encoder after the PyTorch one, and back: encoded again, never mixed.

Needs FAISS (the semantic profile always does); the two encoders are fakes, no ML model and no network.
"""
from __future__ import annotations

import hashlib
import json
import socket
import sys

import numpy as np
import pytest

pytest.importorskip("faiss")

from memory_os_v4 import capabilities, memory, onnx_embed  # noqa: E402
from memory_os_v4.config import Config, ProfileError  # noqa: E402
from memory_os_v4.embed import HashEmbedder  # noqa: E402
from memory_os_v4.memory import MemoryV4, RetrievalUnavailable  # noqa: E402
from memory_os_v4.ops import doctor, provision, qualified_runtime, sqlite_probe  # noqa: E402
from memory_os_v4.readiness import engine_readiness  # noqa: E402
from memory_os_v4.sqlite_store import SQLiteStore  # noqa: E402
import onnx_fixture_450 as fx  # noqa: E402

FACTS = ["la clé de sauvegarde est dans le coffre", "le port du serveur est 18411", "Noémie préfère le thé"]


class FakePyTorch:
    """The shape of ``VerifiedEmbedder``: same model family, other vectors, the attestation of ``embed.py``."""

    def __init__(self, model_name, device, max_seq_length, batch_size, dtype):
        self.model_name, self.device, self.dim, self._model = model_name, "cpu", fx.DIM, object()
        self.encoded = ENCODED["torch"]

    def encode(self, texts):
        self.encoded += texts
        return HashEmbedder(fx.DIM).encode(texts)

    def encoding_profile(self):
        return {"parameter_dtypes": ["torch.float32"], "parameter_devices": ["cpu"], "model_revision": "r" * 40,
                "runtime": {"torch": "2.10.0"}, "encoder_source_sha256": "0" * 64, "normalized": True,
                "output_dtype": "float32"}


ENCODED: dict[str, list] = {}


@pytest.fixture
def m(tmp_path, monkeypatch):
    cache = fx.use_machine(monkeypatch, tmp_path)
    data = fx.contents()
    fx.use_catalogue(monkeypatch, tmp_path, data)
    fx.use_runtime(monkeypatch)
    snapshot = fx.install(cache, data)
    ENCODED.update(torch=[], onnx=[])
    monkeypatch.setattr(memory, "VerifiedEmbedder", FakePyTorch)
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("network attempt"))
    monkeypatch.setitem(sys.modules, "tokenizers", sys.modules.get("tokenizers") or type(sys)("tokenizers"))
    monkeypatch.delitem(sys.modules, "tokenizers")
    for name in ("torch", "sentence_transformers", "transformers"):
        if name not in sys.modules:
            monkeypatch.setitem(sys.modules, name, type(sys)(name))          # present; the fake never uses them
    real = onnx_embed.OnnxEmbedder.encode

    def encode(self, texts):
        ENCODED["onnx"] += texts
        return real(self, texts)
    monkeypatch.setattr(onnx_embed.OnnxEmbedder, "encode", encode)

    def engine(model=onnx_embed.MODEL_NAME, backend="sqlite_s1", **options):
        return MemoryV4(config=Config(data_dir=str(tmp_path / "store"), store_backend=backend, embed_model=model,
                                      **options))
    return type("Machine", (), {"engine": staticmethod(engine), "snapshot": snapshot, "patch": monkeypatch,
                                "torch": provision.catalog()["model_id"], "data": data, "root": tmp_path})


def vectors(engine) -> dict:
    ids, matrix = engine.vector_index.export()
    return {engine.store.get(key).text: row.copy() for key, row in zip(ids, matrix)}


def expected(encode, engine) -> dict:
    return {item.text: encode([memory.index_text(item, engine.config)])[0] for item in engine.store.all(False)}


def index_texts(engine) -> list[str]:
    return sorted(memory.index_text(item, engine.config) for item in engine.store.all(False))


def fill(engine):
    engine.add_facts([{"text": text} for text in FACTS], event_time=100)


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
@pytest.mark.parametrize("first", ["torch", "onnx"])
def test_the_other_encoder_encodes_everything_again(m, backend, first):
    models = {"torch": m.torch, "onnx": onnx_embed.MODEL_NAME}
    second = "onnx" if first == "torch" else "torch"
    with m.engine(models[first], backend) as engine:
        fill(engine)
        before = vectors(engine)
    ENCODED[second].clear()
    with m.engine(models[second], backend) as engine:
        assert len(set(ENCODED[second])) == len(FACTS)
        after = vectors(engine)
        wanted = expected(HashEmbedder(fx.DIM).encode if second == "torch" else
                          lambda texts: onnx_embed.OnnxEmbedder().encode(texts), engine)
        assert set(after) == set(FACTS) and all(np.array_equal(after[text], wanted[text]) for text in FACTS)
        assert not any(np.array_equal(after[text], before[text]) for text in FACTS)
        assert onnx_embed.is_onnx_profile(engine.store.meta["embed_compute_profile"]) is (second == "onnx")
        assert {hit.item.text for hit in engine.search("clé de sauvegarde", top_k=3)} <= set(FACTS)


def test_going_back_to_pytorch_is_immediate_and_exact(m):
    with m.engine(m.torch) as engine:
        fill(engine)
        before = vectors(engine)
    with m.engine():
        pass
    ENCODED["torch"].clear()
    with m.engine(m.torch) as engine:
        after = vectors(engine)
    assert ENCODED["torch"] == []                                       # the rows of PyTorch were kept
    assert all(np.array_equal(after[text], before[text]) for text in FACTS)


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
def test_a_store_of_another_processor_is_encoded_again(m, backend):
    """Same version, same platform, other roundings: not one vector of the other machine is served."""
    with m.engine(backend=backend) as engine:
        fill(engine)
        before = vectors(engine)
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch, fx.FakeRuntime(machine="other"))
    with m.engine(backend=backend) as engine:
        after = vectors(engine)
        wanted = expected(lambda texts: onnx_embed.OnnxEmbedder().encode(texts), engine)
    assert all(np.array_equal(after[text], wanted[text]) and not np.array_equal(after[text], before[text]) for text in FACTS)
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch, fx.FakeRuntime(machine="other"))            # a restart on that machine: encoded again, same bytes
    written, write = [], SQLiteStore.write
    m.patch.setattr(SQLiteStore, "write", lambda self, label, *a: written.append(label) or write(self, label, *a))
    with m.engine(backend=backend) as engine:
        assert "embedding_cache" not in written
        assert sorted(ENCODED["onnx"]) == index_texts(engine) and all(np.array_equal(vectors(engine)[text], after[text])
                                                                 for text in FACTS)
        assert backend == "jsonl" or cache(engine) == (len(FACTS), 0)  # every row checked, kept, none written


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
@pytest.mark.parametrize("change", ["nothing", "architecture", "system", "tokenizers", "weights", "module"])
def test_rows_are_looked_up_only_for_the_very_same_identity(m, change, backend):
    """4.5.0 (Lot 6): every start encodes the store again; another identity does not even find the rows of the first."""
    with m.engine(backend=backend) as engine:
        fill(engine)
    ENCODED["onnx"].clear()
    if change == "architecture":                                        # an x86 store announced on this machine
        m.patch.setattr(onnx_embed.platform, "machine", lambda: "another-machine")
    elif change == "system":
        m.patch.setattr(onnx_embed, "host_platform", lambda: "other-arm64")
    elif change == "tokenizers":
        fx.use_runtime(m.patch, versions={"tokenizers": "0.22.3"})
    elif change == "weights":
        data = fx.contents(**{fx.WEIGHTS: {"fake": "other weights"}})
        fx.use_catalogue(m.patch, m.root, data)
        fx.use_runtime(m.patch)
        (m.snapshot / fx.WEIGHTS).write_bytes(data[fx.WEIGHTS])
    elif change == "module":
        copy = m.root / "onnx_embed.py"
        copy.write_text("# another source\n")
        m.patch.setattr(onnx_embed, "__file__", str(copy))
    with m.engine(backend=backend) as engine:
        assert len(ENCODED["onnx"]) == len(FACTS)
        assert backend == "jsonl" or cache(engine) == ((len(FACTS), 0) if change == "nothing" else (0, len(FACTS)))
        assert engine_readiness(engine) == (True, "ready")


def cache(engine) -> tuple[int, int]:
    return engine._embedding_cache.hits, engine._embedding_cache.misses


@pytest.mark.parametrize("backend", ["sqlite_s1", "jsonl"])
def test_equal_witnesses_never_vouch_for_a_stored_vector(m, backend):
    """4.5.0 (Lot 6), Codex round 1: same files, versions, platform and witnesses, but one text of the store gives another
    vector in the new process. The stored vector of that text is refused; the others are checked, byte for byte."""
    with m.engine(backend=backend) as engine:
        fill(engine)
        before, profile = vectors(engine), engine.store.meta["embed_compute_profile"]
        moved = next(memory.index_text(item, engine.config) for item in engine.store.all(False) if item.text == FACTS[1])
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch, fx.FakeRuntime(moved=(moved,)))
    with m.engine(backend=backend) as engine:
        assert engine.store.meta["embed_compute_profile"] == profile    # nothing declared tells the two processes apart
        after = vectors(engine)
        assert sorted(ENCODED["onnx"]) == index_texts(engine)
        assert backend == "jsonl" or cache(engine) == (len(FACTS) - 1, 1)
        assert not np.array_equal(after[FACTS[1]], before[FACTS[1]])
        assert np.array_equal(after[FACTS[1]], onnx_embed.OnnxEmbedder().encode([moved])[0])
        assert all(np.array_equal(after[text], before[text]) for text in FACTS if text != FACTS[1])
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch)                                             # the first process again: its vector comes back
    with m.engine(backend=backend) as engine:
        assert all(np.array_equal(vectors(engine)[text], before[text]) for text in FACTS)
        assert len(ENCODED["onnx"]) == len(FACTS) and (backend == "jsonl" or cache(engine) == (len(FACTS) - 1, 1))


def test_the_background_load_checks_the_stored_vectors_without_holding_the_lock(m):
    """4.5.0, Lots 2 and 6: the stored ONNX vectors are set aside as missing, encoded ahead, then compared."""
    import threading

    with m.engine(work_state=True) as engine:
        fill(engine)
        engine.ensure_retrieval()
        before = vectors(engine)
    free, encode = [], onnx_embed.OnnxEmbedder.encode

    def watched(self, texts):
        def probe():
            taken = engine._lock.acquire(timeout=5)
            free.append(taken)
            if taken:
                engine._lock.release()
        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        return encode(self, texts)
    m.patch.setattr(onnx_embed.OnnxEmbedder, "encode", watched)
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch)
    with m.engine(work_state=True) as engine:
        engine.load_retrieval()
        assert engine._retrieval_ready and sorted(ENCODED["onnx"]) == index_texts(engine)
        assert free and all(free) and cache(engine) == (len(FACTS), 0)
        assert all(np.array_equal(vectors(engine)[text], before[text]) for text in FACTS)


def test_within_one_process_a_checked_row_is_reused_and_a_changed_one_is_not(m):
    with m.engine() as engine:
        fill(engine)
        ENCODED["onnx"].clear()
        engine._rebuild_sql_indexes()                                    # a rebuild of this process: nothing to encode
        assert ENCODED["onnx"] == []
        key = next(iter(engine._embedding_cache.established))
        blob = np.full(fx.DIM, 0.5, dtype="<f4").tobytes()               # another process wrote that row meanwhile
        with engine.store.transaction():
            engine.store.write("embedding_cache", "UPDATE embedding_cache SET vector=?, vector_sha256=? WHERE cache_key=?",
                               (blob, hashlib.sha256(blob).hexdigest(), key))
        engine._rebuild_sql_indexes()
        assert len(ENCODED["onnx"]) == 1 and all(not np.array_equal(row, np.full(fx.DIM, 0.5)) for row in vectors(engine).values())


def test_a_read_that_corrects_a_stored_vector_writes_nothing_and_serves_its_own(m):
    """4.5.0, Lots 3 and 6 together: the first search finds a row that differs. Its own vector is served, the older row is
    neither served nor replaced by the read, nor asked again; the next mutation writes it."""
    def rows(engine):
        return dict(engine.store._connection.execute("SELECT cache_key, vector_sha256 FROM embedding_cache"))

    with m.engine() as engine:
        fill(engine)
        before = vectors(engine)
        moved = next(memory.index_text(item, engine.config) for item in engine.store.all(False) if item.text == FACTS[1])
    ENCODED["onnx"].clear()
    fx.use_runtime(m.patch, fx.FakeRuntime(moved=(moved,)))
    with m.engine(work_state=True) as engine:
        kept, changes = rows(engine), engine.store._connection.total_changes
        assert engine.execute_request("memory_search", "p", {"query": FACTS[0]}, None, lambda: engine.search(FACTS[0]))
        assert not np.array_equal(vectors(engine)[FACTS[1]], before[FACTS[1]])
        assert (rows(engine), engine.store._connection.total_changes) == (kept, changes)
        ENCODED["onnx"].clear()
        with engine._pure_read():
            engine._rebuild_sql_indexes()
        assert ENCODED["onnx"] == [] and rows(engine) == kept
        engine.add_facts([{"text": "one more fact"}])
        assert sum(rows(engine)[key] != value for key, value in kept.items()) == 1


def test_an_altered_file_never_serves_the_stored_vectors(m):
    with m.engine() as engine:
        fill(engine)
    raw = bytearray(m.data[fx.WEIGHTS])
    raw[-2] ^= 1
    (m.snapshot / fx.WEIGHTS).write_bytes(raw)
    m.patch.setattr(onnx_embed, "_SESSIONS", {})                        # a new process
    with pytest.raises(RuntimeError, match="differs from the pinned manifest"):
        m.engine()


def test_tasks_stay_available_when_the_files_are_missing(m):
    (m.snapshot / fx.WEIGHTS).unlink()
    with m.engine(work_state=True) as engine:
        with pytest.raises(RetrievalUnavailable):
            engine.search("x")
        assert engine.embedder is None and engine_readiness(engine) == (True, "ready_work_only")


def test_without_onnxruntime_the_store_is_untouched_and_nothing_else_is_tried(m):
    with m.engine() as engine:
        fill(engine)
    before = {path.name: path.read_bytes() for path in (m.root / "store").iterdir()}
    m.patch.setitem(sys.modules, "onnxruntime", None)
    ENCODED["torch"].clear()
    with pytest.raises(ProfileError, match=r"memory-os-ai\[onnx\]"):
        m.engine()
    assert {path.name: path.read_bytes() for path in (m.root / "store").iterdir()} == before and not ENCODED["torch"]


# ------------------------------------------------------------------------------------------------ what is reported
def deployed(engine) -> dict:
    caps = json.loads(json.dumps(capabilities.deployed(engine, {"commit": "c" * 40})))
    return {"version": caps["engine"]["version"], "commit": "c" * 40, "encoding_profile": caps["encoding"]["profile"],
            "capabilities": caps}


def test_capabilities_and_doctor_name_the_experimental_encoder(m):
    with m.engine() as engine:
        info = deployed(engine)
    encoding = info["capabilities"]["encoding"]
    assert (encoding["backend"], encoding["status"], encoding["profile"]["backend"]) == ("onnx", "experimental", "onnx")
    expected_core = qualified_runtime.inspect_current(profile="lexical", extras=("ops", "brief"))
    assert info["capabilities"]["runtime"] == expected_core                       # no PyTorch asked of an ONNX server
    checks = {check.area: check for check in doctor._capabilities(info)}
    assert checks["capabilities"].status == "PASS"
    assert checks["encoder-runtime"].status == "WARN" and "experimental ONNX encoder" in checks["encoder-runtime"].detail
    assert "every start encodes the whole store again (extrapolated" in checks["encoder-runtime"].detail      # Codex, Lot 6
    assert "torch" not in checks["server-runtime"].detail


def test_capabilities_of_the_pytorch_encoder_are_unchanged(m):
    with m.engine(m.torch) as engine:
        encoding = deployed(engine)["capabilities"]["encoding"]
    assert set(encoding) == {"model", "requested_device", "profile", "loaded", "profile_source"}


@pytest.mark.parametrize("state, status", [("ready", "PASS"), ("altered", "FAIL"), ("absent", "FAIL")])
def test_doctor_checks_the_files_of_the_onnx_encoder(m, state, status):
    """Through the branch of ``model-cache`` that a real ``doctor`` takes, with the environment of this shell."""
    from memory_os_v4.ops.settings import OpsSettings

    if state == "altered":
        (m.snapshot / "config.json").write_bytes(b"other")
    elif state == "absent":
        m.snapshot.parents[2].rename(m.root / "aside")
    m.patch.setenv("MEMORY_V4_EMBED_MODEL", onnx_embed.MODEL_NAME)
    check = doctor._model_cache(OpsSettings.from_env(), m.root / "home", "semantic", "environment")
    assert (check.area, check.status) == ("model-cache", status) and "ONNX" in check.detail
    assert (status == "PASS") or "--resources granite-onnx" in check.hint
    assert ("aside" in check.hint) is (state == "altered")               # a damaged file is never repaired in place
    m.patch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    assert doctor._model_cache(OpsSettings.from_env(), m.root / "home", "lexical", "environment") is None


def test_doctor_compares_this_environment_with_the_core_lock_only(m):
    from memory_os_v4.ops.settings import OpsSettings

    seen = []
    real = qualified_runtime.inspect_current
    m.patch.setattr(qualified_runtime, "inspect_current", lambda **options: seen.append(options["profile"]) or real(**options))
    m.patch.setattr(doctor, "http_get", lambda *a, **k: (-1, b""))

    def nobody(*args, **kwargs):                                         # the local server it looks for is not there
        raise ConnectionRefusedError
    m.patch.setattr(socket.socket, "connect", nobody)
    for model, profile in ((onnx_embed.MODEL_NAME, "lexical"), (m.torch, "semantic")):
        m.patch.setenv("MEMORY_V4_EMBED_MODEL", model)
        seen.clear()
        checks = {check.area: check for check in doctor.run(OpsSettings.from_env(), m.root / "home")}
        assert seen[0] == profile and ("ONNX" in checks["local-runtime"].detail) is (profile == "lexical")


def test_the_restore_probe_reopens_with_the_encoder_of_the_store(m, tmp_path):
    """The private reopen after a recovery takes the model, device and dtype from the store: the ONNX name is enough."""
    from memory_os_v4.ops.settings import OpsSettings

    with m.engine() as engine:
        fill(engine)
        meta = dict(engine.store.meta)
    seen = {}

    class Con:
        def execute(self, *args):
            return self

        def fetchone(self):
            return (0,)

        def close(self):
            pass

        def __iter__(self):
            return iter(())

    def popen(argv, env, **kwargs):
        seen.update(env)
        raise RuntimeError("stop before any process")
    m.patch.setenv("MEMORY_V4_BUILD_COMMIT", "c" * 40)
    m.patch.setenv("MEMORY_V4_EMBED_MODEL", m.torch)                             # the shell says something else
    m.patch.setattr(sqlite_probe, "authority_cut", lambda *a: None)
    m.patch.setattr(sqlite_probe, "readonly", lambda *a, **k: Con())
    m.patch.setattr(sqlite_probe, "create_token", lambda path: None)
    m.patch.setattr(sqlite_probe.subprocess, "Popen", popen)
    (tmp_path / "private").mkdir()
    with pytest.raises(RuntimeError, match="stop before"):
        sqlite_probe.probe(tmp_path / "private/store", OpsSettings.from_env(), {
            "model": meta["embed_model"], "dim": meta["dim"], "encoding_profile": meta["embed_compute_profile"],
            "reconciliation": {}})
    for name, value in seen.items():
        if name.startswith("MEMORY_V4_") and name in ("MEMORY_V4_EMBED_MODEL", "MEMORY_V4_DEVICE", "MEMORY_V4_EMBED_DTYPE",
                                                      "MEMORY_V4_EMBED_MAX_SEQ_LENGTH"):
            m.patch.setenv(name, value)
    config = Config.from_env()
    assert config.embed_model == onnx_embed.MODEL_NAME and not onnx_embed.option_conflicts(config)
