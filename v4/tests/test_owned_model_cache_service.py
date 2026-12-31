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
from owned_cache_fixture import (FOLDER, NEW_MAIN, PINNED, REAL_APPLY, REAL_PLAN, Upstream, fill, inventory, shared_hub, use_home,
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
    result = install(c, profile="semantic", **kwargs)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    assert result["ok"] and document["EnvironmentVariables"]["HF_HUB_CACHE"] == str(c.owned)
    document["EnvironmentVariables"]["HF_HUB_CACHE"] = str(c.shared)
    path.write_bytes(plistlib.dumps(document, sort_keys=False))
    shutil.rmtree(c.owned)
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
def test_quickstart_recognises_an_installation_on_the_shared_cache_and_gives_it_its_own_copy(c):
    install_as_441(c)
    before, shared = Path(c.system.service["path"]).read_bytes(), inventory(c.shared)
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["service"]["state"] == "owned"
    assert plan["provision"]["cache_dir"] == str(c.owned) and plan["provision"]["local_copy_from"] == str(c.shared)
    assert any(notice.startswith("model_cache_shared") for notice in plan["notices"])
    result = install(c, profile="semantic")
    assert result["ok"] and Path(c.system.service["path"]).read_bytes() == before      # the definition is not touched
    assert inventory(c.shared) == shared and provision.cache_state(c.owned) == "ready" and check(c).status == "PASS"


@pytest.mark.parametrize("installed, exported", [(True, False), (True, True), (False, True)])
@pytest.mark.parametrize("where", ["default", "custom"])
def test_quickstart_never_writes_the_model_into_a_shared_cache(c, installed, exported, where):
    if where == "custom":
        c.shared.parent.rename(c.root / "ml")
        c.shared = c.root / "ml/hub"
        c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    if installed:
        install_as_441(c)
    shutil.rmtree(c.shared)
    if exported:
        c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    upstream = Upstream(provision.catalog())
    c.monkeypatch.setattr(provision, "opener", lambda: upstream)
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["provision"]["cache_dir"] == str(c.owned) and plan["provision"]["download_bytes"] > 0
    with pytest.raises(qs.QuickstartError, match="(?i)download"):
        qs.apply_install(plan, c.settings, home=c.home, run=c.system)
    qs.apply_install(plan, c.settings, home=c.home, run=c.system, download_approved=True)    # (no relay to probe here)
    assert not c.shared.exists() and provision.cache_state(c.owned) == "ready"


def test_a_shared_cache_named_by_the_shell_is_only_a_source(c):
    c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    assert install(c, profile="semantic")["ok"]
    assert definition(c)["EnvironmentVariables"]["HF_HUB_CACHE"] == str(c.owned)


def test_a_chosen_cache_is_written_in_the_definition_with_the_variable_that_chose_it(c):
    chosen = c.root / "chosen"
    c.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(chosen))
    assert install(c, profile="semantic")["ok"]
    env = definition(c)["EnvironmentVariables"]
    assert env["HF_HUB_CACHE"] == env["MEMORY_V4_MODEL_CACHE"] == str(chosen) and not c.owned.exists()
    assert check(c).status == "PASS" and "(configured, the service definition)" in check(c).detail
    assert prepare(c, profile="semantic")["service"]["state"] == "owned"
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
    assert service_of(c)["state"] == "owned"
    shutil.rmtree(c.home / ".cache")
    path = Path(c.system.service["path"])                                          # written by 4.4.1: one variable only
    document = plistlib.loads(path.read_bytes())
    del document["EnvironmentVariables"]["MEMORY_V4_MODEL_CACHE"]
    path.write_bytes(plistlib.dumps(document))
    assert service_of(c)["state"] == "owned" and prepare(c, profile="semantic")["service"]["state"] == "owned"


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
@pytest.mark.parametrize("dots", [False, True])
def test_the_printed_repair_is_accepted_and_keeps_the_installation(c, capsys, backend, state, dots):
    """The commands are EXECUTED as printed, on an installation that holds data; launchctl is only compared. ``dots``
    (Codex, round 2, point 5): the definition names its cache with ``..``, which ``--cache-dir`` refuses."""
    from memory_os_v4.ops import cli
    if dots:
        (c.shared.parent / "x").mkdir()
        c.shared = Path(os.path.join(c.shared.parent, "x/../hub"))
    install_as_441(c, backend=backend)
    plant_data(c)
    before, data = definition(c), data_inventory(c)
    if state == "emptied":
        shutil.rmtree(c.home / ".cache")
        upstream = Upstream(provision.catalog())
        c.monkeypatch.setattr(provision, "opener", lambda: upstream)
    found = check(c)
    assert found.status == ("WARN" if state == "intact" else "FAIL") and ".." not in found.hint
    assert "uninstall" not in found.hint and "quickstart" not in found.hint
    commands = [shlex.split(command) for command in re.findall(r"`([^`]+)`", found.hint)]
    assert commands[0][:2] == ["memory-os-admin", "provision"] and commands[0][-2:] == ["--cache-dir", str(c.owned)]
    extra = ["--download-approved"] if state == "emptied" else []
    assert cli.main(commands[0][1:] + extra) == 0 and '"ready": true' in capsys.readouterr().out
    if state == "emptied":
        assert commands[1:] == [["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{c.settings.service_label}"]]
    assert definition(c) == before and data_inventory(c) == data and check(c).status == "PASS"
    if dots:
        c.monkeypatch.setenv("HF_HUB_CACHE", str(c.shared))
    assert service_of(c)["state"] == "owned"
    plan = prepare(c, profile="semantic", backend=backend)
    assert plan["service"]["state"] == "owned" and plan["provision"]["cache_dir"] == str(c.owned)


