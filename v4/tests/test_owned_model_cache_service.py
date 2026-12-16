"""The owned model cache in the services: quickstart, setup, uninstall, doctor, and the installations of 4.1 to 4.4.1.

A simulated macOS host (``setup_fixture_410``) with the REAL ``provision`` and a synthetic model: the definitions, the
plans and the copies are the product's own.
"""
from __future__ import annotations

import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil

import pytest

from memory_os_v4.ops import doctor, provision, quickstart as qs, uninstall
from owned_cache_fixture import (FOLDER, NEW_MAIN, REAL_APPLY, REAL_PLAN, Upstream, fill, inventory, shared_hub, use_home,
                                 use_synthetic_model)
from setup_fixture_410 import data_inventory, install, plant_data, prepare, setup_context

pytestmark = pytest.mark.posix_only("launchd-sim")


@pytest.fixture
def c(tmp_path, monkeypatch):
    context = setup_context(tmp_path, monkeypatch)
    use_home(monkeypatch, context.home)
    use_synthetic_model(monkeypatch, tmp_path)
    monkeypatch.setattr(provision, "plan", REAL_PLAN)
    monkeypatch.setattr(provision, "apply", REAL_APPLY)
    monkeypatch.setattr(provision, "opener", lambda: pytest.fail("no network in these tests"))
    context.shared = shared_hub(context.home)
    context.owned = context.home / ".local/share/memory-os/models/hf-cache"
    context.monkeypatch = monkeypatch
    fill(context.shared)
    return context


def definition(c) -> dict:
    return plistlib.loads(Path(c.system.service["path"]).read_bytes())


def install_as_441(c, **kwargs) -> dict:
    """What 4.1.0 to 4.4.1 wrote: the same definition, with the shared cache in HF_HUB_CACHE."""
    c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    result = install(c, profile="semantic", **kwargs)
    c.monkeypatch.delenv("HF_HUB_CACHE")
    assert result["ok"] and definition(c)["EnvironmentVariables"]["HF_HUB_CACHE"] == str(c.shared)
    assert not c.owned.exists()
    return result


def service_of(c) -> dict:
    return uninstall._service(c.settings, c.home, c.python, run=c.system)


def check(c, **kwargs):
    return doctor._model_cache(c.settings, c.home, kwargs.get("profile", "semantic"), kwargs.get("source", "deployed"))


# ------------------------------------------------------------------------------------------------ new installation
def test_a_new_installation_copies_the_model_and_declares_the_owned_cache(c):
    before = inventory(c.shared)
    result = install(c, profile="semantic")
    env = definition(c)["EnvironmentVariables"]
    assert result["ok"] and env["HF_HUB_CACHE"] == str(c.owned) and Path(env["HF_HUB_CACHE"]).is_absolute()
    assert str(c.shared) not in str(env) and "HF_HOME" not in env
    assert result["paths"]["resources"]["HF_HUB_CACHE"] == str(c.owned)           # the install journal
    assert provision.cache_state(c.owned) == "ready" and inventory(c.shared) == before
    shutil.rmtree(c.home / ".cache")
    again = prepare(c, profile="semantic")
    assert again["ok"] and again["service"]["state"] == "owned" and again["provision"]["ready"]


def test_an_hf_home_of_the_shell_does_not_divert_a_new_installation(c):
    c.monkeypatch.setenv("HF_HOME", str(c.root / "ml"))
    install(c, profile="semantic")
    assert definition(c)["EnvironmentVariables"]["HF_HUB_CACHE"] == str(c.owned) and not (c.root / "ml").exists()


# ------------------------------------------------------------------------------------------------ installations of 4.4.x
def test_quickstart_recognises_an_installation_on_the_shared_cache_and_keeps_its_cache(c):
    install_as_441(c)
    before = Path(c.system.service["path"]).read_bytes()
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["service"]["state"] == "owned"
    assert plan["provision"]["cache_dir"] == str(c.shared) and plan["provision"]["ready"]
    assert any(notice.startswith("model_cache_shared") for notice in plan["notices"])
    result = install(c, profile="semantic")
    assert result["ok"] and Path(c.system.service["path"]).read_bytes() == before and not c.owned.exists()


@pytest.mark.parametrize("installed, exported", [(True, False), (True, True), (False, True)])
def test_quickstart_never_writes_the_model_into_a_shared_cache(c, installed, exported):
    if installed:
        install_as_441(c)
    shutil.rmtree(c.home / ".cache")
    if exported:
        c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    plan = prepare(c, profile="semantic")
    assert not plan["ok"] and plan["blocker_codes"] == ["model_cache_missing"] and "doctor" in plan["blockers"][0]
    with pytest.raises(qs.QuickstartError, match="model_cache_missing"):
        qs.apply_install(plan, c.settings, home=c.home, run=c.system, download_approved=True)
    assert not (c.home / ".cache").exists()


