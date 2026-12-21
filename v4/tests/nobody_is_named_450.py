"""4.5.0, Lot 4 (Codex, r4, r5): when the first line of the body of a test runs, nobody is named and the seam is the product's.

The check IS the first statement of the body. pytest already rewrites the source of every test file when it imports it (for the
``assert``); the call of :func:`begin` is written there at the same time, at the head of every function whose name begins with
``test``. Nothing runs between it and the body: not a decorator, a fixture, a hook, a loop, another thread or context, whatever
they are called, and it is made again each time that the body is entered. (A profile function would see one entry, in one
thread, or slow down the whole test.)

Closed: a test that fails the check fails, even if a decorator or ``xfail`` swallows its exception. One whose body was never
seen to begin (a function of another name behind the test, one made by ``exec`` or in a file that pytest does not rewrite,
``--assert=plain``) fails too, and says so, whatever pytest would call it: passed, skipped, XPASS, or XFAIL, an error of its setup or
of its teardown that ``xfail`` would hide included (:func:`_never_seen`). Once the call has begun there is no exception, not even for
a decorator that skips (``unittest.skip``: write ``pytest.mark.skip``). What is said BEFORE the call stays out, for then no body
runs: a skip (a mark, a fixture), and an ``xfail`` (``run=False``, ``pytest.xfail`` in a fixture).

What the body does next is a request that its reader sees: ``server.local_call``, ``local_owner_450``, a ``with`` or a patch of its
own. Out of reach: code written to deceive this very check (it can replace :func:`begin`), and a thread that changes the seam
while the body runs. That the check was not taken away is told by the tests of its presence, WHEN THEY RUN: one in each
of ``v4/tests``, ``s4`` and ``tests``; a run of other tests alone, with ``--noconftest``, says nothing.

Used by the two ``conftest.py`` of the suites, one module object for both. Not a test module."""
from __future__ import annotations

import ast
import sys
import types
import unittest

from _pytest.assertion import rewrite
import pytest

NAME = "nobody_is_named_450"
_NOW: list = [None]         # the item whose call is running
_LEFT_BY: list = []         # who left a caller in place, as far as it was seen
# What a call goes through, by module, and the entries that name their caller themselves (``test_authorization_450`` compares them
# with its inventory): a function that is not the one written there under this name is not the product's.
SEAM = {"authorization": ("_caller_refusal", "refusal", "operation_refusal", "route_refusal"),
        "server": ("dispatch", "_dispatch", "call_tool", "local_call", "_selfcheck", "_run_stdio", "_MemoryServer._refusal", "_MemoryServer._handle_request",
                   "_MemoryServer._handle_notification")}


# ---------------------------------------------------------------------------------------------------------- in the source
def _written(tree: ast.Module) -> None:
    """``import nobody_is_named_450 as @nobody`` after the docstring and the ``__future__``, and the first statement of each test."""
    tests = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")]
    for node in tests:
        call = ast.Expr(ast.Call(ast.Attribute(ast.Name("@nobody", ast.Load()), "begin", ast.Load()), [ast.Constant(node.name)], []))
        place = 1 if ast.get_docstring(node, clean=False) is not None else 0
        node.body.insert(place, ast.fix_missing_locations(ast.copy_location(call, node.body[0])))
    if tests:
        place = 1 if ast.get_docstring(tree, clean=False) is not None else 0
        while place < len(tree.body) and isinstance(tree.body[place], ast.ImportFrom) and tree.body[place].module == "__future__":
            place += 1
        named = ast.copy_location(ast.Import([ast.alias(NAME, "@nobody")]), tree.body[place])
        tree.body.insert(place, ast.fix_missing_locations(named))


def install() -> None:
    """Once per process, before any test file is imported; the files that pytest keeps rewritten get a name of their own."""
    real = rewrite.rewrite_asserts

    def rewrite_asserts(tree, *args, **kwargs):
        _written(tree)
        return real(tree, *args, **kwargs)
    rewrite.rewrite_asserts = rewrite_asserts
    rewrite.PYC_TAIL = "-nobody450" + rewrite.PYC_TAIL


# ------------------------------------------------------------------------------------------------------------- in the body
def _put_back(owner, name) -> bool:
    """Whether ``owner`` has no ``name`` of its own, or its very method, bound to it: what ``monkeypatch`` leaves there when it undoes
    a replacement (pytest 9.0, which the CI plays; 9.2 takes it away)."""
    left = vars(owner).get(name)
    return left is None and name not in vars(owner) or (
        type(left) is types.MethodType and left.__self__ is owner and left.__func__ is vars(type(owner)).get(name))