@pytest.mark.parametrize("name", ["with space", "$(touch pwned)", "quote'd", "`id`", "a;b"])
def test_every_printed_path_is_one_literal_argument(c, name):
    strange = c.root / name
    install(c, profile="semantic")
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    document["EnvironmentVariables"]["MEMORY_V4_MODEL_CACHE"] = str(strange)
    path.write_bytes(plistlib.dumps(document))
    shutil.rmtree(c.owned)
    found = check(c)
    assert found.status == "FAIL" and shlex.quote(str(strange)) in found.hint
    assert str(strange) not in found.hint.replace(shlex.quote(str(strange)), "")
    fill(strange, ref=NEW_MAIN)
    assert shlex.quote(str(strange / FOLDER)) in check(c).hint


@pytest.mark.parametrize("wrong", ["other-revision", "unreadable"])
def test_r2_6_the_state_of_the_owned_cache_does_not_hide_an_intact_installation(c, wrong):
    install_as_441(c)
    model = fill(c.owned, ref=NEW_MAIN if wrong == "other-revision" else PINNED)
    blob = next((model / "snapshots").rglob("model.safetensors")).resolve()
    if wrong == "unreadable":
        blob.chmod(0)
    try:
        plan = prepare(c, profile="semantic")
        assert plan["ok"] and plan["service"]["state"] == "owned"
        assert plan["provision"]["cache_dir"] == str(c.shared) and plan["provision"]["ready"]
        c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
        assert service_of(c)["state"] == "owned"
        found = check(c)                                                           # it starts, and the repair is said
        assert found.status == "WARN" and "still loads" in found.detail and "aside" in found.hint
        conflict = prepare(c, profile="lexical")
        assert "setup_profile_conflict" in conflict["blocker_codes"]
        assert "service_foreign" not in conflict["blocker_codes"]
    finally:
        blob.chmod(0o600)


# ------------------------------------------------------------------------------------------------ Codex, round 3
def typed(c, monkeypatch, hint, *extra) -> int:
    """Type the printed ``provision`` command in a terminal that knows nothing of the service."""
    from memory_os_v4.ops import cli
    words = shlex.split(re.findall(r"`([^`]+)`", hint)[0])
    with monkeypatch.context() as terminal:
        for name in ("HF_HUB_CACHE", "HF_HOME", "MEMORY_V4_MODEL_CACHE"):
            terminal.delenv(name, raising=False)
        while "=" in words[0]:
            terminal.setenv(*words.pop(0).split("=", 1))
        assert words[0] == "memory-os-admin"
        return cli.main(words[1:] + list(extra))


@pytest.mark.parametrize("wish", ["other", "default", "empty"])
def test_r3_3_a_choice_that_the_installed_service_would_ignore_is_refused(c, wish):
    """The definition of 4.4.x is kept: filling the chosen folder and answering ok would be a lie."""
    install_as_441(c)
    path = Path(c.system.service["path"])
    before, chosen = path.read_bytes(), c.root / "chosen" if wish == "other" else c.owned
    c.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", "" if wish == "empty" else str(chosen))
    plan = prepare(c, profile="semantic")
    assert not plan["ok"] and "model_cache_conflict" in plan["blocker_codes"] and plan["service"]["state"] == "owned"
    with pytest.raises(qs.QuickstartError, match="model_cache_conflict"):
        qs.apply_install(plan, c.settings, home=c.home, run=c.system, download_approved=True)
    assert path.read_bytes() == before and not chosen.exists()
    assert service_of(c)["state"] == "owned"                                       # still ours to uninstall
    if wish == "empty":
        return
    document = plistlib.loads(before)                                              # the first way out that is printed
    document["EnvironmentVariables"].update(HF_HUB_CACHE=str(chosen), MEMORY_V4_MODEL_CACHE=str(chosen))
    path.write_bytes(plistlib.dumps(document))
    assert prepare(c, profile="semantic")["ok"]
    path.write_bytes(before)                                                       # and the second one
    c.monkeypatch.delenv("MEMORY_V4_MODEL_CACHE")
    assert prepare(c, profile="semantic")["ok"]


def test_r3_3_the_default_folder_chosen_explicitly_stays_declared_and_recognised(c):
    c.monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", str(c.owned))
    assert install(c, profile="semantic")["ok"]
    assert definition(c)["EnvironmentVariables"]["MEMORY_V4_MODEL_CACHE"] == str(c.owned)
    assert prepare(c, profile="semantic")["ok"]
    c.monkeypatch.delenv("MEMORY_V4_MODEL_CACHE")                                  # another terminal
    plan = prepare(c, profile="semantic")
    assert plan["ok"] and plan["service"]["state"] == "owned"
    c.monkeypatch.setattr(qs, "_install_journals", lambda root: [])
    assert service_of(c)["state"] == "owned"


