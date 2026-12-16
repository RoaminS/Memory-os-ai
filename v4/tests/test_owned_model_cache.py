"""The model cache owned by Memory OS AI: where the catalogue model goes, what is copied, what is loaded.

Two incidents (2026-11-04, 2026-12-16): another project emptied ``~/.cache/huggingface/hub``, and the service no longer
started. Here: the priority rule, the verified local copy, the isolation from the shared cache, and the installations
that never had an owned cache. The services (quickstart, uninstall, doctor) are in ``test_owned_model_cache_service``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import shutil
from types import SimpleNamespace

import pytest

from memory_os_v4 import model_loading
from memory_os_v4.model_loading import ModelPathRefused, resolve_model_path
from memory_os_v4.ops import cli, provision
from owned_cache_fixture import (FILES, FOLDER, GRANITE, NEW_MAIN, PINNED, Upstream, fill, inventory, shared_hub, use_home,
                                 use_synthetic_model)


@pytest.fixture
def m(tmp_path, monkeypatch):
    """A machine whose HOME is empty, without any cache variable and without network."""
    home = tmp_path / "home"
    home.mkdir()
    use_home(monkeypatch, home)
    record = use_synthetic_model(monkeypatch, tmp_path)
    monkeypatch.setattr(provision, "opener", lambda: pytest.fail("no network without a download to make"))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    return SimpleNamespace(root=tmp_path, home=home, record=record, shared=shared_hub(home),
                           owned=home / ".local/share/memory-os/models/hf-cache", monkeypatch=monkeypatch)


def online(m) -> Upstream:
    upstream = Upstream(m.record)
    m.monkeypatch.setattr(provision, "opener", lambda: upstream)
    return upstream


def install(m, **kwargs) -> dict:
    result = provision.apply(provision.plan(**kwargs), download_approved=True)
    assert result["ok"] and result["ready"], result
    return result


# ------------------------------------------------------------------------------------------------ priority
def test_the_default_is_the_owned_cache_outside_any_shared_cache(m):
    plan = provision.plan()
    assert plan["cache_dir"] == plan["env"]["HF_HUB_CACHE"] == str(m.owned)
    assert plan["cache_source"] == "private" and ".cache" not in Path(plan["cache_dir"]).relative_to(m.home).parts
    assert all(Path(item["target"]).is_relative_to(m.owned) for item in plan["files"] if item["resource"] == "granite")
    assert not m.owned.exists()                                        # a preview writes nothing


@pytest.mark.parametrize("variables, argument, expected", [
    ({}, None, "private"),
    ({"HF_HOME": "hf"}, None, "private"),                              # a shell setting of the other projects
    ({"HF_HUB_CACHE": "hub"}, None, "HF_HUB_CACHE"),
    ({"HF_HUB_CACHE": ""}, None, "private"),                           # empty = absent, as before
    ({"HF_HOME": "hf", "HF_HUB_CACHE": "hub"}, None, "HF_HUB_CACHE"),
    ({"HF_HUB_CACHE": "hub", "MEMORY_V4_MODEL_CACHE": "own"}, None, "MEMORY_V4_MODEL_CACHE"),
    ({"HF_HOME": "hf", "HF_HUB_CACHE": "hub", "MEMORY_V4_MODEL_CACHE": "own"}, "given", "argument"),
])
def test_one_priority_rule_for_the_plan_and_the_loader(m, variables, argument, expected):
    for name, value in variables.items():
        m.monkeypatch.setenv(name, str(m.root / value) if value else "")
    want = {"private": m.owned, "HF_HUB_CACHE": m.root / "hub", "MEMORY_V4_MODEL_CACHE": m.root / "own",
            "argument": m.root / "given"}[expected]
    given = m.root / argument if argument else None
    assert provision.model_cache_setting(given) == (want, expected)
    plan = provision.plan(cache_dir=given)
    assert (plan["cache_dir"], plan["cache_source"]) == (str(want), expected)
    if argument is None:
        assert model_loading._catalogue_cache(m.record) == want


def test_xdg_and_localappdata_never_move_the_owned_cache(m):
    # A service does not inherit the shell: both must compute the same folder.
    m.monkeypatch.setenv("XDG_DATA_HOME", str(m.root / "xdg"))
    m.monkeypatch.setenv("LOCALAPPDATA", str(m.root / "local"))
    assert provision.model_cache_setting() == (m.owned, "private")


def test_an_hf_home_of_the_shell_neither_receives_the_model_nor_is_changed(m):
    other = m.root / "ml-projects"
    (other / "hub").mkdir(parents=True)
    (other / "hub/notes.txt").write_text("another project")
    m.monkeypatch.setenv("HF_HOME", str(other))
    before = inventory(other)
    upstream = online(m)
    assert install(m)["cache_dir"] == str(m.owned) and upstream.calls
    assert inventory(other) == before and not m.shared.exists()


@pytest.mark.parametrize("value", ["relative/hub", "./hub", "", "  ", "/a/../b", "/a/b\nc", "/a/\x00b"])
@pytest.mark.parametrize("how", ["argument", "MEMORY_V4_MODEL_CACHE"])
def test_an_unsafe_cache_folder_is_refused_before_any_write(m, value, how):
    if "\x00" in value and how != "argument":
        value = "/a/\x7fb"                                             # the environment cannot hold a NUL
    if how != "argument":
        m.monkeypatch.setenv(how, value)
    with pytest.raises(provision.ProvisionError) as caught:
        provision.plan(cache_dir=value if how == "argument" else None)
    assert "/a/" not in str(caught.value)                              # a value is never repeated
    if how != "argument":
        with pytest.raises(ModelPathRefused):
            resolve_model_path(GRANITE)
    assert not any(m.home.rglob("*"))


def test_a_relative_hf_hub_cache_is_refused_by_the_plan_and_by_the_loader(m):
    m.monkeypatch.setenv("HF_HUB_CACHE", "hub")
    with pytest.raises(provision.ProvisionError, match="absolute"):
        provision.plan()
    with pytest.raises(ModelPathRefused, match="HF_HUB_CACHE must be an absolute path"):
        resolve_model_path(GRANITE)


@pytest.mark.parametrize("value, accepted", [
    (r"C:\Users\me\models", True), (r"d:\hf", True), (r"C:models", False), (r"\models", False), ("models", False),
    (r"\\server\share\models", False), (r"\\?\C:\models", False), (r"\\.\C:\models", False), (r"C:\a\..\b", False),
    (r"C:\a\b:stream", False)])
def test_windows_cache_paths_are_folders_of_a_local_drive(value, accepted):
    if accepted:
        path = provision.checked_cache_path(value, "x", windows=True)
        assert PureWindowsPath(os.fspath(path)).is_absolute()
        return
    with pytest.raises(provision.ProvisionError):
        provision.checked_cache_path(value, "x", windows=True)


def test_the_lexical_profile_reads_no_cache_setting_at_all(m):
    m.monkeypatch.setenv("HF_HUB_CACHE", "relative")
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", "")
    plan = provision.plan(resources=("cl100k",))
    assert "HF_HUB_CACHE" not in plan["env"] and plan["local_copy_from"] is None


# ------------------------------------------------------------------------------------------------ isolation
def test_emptying_the_shared_cache_changes_nothing_for_an_installed_model(m):
    fill(m.shared)
    install(m)
    shutil.rmtree(m.home / ".cache")
    assert Path(resolve_model_path(GRANITE)) == (m.owned / FOLDER / "snapshots" / PINNED).resolve()
    assert provision.plan()["ready"]


def test_a_new_main_in_the_shared_cache_changes_nothing_for_an_installed_model(m):
    fill(m.shared)
    install(m)
    (m.shared / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    assert provision.plan()["ready"] and resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))


def test_the_service_environment_alone_finds_the_owned_cache(m):
    """What launchd or systemd hands over: HF_HUB_CACHE declared, and an HF_HOME that has nothing to do with it."""
    env = install(m)["env"] if online(m) else {}
    for name, value in env.items():
        m.monkeypatch.setenv(name, value)
    m.monkeypatch.setenv("HF_HOME", str(m.root / "elsewhere"))
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))


# ------------------------------------------------------------------------------------------------ verified local copy
def test_a_verified_local_model_is_copied_without_network_nor_download_consent(m):
    fill(m.shared)
    before = inventory(m.shared)
    plan = provision.plan()
    total = sum(len(data) for data in FILES.values())
    assert plan["local_copy_from"] == str(m.shared) and not plan["ready"]
    assert (plan["download_bytes"], plan["copy_bytes"]) == (0, total)
    result = provision.apply(plan)                                     # no --download-approved, and ``opener`` fails
    assert result["ok"] and result["ready"] and (result["downloaded_bytes"], result["copied_bytes"]) == (0, total)
    snapshot = m.owned / FOLDER / "snapshots" / PINNED
    for name, data in FILES.items():
        copy = snapshot / name
        assert copy.read_bytes() == data and not copy.is_symlink()
        assert not os.path.samefile(copy, m.shared / FOLDER / "snapshots" / PINNED / name)     # no hard link either
    assert not [path for path in m.owned.rglob("*") if path.is_symlink()]
    assert inventory(m.shared) == before                               # the shared cache is only read
    again = provision.apply(provision.plan())
    assert again["ready"] and again["modified"] is False


@pytest.mark.parametrize("where", ["HF_HOME", "HF_HUB_CACHE"])
def test_the_copy_also_comes_from_the_configured_hugging_face_cache(m, where):
    hub = m.root / "hf/hub"
    fill(hub)
    m.monkeypatch.setenv(where, str(hub.parent if where == "HF_HOME" else hub))
    result = provision.apply(provision.plan(cache_dir=m.owned, local_reuse=True))
    assert result["ready"] and result["local_copy_from"] == str(hub) and (m.owned / FOLDER / "refs/main").is_file()


def damage(m, case):
    model = fill(m.shared, skip=("config.json",) if case == "partial" else ())
    snapshot = model / "snapshots" / PINNED
    weights = snapshot / "model.safetensors"
    if case == "altered":
        blob = weights.resolve()
        blob.write_bytes(bytes(len(FILES["model.safetensors"])))       # same size, other bytes
    elif case == "other-revision":
        (model / "refs/main").write_bytes(NEW_MAIN.encode())
    elif case == "no-ref":
        (model / "refs/main").unlink()
    elif case == "linked-out":                                         # the right bytes, outside the model folder
        outside = m.root / "weights"
        outside.write_bytes(FILES["model.safetensors"])
        weights.unlink()
        weights.symlink_to(outside)
    elif case == "linked-snapshot":
        real = snapshot.with_name("real")
        snapshot.rename(real)
        snapshot.symlink_to(real, target_is_directory=True)
    elif case == "linked-model":
        real = model.with_name("real-model")
        model.rename(real)
        model.symlink_to(real, target_is_directory=True)


@pytest.mark.parametrize("case", ["partial", "altered", "other-revision", "no-ref", "linked-out", "linked-snapshot",
                                  "linked-model"])
def test_an_unfit_local_model_is_ignored_untouched_and_the_pinned_files_are_downloaded(m, case):
    damage(m, case)
    before = inventory(m.home / ".cache")
    plan = provision.plan()
    assert plan["local_copy_from"] is None and plan["copy_bytes"] == 0 and plan["download_bytes"] > 0
    with pytest.raises(provision.ProvisionError, match="consent"):
        provision.apply(plan)
    upstream = online(m)
    result = provision.apply(plan, download_approved=True)
    assert result["ready"] and len(upstream.calls) == 1 + len(FILES)
    assert inventory(m.home / ".cache") == before
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))


def test_a_local_model_changed_between_the_preview_and_the_copy_activates_nothing(m, monkeypatch):
    fill(m.shared)
    plan = provision.plan()
    real = provision._staged_copy

    def swapped(item, partial):
        if item["path"] == "model.safetensors":
            Path(item["local_copy"]).write_bytes(bytes(item["bytes"]))
        return real(item, partial)
    monkeypatch.setattr(provision, "_staged_copy", swapped)
    result = provision.apply(plan)
    assert not result["ok"] and "changed since the preview" in result["error"]
    assert not (m.owned / FOLDER).exists()
    assert provision.legacy_cache() is not None                        # nothing is announced as owned


@pytest.mark.parametrize("swap", ["pipe", "directory", "linked-parent"])
def test_a_local_model_replaced_by_something_else_never_blocks_the_copy(m, monkeypatch, swap):
    if swap == "pipe" and not hasattr(os, "mkfifo"):
        swap = "directory"                                             # no named pipe in a Windows folder
    fill(m.shared)
    plan = provision.plan()
    real = provision._staged_copy

    def swapped(item, partial):
        path = Path(item["local_copy"])
        if item["path"] == "model.safetensors":
            if swap == "linked-parent":
                path.parent.rename(m.root / "moved")
                path.parent.symlink_to(m.root / "moved", target_is_directory=True)
            else:
                path.unlink()
                os.mkfifo(path) if swap == "pipe" else path.mkdir()
        return real(item, partial)
    monkeypatch.setattr(provision, "_staged_copy", swapped)
    result = provision.apply(plan)                                     # a blocking open would never return
    assert not result["ok"] and "changed since the preview" in result["error"]
    assert not (m.owned / FOLDER).exists() and not (m.owned / ".memory-os-provision.lock").exists()


@pytest.mark.parametrize("kind", ["symbolic", "hard", "elsewhere"])
def test_a_file_already_in_the_owned_cache_must_not_belong_to_another_one(m, kind):
    """The right bytes, through a link to the shared cache or to any other place: never announced as ready."""
    theirs = fill(m.shared) / "snapshots" / PINNED / "model.safetensors"
    if kind == "elsewhere":
        theirs = m.root / "weights"
        theirs.write_bytes(FILES["model.safetensors"])
    ours = m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors"
    ours.parent.mkdir(parents=True)
    os.link(theirs.resolve(), ours) if kind == "hard" else ours.symlink_to(theirs.resolve())
    for arguments in ({}, {"cache_dir": m.owned, "local_reuse": True}):
        with pytest.raises(provision.ProvisionError, match="link to another cache"):
            provision.plan(**arguments)


def test_an_inherited_shared_cache_is_never_written_but_a_named_one_is(m):
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.shared))
    online(m)
    with pytest.raises(provision.ProvisionError, match="never written"):
        provision.apply(provision.plan(), download_approved=True)
    assert not (m.home / ".cache").exists()
    assert provision.apply(provision.plan(cache_dir=m.shared), download_approved=True)["ready"]     # the operator's word
    assert provision.apply(provision.plan())["modified"] is False      # complete: used as before, nothing to write


def test_a_caller_that_names_its_cache_has_nothing_else_read_behind_its_back(m, monkeypatch):
    fill(m.shared)
    monkeypatch.setattr(provision, "shared_copy", lambda *a: pytest.fail("the shared cache was looked at"))
    assert provision.plan(cache_dir=m.root / "mine")["download_bytes"] > 0


def test_a_linked_destination_is_never_written_through(m):
    fill(m.shared)
    outside = m.root / "outside"
    outside.mkdir()
    m.owned.parent.mkdir(parents=True)
    m.owned.symlink_to(outside, target_is_directory=True)
    result = provision.apply(provision.plan())
    assert not result["ok"] and "symlinked" in result["error"] and not any(outside.iterdir())


def test_the_provision_command_copies_into_the_owned_cache(m, capsys):
    fill(m.shared)
    assert cli.main(["provision", "--resources", "granite", "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cache_dir"] == str(m.owned) and report["downloaded_bytes"] == 0 and report["ready"]
    assert cli.main(["provision", "--resources", "granite", "--cache-dir", "relative"]) == 1
    assert "absolute" in json.loads(capsys.readouterr().out)["error"]


# ------------------------------------------------------------------------------------------------ loading
def test_an_installation_without_any_cache_setting_keeps_loading_from_the_shared_cache(m, caplog):
    """``setup`` up to 4.4.1 wrote no cache variable: after the upgrade, and before any provision, it must start."""
    fill(m.shared)
    with caplog.at_level(logging.WARNING, logger="memory_os_v4"):
        assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    assert provision.PROVISION_COMMAND in caplog.text and str(m.home) not in caplog.text
    install(m)
    caplog.clear()
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve())) and not caplog.text


def test_the_shared_cache_goes_through_the_same_checks(m):
    damage(m, "altered")
    with pytest.raises(ModelPathRefused, match="model.safetensors"):
        resolve_model_path(GRANITE)
    shutil.rmtree(m.shared)
    damage(m, "linked-out")
    with pytest.raises(ModelPathRefused, match="link leaving"):
        resolve_model_path(GRANITE)


def test_a_damaged_owned_cache_is_refused_never_bypassed(m):
    fill(m.shared)
    install(m)
    target = m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors"
    target.unlink()
    target.write_bytes(bytes(len(FILES["model.safetensors"])))
    with pytest.raises(ModelPathRefused, match="model.safetensors"):   # although the shared cache is intact
        resolve_model_path(GRANITE)
    (m.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    with pytest.raises(ModelPathRefused, match="pinned revision"):
        resolve_model_path(GRANITE)


@pytest.mark.parametrize("name", ["HF_HUB_CACHE", "MEMORY_V4_MODEL_CACHE"])
def test_a_configured_cache_has_no_fallback(m, name):
    fill(m.shared)
    install(m)
    m.monkeypatch.setenv(name, str(m.root / "empty"))
    with pytest.raises(ModelPathRefused, match="doctor"):
        resolve_model_path(GRANITE)


def test_the_other_models_stay_where_hugging_face_puts_them(m):
    """A service declares the owned cache in HF_HUB_CACHE; a reranker chosen by the operator is not looked up in it."""
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.owned))
    assert provision.hub_cache_setting() == m.shared
    m.monkeypatch.setenv("HF_HOME", str(m.root / "hf"))
    assert provision.hub_cache_setting() == m.root / "hf/hub"
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.root / "mine"))
    assert provision.hub_cache_setting() == m.root / "mine"


def test_cache_state_says_what_the_loader_will_meet(m):
    assert provision.cache_state(m.shared) == "missing"
    for case, expected in (("none", "ready"), ("partial", "missing"), ("altered", "damaged"),
                           ("other-revision", "other-revision"), ("no-ref", "missing"), ("linked-out", "damaged")):
        shutil.rmtree(m.shared, ignore_errors=True)
        damage(m, case)
        assert provision.cache_state(m.shared) == expected, case
        m.monkeypatch.setenv("HF_HUB_CACHE", str(m.shared))
        if expected == "ready":
            assert resolve_model_path(GRANITE)
        else:
            with pytest.raises(ModelPathRefused):
                resolve_model_path(GRANITE)


@pytest.fixture
def serving(m, monkeypatch):
    """``serve --profile semantic`` on a retained cell with a qualified build: only the resources decide."""
    from memory_os_v4 import readiness
    from memory_os_v4.ops import cell, qualified_runtime, quickstart, serve
    from memory_os_v4.ops.auth import create_token
    from memory_os_v4.ops.settings import OpsSettings
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cell, "acceptance", lambda detected, profile: {"ok": True, "code": None, "message": None})
    monkeypatch.setattr(qualified_runtime, "inspect_current", lambda **kw: {"ok": True, "mismatches": {}})
    monkeypatch.setattr(readiness, "build_identity", lambda: {"identity_source": "embedded_descriptor",
                                                              "commit": "a" * 40, "source_dirty": False})
    monkeypatch.setattr(quickstart, "_installed_profile", lambda *a: None)
    settings = OpsSettings("http://127.0.0.1:43219/mcp/", m.home / "token", m.home / "store", m.home / "backups",
                           m.home / "backup.key", m.home / "ops", "local.serve-test")
    create_token(settings.token_file)
    detected = {"cell_id": "macos-arm64-py311", "retained": True, "label": "macos-arm64-py311", "refusal": None,
                "sqlite_ok": True, "sqlite_version": "3.53.4", "implementation": "cpython"}
    return lambda: serve.plan(settings, profile="semantic", home=m.home, detected=detected)


def test_serve_uses_the_owned_cache_and_until_then_the_one_it_always_used(m, serving):
    from memory_os_v4.ops.serve import ServeRefused
    with pytest.raises(ServeRefused, match="resources_missing"):
        serving()
    fill(m.shared)
    assert serving()["env"]["HF_HUB_CACHE"] == str(m.shared)           # 4.4.1 and before, without any variable
    install(m)
    assert serving()["env"]["HF_HUB_CACHE"] == str(m.owned)
    (m.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    with pytest.raises(ServeRefused, match="resources_refused.*pinned revision"):
        serving()                                                      # damaged: refused, never bypassed
    m.monkeypatch.setenv("HF_HUB_CACHE", "relative")
    with pytest.raises(ServeRefused, match="resources_refused.*absolute"):
        serving()


def test_every_entry_point_gives_the_same_answer_about_a_value(m):
    """A value that worked in HF_HUB_CACHE up to 4.4.1 (here with '..') still works everywhere; a relative one nowhere."""
    hub = m.root / "x/../hub"
    (m.root / "x").mkdir()
    fill(m.root / "hub")
    m.monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    plan = provision.plan()
    assert plan["ready"] and provision.apply(plan)["ready"] and resolve_model_path(GRANITE)
    assert provision.cache_state(provision.model_cache_setting()[0]) == "ready"
    for value in ("relative", "a\tb"):
        m.monkeypatch.setenv("HF_HUB_CACHE", value)
        with pytest.raises(provision.ProvisionError):
            provision.plan()
        with pytest.raises(ModelPathRefused):
            resolve_model_path(GRANITE)
    assert provision.checked_cache_path(r"\\server\share\hub", "x", windows=True, declared=True)


def test_the_frozen_encoder_file_is_untouched():
    from memory_os_v4 import embed
    assert hashlib.sha256(Path(embed.__file__).read_bytes()).hexdigest() == (
        "c2c335c468d7dedf7cff0ca2ce281c83d7c12fc9c65fd2c5b93adbbfcc5d60a7")
