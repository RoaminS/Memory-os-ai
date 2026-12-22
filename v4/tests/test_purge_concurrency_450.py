"""4.5.0, Lot 5: the purge registry written by several REAL processes at once. Lexical profile, no ML package.

Starts sub-processes: servers (each on an ephemeral loopback port), engines, purges, and holders of the registry lock, one
of them killed while it writes."""
import json
import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops.auth import write_secret_file
from memory_os_v4.purge_registry import PurgeRegistryError
from memory_os_v4.sqlite_store import MIN_SQLITE

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")
TARGET, OTHER = fx.TARGET, fx.OTHER

# argv: tests, what, then its arguments. Every worker waits for the file "go", so that they start together.
WORKER = """
import json, os, pathlib, signal, sys, time
sys.path.insert(0, sys.argv[1])
import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.ops import purge, sqlite_backup
class NoBudget:
    def __init__(self, settings): pass
    def check(self): pass
sqlite_backup.Budget = NoBudget
root, what, rest = pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
print("ready", flush=True)
while not (root / "go").exists():
    time.sleep(0.001)
if what == "open":                          # what a server does at startup, on several copies in a row
    for path in rest:
        MemoryV4(config=fx.config(path)).close()
    print(json.dumps({"ok": True}))
elif what == "purge":
    print(json.dumps(purge.purge(fx.ops_settings(root), project=rest[0], apply=True, confirm=rest[1])))
else:                                       # "hold" the lock, or be "killed" while writing under it
    path, = (root / "ops" / "purge-registry").glob("*.json")
    def fault(point):
        print("holding", flush=True)
        if what == "killed":
            os.kill(os.getpid(), signal.SIGKILL)
        time.sleep(float(rest[0]))
    registry_mod.update(path.parent, path.stem, lambda r: registry_mod.replace(r, locations=(*r.locations, "/held")), fault)
"""