def test_a_shared_cache_chosen_by_the_shell_is_followed_and_said(c):
    c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["provision"]["cache_source"] == "HF_HUB_CACHE"
    assert any("unset HF_HUB_CACHE" in notice for notice in plan["notices"])


@pytest.mark.parametrize("state", ["intact", "emptied", "other-revision", "altered"])
def test_uninstall_recognises_an_installation_on_the_shared_cache_whatever_became_of_it(c, state):
    install_as_441(c)
    if state == "emptied":
        shutil.rmtree(c.home / ".cache")
    elif state == "other-revision":
        (c.shared / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    elif state == "altered":
        blob = next((c.shared / FOLDER / "snapshots").rglob("model.safetensors")).resolve()
        blob.write_bytes(b"x")
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])                # the definition alone must be enough
    facts = service_of(c)
    assert facts["state"] == "owned" and facts["resources"]["HF_HUB_CACHE"] == str(c.shared)


def test_uninstall_recognises_an_installation_on_the_owned_cache(c):
    install(c, profile="semantic")
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
    assert service_of(c)["state"] == "owned"
    (c.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())                # damaged: still ours
    assert service_of(c)["state"] == "owned"


@pytest.mark.parametrize("name, value", [("HF_HUB_CACHE", "relative"), ("MEMORY_V4_MODEL_CACHE", "")])
def test_an_invalid_setting_of_the_shell_does_not_make_a_service_foreign(c, name, value):
    install_as_441(c)
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
    c.monkeypatch.setenv(name, value)
    assert service_of(c)["state"] == "owned"
    assert prepare(c, profile="semantic")["service"]["state"] == "owned"


@pytest.mark.parametrize("change", ["unknown-cache", "other-variable", "other-program"])
def test_a_definition_that_differs_by_anything_else_stays_foreign(c, change):
    install_as_441(c)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    if change == "unknown-cache":
        document["EnvironmentVariables"]["HF_HUB_CACHE"] = str(c.root / "planted")
    elif change == "other-variable":
        document["EnvironmentVariables"]["MEMORY_V4_DEVICE"] = "cpu"
    else:
        document["ProgramArguments"][0] = "/usr/bin/false"
    path.write_bytes(plistlib.dumps(document))
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
    assert service_of(c)["state"] == "foreign-or-different"
    plan = prepare(c, profile="semantic")
    assert not plan["ok"] and plan["service"]["state"] == "foreign-or-different"


@pytest.mark.parametrize("backend", ["sqlite", "jsonl"])
@pytest.mark.parametrize("state", ["intact", "emptied"])
def test_the_printed_migration_changes_one_value_and_keeps_the_installation(c, capsys, backend, state):
    """The commands are EXECUTED as printed (plutil by its effect), on an installation that holds data."""
    from memory_os_v4.ops import cli
    install_as_441(c, backend=backend)
    plant_data(c)
    path = Path(c.system.service["path"])
    before, data = definition(c), data_inventory(c)
    if state == "emptied":
        shutil.rmtree(c.home / ".cache")
        upstream = Upstream(provision.catalog())
        c.monkeypatch.setattr(provision, "opener", lambda: upstream)
    found = check(c)
    assert found.status == ("WARN" if state == "intact" else "FAIL") and "shared with other projects" in found.detail
    assert "uninstall" not in found.hint and "quickstart" not in found.hint
    commands = [shlex.split(command) for command in re.findall(r"`([^`]+)`", found.hint)]
    assert [command[0] for command in commands] == ["memory-os-admin", "plutil", "launchctl", "launchctl"]
    extra = ["--download-approved"] if state == "emptied" else []
    assert cli.main(commands[0][1:] + extra) == 0 and '"ready": true' in capsys.readouterr().out
    _, verb, key, kind, value, target = commands[1]
    assert (verb, kind, target) == ("-replace", "-string", str(path)) and key == "EnvironmentVariables.HF_HUB_CACHE"
    after = plistlib.loads(path.read_bytes())
    after["EnvironmentVariables"]["HF_HUB_CACHE"] = value
    path.write_bytes(plistlib.dumps(after))
    label = f"gui/{os.getuid()}/{c.settings.service_label}"
    assert commands[2] == ["launchctl", "bootout", label]
    assert commands[3] == ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)]
    assert {k: v for k, v in after["EnvironmentVariables"].items() if k != "HF_HUB_CACHE"} == {
        k: v for k, v in before["EnvironmentVariables"].items() if k != "HF_HUB_CACHE"}
    assert value == str(c.owned) and after["ProgramArguments"] == before["ProgramArguments"]
    assert data_inventory(c) == data and check(c).status == "PASS"
    assert service_of(c)["state"] == "owned"
    plan = prepare(c, profile="semantic", backend=backend)
    assert plan["service"]["state"] == "owned" and plan["provision"]["cache_dir"] == str(c.owned)


