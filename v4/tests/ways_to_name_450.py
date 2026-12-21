"""4.5.0, Lot 4 (Codex, r5): the ways to have a caller, or another seam, in place when the body of a test begins. Not a test module:
``test_test_home_isolation`` plays it under the name of one, in a tree of its own with the real ``conftest.py`` files.

``test_lent_*``: must fail on the first line of its body, which says so; ``test_unseen_*``: must fail because its body was never
seen; ``test_fine_*``: must pass. ``REACHED``: the bodies that went on past their first line. Every one of them passes when the
check is taken out: that is what it is worth."""
import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
import functools
import sys
import threading
import types
import unittest
from unittest import mock

import pytest
import pytest_asyncio

from memory_os_v4 import authorization as auth, server

REACHED = []


def reached():
    REACHED.append(sys._getframe(1).f_code.co_name)


@contextlib.contextmanager
def local_store():
    """The witness of Codex: it names the owner after everything that comes before the call, and takes it back."""
    token = auth.principal.set(auth.LOCAL_OWNER)
    try:
        yield
    finally:
        auth.principal.reset(token)


@contextlib.asynccontextmanager
async def local_store_async():
    with local_store():
        yield


def named(function):
    @functools.wraps(function)
    def call(*args, **kwargs):
        with local_store():
            return function(*args, **kwargs)
    return call


def named_async(function):
    @functools.wraps(function)
    async def call(*args, **kwargs):
        with local_store():
            return await function(*args, **kwargs)
    return call


def plain(function):
    return functools.wraps(function)(lambda *args, **kwargs: function(*args, **kwargs))


def without_wraps(function):
    def anything():
        with local_store():
            return function()
    return anything


def without_wraps_async(function):
    async def anything():
        with local_store():
            return await function()
    return anything


def in_context(function):
    context = copy_context()
    context.run(auth.principal.set, auth.LOCAL_OWNER)
    return context.run(function)


def around(run):
    """A decorator that hands the call of the test to ``run``; the exception of the check may be lost there."""
    return lambda function: functools.wraps(function)(lambda: run(function))


# ------------------------------------------------------------------------------------------------------------- decorators
@local_store()
def test_lent_by_the_decorator_of_codex(request):
    reached()


@local_store_async()
async def test_lent_by_the_decorator_of_codex_awaited():
    reached()


@named
def test_lent_by_a_decorator(request, tmp_path):
    reached()


@named_async
async def test_lent_by_a_decorator_awaited(request):
    reached()


@without_wraps
def test_lent_without_wraps():
    reached()


@without_wraps_async
async def test_lent_without_wraps_awaited():
    reached()


@plain
@named
@plain
def test_lent_in_the_middle_of_a_stack():
    reached()


@pytest.mark.parametrize("n", [1, 2])
@named
def test_lent_and_parametrized(n):
    reached()


@pytest.mark.parametrize("n", [1, 2])
@named_async
async def test_lent_and_parametrized_awaited(n):
    reached()


@mock.patch.object(server, "dispatch", server.local_call)
def test_lent_by_mock_patch_object():
    reached()


@mock.patch.object(server, "dispatch", server.local_call)
async def test_lent_by_mock_patch_object_awaited():
    reached()


@mock.patch("memory_os_v4.server._dispatch", new=lambda *a: {"ok": True})
def test_lent_by_mock_patch():
    reached()


@mock.patch.dict(vars(server), call_tool=server.local_call)
def test_lent_by_mock_patch_dict():
    reached()


@mock.patch.object(server, "dispatch", autospec=True)
def test_lent_by_an_autospec(dispatch):
    reached()


def patched(*change):
    def decorate(function):
        @functools.wraps(function)
        def call():
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(*change)
                return function()
        return call
    return decorate


@patched(server, "dispatch", server.local_call)
def test_lent_by_monkeypatch_as_a_decorator():
    reached()


@patched(server, "local_call", lambda *a: {"ok": True})
def test_lent_by_another_local_call():
    reached()


@patched(auth, "principal", ContextVar("other", default=auth.LOCAL_OWNER))
def test_lent_by_another_default():
    reached()


@patched(auth, "_caller_refusal", lambda needed: None)
def test_lent_by_a_refusal_that_refuses_nobody():
    reached()


@patched(auth, "refusal", lambda name: None)
def test_lent_by_another_refusal():
    reached()


@patched(server, "authorization", types.SimpleNamespace(refusal=lambda name: None, principal=auth.principal))
def test_lent_by_another_authorization_in_the_server():
    reached()


@patched(server._MemoryServer, "_refusal", lambda self, handlers, message: None)
def test_lent_by_another_refusal_of_the_operations():
    reached()


@patched(server.server, "_refusal", lambda handlers, message: None)
def test_lent_by_another_refusal_on_the_mcp_server():
    reached()


