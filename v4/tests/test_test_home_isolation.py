"""Exercise the v4-specific pytest entry point without any model or transport."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

isolation = sys.modules['memory_home_isolation_pytest']
assert Path.home() != isolation.REAL_HOME  # Also required during collection.


def test_home_is_private():
    assert Path.home() != isolation.REAL_HOME
    assert Path.home().is_dir()
    assert os.environ['HOME'] == os.environ['USERPROFILE'] == str(Path.home())
    assert os.environ['XDG_CONFIG_HOME'] == str(Path.home() / '.config')


def test_v4_config_with_confcutdir_keeps_shared_guard(tmp_path):
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    env.pop('PYTEST_ADDOPTS', None)
    command = [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
               '-c', str(root / 'v4/pyproject.toml'), '--confcutdir=' + str(root / 'v4'),
               '--basetemp=' + str(tmp_path / 'subtest'),
               str(Path(__file__).resolve()) + '::test_home_is_private']
    result = subprocess.run(command, cwd=root / 'v4', env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '1 passed' in result.stdout


# ------------------------------------------------------------------------------- 4.5.0, Lot 4 (Codex, r4): nobody is named in a test
def test_this_test_began_with_nobody_named(request):
    """Fails when the check of ``nobody_is_named_450`` is gone, whatever took it away. Also in ``s4`` and in ``tests``. It tells
    only when it runs: a run of other tests alone, without the conftests, is not covered."""
    assert request.node.begun_as_nobody is True


ME = "from memory_os_v4 import authorization, server\n"
SET = "authorization.principal.set(authorization.LOCAL_OWNER)"
PLAYED = "\ndef test_it():\n    server.dispatch('memory_status', {})\n"
AWAITED = "\nasync def test_it():\n    await server.call_tool('memory_status', {})\n"
# A manager that names the owner and stays open, as the aid of the tests was until r4, under another name.
HELPER = "import contextlib\n" + ME + "@contextlib.contextmanager\ndef owner():\n    " + SET + "\n    yield\ndef ready():\n    " + SET + "\n"
AMBIENT = "import pytest\nfrom helper import owner as identity\n" + ME + "@pytest.fixture(autouse=True)\ndef ambient():\n    with identity():\n        yield\n"
WITNESSES = {       # what is put in place (file: source), and who the message must name
    "the witness of Codex": ({"helper.py": HELPER, "test_new.py": AMBIENT + PLAYED}, "the fixture 'ambient' (test_new)"),
    "the same, awaited": ({"helper.py": HELPER, "test_new.py": AMBIENT + AWAITED}, "the fixture 'ambient' (test_new)"),
    "a helper called by a fixture": ({"helper.py": HELPER, "test_new.py": "import pytest\nimport helper as h\n" + ME
                                      + "@pytest.fixture(autouse=True)\ndef made():\n    h.ready()\n" + PLAYED}, "the fixture 'made'"),
    "a fixture of the session": ({"sub/conftest.py": "import pytest\n" + ME + "@pytest.fixture(scope='session', autouse=True)\n"
                                  "def for_all():\n    " + SET + "\n    yield\n", "sub/test_new.py": ME + PLAYED}, "a fixture of the session"),
    "an asynchronous fixture": ({"test_new.py": "import pytest_asyncio\n" + ME + "@pytest_asyncio.fixture(autouse=True)\nasync def later():\n    "
                                 + SET + "\n    yield\n" + AWAITED}, "the fixture 'later'"),
    "an asynchronous fixture that returns": ({"test_new.py": "import pytest_asyncio\n" + ME + "@pytest_asyncio.fixture\nasync def later():\n    "
                                              + SET + "\nasync def test_it(later):\n    await server.call_tool('memory_status', {})\n"},
                                             "the fixture 'later'"),
    "pytest_runtest_setup": ({"sub/conftest.py": ME + "def pytest_runtest_setup(item):\n    " + SET, "sub/test_new.py": ME + PLAYED}, "a hook"),
    "pytest_runtest_call, after ours": ({"sub/conftest.py": "import pytest\n" + ME + "@pytest.hookimpl(tryfirst=True)\ndef pytest_runtest_call(item):\n    "
                                         + SET, "sub/test_new.py": ME + PLAYED}, "a hook"),
    "pytest_pyfunc_call": ({"sub/conftest.py": ME + "def pytest_pyfunc_call(pyfuncitem):\n    " + SET, "sub/test_new.py": ME + PLAYED}, "a hook"),
    "setup_module": ({"test_new.py": ME + "def setup_module():\n    " + SET + "\n" + PLAYED}, "'_xunit_setup_module_fixture"),
    "the import of a module": ({"test_new.py": ME + SET + "\n" + PLAYED}, "a module imported"),
    "the test before": ({"test_a.py": ME + "def test_before():\n    " + SET + "\n", "test_new.py": ME + PLAYED}, "test_a.py::test_before"),
    "a hook that plays the test itself": ({"sub/conftest.py": "import pytest\n" + ME + "@pytest.hookimpl(tryfirst=True)\ndef pytest_pyfunc_call(pyfuncitem):\n"
                                           "    token = " + SET + "\n    try:\n        pyfuncitem.obj()\n    finally:\n"
                                           "        authorization.principal.reset(token)\n    return True\n", "sub/test_new.py": ME + PLAYED}, "a hook"),
    "a hook around the call": ({"sub/conftest.py": "import pytest\nfrom helper import owner\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_call(item):\n"
                                "    with owner():\n        yield\n", "sub/helper.py": HELPER, "sub/test_new.py": ME + PLAYED}, "a hook"),
    "a hook that wraps the tests at their collection": ({"sub/conftest.py": "from helper import owner\ndef pytest_collection_modifyitems(items):\n    for item in items:\n"
                                                         "        item.obj = owner()(item.obj)\n", "sub/helper.py": HELPER.replace("LOCAL_OWNER)\n    yield",
                                                         "LOCAL_OWNER)\n    yield\n    authorization.principal.set(None)"),
                                                         "sub/test_new.py": ME + PLAYED}, "a decorator, a hook"),
    "a hook that replaces runtest": ({"sub/conftest.py": ME + "def pytest_itemcollected(item):\n    item.runtest = lambda: (" + SET + ", item.obj())\n",
                                      "sub/test_new.py": ME + PLAYED}, "a hook"),
    "a hook that makes the item": ({"sub/conftest.py": "import pytest\nfrom helper import owner\ndef pytest_pycollect_makeitem(collector, name, obj):\n"
                                    "    if name == 'test_it':\n        return pytest.Function.from_parent(collector, name=name, callobj=owner()(obj))\n",
                                    "sub/helper.py": HELPER, "sub/test_new.py": ME + PLAYED}, "a decorator, a hook"),
    "a plugin of the conftest": ({"sub/conftest.py": "import sys\nimport helper\ndef pytest_itemcollected(item):\n    manager = item.config.pluginmanager\n"
                                  "    if not manager.is_registered(helper):\n        manager.register(helper)\n", "sub/helper.py": ME
                                  + "def pytest_runtest_setup(item):\n    " + SET, "sub/test_new.py": ME + PLAYED}, "a hook"),
    "a finalizer of the test before": ({"test_a.py": ME + "def test_before(request):\n    request.addfinalizer(lambda: " + SET + ")\n",
                                        "test_new.py": ME + PLAYED}, "an earlier test"),
    "the default of a parameter": ({"test_new.py": ME + "def test_it(owner=" + SET + "):\n    server.dispatch('memory_status', {})\n"}, "a module imported"),
    "the parameters of a test": ({"test_new.py": ME + "def pytest_generate_tests(metafunc):\n    " + SET + "\n" + PLAYED}, "a hook"),
    "an asynchronous fixture of the module": ({"test_new.py": "import pytest_asyncio\n" + ME + "@pytest_asyncio.fixture(scope='module', loop_scope='module', autouse=True)\n"
                                               "async def later():\n    " + SET + "\n    yield\n" + AWAITED}, "the fixture 'later'"),
    "a test decorated in another file": ({"test_a.py": "from helper import owner\n" + ME + "@owner()" + PLAYED, "helper.py": HELPER.replace(
        "LOCAL_OWNER)\n    yield", "LOCAL_OWNER)\n    yield\n    authorization.principal.set(None)"), "test_new.py": "from test_a import test_it\n"}, "a decorator"),
    "a file whose assertions are not rewritten": ({"helper.py": HELPER, "test_new.py": '"""PYTEST_DONT_REWRITE"""\n' + AMBIENT + PLAYED}, "the fixture 'ambient'"),
    "local_call in place of dispatch": ({"test_new.py": "import pytest\n" + ME + "@pytest.fixture(autouse=True)\ndef calls(monkeypatch):\n"
                                         "    monkeypatch.setattr(server, 'dispatch', lambda *a: server.local_call(*a))\n" + PLAYED}, "the fixture 'calls'"),
    "local_call itself, by a module": ({"test_new.py": ME + "server.dispatch = server.local_call\n" + PLAYED}, "a module imported"),
    "another default": ({"test_new.py": "import contextvars\nimport pytest\n" + ME + "@pytest.fixture(autouse=True)\ndef default(monkeypatch):\n"
                         "    monkeypatch.setattr(authorization, 'principal', contextvars.ContextVar('p', default=authorization.LOCAL_OWNER))\n"
                         + PLAYED}, "the fixture 'default'"),
}


def written(tmp_path):
    """Where the new pytest may write: its own guard refuses the rest of the real HOME, and P1 on Linux keeps ``tmp_path``
    under it."""
    folder = tmp_path / "tree/.local-qualification"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def suite(tmp_path, files, *options, folder="v4/tests", keep=False):
    """A tree of its own with the REAL ``conftest.py`` files and these tests, played by a new pytest: (code, output). ``keep``:
    with the files that Python and pytest write beside the sources."""
    root, tree = Path(__file__).resolve().parents[2], tmp_path / "tree"
    for name in ("conftest.py", "scripts/test_home_guard.py", "tests/conftest.py", "v4/tests/conftest.py", "v4/tests/secret_guard_430.py",
                 "v4/tests/local_owner_450.py", "v4/tests/nobody_is_named_450.py"):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, tree / name)
    for name, source in files.items():
        (tree / folder / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / folder / name).write_text(source, encoding="utf-8")
    (tree / "pytest.ini").write_text("[pytest]\nasyncio_mode = auto\n", encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(root / "v4/src")}
    env.pop("PYTEST_ADDOPTS", None)
    if keep:
        env.pop("PYTHONDONTWRITEBYTECODE")
    done = subprocess.run([sys.executable, *(() if keep else ("-B",)), "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", "-c", str(tree / "pytest.ini"),
                           "--rootdir", str(tree), "--basetemp", str(written(tmp_path) / "base"), *(option.format(conftest=tree / "v4/tests/conftest.py") for option in options),
                           str(tree / folder)], cwd=tree, env=env, capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout + done.stderr


@pytest.mark.parametrize("name", WITNESSES)
def test_a_caller_lent_to_a_test_makes_it_fail_whatever_lent_it(tmp_path, name):
    files, who = WITNESSES[name]
    code, output = suite(tmp_path, files)
    assert code == 1 and "test_new.py::test_it begins with" in output and "PASSED" not in output.replace("PASSED v4/tests/test_a.py::test_before", ""), output
    assert who in output, output


def ways(tmp_path, folder):
    """``ways_to_name_450`` played: {the name of a test: (what it did, its message)}; a parametrized test once by case."""
    from xml.etree import ElementTree
    source = (Path(__file__).resolve().parent / "ways_to_name_450.py").read_text(encoding="utf-8")
    _, output = suite(tmp_path, {"test_ways.py": source}, "--junitxml", str(written(tmp_path) / "ways.xml"), folder=folder)
    played = {}
    for case in ElementTree.parse(written(tmp_path) / "ways.xml").iter("testcase"):      # noqa: S314 - written by the pytest above
        failure = case.find("failure")
        played[case.get("name")] = ("failed", failure.get("message", "") + (failure.text or "")) if failure is not None else (
            "skipped" if case.find("skipped") is not None else "error" if case.find("error") is not None else "passed", "")
    return source, output, played


@pytest.mark.parametrize("folder", ["v4/tests", "tests"])
def test_the_body_of_a_test_never_begins_with_somebody_named(tmp_path, folder):
    """Codex, r5: what names a caller, or replaces the seam, between any check made before the call and the body."""
    source, output, played = ways(tmp_path, folder)
    wrong = {}
    for name, (did, message) in played.items():
        kind = name.split("_")[1]
        if (did, {"lent": "begins with ", "unseen": "was never seen to begin", "fine": ""}[kind] in message) != (
                ("failed", True) if kind != "fine" else (did if did in ("passed", "skipped") else "passed", True)):
            wrong[name] = (did, message[:300])
    assert wrong == {} and set(re.findall(r"def (test_\w+)", source)) == {name.split("[")[0] for name in played} - {
        "test_unseen_under_another_name", "test_unseen_partial"}, (wrong, output[-3000:])


@pytest.mark.parametrize("folder", ["v4/tests", "tests"])
def test_a_test_that_says_who_calls_in_its_call_passes_and_an_entry_that_forgets_it_fails(tmp_path, folder):
    code, output = suite(tmp_path, {"test_new.py": """import json
