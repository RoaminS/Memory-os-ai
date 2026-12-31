"""4.5.0: an engine that nobody closed is released by the garbage collector, which may run while the same thread holds the registry
of the leases. Seen on 2026-12-21: a run of the suite waited for ever in ``set_contains -> gc_collect -> finalizer -> WriterLock.close``.

Each case plays the collection at one precise moment, in a process of its own that is killed if it waits. Lexical profile, no port."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

PROGRAM = """
import gc, sys
from pathlib import Path
from memory_os_v4 import Config, MemoryV4, _winfs, writer_lock

root, moment = Path(sys.argv[1]), sys.argv[2]
gc.disable()                                    # the collection comes when this program says so, and only then


def forgotten(name):
    engine = MemoryV4(config=Config.lexical(data_dir=str(root / name)))
    engine.itself = engine                      # a cycle: only the collector takes it
    return engine.config.data_dir


def collecting(real):
    def call(*args, **kwargs):
        held.append(writer_lock._registry_lock._is_owned())
        gc.collect()
        return real(*args, **kwargs)
    return call


held, other = [], MemoryV4(config=Config.lexical(data_dir=str(root / "other"))) if moment == "close" else None
old = forgotten("old")
assert len(writer_lock._owned) == (2 if other else 1)
if moment == "open":                            # WriterLock.__init__, once the file is open
    _winfs.lock = collecting(_winfs.lock)
    other = MemoryV4(config=Config.lexical(data_dir=str(root / "other")))
elif moment == "reserve":                       # WriterLock.reserve
    writer_lock.os = type("os", (), {**vars(writer_lock.os), "dup": staticmethod(collecting(writer_lock.os.dup))})
    other = MemoryV4(config=Config.lexical(data_dir=str(root / "other")))
elif moment == "close":                         # WriterLock.close
    _winfs.unlock = collecting(_winfs.unlock)
    other.close()
assert held and held[0], held                   # it did run under the registry
gone = {path.parent.name for path in writer_lock._owned}
assert gone == ({"other"} if moment != "close" else set()), gone
with MemoryV4(config=Config.lexical(data_dir=old)) as again:        # the lease was given back, the store is whole
    assert again.store.check_integrity()
other.close()
assert not writer_lock._owned and not writer_lock._owned_ids and not writer_lock._reserved_fds
print("released")
"""


@pytest.mark.parametrize("moment", ["open", "reserve", "close"])
def test_a_forgotten_engine_collected_under_the_registry_of_the_leases_is_released(tmp_path, moment):
    source = Path(__file__).resolve().parents[1] / "src"
    done = subprocess.run([sys.executable, "-B", "-c", PROGRAM, str(tmp_path), moment], env={**os.environ, "PYTHONPATH": str(source)},
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip().endswith("released"), done.stderr[-3000:]


def test_another_thread_still_waits_for_the_registry():
    """Reentrant for one thread, exclusive between two."""
    from threading import Thread
    from memory_os_v4 import writer_lock
    got = []
    with writer_lock._registry_lock:
        thread = Thread(target=lambda: got.append(writer_lock._registry_lock.acquire(timeout=0.2)))
        thread.start()
        thread.join()
    assert got == [False]
