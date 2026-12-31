"""4.5.0: the experimental ONNX encoder and its files (no ML package, no network: fakes of ``onnx_fixture_450``).

The store side (no vector of one encoder is ever served to the other) is in ``test_onnx_store_450``; the real model in
``test_onnx_real_450``.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import tomllib

import numpy as np
import pytest

from memory_os_v4 import embed, memory, onnx_embed
from memory_os_v4.config import Config, ProfileError
from memory_os_v4.model_loading import ModelPathRefused
from memory_os_v4.ops import cli, provision, provision_onnx
import onnx_fixture_450 as fx

ROOT = Path(__file__).resolve().parents[2]
ML = {"torch", "transformers", "sentence-transformers"}


@pytest.fixture
def m(tmp_path, monkeypatch):
    """An empty machine: synthetic catalogue, fake packages, and any connection is a failure."""
    cache = fx.use_machine(monkeypatch, tmp_path)
    data = fx.contents()
    record = fx.use_catalogue(monkeypatch, tmp_path, data)

    def no_network(*args, **kwargs):
        pytest.fail("network attempt")
    monkeypatch.setattr(provision, "opener", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    return type("Machine", (), {"cache": cache, "data": data, "record": record, "root": tmp_path,
                                "runtime": fx.use_runtime(monkeypatch), "patch": monkeypatch})


# ------------------------------------------------------------------------------------------------ what is frozen
def test_the_set_is_pinned_separate_and_below_the_cap():
    onnx, torch = provision_onnx.catalog(), provision.catalog()
    assert (onnx["model_id"], onnx["revision"]) == (torch["model_id"], torch["revision"])
    assert onnx_embed.MODEL_NAME == onnx["model_id"] + "#onnx-quint8"
    shared = {item["path"]: item for item in torch["files"]}
    own = [item for item in onnx["files"] if item["path"] not in shared]
    assert [item["path"] for item in own] == [onnx["encoder"]["file"]] == ["onnx/model_quint8_avx2.onnx"]
    assert own[0]["bytes"] == 98_247_878 and own[0]["sha256"] == own[0]["upstream_blob"]
    assert all(item == shared[item["path"]] for item in onnx["files"] if item["path"] in shared)
    total = sum(item["bytes"] for item in onnx["files"])
    assert total == 123_585_315 < provision.CAP == 300_000_000
    assert "model.safetensors" not in {item["path"] for item in onnx["files"]}


def test_the_pytorch_encoder_and_the_locks_do_not_change():
    assert hashlib.sha256(Path(embed.__file__).read_bytes()).hexdigest() == (
        "c2c335c468d7dedf7cff0ca2ce281c83d7c12fc9c65fd2c5b93adbbfcc5d60a7")
    constraints = sorted(provision.CATALOG.parent.glob("qualified_runtime_constraints*.txt"))
    assert constraints and not any("onnxruntime" in path.read_text(encoding="utf-8") for path in constraints)


def test_the_extra_is_separate_and_without_pytorch():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {re.split("[=<>]", text)[0] for text in meta["optional-dependencies"]["onnx"]}
    assert names == {"faiss-cpu", "onnxruntime", "tokenizers"} and not names & ML
    others = [*meta["dependencies"], *(text for extra, texts in meta["optional-dependencies"].items()
                                       if extra != "onnx" for text in texts)]
    assert not any(text.startswith("onnx") for text in others)


# ------------------------------------------------------------------------------------------------ choice
@pytest.mark.parametrize("option, value", [("device", "mps"), ("device", "cuda"), ("embed_dtype", "float32"),
                                           ("embed_max_seq_length", 2), ("embed_max_seq_length", 40_000)])
def test_an_option_the_encoder_cannot_honour_is_refused_before_any_file(m, option, value):
    with pytest.raises(ProfileError) as refused:
        memory.MemoryV4(config=Config(data_dir=str(m.root / "store"), embed_model=onnx_embed.MODEL_NAME, **{option: value}))
    assert refused.value.code == "onnx_option_conflict" and not (m.root / "store").exists()


@pytest.mark.parametrize("package", ["faiss", "onnxruntime", "tokenizers"])
def test_a_missing_package_names_the_extra_and_never_falls_back(m, package):
    m.patch.setitem(sys.modules, "faiss", sys)                        # present, whatever this environment holds
    m.patch.setitem(sys.modules, package, None)
    with pytest.raises(ProfileError, match=r"memory-os-ai\[onnx\]") as refused:
        memory.MemoryV4(config=Config(data_dir=str(m.root / "store"), embed_model=onnx_embed.MODEL_NAME))
    assert refused.value.code == "semantic_dependency_missing" and package in str(refused.value)
    assert not (m.root / "store").exists()


@pytest.mark.parametrize("name", ["#onnx-int8", "#ONNX-quint8", "#onnx-quint8 ", "#", "#onnx-quint8#x"])
def test_a_malformed_name_is_refused_with_the_exact_one(m, name):
    """Whatever is installed: the message never sends to the packages of the PyTorch encoder."""
    for package in ("faiss", "torch", "sentence_transformers", "transformers"):
        m.patch.setitem(sys.modules, package, None)
    with pytest.raises(ProfileError) as refused:
        memory.MemoryV4(config=Config(data_dir=str(m.root / "store"), embed_model=m.record["model_id"] + name))
    assert refused.value.code == "onnx_model_unknown" and repr(onnx_embed.MODEL_NAME) in str(refused.value)
    assert "semantic]" not in str(refused.value) and not (m.root / "store").exists()


def test_only_a_relative_name_with_a_hash_is_an_onnx_name():
    assert onnx_embed.named(onnx_embed.MODEL_NAME) and not onnx_embed.named(provision.catalog()["model_id"])
    assert not any(onnx_embed.named(name) for name in ("hash", "", None, os.path.abspath("/models/a#b")))


@pytest.mark.parametrize("package, version", [
    ("onnxruntime", "1.16.0"), ("onnxruntime", "1.31.9"), ("onnxruntime", "1.32.1"), ("onnxruntime", "1.33.0"),
    ("onnxruntime", "1.32.0rc1"), ("onnxruntime", "1.32.0+local"), ("onnxruntime", "2.0.0"), ("onnxruntime", None),
    ("onnxruntime", "unknown"), ("tokenizers", "0.22.1"), ("tokenizers", "0.23.0rc1"), ("tokenizers", "1.0.0rc1"),
    ("tokenizers", "1.0.0"), ("tokenizers", None)])
def test_a_version_outside_the_bounds_or_unknown_is_refused_before_any_import(m, package, version):
    """``None``: the same library under another distribution name (onnxruntime-gpu), whose changes would not be seen."""
    runtime = fx.use_runtime(m.patch, versions={package: version})
    m.patch.setitem(sys.modules, "faiss", sys)
    with pytest.raises(ProfileError) as refused:
        memory.MemoryV4(config=Config(data_dir=str(m.root / "store"), embed_model=onnx_embed.MODEL_NAME))
    assert refused.value.code == "onnx_runtime_version" and f"expected {onnx_embed.VERSIONS[package]}" in str(refused.value)
    assert ("sends telemetry by default" in str(refused.value)) is (package == "onnxruntime")       # it says why
    fx.install(m.cache, m.data)
    with pytest.raises(ModelPathRefused, match=package):
        onnx_embed.OnnxEmbedder().encode(["x"])
    assert runtime.environment == "never imported" and not (m.root / "store").exists()


def test_the_bounds_are_those_of_the_extra():
    texts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]["onnx"]
    assert {name + wanted for name, wanted in onnx_embed.VERSIONS.items()} < set(texts)
    assert onnx_embed.VERSIONS["onnxruntime"] == "==1.32.0"            # another one: check its telemetry first
    assert not onnx_embed.version_conflicts({"onnxruntime": "1.32.0", "tokenizers": "0.99.1"})


def test_the_loaded_library_must_be_the_installed_one(m):
    fx.install(m.cache, m.data)
    m.runtime.__version__ = "1.33.0"
    for _ in range(2):                                                 # the same reason each time, never "already imported"
        with pytest.raises(ModelPathRefused, match="not the installed one"):
            onnx_embed.OnnxEmbedder().encode(["x"])


def test_an_import_that_fails_gives_the_same_reason_each_time(m):
    fx.install(m.cache, m.data)
    fx.use_runtime(m.patch, fx.FakeRuntime(broken=ImportError("no such symbol")))
    for _ in range(2):
        with pytest.raises(ModelPathRefused, match=r"could not be imported \(ImportError\)"):
            onnx_embed.OnnxEmbedder().encode(["x"])
        m.patch.setitem(sys.modules, "onnxruntime.capi", m.runtime)     # what a half-finished import leaves behind


@pytest.mark.parametrize("options", [{"device": "mps"}, {"dtype": "float32"}, {"model_name": "other"}])
def test_the_encoder_itself_refuses_what_it_cannot_do(options):
    with pytest.raises(ModelPathRefused):
        onnx_embed.OnnxEmbedder(**options)


# ------------------------------------------------------------------------------------------------ telemetry
@pytest.mark.parametrize("asked", [None, "0", "", "false", "1"])
def test_the_telemetry_is_off_before_the_import_whatever_the_user_asked(m, asked):
    fx.install(m.cache, m.data)
    if asked is None:
        m.patch.delenv("ORT_DISABLE_TELEMETRY")
    else:
        m.patch.setenv("ORT_DISABLE_TELEMETRY", asked)
    onnx_embed.OnnxEmbedder().encode(["x"])
    assert m.runtime.environment == "1"                               # what the library read when it was imported
    assert m.runtime.telemetry is False                                # and the older Windows channel


@pytest.mark.parametrize("name", ["onnxruntime", "onnxruntime.capi._pybind_state"])
def test_a_library_imported_by_something_else_is_refused(m, name):
    fx.install(m.cache, m.data)
    m.patch.setitem(sys.modules, name, m.runtime)
    with pytest.raises(ModelPathRefused, match="already imported"):
        onnx_embed.OnnxEmbedder().encode(["x"])
    assert not m.runtime.sessions


def test_no_other_module_imports_onnxruntime():
    importing = [path.name for path in Path(onnx_embed.__file__).parent.rglob("*.py")
                 if re.search(r"^\s*(import|from) onnxruntime", path.read_text(encoding="utf-8"), re.M)]
    assert importing == ["onnx_embed.py"]


def test_installed_packages_never_choose_the_encoder(m):
    assert Config().embed_model == provision.catalog()["model_id"]
    assert not any(onnx_embed.selected(name) for name in (Config().embed_model, "hash", "", None,
                                                          onnx_embed.MODEL_NAME.upper(), onnx_embed.MODEL_NAME + " "))


def test_the_lexical_profile_refuses_the_onnx_encoder():
    with pytest.raises(ProfileError) as refused:
        Config.lexical(embed_model=onnx_embed.MODEL_NAME).validate_retrieval_profile()
    assert refused.value.code == "profile_option_conflict"


def test_a_server_with_the_onnx_encoder_does_not_copy_the_pytorch_files(m):
    from memory_os_v4 import server

    m.patch.setenv("MEMORY_V4_EMBED_MODEL", onnx_embed.MODEL_NAME)
    m.patch.setattr(provision, "own_local_model", lambda: pytest.fail("PyTorch files copied for an ONNX server"))
    server._own_the_model()


# ------------------------------------------------------------------------------------------------ encoding
def test_vectors_are_the_normalised_first_token_one_text_per_inference(m):
    fx.install(m.cache, m.data)
    encoder = onnx_embed.OnnxEmbedder()
    texts = ["un deux trois", "un", "", "  un deux trois \n"]
    vectors = encoder.encode(texts)
    assert vectors.shape == (4, fx.DIM) == (4, encoder.dim) and vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1)
    runs = m.runtime.runs[len(onnx_embed.WITNESSES):]                                           # after the witnesses
    assert [ids.shape for ids in runs] == [(1, 5), (1, 3), (1, 2), (1, 5)]
    assert all(np.allclose(vector, fx.expected_vector(ids[0]), atol=1e-6) for vector, ids in zip(vectors, runs))
    assert vectors[0].tobytes() == vectors[3].tobytes()                                        # stripped, like embed.py
    assert encoder.encode([]).shape == (0, fx.DIM)
    alone = np.concatenate([encoder.encode([text]) for text in texts])
    assert alone.tobytes() == vectors.tobytes()


def test_truncation_keeps_the_special_tokens(m):
    fx.install(m.cache, m.data)
    ids = onnx_embed.OnnxEmbedder(max_seq_length=8)._ensure_model().token_ids("mot " * 100)
    assert len(ids) == 8 and (ids[0], ids[-1]) == (0, 1)


def test_two_lengths_or_thread_counts_never_share_a_model(m):
    fx.install(m.cache, m.data)
    long, short = onnx_embed.OnnxEmbedder(), onnx_embed.OnnxEmbedder(max_seq_length=8)
    text = "mot " * 100
    for _ in range(2):                                                 # whichever was used last
        assert len(long._ensure_model().token_ids(text)) == 102 and len(short._ensure_model().token_ids(text)) == 8
    assert long.encoding_profile()["witness_sha256"] != short.encoding_profile()["witness_sha256"]
    onnx_embed.OnnxEmbedder(threads=1).encode(["x"])
    assert [session.options.intra_op_num_threads for session in m.runtime.sessions][-1] == 1
    assert len(m.runtime.sessions) == 3


def test_the_session_is_bounded_on_the_cpu_and_built_from_verified_bytes(m):
    fx.install(m.cache, m.data)
    first, second = onnx_embed.OnnxEmbedder(), onnx_embed.OnnxEmbedder()
    assert first.dim == second.dim and len(m.runtime.sessions) == 1                             # one session per process
    session = m.runtime.sessions[0]
    assert session.asked == ["CPUExecutionProvider"] and m.runtime.telemetry is False
    assert 1 <= session.options.intra_op_num_threads <= onnx_embed.MAX_THREADS == 4
    assert session.options.inter_op_num_threads == 1
    assert session.options.entries == {"session.intra_op.allow_spinning": "0"}
    m.patch.setattr(os, "cpu_count", lambda: None)
    assert onnx_embed.default_threads() == 1


@pytest.mark.parametrize("runtime", [fx.FakeRuntime(providers=["CoreMLExecutionProvider", "CPUExecutionProvider"]),
                                     fx.FakeRuntime(outputs=("sentence_embedding",)),
                                     fx.FakeRuntime(inputs=("input_ids",)),
                                     fx.FakeRuntime(inputs=("input_ids", "attention_mask", "token_type_ids")),
                                     fx.FakeRuntime(extra_dim=1)])
def test_another_provider_or_graph_is_refused(m, runtime):
    fx.install(m.cache, m.data)
    fx.use_runtime(m.patch, runtime)
    with pytest.raises(ModelPathRefused):
        onnx_embed.OnnxEmbedder().encode(["x"])


def test_a_non_finite_vector_is_never_returned(m):
    fx.install(m.cache, m.data)
    fx.use_runtime(m.patch, fx.FakeRuntime(value=np.nan))
    with pytest.raises(ValueError, match="non-finite"):
        onnx_embed.OnnxEmbedder().encode(["x"])


@pytest.mark.parametrize("name, value", [
    ("1_Pooling/config.json", {"word_embedding_dimension": fx.DIM, "pooling_mode_mean_tokens": True}),
    ("1_Pooling/config.json", {"word_embedding_dimension": fx.DIM, "pooling_mode_cls_token": True, "pooling_mode_mean_tokens": True}),
    ("1_Pooling/config.json", {"word_embedding_dimension": fx.DIM + 1, "pooling_mode_cls_token": True}),
    ("modules.json", [{"type": "sentence_transformers.models.Transformer"}, {"type": "sentence_transformers.models.Pooling"}]),
    ("sentence_bert_config.json", {"max_seq_length": 32768, "do_lower_case": True}),
    ("sentence_bert_config.json", {"max_seq_length": 256, "do_lower_case": False}),
    ("config_sentence_transformers.json", {"prompts": {"query": "query: "}}),
    ("tokenizer_config.json", {"truncation_side": "left", "truncation_strategy": "longest_first"}),
    ("modules.json", {})])
def test_model_files_asking_for_another_preparation_are_refused(m, name, value):
    """Even pinned: a later revision of the catalogue cannot silently change the pooling."""
    data = fx.contents(**{name: value})
    fx.use_catalogue(m.patch, m.root, data)
    fx.install(m.cache, data)
    with pytest.raises(ModelPathRefused):
        onnx_embed.OnnxEmbedder().encode(["x"])
    assert not m.runtime.sessions


# ------------------------------------------------------------------------------------------------ files
@pytest.mark.parametrize("name", sorted(fx.FILES))
def test_an_altered_or_missing_file_is_refused_offline(m, name):
    snapshot = fx.install(m.cache, m.data)
    raw = bytearray(m.data[name])
    raw[0] ^= 1                                                       # same size
    (snapshot / name).write_bytes(raw)
    with pytest.raises(ModelPathRefused, match="differs from the pinned manifest"):
        onnx_embed.OnnxEmbedder().encode(["x"])
    (snapshot / name).unlink()
    with pytest.raises(ModelPathRefused, match="missing or differs"):
        onnx_embed.OnnxEmbedder().encode(["x"])
    assert not m.runtime.sessions


def test_files_not_installed_name_the_command(m):
    with pytest.raises(ModelPathRefused, match="provision --resources granite-onnx"):
        onnx_embed.OnnxEmbedder().encode(["x"])


def test_the_pytorch_files_alone_are_not_the_onnx_set(m):
    """The two sets live in two folders: neither completes the other."""
    snapshot = fx.install(m.cache, m.data)
    (m.cache / fx.FOLDER).parent.mkdir(parents=True, exist_ok=True)
    (m.cache / provision_onnx.SUBFOLDER / fx.FOLDER).rename(m.cache / fx.FOLDER)
    assert not snapshot.exists()
    with pytest.raises(ModelPathRefused, match="not installed"):
        onnx_embed.OnnxEmbedder().encode(["x"])


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege on Windows")
def test_a_link_leaving_the_folder_is_refused(m):
    snapshot = fx.install(m.cache, m.data)
    outside = m.root / "outside.onnx"
    outside.write_bytes(m.data[fx.WEIGHTS])                            # right content, wrong place
    (snapshot / fx.WEIGHTS).unlink()
    (snapshot / fx.WEIGHTS).symlink_to(outside)
    with pytest.raises(ModelPathRefused, match="link leaving"):
        onnx_embed.OnnxEmbedder().encode(["x"])


def test_another_revision_is_refused(m):
    snapshot = fx.install(m.cache, m.data)
    (snapshot.parents[1] / "refs/main").write_bytes(b"0" * 40)
    with pytest.raises(ModelPathRefused, match="pinned revision"):
        onnx_embed.OnnxEmbedder().encode(["x"])


# ------------------------------------------------------------------------------------------------ identity
def witness(machine="") -> str:
    """The digest the fake network must give, computed without the module's encoding: every token, then the vector."""
    digest = hashlib.sha256()
    for text in onnx_embed.WITNESSES:
        hidden = fx.hidden_states(fx.token_ids(text), machine)
        first = hidden[0].astype(np.float32)
        digest.update(hidden.astype("<f4").tobytes() + (first / max(float(np.linalg.norm(first)), 1e-12)).tobytes())
    return digest.hexdigest()