import pytest
from memory_os_v4 import authorization, server

@pytest.fixture
def played():
    return server.local_call("no_such_tool", {})

def test_said(played, request):
    assert "unknown tool" in played["error"] and request.node.begun_as_nobody
    assert "unknown tool" in server.local_call("no_such_tool", {})["error"]

async def test_awaited(request):
    assert request.node.begun_as_nobody
    [answer] = await server.call_tool("memory_status", {})
    assert json.loads(answer.text)["code"] == "caller_undefined"

def test_an_entry_that_forgets():
    assert getattr(server, "dis" + "patch")("memory_status", {}).get("code") != "caller_undefined"
"""}, folder=folder)
    assert code == 1 and "1 failed, 2 passed" in output and "FAILED" in output and "test_an_entry_that_forgets" in output, output


PRESENT = {"test_present.py": "def test_present(request):\n    assert request.node.begun_as_nobody is True\n"}


@pytest.mark.parametrize("name,files,options,code", [
    ("nothing", {}, (), 0),
    ("a conftest below with hooks of the same names", {"sub/conftest.py": "import pytest\ndef pytest_runtest_call(item):\n    pass\n"
                                                       "@pytest.hookimpl(hookwrapper=True)\ndef pytest_fixture_setup(fixturedef):\n    yield\n",
                                                       "sub/test_below.py": PRESENT["test_present.py"]}, (), 0),
    ("the plugins that have a name", {}, ("-p", "no:memory-home-isolation", "-p", "no:memory-secret-guard", "-p", "no:conftest"), 0),
    ("its path as a plugin", {}, ("-p", "no:{conftest}"), (1, 4)),      # refused by pytest itself since 9.2; before, seen
    ("files imported otherwise", {}, ("--import-mode=importlib",), 0),
    ("assertions left as they are", {}, ("--assert=plain",), 1),
    ("a body in a file that pytest does not rewrite", {"helper.py": "def test_far():\n    pass\n", "test_far.py": "from helper import test_far\n"}, (), 1),
    ("no conftest at all", {}, ("--noconftest",), 1),
    ("unregistered by a conftest below", {"sub/conftest.py": "def pytest_itemcollected(item):\n    manager = item.config.pluginmanager\n"
                                          "    for name, plugin in list(manager.list_name_plugin()):\n"
                                          "        if name.replace(chr(92), '/').endswith('v4/tests/conftest.py') and plugin:\n            manager.unregister(plugin)\n",
                                          "sub/test_below.py": PRESENT["test_present.py"]}, (), 1)])
def test_the_check_is_never_taken_away_in_silence(tmp_path, name, files, options, code):
    """What would disable it makes the test of its presence fail (one in each of ``v4/tests``, ``s4`` and ``tests``)."""
    got, output = suite(tmp_path, {**PRESENT, **files}, *options)
    assert got in (code if isinstance(code, tuple) else (code,)), output
    assert code == 0 or any(said in output for said in ("begun_as_nobody", "cannot be disabled via -p", "was never seen to begin")), output


STATUSES = """import functools
import unittest
import pytest
from memory_os_v4 import authorization as auth

