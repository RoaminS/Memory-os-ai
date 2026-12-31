"""The model cache owned by Memory OS ai: where the catalogue model goes, what is copied, what is loaded.

One rule for WRITING: ``--cache-dir`` > ``MEMORY_V4_MODEL_CACHE`` > the owned cache. ``HF_HUB_CACHE`` is only read.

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
import sys
from types import SimpleNamespace

import pytest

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
    ({"HF_HUB_CACHE": "hub"}, None, "private"),                        # only read: source of a copy, old services
    ({"HF_HUB_CACHE": ""}, None, "private"),                           # empty = absent, as before
    ({"HF_HOME": "hf", "HF_HUB_CACHE": "hub"}, None, "private"),
    ({"HF_HUB_CACHE": "hub", "MEMORY_V4_MODEL_CACHE": "own"}, None, "MEMORY_V4_MODEL_CACHE"),
    ({"HF_HOME": "hf", "HF_HUB_CACHE": "hub", "MEMORY_V4_MODEL_CACHE": "own"}, "given", "argument"),
])
def test_one_priority_rule_for_the_plan_and_the_loader(m, variables, argument, expected):
    for name, value in variables.items():
        m.monkeypatch.setenv(name, str(m.root / value) if value else "")
    want = {"private": m.owned, "MEMORY_V4_MODEL_CACHE": m.root / "own", "argument": m.root / "given"}[expected]
    given = m.root / argument if argument else None
    assert provision.model_cache_setting(given) == (want, expected)
    plan = provision.plan(cache_dir=given)
    assert (plan["cache_dir"], plan["cache_source"]) == (str(want), expected)
    if argument is None:
        online(m)
        install(m)
        assert Path(resolve_model_path(GRANITE)).is_relative_to(want.resolve())
        assert not (m.root / "hub").exists() and not (m.root / "hf").exists()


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
        with pytest.raises(provision.ProvisionError, match="link to another cache|link leaving"):
            provision.plan(**arguments)


# ------------------------------------------------------------------------------------------------ Codex, round 2
@pytest.mark.parametrize("where", ["default", "custom"])
@pytest.mark.parametrize("state", ["absent", "partial"])
def test_r2_1_hf_hub_cache_is_never_written_wherever_it_is(m, where, state):
    """A hub on another disk is as shared as the default one, and nothing tells them apart."""
    hub = m.shared if where == "default" else m.root / "volumes/ml/hub"
    if state == "partial":
        fill(hub, skip=("model.safetensors",))
    before = inventory(m.root / "volumes"), inventory(m.home / ".cache")
    m.monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    online(m)
    assert install(m)["cache_dir"] == str(m.owned)
    assert (inventory(m.root / "volumes"), inventory(m.home / ".cache")) == before
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))


def test_r2_1_the_cache_of_a_definition_is_never_written_but_a_named_one_is(m):
    online(m)
    with pytest.raises(provision.ProvisionError, match="only read"):
        provision.apply(provision.plan(cache_dir=m.shared, cache_source="definition"), download_approved=True)
    assert not (m.home / ".cache").exists()
    assert provision.apply(provision.plan(cache_dir=m.shared), download_approved=True)["ready"]     # the operator's word


@pytest.mark.parametrize("how", ["variable", "command"])
@pytest.mark.parametrize("complete", [True, False])
def test_r2_2_a_chosen_cache_holds_no_hard_link_to_a_shared_one_either(m, how, complete, capsys):
    theirs = fill(m.shared) / "snapshots" / PINNED
    chosen = m.root / "chosen"
    if complete:
        install(m, cache_dir=chosen) if online(m) else None
    ours = chosen / FOLDER / "snapshots" / PINNED / "model.safetensors"
    ours.parent.mkdir(parents=True, exist_ok=True)
    ours.unlink(missing_ok=True)
    os.link((theirs / "model.safetensors").resolve(), ours)
    if how == "command":
        assert cli.main(["provision", "--resources", "granite", "--cache-dir", str(chosen), "--apply"]) == 1
        assert "link to another cache" in json.loads(capsys.readouterr().out)["error"]
        return
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(chosen))
    with pytest.raises(provision.ProvisionError, match="link to another cache"):
        provision.plan()


def test_r2_2_one_shared_cache_under_two_spellings_is_not_another_cache(m):
    """An installation of 4.4.1 whose ``~/.cache`` is a link to a disk: its own files are not a theft."""
    fill(m.root / "disk/hub")
    (m.root / "alias").symlink_to(m.root / "disk", target_is_directory=True)
    m.monkeypatch.setenv("HF_HOME", str(m.root / "disk"))
    assert provision.plan(cache_dir=m.root / "alias/hub", cache_source="definition", local_reuse=True)["ready"]


@pytest.mark.parametrize("linked", ["snapshot", "snapshots", "model"])
def test_r2_3_a_cache_the_loader_refuses_is_never_announced_as_ready(m, linked):
    online(m)
    chosen = m.root / "chosen"
    install(m, cache_dir=chosen)
    folder = {"snapshot": chosen / FOLDER / "snapshots" / PINNED, "snapshots": chosen / FOLDER / "snapshots",
              "model": chosen / FOLDER}[linked]
    folder.rename(folder.with_name("content"))
    folder.symlink_to(folder.with_name("content"), target_is_directory=True)
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(chosen))
    with pytest.raises(ModelPathRefused, match="linked folder"):
        resolve_model_path(GRANITE)
    with pytest.raises(provision.ProvisionError, match="linked folder.*move the model folder aside"):
        provision.plan()


@pytest.mark.parametrize("level", ["blobs", "model", "hub", "huggingface"])
def test_r2_4_a_parent_replaced_during_the_copy_is_never_entered(m, monkeypatch, level):
    """The folder becomes a link to the SAME bytes after every check, just before the file is opened."""
    fill(m.shared)
    plan = provision.plan()
    folder = {"blobs": m.shared / FOLDER / "blobs", "model": m.shared / FOLDER, "hub": m.shared,
              "huggingface": m.shared.parent}[level]
    real, swapped = provision._winfs.open_confined, []

    def race(path):
        if not swapped:
            swapped.append(folder.rename(m.root / "moved"))
            folder.symlink_to(m.root / "moved", target_is_directory=True)
        return real(path)
    monkeypatch.setattr(provision._winfs, "open_confined", race)
    result = provision.apply(plan)
    assert swapped and not result["ok"] and "changed since the preview" in result["error"]
    assert not (m.owned / FOLDER).exists()


def test_r2_4_a_parent_replaced_between_two_folders_is_never_entered(tmp_path, monkeypatch):
    from memory_os_v4 import _winfs
    root = Path(os.path.realpath(tmp_path))
    (root / "a/b").mkdir(parents=True)
    (root / "a/b/file").write_bytes(b"right")
    (root / "evil/b").mkdir(parents=True)
    (root / "evil/b/file").write_bytes(b"wrong")
    path, real = str(root / "a/b/file"), _winfs.open_at

    def read():
        with os.fdopen(_winfs.open_confined(path), "rb") as source:
            return source.read()
    assert read() == b"right"
    if _winfs.WINDOWS:                                                 # no ``dir_fd``: the final path of the handle
        (root / "a").rename(root / "kept")
        (root / "a").symlink_to(root / "evil", target_is_directory=True)
        with pytest.raises(OSError):
            read()
        return

    def race(directory, name, flags, mode=0o777):
        if name == "b":                                                # "a" is already open: the link is too late
            (root / "a").rename(root / "kept")
            (root / "a").symlink_to(root / "evil", target_is_directory=True)
        return real(directory, name, flags, mode)
    monkeypatch.setattr(_winfs, "open_at", race)
    assert read() == b"right"
    monkeypatch.setattr(_winfs, "open_at", real)
    before = len(os.listdir("/dev/fd"))
    for refused in (path, "relative/file", str(root / "kept/../kept/b/file"), str(root / "kept/b/none")):
        with pytest.raises(OSError):
            _winfs.open_confined(refused)
    assert len(os.listdir("/dev/fd")) == before                        # no descriptor left open


@pytest.mark.posix_only("posix-modes")
def test_r2_4_a_folder_that_can_only_be_traversed_does_not_stop_the_copy(m):
    fill(m.shared)                                                     # e.g. a /home in 0711
    m.home.chmod(0o311)
    try:
        result = provision.apply(provision.plan())
    finally:
        m.home.chmod(0o755)
    assert result["ok"] and result["ready"]


@pytest.mark.posix_only("posix-modes")
def test_r2_6_an_unreadable_file_is_a_refusal_of_provision(m):
    online(m)
    install(m)
    weights = m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors"
    weights.chmod(0)
    try:
        with pytest.raises(provision.ProvisionError, match="cannot be read.*PermissionError"):
            provision.plan()
        with pytest.raises(ModelPathRefused):
            resolve_model_path(GRANITE)
    finally:
        weights.chmod(0o600)


# ------------------------------------------------------------------------------------------------ the server's own copy
def test_a_starting_server_gives_itself_a_verified_physical_copy_without_network(m):
    fill(m.shared)
    before = inventory(m.home / ".cache")
    m.monkeypatch.setattr(provision, "guard", lambda *a: pytest.fail("the guards are for an operator's command"))
    assert provision.own_local_model() == "copied"
    assert inventory(m.home / ".cache") == before
    snapshot = m.owned / FOLDER / "snapshots" / PINNED
    for name, data in FILES.items():
        assert (snapshot / name).read_bytes() == data and not (snapshot / name).is_symlink()
        assert not os.path.samefile(snapshot / name, m.shared / FOLDER / "snapshots" / PINNED / name)
    assert (m.owned / FOLDER / "refs/main").read_bytes() == PINNED.encode()
    assert [path.name for path in m.owned.iterdir()] == [FOLDER]       # no staging folder, no lock
    shutil.rmtree(m.home / ".cache")
    assert provision.own_local_model() == "owned" and resolve_model_path(GRANITE)


@pytest.mark.parametrize("case", ["absent", "partial", "altered", "other-revision", "no-ref", "linked-out",
                                  "linked-snapshot", "linked-model"])
def test_a_starting_server_copies_nothing_less_than_the_pinned_model(m, case):
    if case != "absent":
        damage(m, case)
    assert provision.own_local_model() == "unavailable" and not m.owned.exists()


def test_a_starting_server_leaves_a_chosen_cache_alone(m):
    fill(m.shared)
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(m.root / "mine"))
    assert provision.own_local_model() == "configured"
    assert not m.owned.exists() and not (m.root / "mine").exists()


def test_a_copy_that_fails_leaves_nothing_and_the_old_cache_still_serves(m, monkeypatch):
    fill(m.shared)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=1000))
    with pytest.raises(provision.ProvisionError, match="free disk"):
        provision.own_local_model()
    monkeypatch.undo()
    use_home(m.monkeypatch, m.home)
    use_synthetic_model(m.monkeypatch, m.root)
    real = provision._install
    m.monkeypatch.setattr(provision, "_install", lambda *a: (_ for _ in ()).throw(OSError(28, "full")))
    with pytest.raises(provision.ProvisionError, match="OSError"):
        provision.own_local_model()
    assert not [path for path in m.owned.rglob("*") if path.is_file()]
    assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    m.monkeypatch.setattr(provision, "_install", real)
    assert provision.own_local_model() == "copied"


@pytest.mark.parametrize("finished", [True, False])
def test_two_servers_starting_together_make_one_copy(m, monkeypatch, finished):
    fill(m.shared)
    (m.owned).mkdir(parents=True)
    held = m.owned / provision.LOCK_NAME
    held.touch()

    def other_server(_seconds):
        if finished:
            held.unlink()
            provision.apply(provision.plan(), startup=True)
    monkeypatch.setattr(provision.time, "sleep", other_server)
    if finished:
        assert provision.own_local_model() == "owned"
        return
    with pytest.raises(provision.ProvisionError, match="lock exists"):
        provision.own_local_model(wait_s=0.01)
    assert held.exists() and resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))


def test_an_abandoned_lock_never_slows_a_start_and_is_never_removed(m, monkeypatch):
    fill(m.shared)
    m.owned.mkdir(parents=True)
    held = m.owned / provision.LOCK_NAME
    held.touch()
    os.utime(held, (1, 1))                                             # a power cut during an earlier copy
    monkeypatch.setattr(provision.time, "sleep", lambda s: pytest.fail("nobody will release this lock"))
    with pytest.raises(provision.ProvisionError, match="lock exists"):
        provision.own_local_model()
    assert held.exists() and resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))


@pytest.mark.parametrize("stop", [SystemExit, KeyboardInterrupt])
def test_a_server_stopped_during_its_copy_leaves_no_staging_folder(m, monkeypatch, stop):
    fill(m.shared)
    real = provision._staged_copy

    def stopped(item, partial):
        real(item, partial)
        raise stop()
    monkeypatch.setattr(provision, "_staged_copy", stopped)
    with pytest.raises(stop):
        provision.own_local_model()
    assert not any(m.owned.iterdir())                                  # neither staging nor lock
    monkeypatch.setattr(provision, "_staged_copy", real)
    assert provision.own_local_model() == "copied"


@pytest.mark.parametrize("other_server", ["finished", "failed"])
def test_r3_1_a_lock_released_at_any_moment_never_stops_a_start(m, monkeypatch, other_server):
    """Codex, round 3, point 1: the lock disappears right after its age was read, or just before."""
    fill(m.shared)
    m.owned.mkdir(parents=True)
    held, reads, real = m.owned / provision.LOCK_NAME, [], provision.lock_age
    held.touch()

    def release():
        held.unlink()
        if other_server == "finished":
            assert provision.apply(provision.plan(), startup=True)["ok"]

    def age(cache):
        reads.append(1)
        if len(reads) == 1:
            found = real(cache)
            release()                                                  # after the only reading of this attempt
            return found
        return real(cache)
    monkeypatch.setattr(provision, "lock_age", age)
    assert provision.own_local_model() == ("owned" if other_server == "finished" else "copied")
    assert len(reads) == 1 and resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))
    shutil.rmtree(m.owned)
    m.owned.mkdir(parents=True)
    held.touch()
    monkeypatch.setattr(provision, "lock_age", lambda cache: (release(), real(cache))[1])       # just before it
    if other_server == "finished":
        assert provision.own_local_model() == "owned"
    else:
        with pytest.raises(provision.ProvisionError):                  # a refusal, that the server turns into a warning
            provision.own_local_model()


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_r3_2_a_stdio_server_stopped_by_a_signal_during_its_copy_leaves_nothing(m, monkeypatch, name):
    """Codex, round 3, point 2: a REAL signal, through ``server.run``; without a handler this very process would die."""
    import signal
    from memory_os_v4 import server
    fill(m.shared)
    monkeypatch.setattr(server.Config, "from_env", classmethod(
        lambda cls: SimpleNamespace(retrieval_profile="semantic", embed_model=GRANITE)))
    monkeypatch.setattr(server.logfile, "configure", lambda *a: None)
    monkeypatch.setattr(server, "set_engine", lambda engine: None)
    monkeypatch.setattr(server, "_run_stdio", lambda: pytest.fail("the server was asked to stop"))
    monkeypatch.setattr("sys.argv", ["server"])
    seen, real = [], provision._staged_copy
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)

    def stopped(item, partial):
        real(item, partial)
        seen.append(sorted(path.name[:20] for path in m.owned.iterdir()))
        signal.raise_signal(getattr(signal, name))
    monkeypatch.setattr(provision, "_staged_copy", stopped)
    console = (signal.SIGINT, signal.SIGBREAK) if sys.platform == "win32" else ()
    kept = {signum: signal.getsignal(signum) for signum in console}
    try:
        with pytest.raises(SystemExit) as stop:
            server.run()
        after = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    finally:
        for signum, handler in kept.items():
            signal.signal(signum, handler)
    assert stop.value.code == 0 and len(seen) == 1 and len(seen[0]) == 2       # the lock and the staging folder were there
    assert not any(m.owned.iterdir())
    # Windows (W7-FIX4): once the stop has begun, a further Ctrl+C is ignored until the process ends.
    assert after == ((before[0], signal.SIG_IGN) if console else before)
    monkeypatch.setattr(provision, "_staged_copy", real)
    server._own_the_model_stdio()
    assert provision.cache_state(m.owned) == "ready"
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before       # stdio: as it always was


def test_r3_3_a_chosen_cache_is_always_declared_even_when_it_is_the_default_folder(m):
    """Codex, round 3, point 3: without the variable, the service would fall back to another cache."""
    fill(m.shared)
    assert "MEMORY_V4_MODEL_CACHE" not in provision.plan()["env"]
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(m.owned))
    env = install(m)["env"]
    assert env["MEMORY_V4_MODEL_CACHE"] == env["HF_HUB_CACHE"] == str(m.owned)
    assert provision.service_env()["MEMORY_V4_MODEL_CACHE"] == str(m.owned)
    (m.owned / FOLDER / "refs/main").unlink()
    with pytest.raises(ModelPathRefused, match="refs/main missing"):   # chosen: no fallback, although intact
        resolve_model_path(GRANITE)


@pytest.mark.parametrize("marker", [True, False])
def test_r3_5_an_incomplete_and_altered_cache_is_damaged_not_missing(m, marker):
    fill(m.shared)
    install(m)
    snapshot = m.owned / FOLDER / "snapshots" / PINNED
    (snapshot / "config.json").unlink()
    if not marker:
        (m.owned / FOLDER / "refs/main").unlink()
    assert provision.cache_state(m.owned) == "missing"                 # ``provision`` completes it
    (snapshot / "model.safetensors").unlink()
    (snapshot / "model.safetensors").write_bytes(bytes(len(FILES["model.safetensors"])))
    assert provision.cache_state(m.owned) == "damaged"                 # ``provision`` refuses it


@pytest.mark.parametrize("lost", ["marker", "marker-and-weights"])
def test_a_lost_marker_comes_back_only_with_the_verified_files(m, lost):
    """Agreed with Romain (2026-12-16): the verified return to the old cache, then a physical copy."""
    fill(m.shared)
    install(m)
    (m.owned / FOLDER / "refs/main").unlink()
    if lost != "marker":
        (m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors").unlink()
    assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    before = inventory(m.shared)
    assert provision.own_local_model() == "copied" and inventory(m.shared) == before
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))
    (m.owned / FOLDER / "refs/main").unlink()
    (m.shared / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    altered = m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors"
    altered.unlink()
    altered.write_bytes(bytes(len(FILES["model.safetensors"])))
    with pytest.raises(provision.ProvisionError, match="differs"):
        provision.own_local_model()
    with pytest.raises(ModelPathRefused):
        resolve_model_path(GRANITE)


@pytest.mark.parametrize("profile, model, expected", [
    ("semantic", GRANITE, 1), ("lexical", GRANITE, 0), ("semantic", "hash", 0), ("semantic", "org/other", 0)])
def test_only_a_semantic_server_of_the_catalogue_model_makes_a_copy(m, monkeypatch, caplog, profile, model, expected):
    from memory_os_v4 import server
    calls = []
    monkeypatch.setattr(server.Config, "from_env", classmethod(
        lambda cls: SimpleNamespace(retrieval_profile=profile, embed_model=model)))
    monkeypatch.setattr(provision, "own_local_model", lambda: calls.append(1) or "copied")
    server._own_the_model()
    assert len(calls) == expected
    for error in (provision.ProvisionError("no room"), OSError(28, "full"), ValueError("bad")):
        monkeypatch.setattr(provision, "own_local_model", lambda error=error: (_ for _ in ()).throw(error))
        server._own_the_model()                                        # never a reason not to start


@pytest.mark.parametrize("transport", ["http", "stdio"])
def test_the_copy_comes_before_the_model_is_loaded(monkeypatch, transport):
    from memory_os_v4 import server
    order = []
    monkeypatch.setattr(server, "_own_the_model", lambda: order.append("copy"))
    if transport == "http":
        monkeypatch.setattr(server, "_exit_cleanly_on_stop_signals", lambda: None)
        monkeypatch.setattr(server, "_build_http_app", lambda *a: order.append("credentials"))
        # 4.5.0 (Lot 2, D4): the port first, then the store, the copy and the model (``memory_os_v4.startup``).
        monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "sqlite_s1")
        monkeypatch.setattr(server, "_open_engine", lambda aborted: SimpleNamespace(
            _retrieval_ready=False, load_retrieval=lambda: order.append("load")))

        def serve(app, host, port, on_bound):
            order.append("serve")
            on_bound()
            server._startup._thread.join(10)
        monkeypatch.setattr(server, "_serve_http", serve)
        server._run_http("127.0.0.1", 1, warm=True)
        assert order == ["credentials", "serve", "copy", "load"]
        return

    async def stdio():
        order.append("serve")
    monkeypatch.setattr(server, "_run_stdio", stdio)
    monkeypatch.setattr(server.logfile, "configure", lambda *a: None)
    monkeypatch.setattr(server, "set_engine", lambda engine: None)
    monkeypatch.setattr("sys.argv", ["server"])
    server.run()
    assert order == ["copy", "serve"]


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
    assert provision.legacy_cache() == m.shared
    install(m)
    assert provision.legacy_cache() is None
    target = m.owned / FOLDER / "snapshots" / PINNED / "model.safetensors"
    target.unlink()
    target.write_bytes(bytes(len(FILES["model.safetensors"])))
    with pytest.raises(ModelPathRefused, match="model.safetensors"):   # although the shared cache is intact
        resolve_model_path(GRANITE)
    (m.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    with pytest.raises(ModelPathRefused, match="pinned revision"):
        resolve_model_path(GRANITE)


@pytest.mark.parametrize("declared", [False, True])
def test_a_chosen_cache_has_no_fallback(m, declared):
    fill(m.shared)
    install(m)
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(m.root / "empty"))
    if declared:                                                       # intact, and still not used
        m.monkeypatch.setenv("HF_HUB_CACHE", str(m.shared))
    with pytest.raises(ModelPathRefused, match="doctor"):
        resolve_model_path(GRANITE)


def test_the_owned_cache_comes_first_and_an_intact_declared_one_replaces_it_when_it_is_damaged(m, caplog):
    """A service of 4.4.1 keeps HF_HUB_CACHE in its definition: what worked before the upgrade still works."""
    fill(m.shared)
    install(m)
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.shared))
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))
    (m.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    with caplog.at_level(logging.WARNING, logger="memory_os_v4"):
        assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    assert provision.PROVISION_COMMAND in caplog.text
    damage_weights = (m.shared / FOLDER / "snapshots" / PINNED / "model.safetensors").resolve()
    damage_weights.write_bytes(bytes(len(FILES["model.safetensors"])))
    with pytest.raises(ModelPathRefused, match="pinned revision"):     # both damaged: the owned one is named
        resolve_model_path(GRANITE)


def test_the_other_models_stay_where_hugging_face_puts_them(m):
    """A service declares the owned cache in HF_HUB_CACHE; a reranker chosen by the operator is not looked up in it."""
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.owned))
    assert provision.hub_cache_setting() == m.shared
    m.monkeypatch.setenv("HF_HOME", str(m.root / "hf"))
    assert provision.hub_cache_setting() == m.root / "hf/hub"
    m.monkeypatch.setenv("HF_HUB_CACHE", str(m.root / "mine"))
    assert provision.hub_cache_setting() == m.root / "mine"
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(m.root / "mine"))    # the catalogue model alone is there
    assert provision.hub_cache_setting() == m.root / "hf/hub"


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


def test_serve_says_that_it_does_not_start_the_onnx_encoder(m, serving):
    """4.5.0: never a silent return to PyTorch, whose vectors replace those of the store."""
    from memory_os_v4 import onnx_embed
    fill(m.shared)
    assert not any("ONNX" in notice for notice in serving()["notices"])
    m.monkeypatch.setenv("MEMORY_V4_EMBED_MODEL", onnx_embed.MODEL_NAME)
    result = serving()
    assert [notice for notice in result["notices"] if "experimental ONNX encoder" in notice and "encoded again" in notice]
    assert result["env"]["MEMORY_V4_EMBED_MODEL"] == GRANITE


def test_serve_uses_the_owned_cache_and_until_then_the_one_it_always_used(m, serving):
    from memory_os_v4.ops.serve import ServeRefused
    with pytest.raises(ServeRefused, match="resources_missing"):
        serving()
    fill(m.shared)
    assert serving()["env"]["HF_HUB_CACHE"] == str(m.shared)           # the server copies from it when it starts
    m.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(m.root / "mine"))
    with pytest.raises(ServeRefused, match="resources_missing"):
        serving()                                                      # a chosen cache is provisioned by a command
    m.monkeypatch.delenv("MEMORY_V4_MODEL_CACHE")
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
    assert resolve_model_path(GRANITE).startswith(str((m.root / "hub").resolve()))
    plan = provision.plan()
    assert plan["copy_bytes"] and provision.apply(plan)["ready"] and resolve_model_path(GRANITE)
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