def test_the_witnesses_tell_two_processors_apart(m):
    """Same files, versions and platform, other roundings: what no declared field can show."""
    fx.install(m.cache, m.data)
    here = onnx_embed.OnnxEmbedder().encoding_profile()
    fx.use_runtime(m.patch)
    assert onnx_embed.OnnxEmbedder().encoding_profile() == here       # another process, same vectors: same identity
    fx.use_runtime(m.patch, fx.FakeRuntime(machine="other"))
    there = onnx_embed.OnnxEmbedder().encoding_profile()
    assert {key for key in here if here[key] != there[key]} == {"witness_sha256"}
    assert (here["witness_sha256"], there["witness_sha256"]) == (witness(), witness("other"))
    assert len(set(onnx_embed.WITNESSES)) == len(onnx_embed.WITNESSES) >= 3


def test_one_unit_in_the_last_place_of_one_other_token_is_another_identity(m):
    """The vectors of the witnesses are the same: only a token that is not returned moved, as little as a float can."""
    fx.install(m.cache, m.data)
    here = onnx_embed.OnnxEmbedder()
    vectors, profile = here.encode(list(onnx_embed.WITNESSES)), here.encoding_profile()
    fx.use_runtime(m.patch, fx.FakeRuntime(nudge=True))
    there = onnx_embed.OnnxEmbedder()
    assert there.encode(list(onnx_embed.WITNESSES)).tobytes() == vectors.tobytes()
    assert there.encoding_profile()["witness_sha256"] != profile["witness_sha256"]