class Named:
    def __call__(self, function):
        @functools.wraps(function)
        def anything(*args, **kwargs):
            token = auth.principal.set(auth.LOCAL_OWNER)
            try:
                return function(*args, **kwargs)
            finally:
                auth.principal.reset(token)
        return anything

@pytest.fixture
def broken_before():
    raise RuntimeError("setup")

@pytest.fixture
def broken_after():
    yield
    raise RuntimeError("teardown")

@pytest.fixture
def excluded():
    pytest.xfail("said by a fixture")

{lend}
def test_passes():
    pass

{lend}
def test_fails():
    raise AssertionError("known")

{lend}
def test_skips():
    pytest.skip("inside")

{lend}
def test_says_xfail():
    pytest.xfail("inside")

@pytest.mark.xfail(reason="known")
{lend}
def test_xfailed():
    raise AssertionError("known")

@pytest.mark.xfail(reason="known", strict=True)
{lend}
def test_xfailed_strict():
    raise AssertionError("known")

@pytest.mark.xfail(reason="known", raises=AssertionError)
{lend}
def test_xfailed_raises():
    raise AssertionError("known")

@pytest.mark.xfail(reason="known")
{lend}
def test_xpassed():
    pass

@pytest.mark.xfail(reason="known", strict=True)
{lend}
def test_xpassed_strict():
    pass

