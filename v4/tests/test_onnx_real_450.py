"""4.5.0: the real ONNX encoder (onnxruntime and the pinned files). Opt-in: ``slow`` and ``MEMORY_V4_TEST_ONNX_CACHE``.

That variable names a model cache provisioned with ``memory-os-admin provision --resources granite-onnx``. Nothing is
downloaded; without onnxruntime or that folder, every test is skipped.

Run them with the network closed and a disposable HOME. onnxruntime is never imported by this file, only by the encoder:
its telemetry must already be off at that moment.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from memory_os_v4 import onnx_embed

CACHE = os.environ.get("MEMORY_V4_TEST_ONNX_CACHE")
pytestmark = [pytest.mark.slow, pytest.mark.skipif(not CACHE, reason="MEMORY_V4_TEST_ONNX_CACHE not set")]

TEXTS = ["Où est la clé de sauvegarde ?", "Where is the backup key?", "def f(x):\n    return x + 1", "🎉 prêt", "",
         "mot " * 3000]
CHILD = """
import json, socket, sys
def no(*a, **k): raise SystemExit('network attempt')
socket.socket.connect = no; socket.getaddrinfo = no
import numpy as np
from memory_os_v4.config import Config
from memory_os_v4.memory import MemoryV4
from memory_os_v4 import onnx_embed
with MemoryV4(config=Config(data_dir=sys.argv[1], store_backend='sqlite_s1', embed_model=onnx_embed.MODEL_NAME)) as engine:
    engine.add_facts([{'text': t} for t in ('The backup key is in the safe', 'Le port du serveur est 18411',
                                            'Noémie préfère le thé vert')], event_time=100)
    found = [engine.search(q, top_k=1)[0].item.text for q in ('where is the key for the backups?', 'quelle boisson aime Noémie')]
heavy = sorted({name.split('.')[0] for name in sys.modules} & {'torch', 'transformers', 'sentence_transformers', 'huggingface_hub'})
print(json.dumps({'found': found, 'heavy': heavy, 'faiss': 'faiss' in sys.modules}))
"""


@pytest.fixture
def encoder(monkeypatch):
    for package in ("onnxruntime", "tokenizers", "faiss"):      # here, not at import: the file stays collectable without ML
        if importlib.util.find_spec(package) is None:            # never importorskip: that would import it unprotected
            pytest.skip(f"{package} not installed")
    monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", CACHE)
    return onnx_embed.OnnxEmbedder()


def test_tokens_are_bounded_and_framed(encoder):
    model = encoder._ensure_model()
    ids = [model.token_ids(text) for text in TEXTS]
    assert all(row[0] == 179934 and row[-1] == 179938 for row in ids)
    assert len(ids[4]) == 2 and len(ids[5]) == 512


def test_a_vector_depends_neither_on_its_neighbours_nor_on_the_threads(encoder):
    vectors = encoder.encode(TEXTS)
    assert vectors.shape == (len(TEXTS), 384) and np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-6)
    assert np.concatenate([encoder.encode([text]) for text in reversed(TEXTS)])[::-1].tobytes() == vectors.tobytes()
    assert onnx_embed.OnnxEmbedder(threads=1).encode(TEXTS).tobytes() == vectors.tobytes()


def test_a_real_store_offline_with_faiss_and_without_pytorch(encoder, tmp_path):
    done = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "store")], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(Path(onnx_embed.__file__).parents[1])}, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout.splitlines()[-1])
    assert report == {"found": ["The backup key is in the safe", "Noémie préfère le thé vert"], "heavy": [], "faiss": True}


def test_a_weight_changed_by_one_unit_in_the_last_place_is_seen(encoder):
    """Another rounding, imitated in the real network: whenever a vector changes, the witnesses change too."""
    from memory_os_v4.ops import provision_onnx

    record = provision_onnx.catalog()
    files = provision_onnx.verified_files(provision_onnx.located(), record)
    name, weights = record["encoder"]["file"], files[record["encoder"]["file"]]
    # TensorProto of the first normalisation: its name, then raw_data (field 9) of 384 float32, 1,536 bytes.
    at = weights.index(b"embeddings.norm.weight\x4a\x80\x0c") + len(b"embeddings.norm.weight\x4a\x80\x0c")
    texts = [*TEXTS, *(f"note {i} : la décision {i * 37} remplace la {i * 11}, voir le fichier {i}.md" for i in range(60))]
    reference, seen = encoder._ensure_model(), 0
    vectors = encoder.encode(texts)
    for coordinate in (0, 50, 100, 150, 200, 250, 300, 383):
        changed, spot = bytearray(weights), at + 4 * coordinate
        value = np.frombuffer(weights[spot:spot + 4], dtype="<f4")
        changed[spot:spot + 4] = np.nextafter(value, np.float32(np.inf)).astype("<f4").tobytes()
        other = onnx_embed._Loaded({**files, name: bytes(changed)}, record, 512, encoder.threads)
        if np.stack([other.encode_one(text) for text in texts]).tobytes() != vectors.tobytes():
            seen += 1
            assert other.witness_sha256 != reference.witness_sha256, coordinate
    assert seen                                                        # otherwise nothing was tried


TELEMETRY_CHILD = """
import os, sys
def guard(event, args):                       # the library is not loaded at all if the encoder forgot to protect it
    if event == 'import' and args[0] == 'onnxruntime' and os.environ.get('ORT_DISABLE_TELEMETRY') != '1':
        os.write(1, b'UNPROTECTED'); os._exit(3)
sys.addaudithook(guard)
from memory_os_v4 import onnx_embed
os.environ['ORT_DISABLE_TELEMETRY'] = '0'     # what a user could have set
onnx_embed.OnnxEmbedder().encode(['one text', 'deux textes'])
print('ENCODED', flush=True)
"""


def test_the_library_writes_nothing_below_the_home(encoder, tmp_path):
    """With its telemetry on, the import alone creates ``.onnxruntime/deviceid`` and a database of pending events."""
    home = tmp_path / "home"
    home.mkdir()
    done = subprocess.run([sys.executable, "-B", "-c", TELEMETRY_CHILD], capture_output=True, text=True, timeout=300, env={
        **os.environ, "HOME": str(home), "TMPDIR": str(home), "ORT_DISABLE_TELEMETRY": "1",
        "PYTHONPATH": str(Path(onnx_embed.__file__).parents[1])})
    assert done.returncode == 0 and done.stdout.split() == ["ENCODED"], done.stdout + done.stderr[-2000:]
    assert list(home.rglob("*")) == []