@pytest.mark.parametrize("through", ["HF_HUB_CACHE", "HF_HOME"])
@pytest.mark.parametrize("name", ["old", "old disk's"])
def test_r3_4_the_repair_names_the_source_that_only_the_service_knows(c, monkeypatch, capsys, through, name):
    old = c.root / name / "hub"
    old.parent.mkdir()
    c.shared.rename(old)
    c.shared = old
    c.monkeypatch.setenv("HF_HUB_CACHE", str(old))
    install(c, profile="semantic")
    c.monkeypatch.delenv("HF_HUB_CACHE")
    shutil.rmtree(c.owned)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    del document["EnvironmentVariables"]["HF_HUB_CACHE"]
    document["EnvironmentVariables"][through] = str(old if through == "HF_HUB_CACHE" else old.parent)
    path.write_bytes(plistlib.dumps(document))
    before, found = inventory(old), check(c)
    assert found.status == "WARN" and f"HF_HUB_CACHE={shlex.quote(str(old))} memory-os-admin" in found.hint
    assert "--download-approved" not in found.hint
    assert typed(c, monkeypatch, found.hint) == 0 and '"downloaded_bytes": 0' in capsys.readouterr().out
    assert provision.cache_state(c.owned) == "ready" and inventory(old) == before and check(c).status == "PASS"


@pytest.mark.parametrize("marker", [True, False])
@pytest.mark.parametrize("source", [True, False])
def test_r3_5_the_repair_of_an_incomplete_and_altered_cache_works_as_printed(c, monkeypatch, capsys, marker, source):
    install(c, profile="semantic")
    model = c.owned / FOLDER
    snapshot = model / "snapshots" / PINNED
    (snapshot / "config.json").unlink()
    (snapshot / "model.safetensors").unlink()
    (snapshot / "model.safetensors").write_bytes(b"altered")
    if not marker:
        (model / "refs/main").unlink()
    if not source:
        shutil.rmtree(c.home / ".cache")
        upstream = Upstream(provision.catalog())
        c.monkeypatch.setattr(provision, "opener", lambda: upstream)
    found = check(c)
    assert "damaged" in found.detail and found.hint.startswith(f"move {model} aside")
    assert "the next start of the service also copies it" not in found.hint        # it would refuse the altered file
    assert ("--download-approved" in found.hint) is not source
    extra = [] if source else ["--download-approved"]
    assert typed(c, monkeypatch, found.hint, *extra) == 1                          # the first step is not optional
    model.rename(c.owned / "aside")
    assert typed(c, monkeypatch, found.hint, *extra) == 0 and '"ready": true' in capsys.readouterr().out
    assert check(c).status == "PASS"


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
    assert found.status == "WARN" and "missing" in found.detail and "loaded from" in found.detail
    shutil.rmtree(c.home / ".cache")
    found = check(c)
    assert found.status == "FAIL" and f"--cache-dir {c.owned}`" in found.hint and "--download-approved" in found.hint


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
    assert found.status == "WARN" and "shared with other projects" in found.detail and "remove the link" in found.hint
    with pytest.raises(provision.ProvisionError, match="link to another cache"):
        provision.plan()
    c.owned.unlink()
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    document["EnvironmentVariables"]["MEMORY_V4_MODEL_CACHE"] = str(c.shared)      # chosen, but still shared
    path.write_bytes(plistlib.dumps(document))
    found = check(c)
    assert found.status == "WARN" and "name a folder of its own" in found.hint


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
    assert found.status == "WARN" and "plutil" not in found.hint and "the next start" in found.hint


def test_doctor_names_an_abandoned_lock(c):
    install_as_441(c)
    c.owned.mkdir(parents=True)
    held = c.owned / provision.LOCK_NAME
    held.touch()
    assert "lock" not in check(c).hint                                 # a copy may be running
    os.utime(held, (1, 1))
    assert f"remove the abandoned lock {held} and run `memory-os-admin provision" in check(c).hint


def test_doctor_survives_a_strange_definition_and_an_unreadable_cache(c):
    install_as_441(c)
    path = Path(c.system.service["path"])
    document = plistlib.loads(path.read_bytes())
    document["EnvironmentVariables"].update(MEMORY_V4_MODEL_CACHE="", MEMORY_V4_HASH_DIM=384, HF_HUB_CACHE=7)
    path.write_bytes(plistlib.dumps(document))
    found = check(c)
    assert found.status == "FAIL" and "correct that value" in found.hint
    assert "launchctl bootout" in found.hint and "launchctl bootstrap" in found.hint and "kickstart" not in found.hint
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
    monkeypatch.setenv("MEMORY_V4_MODEL_CACHE", "relative")
    assert cli.main(["setup"]) == 2 and "absolute" in capsys.readouterr().err