@pytest.mark.xfail(reason="known")
{lend}
def test_xfailed_and_teardown(broken_after):
    raise AssertionError("known")

@pytest.mark.xfail(reason="known")
def test_setup_hidden(broken_before):
    pass

def test_setup_error(broken_before):
    pass

{lend}
def test_teardown_error(broken_after):
    pass

@pytest.mark.skip(reason="mark")
def test_out_by_mark():
    pass

@pytest.mark.xfail(reason="known", run=False)
def test_out_not_run():
    pass

def test_out_by_a_fixture(excluded):
    pass

@unittest.skip("by unittest")
def test_out_by_a_decorator():
    pass

def stopped(by):
    def decorate(function):
        @functools.wraps(function)
        def call():
            by("before the body")
        return call
    return decorate

def broken(why):
    raise RuntimeError(why)

@pytest.mark.xfail(reason="known")
@stopped(broken)
def test_decorator_hidden():
    pass

@stopped(pytest.xfail)
def test_decorator_says_xfail():
    pass

@stopped(pytest.skip)
def test_out_by_a_decorator_of_ours():
    pass

class CaseTest(unittest.TestCase):
    @unittest.expectedFailure
    {lend}
    def test_case_expected(self):
        self.fail("known")

    @unittest.expectedFailure
    {lend}
    def test_case_unexpected(self):
        pass

    {lend}
    def test_case_skips(self):
        self.skipTest("inside")

    @unittest.skip("mark")
    def test_out_of_a_case(self):
        pass