def test_a_change_of_the_normalisation_alone_is_another_identity(m):
    """4.5.0 (Lot 6): the witnesses hold the vectors as they are served, after the normalisation, not only the network."""
    fx.install(m.cache, m.data)
    here = onnx_embed.OnnxEmbedder().encoding_profile()["witness_sha256"]
    real = onnx_embed._Loaded.normalised

    def other(first):
        vector = real(first)
        vector[0] = np.nextafter(vector[0], np.float32(np.inf))
        return vector
    m.patch.setattr(onnx_embed._Loaded, "normalised", staticmethod(other))
    fx.use_runtime(m.patch)
    assert onnx_embed.OnnxEmbedder().encoding_profile()["witness_sha256"] != here


def test_the_identity_names_everything_the_vectors_depend_on(m):
    fx.install(m.cache, m.data)
    profile = onnx_embed.OnnxEmbedder().encoding_profile()
    digests = {item["path"]: item["sha256"] for item in m.record["files"]}
    assert profile == {
        "backend": "onnx", "model_revision": m.record["revision"], "model_file": fx.WEIGHTS,
        "model_sha256": digests[fx.WEIGHTS], "tokenizer_sha256": digests["tokenizer.json"],
        "parameter_dtypes": ["quint8"], "parameter_devices": ["cpu"], "execution_provider": "CPUExecutionProvider",
        "platform": onnx_embed.host_platform(), "texts_per_inference": 1, "witness_sha256": witness(), "normalized": True, "output_dtype": "float32",
        "runtime": {"onnxruntime": "1.32.0", "tokenizers": "0.22.2", "numpy": np.__version__},
        "encoder_source_sha256": hashlib.sha256(Path(onnx_embed.__file__).read_bytes()).hexdigest()}
    assert json.loads(json.dumps(profile)) == profile


