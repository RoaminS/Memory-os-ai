"""4.5.0, Lot 1: the owned model cache on a disk that fills up DURING the copy (``ENOSPC``, injected: no real disk is
filled).

The other negatives of the lot are in ``test_owned_model_cache``: altered cache (``a_damaged_owned_cache_is_refused``,
``r3_5``), links (``a_linked_destination``, ``r2_3``, ``r2_4``), erased marker (``a_lost_marker``). There, the full disk
was a refusal BEFORE the copy or a failed activation; here the write itself fails: the first byte, the middle of a
file, the marker written last, or the flush to the disk.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from memory_os_v4.model_loading import resolve_model_path
from memory_os_v4.ops import cli, provision
from owned_cache_fixture import (FILES, FOLDER, GRANITE, PINNED, fill, inventory, shared_hub, use_home,
                                 use_synthetic_model)

FIRST, TOTAL = len(next(iter(FILES.values()))), sum(map(len, FILES.values()))
MARKER = Path(FOLDER, "refs", "main")


@pytest.fixture
def m(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    use_home(monkeypatch, home)
    use_synthetic_model(monkeypatch, tmp_path)
    monkeypatch.setattr(provision, "opener", lambda: pytest.fail("no network without a download to make"))
    shared = shared_hub(home)
    fill(shared)
    return SimpleNamespace(home=home, shared=shared, owned=home / ".local/share/memory-os/models/hf-cache")


class FullDisk:
    """``room`` bytes are left for every file written by the product (``Path.open`` for writing); then ENOSPC, after
    the part that still fits, as a real disk does."""

    def __init__(self, monkeypatch, room: int):
        self.room, self.refused = room, 0
        real = Path.open
        disk = self

        def opened(path, mode="r", *args, **kwargs):
            handle = real(path, mode, *args, **kwargs)
            return handle if "r" in mode else Writer(handle)

        class Writer:
            def __init__(self, handle):
                self.handle = handle

            def write(self, data):
                fits = data[:disk.room]
                self.handle.write(fits)
                disk.room -= len(fits)
                if len(fits) < len(data):
                    self.handle.flush()
                    disk.refused += 1
                    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
                return len(data)

            def __getattr__(self, name):
                return getattr(self.handle, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()

        monkeypatch.setattr(Path, "open", opened)


def nothing_left(m) -> bool:
    """Neither the lock nor a staging folder; the marker, always written last, is absent."""
    return (all(path.name == FOLDER for path in m.owned.iterdir()) and not (m.owned / MARKER).exists()
            and not provision.in_place(m.owned, provision.catalog()))


@pytest.mark.parametrize("room", [0, FIRST + 3, TOTAL - 1, TOTAL, TOTAL + 7],
                         ids=["first-byte", "second-file", "last-byte", "marker", "half-marker"])
def test_a_disk_full_during_the_copy_of_a_starting_server_leaves_nothing_and_the_old_cache_serves(m, room):
    before = inventory(m.shared)
    with pytest.MonkeyPatch.context() as patch:
        disk = FullDisk(patch, room)
        with pytest.raises(provision.ProvisionError, match="^OSError$"):
            provision.own_local_model()
    assert disk.refused == 1 and nothing_left(m) and inventory(m.shared) == before
    # Until the marker is written, whatever was activated is never loaded: the verified old cache still serves.
    assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    assert provision.own_local_model() == "copied"                     # room again: one copy, whole and verified
    snapshot = m.owned / FOLDER / "snapshots" / PINNED
    assert {name: (snapshot / name).read_bytes() for name in FILES} == FILES
    assert (m.owned / MARKER).read_bytes() == PINNED.encode() and inventory(m.shared) == before
    assert resolve_model_path(GRANITE).startswith(str(m.owned.resolve()))


@pytest.mark.parametrize("call", [1, len(FILES), len(FILES) + 1], ids=["first-file", "last-file", "marker"])
def test_a_disk_that_is_full_only_at_the_flush_activates_nothing_unverified(m, monkeypatch, call):
    """Delayed allocation: ``write`` succeeds and ``fsync`` reports ENOSPC."""
    real, calls = os.fsync, []

    def fsync(fd):
        calls.append(fd)
        if len(calls) == call:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real(fd)
    # The flushes of the copied files only: those of the folders (POSIX) are not counted.
    monkeypatch.setattr(provision._winfs, "sync_dir", lambda path: None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(provision.os, "fsync", fsync)
        with pytest.raises(provision.ProvisionError, match="^OSError$"):
            provision.own_local_model()
    assert len(calls) == call and nothing_left(m)
    assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    assert provision.own_local_model() == "copied"


@pytest.mark.parametrize("room", [0, FIRST + 3, TOTAL], ids=["first-byte", "second-file", "marker"])
def test_a_disk_full_during_the_command_of_an_operator_is_a_refusal_not_a_crash(m, capsys, room):
    """``provision`` keeps its staging folder and writes ``PROVENANCE.json`` in it: on a full disk that write fails
    too, and must not replace the report by a traceback."""
    with pytest.MonkeyPatch.context() as patch:
        FullDisk(patch, room)
        report = provision.apply(provision.plan(resources=("granite",)))
    assert report["ok"] is False and report["code"] == "provision_failed" and report["error"] == "OSError"
    assert report["provenance_written"] is False
    assert not (m.owned / MARKER).exists() and not (m.owned / provision.LOCK_NAME).exists()
    assert resolve_model_path(GRANITE).startswith(str(m.shared.resolve()))
    with pytest.MonkeyPatch.context() as patch:
        FullDisk(patch, 0)
        assert cli.main(["provision", "--resources", "granite", "--apply"]) == 1
    assert "Traceback" not in "".join(capsys.readouterr())
    assert provision.apply(provision.plan(resources=("granite",)))["ok"] is True