class SetupTest(unittest.TestCase):
    def setUp(self):
        raise RuntimeError("setup")

    @unittest.expectedFailure
    def test_setup_of_a_case_hidden(self):
        pass
"""
# What pytest calls them when the body is seen to begin as nobody, by phase that is not an ordinary "passed".
SEEN = {"passes": {}, "fails": {"call": "failed"}, "skips": {"call": "skipped"}, "says_xfail": {"call": "xfailed"}, "xfailed": {"call": "xfailed"},
        "xfailed_strict": {"call": "xfailed"}, "xfailed_raises": {"call": "xfailed"}, "xpassed": {"call": "xpassed"}, "xpassed_strict": {"call": "failed"},
        "xfailed_and_teardown": {"call": "xfailed", "teardown": "xfailed"}, "teardown_error": {"teardown": "failed"},
        "case_expected": {"call": "xfailed"}, "case_unexpected": {"call": "failed"}, "case_skips": {"call": "skipped"}}
ALWAYS = {"setup_hidden": {"setup": "failed"}, "setup_error": {"setup": "failed"}, "setup_of_a_case_hidden": {"call": "failed"},
          "decorator_hidden": {"call": "failed"}, "decorator_says_xfail": {"call": "failed"},
          "out_by_a_decorator": {"call": "failed"}, "out_by_a_decorator_of_ours": {"call": "failed"}, "out_of_a_case": {"call": "failed"},
          "out_by_mark": {"setup": "skipped"}, "out_not_run": {"setup": "xfailed"}, "out_by_a_fixture": {"setup": "xfailed"}}
RECORD = """import json, os
def pytest_runtest_logreport(report):
    said = ("x" if hasattr(report, "wasxfail") else "") + {"passed": "passed", "failed": "failed", "skipped": "skipped"}[report.outcome]
    said = {"xskipped": "xfailed", "xpassed": "xpassed"}.get(said, said)
    if said != "passed":
        with open(os.environ["STATUSES"], "a", encoding="utf-8") as out:
            out.write(json.dumps([report.nodeid.split("::")[-1][5:], report.when, said, str(report.longrepr)]) + "\\n")