def test_another_machine_or_version_is_another_identity(m):
    fx.install(m.cache, m.data)
    encoder = onnx_embed.OnnxEmbedder()
    seen = [encoder.encoding_profile()]
    for machine in ("sparc64", "riscv64"):                  # neither is a machine the tests run on
        m.patch.setattr(onnx_embed.platform, "machine", lambda machine=machine: machine)
        seen.append(encoder.encoding_profile())
    fx.use_runtime(m.patch, versions={"tokenizers": "0.23.0"})
    seen.append(onnx_embed.OnnxEmbedder().encoding_profile())
    assert len({json.dumps(profile, sort_keys=True) for profile in seen}) == 4


# ------------------------------------------------------------------------------------------------ provisioning
def run_cli(capsys, *argv):
    code = cli.main(["provision", "--resources", "granite-onnx", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_a_preview_writes_nothing_and_a_download_needs_both_consents(m, capsys):
    code, preview = run_cli(capsys)
    assert code == 0 and preview["mode"] == "preview" and not preview["ready"]
    assert preview["download_bytes"] == sum(map(len, m.data.values()))
    assert preview["env"]["MEMORY_V4_EMBED_MODEL"] == onnx_embed.MODEL_NAME
    code, refused = run_cli(capsys, "--apply")
    assert code == 1 and "consent" in refused["error"]
    assert not m.cache.exists()


def test_provisioning_installs_the_set_once_then_works_offline(m, capsys):
    upstream = fx.Upstream(m.record, m.data)
    m.patch.setattr(provision, "opener", lambda: upstream)
    code, done = run_cli(capsys, "--apply", "--download-approved")
    assert code == 0 and done["ready"] and done["downloaded_bytes"] == sum(map(len, m.data.values()))
    assert len(upstream.calls) == 1 + len(m.data)
    assert onnx_embed.OnnxEmbedder().encode(["x"]).shape == (1, fx.DIM)
    m.patch.setattr(provision, "opener", lambda: pytest.fail("already there"))
    code, again = run_cli(capsys, "--apply")
    assert code == 0 and again["ready"] and not again["modified"]
    assert not (m.cache / fx.FOLDER).exists()                          # nothing in the PyTorch folder


@pytest.mark.parametrize("fault", ["content", "host", "licence"])
def test_a_bad_download_activates_nothing(m, capsys, fault):
    data, record = dict(m.data), m.record
    if fault == "content":
        data[fx.WEIGHTS] = bytes(len(data[fx.WEIGHTS]))
    upstream = fx.Upstream(record, data, host="https://example.com" if fault == "host" else "https://huggingface.co")
    if fault == "licence":
        upstream.record = {**record, "revision": "0" * 40}
    m.patch.setattr(provision, "opener", lambda: upstream)
    code, report = run_cli(capsys, "--apply", "--download-approved")
    assert code == 1 and report["code"] == "provision_failed"
    assert not (m.cache / provision_onnx.SUBFOLDER / fx.FOLDER).exists()
    with pytest.raises(ModelPathRefused):
        onnx_embed.OnnxEmbedder().encode(["x"])


@pytest.mark.parametrize("fault", ["declared length", "no length", "too long", "too slow"])
def test_a_download_is_bounded_while_it_runs(m, capsys, fault):
    upstream = fx.Upstream(m.record, m.data)
    real_open, reads = upstream.open, []

    def opened(url, timeout):
        answer = real_open(url, timeout)
        if "/resolve/" not in url:
            return answer
        size = int(answer.headers["Content-Length"])
        if fault == "declared length":
            answer.headers["Content-Length"] = str(size + 1)
        elif fault == "no length":
            answer.headers = {}
        elif fault == "too long":                                      # the announced length, then more bytes
            answer.seek(0, 2)
            answer.write(b"x" * 5_000_000)
            answer.seek(0)
        read = answer.read
        answer.read = lambda n: (reads.append(n), read(n))[1]
        return answer
    upstream.open = opened
    if fault == "too slow":
        m.patch.setattr(provision_onnx, "WALL_TIME_S", -1)
    m.patch.setattr(provision, "opener", lambda: upstream)
    code, report = run_cli(capsys, "--apply", "--download-approved")
    wanted = {"too long": "cap exceeded", "too slow": "wall-time"}.get(fault, "declared length")
    assert code == 1 and wanted in report["error"]
    assert fault != "too long" or sum(reads) <= 2 * max(map(len, m.data.values()))               # stopped at once
    assert not (m.cache / provision_onnx.SUBFOLDER / fx.FOLDER).exists()


def test_the_guards_of_the_operator_apply(m, capsys):
    """The cells of the semantic profile and the disk, before the network and while downloading."""
    asked = []
    m.patch.setattr(provision, "resource_gate", lambda resources: asked.append(resources))
    run_cli(capsys)
    assert asked == []                                                 # a preview is free
    m.patch.setattr(provision, "resource_gate", lambda resources: (_ for _ in ()).throw(
        provision.ProvisionError("cell refused")) if resources == ("granite",) else None)
    code, report = run_cli(capsys, "--apply", "--download-approved")
    assert code == 1 and report["error"] == "cell refused" and not m.cache.exists()
    m.patch.setattr(provision, "resource_gate", lambda resources: None)

    def full(path):
        raise provision.ProvisionError("disk refused")
    m.patch.setattr(provision, "guard", full)
    code, report = run_cli(capsys, "--apply", "--download-approved")
    assert code == 1 and report["error"] == "disk refused" and not m.cache.exists()
    upstream = fx.Upstream(m.record, m.data)                            # the disk fills up during the download
    m.patch.setattr(provision, "opener", lambda: upstream)
    m.patch.setattr(provision, "guard", lambda path: full(path) if upstream.calls else None)
    code, report = run_cli(capsys, "--apply", "--download-approved")
    assert code == 1 and report["error"] == "disk refused" and len(upstream.calls) == 2
    assert not (m.cache / provision_onnx.SUBFOLDER / fx.FOLDER).exists()


def test_a_stale_preview_is_refused(m):
    preview = provision_onnx.plan()
    fx.install(m.cache, m.data)
    with pytest.raises(provision.ProvisionError, match="changed since preview"):
        provision_onnx.apply(preview, download_approved=True)


def test_the_table_path_belongs_to_the_other_set(m, capsys):
    code, report = run_cli(capsys, "--table-path", str(m.root / "table"))
    assert code == 1 and "--table-path" in report["error"]


def test_an_existing_different_file_is_never_replaced(m, capsys):
    snapshot = fx.install(m.cache, m.data)
    (snapshot / "config.json").write_bytes(b"mine")
    code, report = run_cli(capsys, "--apply", "--download-approved")
    assert code == 1 and "preserve it" in report["error"] and (snapshot / "config.json").read_bytes() == b"mine"


def test_a_chosen_cache_is_the_only_one_used(m, capsys):
    chosen = m.root / "chosen"
    m.patch.setenv("MEMORY_V4_MODEL_CACHE", str(chosen))
    fx.install(m.cache, m.data)                                       # complete, but not the chosen one
    with pytest.raises(ModelPathRefused, match="not installed"):
        onnx_embed.OnnxEmbedder().encode(["x"])
    code, preview = run_cli(capsys)
    assert preview["env"]["MEMORY_V4_MODEL_CACHE"] == str(chosen) and not preview["ready"]
    fx.install(chosen, m.data)
    assert onnx_embed.OnnxEmbedder().encode(["x"]).shape == (1, fx.DIM)


def test_the_two_sets_are_not_mixed_in_one_command(m, capsys):
    assert cli.main(["provision", "--resources", "granite,granite-onnx"]) == 1
    assert "provision_refused" in capsys.readouterr().out