def _named_already() -> str | None:
    """Who a call of the product would pass for, here and now, without having said it; None: nobody, as in a new process."""
    package = sys.modules.get("memory_os_v4")
    modules = {name: sys.modules.get(f"memory_os_v4.{name}") for name in SEAM}
    for name, module in modules.items():
        if getattr(package, name, None) is not module:
            return f"another module in place of memory_os_v4.{name}"
        for path in SEAM[name] if module is not None else ():
            function = module
            for part in path.split("."):
                function = vars(function).get(part)
            code = getattr(function, "__code__", None)
            if (getattr(function, "__globals__", None) is not vars(module) or function.__qualname__ != path
                    or (code.co_qualname, code.co_filename) != (path, module.__file__)):
                return f"something else in place of memory_os_v4.{name}.{path}"
    authorization, server = modules.values()
    if server is not None and (vars(server).get("authorization") is not authorization or type(server.server) is not server._MemoryServer
                               or not all(_put_back(server.server, path.rpartition(".")[2]) for path in SEAM["server"])):
        return "something else in place of memory_os_v4.server.authorization, or of its MCP server"
    if authorization is not None and authorization._caller_refusal(None) is None:       # the seam itself, asked
        return f"a caller ({authorization.principal.get()!r})"
    return None


def begin(name: str) -> None:
    """The first statement of the body of ``name``; does nothing when it is not the test being run (a test called by another)."""
    __tracebackhide__ = True
    item = _NOW[0]
    if item is None or name != getattr(item, "originalname", None):
        return
    found = _named_already()
    if found is not None:
        who = _LEFT_BY[0] if _LEFT_BY else "a decorator, a hook, a fixture of the session, a module imported or an earlier test"
        item.begun_as_nobody = False
        item.named_by_others = (f"{item.nodeid} begins with {found}, left by {who}: say who calls in the call itself "
                                "(server.local_call, local_owner_450)")
        pytest.fail(item.named_by_others, pytrace=False)
    if item.begun_as_nobody is None:
        item.begun_as_nobody = True


# -------------------------------------------------------------------------------------------------- the hooks of the conftests
@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef):
    """For the message only: which fixture named a caller (pytest shows one of the whole session to the root alone)."""
    nobody = _named_already() is None
    if nobody:
        _LEFT_BY.clear()
    yield
    if nobody and _named_already() is not None:
        _LEFT_BY.append(f"the fixture {fixturedef.argname!r} ({fixturedef.func.__module__})")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """The test being run, for :func:`begin`."""
    item.begun_as_nobody, item.named_by_others, _NOW[0] = None, None, item
    yield
    _NOW[0] = None
    authorization = sys.modules.get("memory_os_v4.authorization")
    if not _LEFT_BY and authorization is not None and authorization._caller_refusal(None) is None:
        _LEFT_BY.append(f"the test {item.nodeid}")


def _never_seen(item, call, report) -> bool:
    """Whether ``report`` would let through a test whose body was not seen to begin."""
    if report.failed or getattr(item, "begun_as_nobody", None) is not None:
        return False
    if report.when == "call":
        return True
    # Nothing to say of an ordinary setup or teardown: the call is judged, or does not come. An error that ``xfail`` hides is one.
    said = (pytest.skip.Exception, pytest.xfail.Exception, unittest.SkipTest)
    return hasattr(report, "wasxfail") and not isinstance(call.excinfo.value if call.excinfo is not None else None, said)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    """The verdict, after everything that could swallow the exception of :func:`begin`, or call a body that was not seen
    otherwise than failed (a decorator, ``xfail``)."""
    outcome = yield
    report = outcome.get_result()
    wrong = getattr(item, "named_by_others", None) if report.when == "call" else None
    if wrong is None and _never_seen(item, call, report):
        wrong = (f"{item.nodeid}: the body of {getattr(item, 'originalname', item.name)} was never seen to begin, so that nothing says that "
                 "nobody was named: write the test as a function of that name, in a test file, without --assert=plain"
                 + (f"; {type(call.excinfo.value).__name__} came first ({report.when}): {call.excinfo.value}" if call.excinfo else "")
                 + ("; to skip it, say so before the call: pytest.mark.skip" if report.when == "call" and report.skipped
                    and not hasattr(report, "wasxfail") else ""))
    if wrong is not None:
        report.outcome, report.longrepr = "failed", wrong
        vars(report).pop("wasxfail", None)
