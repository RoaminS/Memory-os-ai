"""4.5.0, Lot 0: a FAKE system account for the tests of the R1 guard (a helper, not a test module).

``bench.e2e.r1_guard`` protects the production paths of the REAL account, read from the password database whatever ``HOME``
says: it must, and is not changed. Its tests therefore looked at the operator's own directories. Here ``pwd`` is replaced in that
ONE module, by the tests only: the guard runs as it is and protects a throwaway account, different from ``HOME``.

Not reached: the child processes (the launcher and the system verifier read the real account, as they must).
"""
import os
import pwd
from types import SimpleNamespace

from bench.e2e import r1_guard

REAL_PWD = r1_guard.pwd
assert REAL_PWD is pwd                        # the guard asks the password database, nothing else


def fake_account(monkeypatch, tmp_path_factory):
    """The home of the fake account: an existing, empty directory of its own."""
    home = tmp_path_factory.mktemp("system-account")

    def getpwuid(uid):
        assert uid == os.getuid(), uid        # the account of the running user, never another
        return SimpleNamespace(pw_dir=str(home))
    monkeypatch.setattr(r1_guard, "pwd", SimpleNamespace(getpwuid=getpwuid))
    return home