def on_the_server(value):
    """``value`` as the ``_refusal`` of the MCP server itself, taken away afterwards whatever the version of pytest."""
    def decorate(function):
        @functools.wraps(function)
        def call():
            vars(server.server)["_refusal"] = value
            try:
                return function()
            finally:
                vars(server.server).pop("_refusal", None)
        return call
    return decorate


@on_the_server(types.MethodType(lambda self, handlers, message: None, server.server))
def test_lent_by_another_function_bound_to_the_mcp_server():
    reached()


@on_the_server(types.MethodType(server._MemoryServer._refusal, object.__new__(server._MemoryServer)))
def test_lent_by_the_refusal_of_another_mcp_server():
    reached()


@on_the_server(None)
def test_lent_by_no_refusal_on_the_mcp_server():
    reached()


@patched(server, "_selfcheck", lambda entry=server._selfcheck: in_context(entry))
def test_lent_by_an_entry_of_the_product_that_was_wrapped():
    reached()


@patched(server.dispatch, "__code__", server.local_call.__code__)
def test_lent_by_the_code_of_another_function():
    reached()


@patched(server, "dispatch", types.FunctionType(server.dispatch.__code__, {**vars(server), "_dispatch": server.local_call}, "dispatch"))
def test_lent_by_the_same_code_among_other_names():
    reached()


@patched(sys.modules["memory_os_v4"], "server", types.SimpleNamespace(dispatch=server.local_call))
def test_lent_by_another_server_in_the_package():
    reached()


@mock.patch.dict(sys.modules)
@around(lambda function: (sys.modules.pop("memory_os_v4.authorization"), function()))
@named
def test_lent_with_the_module_hidden():
    reached()


# ------------------------------------------------------------------------------ the exception of the check, or its call, displaced
def twice(function):
    @functools.wraps(function)
    def call():
        function()                      # the first time as nobody
        with local_store():
            function()
    return call


@twice
def test_lent_the_second_time():
    pass


def swallowed(function, *args):
    with contextlib.suppress(BaseException):
        function(*args)


@around(lambda function: swallowed(named(function)))
def test_lent_and_swallowed():
    reached()


def expected(function):
    with pytest.raises(BaseException):  # noqa: B017, PT011
        named(function)()


@around(expected)
def test_lent_and_expected_to_fail():
    reached()


@pytest.mark.xfail
@named
def test_lent_under_xfail():
    reached()


@pytest.mark.xfail(strict=True)
@named
def test_lent_under_a_strict_xfail():
    reached()


def retried(function):
    for run in (named(function), function):
        with contextlib.suppress(BaseException):
            run()


@around(retried)
def test_lent_then_tried_again():
    pass


@around(in_context)
def test_lent_by_a_context():
    reached()


def in_a_thread(function):
    thread = threading.Thread(target=swallowed, args=(in_context, function))
    thread.start()
    thread.join()


@around(in_a_thread)
def test_lent_in_a_thread():
    reached()


def in_a_pool(function):
    with ThreadPoolExecutor(1) as pool:
        pool.submit(in_context, function).exception()


@around(in_a_pool)
def test_lent_in_a_pool():
    reached()


@around(lambda function: in_context(lambda: asyncio.run(function())))
async def test_lent_in_a_loop_of_its_own():
    reached()


def in_a_task(function):
    @functools.wraps(function)
    async def call():
        context = copy_context()
        context.run(auth.principal.set, auth.LOCAL_OWNER)
        await asyncio.get_running_loop().create_task(function(), context=context)
    return call


@in_a_task
async def test_lent_in_a_task():
    reached()


def after_a_step(function):
    """The coroutine is made as nobody and begins later, when somebody is."""
    @functools.wraps(function)
    async def call():
        body = function()
        await asyncio.sleep(0)
        with local_store():
            await body
    return call


@after_a_step
async def test_lent_between_the_call_and_the_start():
    reached()


# ---------------------------------------------------------------------------------------------------------------- classes
def every_method(cls):
    for name, value in list(vars(cls).items()):
        if name.startswith("test"):
            setattr(cls, name, (named_async if asyncio.iscoroutinefunction(value) else named)(value))
    return cls


@every_method
class TestDecorated:
    def test_lent_by_the_decorator_of_the_class(self):
        reached()

    async def test_lent_by_the_decorator_of_the_class_awaited(self):
        reached()


class Meta(type):
    def __new__(mcs, name, bases, space):
        return super().__new__(mcs, name, bases, {k: named(v) if k.startswith("test") else v for k, v in space.items()})


class TestMeta(metaclass=Meta):
    def test_lent_by_the_metaclass(self):
        reached()


class TestSetup:
    def setup_method(self):
        self.token = auth.principal.set(auth.LOCAL_OWNER)

    def teardown_method(self):
        auth.principal.reset(self.token)

    def test_lent_by_setup_method(self):
        reached()


class CaseTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(local_store())

    def test_lent_by_setUp(self):
        reached()


class CaseDecoratedTest(unittest.TestCase):
    @named
    def test_lent_to_a_method_of_a_case(self):
        reached()


class CaseClassTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(local_store())

    def test_lent_by_setUpClass(self):
        reached()


class CaseAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        auth.principal.set(auth.LOCAL_OWNER)

    async def test_lent_by_asyncSetUp(self):
        reached()


# --------------------------------------------------------------------------------------------------------------- fixtures
@pytest.fixture
def lending():
    with local_store():
        yield


@pytest.fixture(scope="class")
def replaced():
    with mock.patch.object(server, "dispatch", server.local_call):
        yield


@pytest_asyncio.fixture
async def lending_async():
    token = auth.principal.set(auth.LOCAL_OWNER)
    yield
    auth.principal.reset(token)


@pytest_asyncio.fixture
async def factory():
    """The loop makes every task in a context of the owner."""
    def make(loop, coroutine, context=None, **options):
        other = (context or copy_context()).copy()
        other.run(auth.principal.set, auth.LOCAL_OWNER)
        return asyncio.Task(coroutine, loop=loop, context=other, **options)
    loop = asyncio.get_running_loop()
    loop.set_task_factory(make)
    yield
    loop.set_task_factory(None)


@pytest.fixture
def wrapped_item(request):
    request.node.obj = named(request.node.obj)


@pytest.mark.usefixtures("lending")
def test_lent_by_usefixtures():
    reached()


@pytest.mark.usefixtures("lending")
class TestUsing:
    async def test_lent_by_usefixtures_of_the_class(self):
        reached()


def test_lent_by_getfixturevalue(request, lending_by_name):
    reached()


@pytest.fixture
def lending_by_name(request):
    request.getfixturevalue("lending")


async def test_lent_by_an_asynchronous_fixture(lending_async):
    reached()


async def test_lent_by_a_task_factory(factory):
    reached()


def test_lent_by_a_fixture_that_wraps_the_test(wrapped_item):
    reached()


@pytest.mark.usefixtures("replaced")
class TestReplaced:
    def test_lent_by_a_fixture_of_the_class(self):
        reached()


# ------------------------------------------------------------------------------------------------- a body that is not seen
def body():
    REACHED.append("body")


test_unseen_under_another_name = named(body)
test_unseen_partial = functools.partial(body)
exec("def test_unseen_made_by_exec():\n    REACHED.append('exec')")


@around(lambda function: None)
def test_unseen_because_never_called():
    reached()


# ------------------------------------------------------------------------------------------------------------- what is asked
def test_fine():
    pass


@pytest.mark.skip(reason="synthetic")
def test_fine_skipped_by_a_mark():
    raise AssertionError


async def test_fine_awaited(request):
    """A docstring stays one."""
    assert request.node.begun_as_nobody is True and auth.principal.get() is None
    [answer] = await server.call_tool("memory_status", {})
    assert "caller_undefined" in answer.text


@plain
@pytest.mark.parametrize("n", [1, 2])
def test_fine_decorated(n):
    assert server.dispatch("memory_status", {})["code"] == "caller_undefined"


@on_the_server(server.server._refusal)
def test_fine_with_the_refusal_of_the_mcp_server_put_back_where_it_was():
    """What ``monkeypatch`` leaves with the pytest of the CI (9.0.2)."""
    assert server.dispatch("memory_status", {})["code"] == "caller_undefined"


@mock.patch.dict("os.environ", {"SYNTHETIC": "1"})
def test_fine_with_a_patch_of_something_else():
    import os
    assert os.environ["SYNTHETIC"] == "1"


def test_fine_because_the_body_asks():
    assert "unknown tool" in server.local_call("no_such_tool", {})["error"]
    with local_store(), mock.patch.object(server, "dispatch", server.local_call):
        assert auth.principal.get() is auth.LOCAL_OWNER
        test_fine()


@around(lambda function: threading.Thread(target=function).run())
def test_fine_in_the_same_thread():
    pass


class CaseFineTest(unittest.TestCase):
    def setUp(self):
        self.ready = True

    def test_fine_in_a_case(self):
        assert self.ready

    @unittest.skip("synthetic")             # during the call: no exception, a mark says it before
    def test_unseen_skipped_by_unittest(self):
        raise AssertionError

    def test_fine_skipped_in_its_body(self):
        self.skipTest("synthetic")


class CaseFineAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def test_fine_in_an_asynchronous_case(self):
        assert auth.principal.get() is None


@around(lambda function: pytest.skip("synthetic"))
def test_unseen_skipped_by_a_decorator():
    raise AssertionError


@pytest.mark.xfail(strict=True)
def test_fine_expected_failure():
    raise AssertionError


def test_fine_and_no_lent_body_went_on():
    assert [name for name in REACHED if name.startswith("test_lent")] == []