"""


@pytest.mark.parametrize("unseen", ["seen", "lent", "--assert=plain", "another file"])
def test_no_status_of_pytest_lets_through_a_body_that_was_not_checked(tmp_path, monkeypatch, unseen):
    """Codex, r6: XFAIL did. Every status, by phase: with the check played, each test keeps its own; with a caller lent, or with
    a body that does not carry the check, whatever would not be a failure becomes one. Only what is said before the call stays out."""
    import json
    record = written(tmp_path) / "statuses.jsonl"
    monkeypatch.setenv("STATUSES", str(record))
    source = STATUSES.replace("{lend}", "" if unseen == "seen" else "@Named()")
    files = {"sub/conftest.py": RECORD, "sub/test_new.py": source}
    if unseen == "another file":            # its functions, cases and fixtures are written in a file that pytest does not rewrite
        files.update({"sub/helper.py": source, "sub/test_new.py": "from helper import *\n"})
    code, output = suite(tmp_path, files, *(["--assert=plain"] if unseen == "--assert=plain" else []))
    got, why = {}, {}
    for name, when, said, text in map(json.loads, record.read_text(encoding="utf-8").splitlines()):
        got.setdefault(name, {})[when] = said
        why[name, when] = text
    expected = dict(ALWAYS)
    for name, seen in SEEN.items():         # after a body that was never seen, xfail hides no error of the teardown either
        after = {when: said if unseen == "lent" else "failed" for when, said in seen.items() if when == "teardown"}
        expected[name] = seen if unseen == "seen" else {"call": "failed", **after}
    expected = {name: phases for name, phases in expected.items() if phases}
    assert code == 1, output[-4000:]
    assert {name: (got.get(name), expected.get(name)) for name in {*got, *expected} if got.get(name) != expected.get(name)} == {}
    if unseen != "seen":
        said = "begins with a caller" if unseen == "lent" else "was never seen to begin"
        kept = {"fails", "xpassed_strict", "case_unexpected"} if unseen != "lent" else set()       # failures of their own already
        assert [name for name in SEEN if name not in kept and said not in why[name, "call"]] == [], why
    assert "RuntimeError came first (setup): setup" in why["setup_hidden", "setup"]
    for name in ("out_by_a_decorator", "out_by_a_decorator_of_ours", "out_of_a_case"):
        assert "to skip it, say so before the call: pytest.mark.skip" in why[name, "call"], why[name, "call"]
    assert "pytest.mark.skip" not in why["decorator_hidden", "call"]


def test_a_skip_is_not_let_through_by_another_test_of_the_same_name(tmp_path):
    """Codex, r7: a skip said in a body imported from a file that pytest does not rewrite, beside a method of the same name."""
    helper = ("import functools, pytest\nfrom memory_os_v4 import authorization as auth\ndef lent(function):\n    @functools.wraps(function)\n"
              "    def call():\n        token = auth.principal.set(auth.LOCAL_OWNER)\n        try:\n            return function()\n        finally:\n"
              "            auth.principal.reset(token)\n    return call\n@lent\ndef test_skips():\n    pytest.skip('after its first line')\n")
    code, output = suite(tmp_path, {"helper.py": helper, "test_new.py":
                                    "from helper import test_skips\nclass TestLocal:\n    def test_skips(self):\n        pass\n"})
    assert code == 1 and "test_new.py::test_skips: the body of test_skips was never seen to begin" in output and "1 failed, 1 passed" in output, output


def test_a_file_that_pytest_kept_rewritten_without_the_check_is_not_used(tmp_path):
    for options, code in ((("--noconftest",), 1), ((), 0)):
        got, output = suite(tmp_path, PRESENT, *options, keep=True)
        assert got == code, output
        kept = sorted(path.name for path in (tmp_path / "tree/v4/tests/__pycache__").glob("test_present*"))
        assert len(kept) == 1 and "nobody450" not in kept[0]      # written by the first run; the second has a name of its own