@pytest.fixture
def settings(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    for name in ("MEMORY_V4_WRITE_MODE", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    settings = fx.ops_settings(tmp_path)
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        for project, item_id in ((TARGET, "a"), (OTHER, "k"), ("third", "t")):
            engine.add_episode(f"text {item_id}", project=project, item_id=item_id)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]          # its registry now lists one place
    return settings


def worker(settings, what, *arguments):
    process = subprocess.Popen([sys.executable, "-B", "-c", WORKER, str(Path(__file__).parent), str(settings.store_dir.parent),
                                what, *map(str, arguments)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert process.stdout.readline() == "ready\n", process.stderr.read()
    return process


def finish(process):
    output, errors = process.communicate(timeout=120)
    assert process.returncode == 0, errors[-1500:]
    return json.loads(output.strip().splitlines()[-1])


def copies(settings, tmp_path, label, count):
    made = [tmp_path / f"{label}-{n}" for n in range(count)]
    for path in made:
        shutil.copytree(settings.store_dir, path)
    return made


def registries(settings):
    return [registry_mod.load(p) for p in (settings.ops_dir / "purge-registry").glob("*.json")]


def opens(store_dir):
    try:
        with MemoryV4(config=fx.config(store_dir)) as engine:
            return set(engine.store.items)
    except PurgeRegistryError as exc:
        return exc.code


def test_places_recorded_by_many_processes_at_once_are_all_kept(settings, tmp_path):
    """Five processes, eight copies each: forty writes of one file, none lost."""
    groups = [copies(settings, tmp_path, f"copy{n}", 8) for n in range(5)]
    processes = [worker(settings, "open", *group) for group in groups]
    (tmp_path / "go").touch()
    for process in processes:
        finish(process)
    (registry,) = registries(settings)
    assert set(registry.locations) == {registry_mod.location_of(p) for p in (settings.store_dir, *sum(groups, []))}
    assert len(registry.entries) == 1


def test_servers_starting_during_a_purge_lose_nothing(settings, tmp_path):
    """Real servers open purged copies for the first time while the original is purged again, round after round."""
    write_secret_file(settings.token_file, b"x" * 48)
    places, projects = [], []
    for number in range(4):
        project = f"round{number}"
        with MemoryV4(config=fx.config(settings.store_dir)) as engine:
            engine.add_episode(f"text of {project}", project=project, item_id=project)
        made = copies(settings, tmp_path, project, 3)
        confirm = fx.preview(settings, project=project)["confirm"]
        (tmp_path / "go").unlink(missing_ok=True)
        purging = worker(settings, "purge", project, confirm)
        servers = [fx.start_server(settings, path, "--warm")[0] for path in made]
        (tmp_path / "go").touch()
        try:
            done = finish(purging)
            assert done["ok"], done
            deadline = time.monotonic() + 60
            known = set()
            while time.monotonic() < deadline and not {registry_mod.location_of(p) for p in made} <= known:
                assert all(server.poll() is None for server in servers)
                known = {place for registry in registries(settings) for place in registry.locations}
                time.sleep(0.02)
        finally:
            for server in servers:
                server.terminate()
            outputs = [server.communicate(timeout=30)[0].decode() for server in servers]
        assert {registry_mod.location_of(p) for p in made} <= known, outputs
        places += made
        projects.append(project)
    # Every purge is still recorded for the original, which opens; every copy opens, whatever was purged since elsewhere.
    largest = max(registries(settings), key=lambda r: len(r.entries))
    assert len(largest.entries) == 1 + len(projects)
    assert opens(settings.store_dir) == {"k", "t"}
    assert fx.preview(settings, project=OTHER)["ok"]
    for path in places:
        assert isinstance(opens(path), set), path
    # And an older copy is refused at each of these places.
    for path in (settings.store_dir, *places):
        shutil.rmtree(path)
        shutil.copytree(tmp_path / "old", path)
        assert opens(path) == "purge_registry_not_applied", path


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL")
def test_the_lock_of_a_killed_writer_is_free_and_its_half_write_is_removed(settings, tmp_path):
    (path,) = (settings.ops_dir / "purge-registry").glob("*.json")
    before = path.read_bytes()
    holder = worker(settings, "killed")
    (tmp_path / "go").touch()
    holder.communicate(timeout=60)
    assert holder.returncode == -signal.SIGKILL
    assert path.read_bytes() == before and len(list(path.parent.glob(".*.tmp"))) == 1
    started = time.monotonic()
    (copy,) = copies(settings, tmp_path, "copy", 1)
    assert opens(copy) == {"k", "t"} and fx.apply(settings, project="third")["ok"]
    assert time.monotonic() - started < registry_mod.LOCK_WAIT_S
    assert not list(path.parent.glob(".*.tmp"))
    assert any(registry_mod.location_of(copy) in r.locations for r in registries(settings))


def test_a_writer_that_holds_the_lock_too_long_is_waited_for_then_said(settings, tmp_path, monkeypatch, caplog):
    """Bounded: the purge is refused and changes nothing; a server starts, and says what it could not record."""
    (copy,) = copies(settings, tmp_path, "copy", 1)
    confirm = fx.preview(settings, project="third")["confirm"]
    holder = worker(settings, "hold", 600)
    (tmp_path / "go").touch()
    assert holder.stdout.readline() == "holding\n"
    monkeypatch.setattr(registry_mod, "LOCK_WAIT_S", 0.3)
    before, files = fx.inventory(settings), {p.name: p.read_bytes() for p in (settings.ops_dir / "purge-registry").glob("*.json")}
    try:
        result = purge_mod.purge(settings, project="third", apply=True, confirm=confirm)
        assert (result["code"], result["store_modified"]) == ("purge_registry_busy", False) and "run this again" in result["error"]
        assert opens(copy) == {"k", "t"}
        assert any("could not be recorded (purge_registry_busy)" in r.getMessage() for r in caplog.records)
    finally:
        holder.kill()
        holder.communicate(timeout=30)
    assert fx.inventory(settings) == before
    assert {p.name: p.read_bytes() for p in (settings.ops_dir / "purge-registry").glob("*.json")} == files
    assert purge_mod.purge(settings, project="third", apply=True, confirm=confirm)["ok"]      # the same command, again
    assert opens(copy) == {"k", "t"}
    shutil.rmtree(copy)
    shutil.copytree(tmp_path / "old", copy)
    assert opens(copy) == "purge_registry_not_applied"


@pytest.mark.parametrize("moment", ["after_backup", "during_stage_copy", "after_stage_verify"])
def test_a_place_that_joins_during_a_purge_is_kept_and_never_refused(settings, tmp_path, moment):
    """The two interleavings of the review, forced: the file read when the purge started is never written back."""
    (copy,) = copies(settings, tmp_path, "copy", 1)
    joined = []

    def fault(point):
        if point == moment and not joined:
            joined.append(opens(copy))
    assert fx.apply(settings, project="third", fault=fault)["ok"]
    # The original may be in two files by now, its former one (shared with the copy) and its own.
    places = [{len(r.entries) for r in registries(settings) if registry_mod.location_of(place) in r.locations}
              for place in (copy, settings.store_dir)]
    assert places[0] == {1} and max(places[1]) == 2
    assert joined == [{"k", "t"}] and opens(copy) == {"k", "t"} and opens(settings.store_dir) == {"k"}
    shutil.rmtree(copy)
    shutil.copytree(tmp_path / "old", copy)
    assert opens(copy) == "purge_registry_not_applied"


def test_a_registry_replaced_while_it_is_read_is_not_damaged(settings, monkeypatch):
    """Another process replaces the file between our open and our look at it: what was opened is a whole, earlier state."""
    (path,) = (settings.ops_dir / "purge-registry").glob("*.json")
    real, replaced = registry_mod._winfs.open, []

    def opening(name, *arguments, **more):
        fd = real(name, *arguments, **more)
        if str(name) == str(path) and not replaced:
            replaced.append(path.with_name("new"))
            replaced[0].write_bytes(path.read_bytes())
            os.chmod(replaced[0], 0o600)
            if os.name == "nt":                 # Windows refuses to replace a file that is open: what we read stays
                with pytest.raises(registry_mod._winfs.FileBusyError):
                    registry_mod._winfs.replace(replaced[0], path)
            else:
                registry_mod._winfs.replace(replaced[0], path)
        return fd
    monkeypatch.setattr(registry_mod._winfs, "open", opening)
    assert registry_mod.load(path).entries and replaced


@pytest.mark.parametrize("directory", ["purge-registry", "ops"])
@pytest.mark.parametrize("selection", [{"project": "third"}, {"item": "t", "keep": ["it's kept"]}], ids=["project", "item"])
def test_a_registry_written_but_not_synced_says_how_to_finish(settings, monkeypatch, capsys, directory, selection):
    from memory_os_v4.ops import cli
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.add_episode("third too", project="third", item_id="it's kept")
    confirm = fx.preview(settings, **selection)["confirm"]
    real, failed = registry_mod._winfs.sync_dir, []

    def sync(path, **more):
        if Path(path).name == directory and failed == [] and len(registries(settings)[0].entries) == 2:
            failed.append(path)
            raise OSError(5, "Input/output error")
        return real(path, **more)
    monkeypatch.setattr(registry_mod._winfs, "sync_dir", sync)
    result = purge_mod.purge(settings, apply=True, confirm=confirm, **selection)
    assert failed and (result["code"], result["store_modified"]) == ("purge_not_finished", False)
    assert "refuses to open" in result["error"] and opens(settings.store_dir) == "purge_registry_not_applied"
    words = shlex.split(result["finish_with"])
    assert words[:5] == ["nice", "-n", "15", "memory-os-admin", "purge"]
    for name, value in (("DIR", settings.store_dir), ("BACKUP_DIR", settings.backup_dir), ("BACKUP_KEY", settings.backup_key),
                        ("TOKEN_FILE", settings.token_file)):
        monkeypatch.setenv("MEMORY_V4_" + name, str(value))
    assert cli.main(words[4:]) == 0, capsys.readouterr().out          # the very command, as printed
    assert "t" not in opens(settings.store_dir)


def test_an_entry_recorded_meanwhile_is_never_overwritten(settings):
    (registry,) = registries(settings)
    root, place = settings.ops_dir / "purge-registry", registry_mod.location_of(settings.store_dir)
    first, second = (registry.with_entries([{**registry.entries[0], "purge_id": digit * 32}]) for digit in "12")
    assert registry_mod.decide(root, first, place) == registry
    with pytest.raises(PurgeRegistryError, match="purge_registry_conflict"):
        registry_mod.decide(root, second, place)
    registry_mod.withdraw(root, second, registry)            # not its entry: nothing is taken back
    assert registries(settings) == [first]
    registry_mod.withdraw(root, first, registry)
    assert registries(settings) == [registry]


def test_every_write_of_the_registry_goes_through_one_function():
    source = Path(registry_mod.__file__).read_text(encoding="utf-8")
    assert source.count("_winfs.replace(") == 1 and source.index("def update(") < source.index("_winfs.replace(") < source.index(
        "def decide(")
    purge = Path(purge_mod.__file__).read_text(encoding="utf-8")
    assert "registry_mod.save" not in purge and "registry_mod.update" not in purge