@pytest.mark.parametrize("name", ["with space", "$(touch pwned)", "quote'd", "`id`", "a;b"])
def test_every_printed_path_is_one_literal_argument(c, name):
    strange = c.root / name
    install(c, profile="semantic")
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    document["EnvironmentVariables"]["HF_HUB_CACHE"] = str(strange)
    path.write_bytes(plistlib.dumps(document))
    found = check(c)
    assert found.status == "FAIL" and shlex.quote(str(strange)) in found.hint
    assert str(strange) not in found.hint.replace(shlex.quote(str(strange)), "")
    fill(strange, ref=NEW_MAIN)
    assert shlex.quote(str(strange / FOLDER)) in check(c).hint


def test_another_damaged_cache_does_not_stop_quickstart_on_an_intact_installation(c):
    install_as_441(c)
    fill(c.owned, ref=NEW_MAIN)                        # the default of today, not used by this installation
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["service"]["state"] == "owned" and plan["provision"]["cache_dir"] == str(c.shared)
    conflict = prepare(c, profile="lexical")
    assert "setup_profile_conflict" in conflict["blocker_codes"] and "service_foreign" not in conflict["blocker_codes"]


# ------------------------------------------------------------------------------------------------ doctor
def test_doctor_passes_on_the_owned_cache_and_says_how_to_repair_it(c):
    install(c, profile="semantic")
    found = check(c)
    assert (found.status, found.area) == ("PASS", "model-cache") and "(owned, the service definition)" in found.detail
    (c.owned / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    found = check(c)
    assert found.status == "FAIL" and "other-revision" in found.detail and "aside" in found.hint
    shutil.rmtree(c.owned)
    found = check(c)
    assert found.status == "FAIL" and "missing" in found.detail
    assert f"--cache-dir {c.owned} --download-approved" in found.hint


@pytest.mark.parametrize("state", ["emptied", "other-revision"])
def test_doctor_names_the_two_incidents_on_a_shared_cache(c, state):
    install_as_441(c)
    if state == "emptied":
        shutil.rmtree(c.home / ".cache")
    else:
        (c.shared / FOLDER / "refs/main").write_bytes(NEW_MAIN.encode())
    found = check(c)
    assert found.status == "FAIL" and "will not start again" in found.detail and str(c.owned) in found.hint


def test_doctor_sees_through_an_owned_cache_that_is_a_link_to_the_shared_one(c):
    install(c, profile="semantic")
    shutil.rmtree(c.owned)
    c.owned.symlink_to(c.shared, target_is_directory=True)
    found = check(c)
    assert found.status == "WARN" and "shared with other projects" in found.detail


def test_doctor_says_nothing_of_a_model_cache_where_there_is_none(c):
    assert check(c, source="engine-default") is None
    install(c, profile="lexical")
    assert check(c, profile="lexical") is None


def test_doctor_tells_a_definition_written_by_setup_to_provision_and_restart(c):
    install_as_441(c)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    for name in ("HF_HUB_CACHE", "TRANSFORMERS_OFFLINE"):                          # ``setup`` writes neither
        del document["EnvironmentVariables"][name]
    path.write_bytes(plistlib.dumps(document))
    found = check(c)
    assert found.status == "WARN" and "plutil" not in found.hint and "launchctl kickstart -k" in found.hint


def test_doctor_survives_a_strange_definition_and_an_unreadable_cache(c):
    install_as_441(c)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    document["EnvironmentVariables"].update(MEMORY_V4_MODEL_CACHE="", MEMORY_V4_HASH_DIM=384, HF_HUB_CACHE=7)
    path.write_bytes(plistlib.dumps(document))
    found = check(c)
    assert found.status == "FAIL" and "-replace EnvironmentVariables.MEMORY_V4_MODEL_CACHE" in found.hint
    c.monkeypatch.setattr(provision, "checked_ref", lambda *a: (_ for _ in ()).throw(PermissionError(13, "denied")))
    assert provision.cache_state(c.shared) == "damaged"


def test_doctor_runs_the_check(c, monkeypatch):
    install(c, profile="semantic")
    monkeypatch.setattr(doctor, "http_get", lambda *a, **k: (0, b""))
    assert [found.status for found in doctor.run(c.settings, c.home) if found.area == "model-cache"] == ["PASS"]


# ------------------------------------------------------------------------------------------------ setup
def test_setup_always_writes_the_absolute_owned_cache(c, monkeypatch, capsys, tmp_path):
    from memory_os_v4.ops import cli
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(c.settings.token_file))
    monkeypatch.setenv("MEMORY_V4_SERVICE_LABEL", "test.memory-os")
    folder = tmp_path / "agents"
    assert cli.main(["setup", "--write-launchd", str(folder)]) == 0
    document = plistlib.loads((folder / "test.memory-os.plist").read_bytes())
    assert document["EnvironmentVariables"]["HF_HUB_CACHE"] == str(c.owned)
    assert "missing: before starting a semantic service run `memory-os-admin provision" in capsys.readouterr().out
    monkeypatch.setenv("HF_HUB_CACHE", "relative")
    assert cli.main(["setup"]) == 2 and "absolute" in capsys.readouterr().err
