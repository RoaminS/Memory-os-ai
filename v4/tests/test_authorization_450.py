"""4.5.0, Lot 4: every tool has an access class, an unclassified one is refused by default, the local owner loses nothing."""
from __future__ import annotations

import ast
from collections import Counter
import copy
from pathlib import Path
import sys

import pytest

from memory_os_v4 import Config, MemoryV4, authorization, mcp_app, models, server
from memory_os_v4.ops.durable_relay import MUTATIONS
from local_owner_450 import as_owner, call_tool_as_owner


def test_the_table_is_this_one():
    """Written again by hand: a change of class is a decision, never a side effect."""
    read = {"session_brief", "search", "get_context", "timeline", "block_get", "list_documents", "search_occurrences", "status",
            "request_status", "task_get", "task_list", "task_preview", "open_dashboard", "list_items"}
    write = {"chat_save", "add_facts", "block_set", "block_compare_and_set", "task_create", "task_update", "forget", "ingest"}
    admin = {"consolidate", "compact", "migrate_v3"}
    assert authorization.TOOL_ACCESS == {f"memory_{name}": access for names, access in (
        (read, "read"), (write, "write"), (admin, "admin")) for name in names}


def test_every_tool_is_classified_and_nothing_else_is():
    assert set(authorization.TOOL_ACCESS) == set(server.TOOL_MODELS) == set(server.TOOL_HANDLERS) and len(server.TOOL_MODELS) == 25
    for name, model in server.TOOL_MODELS.items():      # a mutation of the models is never a read
        assert (authorization.TOOL_ACCESS[name] == authorization.READ) is not issubclass(model, models.MutationIn), name
    assert {name for name, access in authorization.TOOL_ACCESS.items() if access != authorization.READ} == set(MUTATIONS)


def test_the_dispatch_is_the_only_caller_of_a_handler():
    """The seam is worth its one entry: no other code of the server takes a handler from the table to run it."""
    tree = ast.parse(Path(server.__file__).read_text(encoding="utf-8"))
    users = {function.name for function in ast.walk(tree) if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
             for node in ast.walk(function) if isinstance(node, ast.Name) and node.id == "TOOL_HANDLERS"}
    assert users == {"_dispatch"}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    made = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store")))
    monkeypatch.setattr(server, "_engine", made)
    yield made
    made.close()


def test_a_registered_but_unclassified_tool_is_refused_before_its_arguments_are_read(engine, monkeypatch):
    class Read(models.StatusIn):
        def __init__(self, **arguments):
            raise AssertionError("the arguments were read")
    ran = []
    monkeypatch.setitem(server.TOOL_MODELS, "memory_new", Read)
    monkeypatch.setitem(server.TOOL_HANDLERS, "memory_new", lambda engine, args: ran.append(1) or {"ok": True})
    for value in (None, "", "owner", "READ", ["read"]):
        if value is not None:
            monkeypatch.setitem(authorization.TOOL_ACCESS, "memory_new", value if isinstance(value, str) else tuple(value))
        answer = server.local_call("memory_new", {"x": 1})
        assert (answer["ok"], answer["code"], answer["outcome"]) == (False, "tool_unclassified", "not_started"), value
    monkeypatch.setitem(server.TOOL_MODELS, "memory_new", models.StatusIn)
    monkeypatch.setitem(authorization.TOOL_ACCESS, "memory_new", authorization.READ)
    server.local_call("memory_new", {})
    assert ran == [1]                                   # classified: served (the refusals above were the missing class)
    assert server.local_call("no_such_tool", {}) == {"ok": False, "error": "unknown tool: 'no_such_tool'"}       # unchanged


@pytest.mark.parametrize("held,allowed,denied", [
    ({"read"}, "memory_search_occurrences", "memory_block_set"), ({"read", "write"}, "memory_block_set", "memory_compact"),
    (set(), None, "memory_status"), ({"admin"}, None, "memory_status")])
def test_a_principal_gets_its_classes_and_no_other(engine, held, allowed, denied):
    arguments = {"memory_search_occurrences": {"keyword": "x"}, "memory_block_set": {"name": "n", "text": "t", "project": "p"}}
    before = dict(engine.blocks.all(project="p"))

    def held_then_given_back():
        token = authorization.principal.set(authorization.Principal("someone", frozenset(held)))
        try:
            refused = server.dispatch(denied, arguments.get(denied, {}))
            assert (refused["code"], refused["outcome"]) == ("access_denied", "not_started")
            assert engine.blocks.all(project="p") == before
            if allowed:
                assert server.dispatch(allowed, arguments[allowed]).get("code") != "access_denied"
        finally:
            authorization.principal.reset(token)
        assert authorization.principal.get() is authorization.LOCAL_OWNER
        assert all(authorization.refusal(name) is None for name in server.TOOL_MODELS)
    as_owner(held_then_given_back)


@pytest.mark.parametrize("name", sorted(server.TOOL_MODELS))
def test_each_tool_is_refused_to_a_caller_without_any_right_before_its_handler(engine, monkeypatch, name):
    ran = []
    monkeypatch.setitem(server.TOOL_HANDLERS, name, lambda *a, **k: ran.append(1) or {"ok": True})
    token = authorization.principal.set(authorization.Principal("nobody", frozenset()))
    try:
        assert server._dispatch(name, {})["code"] == "access_denied"
    finally:
        authorization.principal.reset(token)
    assert ran == []


def test_a_caller_that_no_transport_named_is_refused_everything(engine, monkeypatch):
    """The default is nobody: what a transport of tomorrow that forgets to say who calls would get."""
    import contextvars
    import json
    import anyio
    ran = []
    monkeypatch.setattr(server, "dispatch", lambda name, arguments: ran.append(name) or {"ok": True})
    empty = contextvars.Context()
    assert empty.run(authorization.principal.get) is None
    for name in (*server.TOOL_MODELS, "no_such_tool"):
        [content] = empty.run(anyio.run, server.call_tool, name, {})
        answer = json.loads(content.text)
        assert answer["ok"] is False and answer["outcome"] == "not_started"
        assert answer["code"] == ("caller_undefined" if name in server.TOOL_MODELS else "tool_unclassified"), name
    assert ran == []
    anyio.run(call_tool_as_owner, "memory_status", {})
    assert ran == ["memory_status"]


def users_of(names, folder):
    """(file, function) of every use of these names below ``folder``, called or handed over (``<module>`` outside a function)."""
    found = set()

    def visit(node, function, name):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and function == "<module>":
            function = node.name
        if getattr(node, "id", getattr(node, "attr", None)) in names or isinstance(node, ast.Constant) and node.value in names \
                or isinstance(node, ast.ImportFrom) and any(alias.name in names for alias in node.names):
            found.add((name, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function, name)
    for path in sorted(folder.rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), "<module>", path.relative_to(folder).as_posix())
    return found


def test_the_local_owner_is_named_by_the_identified_entries_only():
    """The guard once the token is verified, the stdio process, ``server.local_call``; outside the package, only a function
    named ``local_call`` (the scripts). ``dispatch`` names nobody (Codex, Lot 4 r1)."""
    named = {path.name: path.read_text(encoding="utf-8").count("principal.set(") for path in Path(server.__file__).parent.rglob("*.py")}
    assert {name: count for name, count in named.items() if count} == {"http_security.py": 1, "server.py": 2}
    tree = ast.parse(Path(server.__file__).read_text(encoding="utf-8"))
    naming = {function.name for function in ast.walk(tree) if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
              for node in ast.walk(function) if isinstance(node, ast.Attribute) and node.attr == "LOCAL_OWNER"}
    assert naming == {"_run_stdio", "local_call"}
    # and in the package ``--selfcheck`` alone uses ``local_call`` (Codex, r2): a route or a handler that did would be the
    # owner, whoever asked
    assert users_of({"local_call"}, Path(server.__file__).parent) == {("server.py", "_selfcheck")}
    root = Path(server.__file__).resolve().parents[3]
    for path in (path for folder in ("scripts", "tools", "v4/bench") for path in (root / folder).rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "principal.set(" in text:
            tree = ast.parse(text)
            inside = {id(node) for function in ast.walk(tree) if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and function.name == "local_call" for node in ast.walk(function)}
            setting = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                       and node.func.attr == "set" and getattr(node.func.value, "attr", None) == "principal"]
            assert setting and all(id(node) in inside for node in setting), path


SEAM = {"dispatch", "_dispatch", "call_tool", "_receipt_first", "local_call"}
# Every use of a name of the seam in the package: (file, function, as written). In ``server.py``, the calls in the process:
# each one is behind an entry that names its caller, or behind the refusal. In ``ops``, the clients of a server: their
# ``call_tool`` is that of an MCP session, of ``ops.auth`` (HTTP) or of a gateway over one, and the guard names the caller.
IN_THE_PROCESS = {
    ("server.py", "dispatch", "_dispatch"): 1, ("server.py", "_dispatch", "_receipt_first"): 1, ("server.py", "local_call", "dispatch"): 1,
    ("server.py", "call_tool", "dispatch"): 1, ("server.py", "call_tool", "server.call_tool"): 1,      # its registration
    ("server.py", "_selfcheck", "local_call"): 3,
}
CLIENTS_OF_A_SERVER = {
    ("ops/admin_ui.py", "rpc", "self.gateway.call_tool"): 1, ("ops/auth.py", "call_tool", "session.call_tool"): 1,
    ("ops/backup.py", "_serve_and_count", "from .auth import call_tool"): 1, ("ops/backup.py", "_serve_and_count", "call_tool"): 2,
    ("ops/hooks.py", "<module>", "from .auth import call_tool, health_ok"): 1, ("ops/hooks.py", "session_start", "call_tool"): 1,
    ("ops/sqlite_probe.py", "<module>", "from .auth import create_token, http_get, call_tool"): 1,
    ("ops/sqlite_probe.py", "probe", "call_tool"): 4, ("ops/quickstart.py", "_relay_probe", "session.call_tool"): 4,
    ("ops/durable_relay.py", "_resolved", "s.call_tool"): 1,
    ("ops/durable_relay.py", "_status", "session.call_tool"): 1, ("ops/durable_relay.py", "call", "s.call_tool"): 2,
    ("ops/durable_relay.py", "call", "session.call_tool"): 2, ("ops/relay.py", "probe_store_identity", "session.call_tool"): 1,
    ("ops/relay.py", "_serve_stdio", "server.call_tool"): 1,        # the relay's own MCP server: the registration of its handler
}


def inventory(folder):
    """How many times each function below ``folder`` uses a name of :data:`SEAM`, as written: called, handed over, renamed,
    imported (under another name, or by ``*``), or named by a string (``getattr``, ``attrgetter``)."""
    found = Counter()

    def visit(node, function, name):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and function == "<module>":
            function = node.name
        imported = [alias.name.split(".")[-1] for alias in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else ()
        string = node.value.rpartition(".")[2] if isinstance(node, ast.Constant) and isinstance(node.value, str) else None
        if getattr(node, "id", getattr(node, "attr", None)) in SEAM or string in SEAM or SEAM.union("*").intersection(imported):
            found[name, function, ast.unparse(node)] += 1
        for child in ast.iter_child_nodes(node):
            visit(child, function, name)
    for path in sorted(folder.rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), "<module>", path.relative_to(folder).as_posix())
    return found


def test_every_entry_that_plays_the_tools_in_its_own_process_is_known():
    """The inventory of the package is exactly this one: a new use, in a new function or once more in a known one, fails here
    and must say who calls. Purge, export and the migrations open the store and call no tool: they are not in it."""
    assert inventory(Path(server.__file__).parent) == IN_THE_PROCESS | CLIENTS_OF_A_SERVER
    # each of them is also looked at when the body of any test begins: one that a decorator or a fixture wrapped is not ours
    watched = sys.modules["nobody_is_named_450"].SEAM["server"]
    assert {function for name, function, _ in IN_THE_PROCESS if name == "server.py"} <= set(watched)


@pytest.mark.parametrize("source", [
    "from . import server\nasync def entry():\n    return await server.call_tool('memory_status', {})",       # the witness of Codex, r3
    "from .server import call_tool as play\nasync def entry():\n    return await play('memory_status', {})",
    "from .server import *\n", "from . import server as local\ndef entry():\n    return local.dispatch('memory_status', {})",
    "import memory_os_v4.server as local\nplay = local._dispatch", "from . import server\ndef entry():\n    play = server.dispatch\n    return play",
    "from . import server\ndef entry():\n    return getattr(server, 'call_tool')", "import operator\nplay = operator.attrgetter('server.dispatch')",
    "from . import server\ndef entry(a):\n    return server._receipt_first('memory_add_facts', a, 'engine_initializing')",
    "from . import server\ndef entry():\n    return server.local_call('memory_status', {})", "import memory_os_v4.server.dispatch"])
def test_the_inventory_sees_a_new_entry_however_it_is_written(tmp_path, source):
    (tmp_path / "entry.py").write_text(source, encoding="utf-8")
    assert {name for name, _, _ in inventory(tmp_path)} == {"entry.py"}


def unnamed(root, folders, wrapping=()):
    """Outside the package: (the uses of the server's seam that name no caller, the files of ``wrapping`` that have one, the files
    that call ``local_call`` with the older ``dispatch`` as its fallback). The server module is known by its name or by the
    one it was imported under."""
    seam, wrong, wraps, named = SEAM - {"local_call"}, [], set(), set()

    def visit(node, inside, name, modules):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "getattr" and len(node.args) == 3 \
                and getattr(node.args[1], "value", None) == "local_call":
            named.add(name)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside = inside or node.name == "local_call"
            for child in node.body:                     # not its decorators: ``@server.call_tool()`` registers
                visit(child, inside, name, modules)
            return
        if isinstance(node, ast.ImportFrom) and (seam.intersection(alias.name for alias in node.names)
                                                 or (node.module or "").split(".")[-1] == "server" and node.names[0].name == "*"):
            wrong.append((name, node.lineno))
        if isinstance(node, ast.Attribute) and node.attr in seam and not inside and ast.unparse(node.value).split(".")[-1] in modules:
            wraps.add(name) if name in wrapping else wrong.append((name, node.lineno))
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "getattr" and getattr(node.args[1], "value", None) in seam:
            wrong.append((name, node.lineno))
        for child in ast.iter_child_nodes(node):
            visit(child, inside, name, modules)
    for folder in folders:
        for path in sorted((root / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            modules = {"server", "server_module"} | {alias.asname for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                                                     for alias in node.names if alias.name.split(".")[-1] == "server" and alias.asname}
            visit(tree, False, path.relative_to(root).as_posix(), modules)
    return wrong, wraps, named


def test_every_script_and_bench_that_plays_the_tools_in_its_own_process_names_its_caller():
    """Outside the package: the server's ``dispatch``, ``_dispatch`` or ``call_tool`` only as the fallback of ``local_call``
    (a source older than 4.5.0), or inside a function of that name. One bench wraps ``dispatch`` in a server process: its
    calls come through the transport. The clients of a server (``session.call_tool``) are not calls in the process."""
    root = Path(server.__file__).resolve().parents[3]
    wrapping = {"v4/bench/e2e/resident.py"}
    wrong, wraps, named = unnamed(root, ("scripts", "tools", "v4/bench", "formal"), wrapping)
    assert wrong == []
    if (root / "scripts/run_integrity_v5_validation.py").is_file():         # a source tree, not an sdist
        assert wraps == wrapping and "v4/bench/e2e/client.py" in named and "scripts/qualify_brief_l1a.py" in named


@pytest.mark.parametrize("source", [
    "from memory_os_v4 import server\nserver.call_tool('memory_status', {})", "from memory_os_v4 import server as local\nlocal.dispatch('x', {})",
    "import memory_os_v4.server as local\nplay = local.call_tool", "from memory_os_v4.server import dispatch as play\nplay('x', {})",
    "from memory_os_v4.server import *\ndispatch('x', {})", "from memory_os_v4 import server\ngetattr(server, 'dispatch')('x', {})"])
def test_a_script_that_names_no_caller_is_seen_however_it_is_written(tmp_path, source):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/new.py").write_text(source, encoding="utf-8")
    assert unnamed(tmp_path, ("scripts",))[0]


def test_the_aid_makes_one_call_as_the_owner_and_leaves_nobody():
    import anyio
    seen = []
    nobody = authorization.principal.get
    assert as_owner(nobody) is authorization.LOCAL_OWNER and nobody() is None
    with pytest.raises(ZeroDivisionError):
        as_owner(lambda: 1 / 0)
    assert nobody() is None

    async def main():
        assert as_owner(nobody) is authorization.LOCAL_OWNER and nobody() is None
        [answer] = await call_tool_as_owner("no_such_tool", {})
        assert "unknown tool" in answer.text and nobody() is None
        [answer] = await server.call_tool("memory_status", {})
        assert "caller_undefined" in answer.text
        waiting = as_owner(anyio.sleep, 0)          # a coroutine only made there: it runs here, as nobody
        await waiting
        seen.append(nobody())
    anyio.run(main)
    assert seen == [None] and nobody() is None


def test_dispatch_names_nobody_and_local_call_names_the_owner_for_one_call(engine):
    import contextvars
    empty = contextvars.Context()
    answer = empty.run(server.dispatch, "memory_status", {})
    assert (answer["ok"], answer["code"], answer["outcome"]) == (False, "caller_undefined", "not_started")
    assert empty.run(server.local_call, "memory_status", {}).get("code") is None
    assert empty.run(authorization.principal.get) is None           # named for that call only
    reader = authorization.Principal("reader", frozenset({authorization.READ}))
    token = authorization.principal.set(reader)
    try:
        assert server.dispatch("memory_compact", {})["code"] == "access_denied"
    finally:
        authorization.principal.reset(token)


def test_the_stdio_process_names_its_owner(monkeypatch):
    import contextlib
    import contextvars
    import anyio
    seen = []

    @contextlib.asynccontextmanager
    async def stdio():
        yield None, None

    async def run(*_):
        seen.append(authorization.principal.get())
    monkeypatch.setattr(server, "stdio_server", stdio)
    monkeypatch.setattr(server.server, "run", run)
    contextvars.Context().run(anyio.run, server._run_stdio)
    assert seen == [authorization.LOCAL_OWNER]


# =================================================================================== routes and MCP operations (Codex, Lot 4 r1)
def test_a_handler_registered_again_for_a_classified_operation_has_no_class(engine, monkeypatch):
    """The SDK replaces a handler without a word: ``@server.list_resources()`` a second time, anywhere, after the server's own."""
    import anyio
    from mcp import types
    from mcp.shared.exceptions import McpError
    from mcp.shared.memory import create_connected_server_and_client_session
    ran = []

    async def session():
        authorization.principal.set(authorization.LOCAL_OWNER)
        async with create_connected_server_and_client_session(server.server) as client:
            await client.list_resources()
            monkeypatch.setitem(server.server.request_handlers, types.ListResourcesRequest,
                                server.server.request_handlers[types.ListResourcesRequest])      # given back at the end

            @server.server.list_resources()
            async def again():
                ran.append(1)
                return []
            with pytest.raises(McpError) as caught:
                await client.list_resources()
            assert (caught.value.error.code, caught.value.error.message) == (server.OPERATION_REFUSED, "operation_unclassified")
            await client.list_tools()                           # the others are still ours
    anyio.run(session)
    assert ran == []


def test_each_handler_and_each_tool_is_written_once():
    """What identity cannot tell: a second registration ABOVE ``classify_handlers``, or a key repeated in the table of the
    tools, where the last one silently wins. The class of a tool is that of its name, which its one handler carries."""
    tree = ast.parse(Path(server.__file__).read_text(encoding="utf-8"))
    registered = [ast.unparse(decorator.func) for function in ast.walk(tree) if isinstance(function, ast.AsyncFunctionDef)
                  for decorator in function.decorator_list if isinstance(decorator, ast.Call)]
    assert sorted(registered) == ["server.call_tool", "server.list_resource_templates", "server.list_resources",
                                  "server.list_tools", "server.read_resource"]
    [table] = [node.value for node in tree.body if isinstance(node, ast.AnnAssign) and node.target.id == "TOOL_HANDLERS"]
    keys = [ast.unparse(key) for key in table.keys]
    assert len(keys) == len(set(keys))
    # completed twice, by tools of their own: 25 in all, so that none replaced another
    added = [node.value.args[0] for node in tree.body if isinstance(node, ast.Expr) and ast.unparse(node.value).startswith("TOOL_HANDLERS.update(")]
    assert [ast.unparse(each) for each in added] == ["{name: _h_work for name in WORK_MODELS}",
                                                     "{mcp_app.OPEN_DASHBOARD: _h_open_dashboard, mcp_app.LIST_ITEMS: _h_list_items}"]
    assert len(keys) + len(server.WORK_MODELS) + 2 == len(server.TOOL_HANDLERS) == 25
    # read by the one call, and given to the counters by the module: nothing else of the package touches the table
    assert users_of({"TOOL_HANDLERS"}, Path(server.__file__).parent) == {("server.py", "_dispatch"), ("server.py", "<module>")}


TOKEN = "synthetic-test-token-" + "r" * 32
PORT = 18766


def test_the_tables_of_the_routes_and_of_the_operations_are_these():
    """Written again by hand, like the tools: the owner holds every class, so the local behaviour is unchanged."""
    assert authorization.ROUTE_ACCESS == {"/health": "read", "/ready": "read", "/metrics": "admin", "/mcp": "operations"}
    assert authorization.OPERATION_ACCESS == {"ping": "read", "tools/list": "read", "tools/call": "tool", "resources/list": "read",
                                              "resources/templates/list": "read", "resources/read": "read"}


@pytest.fixture
def http_app(engine, tmp_path, monkeypatch):
    """The real application of the HTTP transport, with ``/metrics``; no port (ASGI in this process)."""
    from memory_os_v4 import telemetry
    from memory_os_v4.ops.auth import write_secret_file
    token = tmp_path / "token"
    write_secret_file(token, (TOKEN + "\n").encode())        # private on Windows too
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(token))
    monkeypatch.setenv(telemetry.METRICS_ENV, "1")
    monkeypatch.setattr(server, "_metrics", None)       # set again by the build, given back after the test
    return server._build_http_app("127.0.0.1", PORT)


def test_every_route_and_every_operation_is_classified_and_nothing_else_is(http_app):
    """Fails as soon as a route, an MCP operation with a handler, or a notification handler is added without a class."""
    from memory_os_v4 import http_security
    # each path once, a plain route only reads, ``/mcp`` is the mount: a second route on a classified path fails here too
    assert sorted((route.path, type(route).__name__, sorted(getattr(route, "methods", None) or ())) for route in http_app.app.routes) == [
        ("/health", "Route", ["GET", "HEAD"]), ("/mcp", "Mount", []), ("/metrics", "Route", ["GET", "HEAD"]),
        ("/ready", "Route", ["GET", "HEAD"])]
    assert {route.path for route in http_app.app.routes} == set(authorization.ROUTE_ACCESS)
    assert [middleware.cls for middleware in http_app.app.user_middleware] == [http_security.ClassifiedRoutes]
    handled = {kind.model_fields["method"].default for kind in server.server.request_handlers}
    assert handled == set(authorization.OPERATION_ACCESS)
    assert {kind.model_fields["method"].default for kind in server.server.notification_handlers} <= set(authorization.OPERATION_ACCESS)


def test_a_route_without_a_class_is_never_served_and_a_caller_without_its_class_is_refused(http_app, monkeypatch):
    import asyncio
    import httpx
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    ran = []

    async def endpoint(request):
        ran.append(request.url.path)
        return PlainTextResponse("served")
    http_app.app.router.routes.append(Route("/new", endpoint))
    auth = {"Authorization": "Bearer " + TOKEN}

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app), base_url=f"http://127.0.0.1:{PORT}") as client:
            refused = await client.get("/new", headers=auth)
            assert (refused.status_code, refused.json()) == (404, {"error": "route_unclassified", "outcome": "not_started"})
            assert (await client.get("/new")).status_code == 401               # the token first, as before
            assert (await client.get("/nothing", headers=auth)).status_code == 404     # no route: the router's own answer
            monkeypatch.setitem(authorization.ROUTE_ACCESS, "/new", authorization.READ)
            assert (await client.get("/new", headers=auth)).status_code == 404     # its path in the table: not enough
            [middleware] = http_app.app.user_middleware
            middleware.kwargs["classes"].register(http_app.app.router.routes[-1])
            assert (await client.get("/new", headers=auth)).text == "served"
            monkeypatch.setattr(authorization, "LOCAL_OWNER", authorization.Principal("reader", frozenset({authorization.READ})))
            assert (await client.get("/health", headers=auth)).status_code == 200
            denied = await client.get("/metrics", headers=auth)
            assert (denied.status_code, denied.json()) == (403, {"error": "access_denied", "outcome": "not_started"})
    asyncio.run(main())
    assert ran == ["/new"]


def asked(application, *requests, headers=None):
    """The answers of an application (ASGI, no port) to ``(method, path)``, redirections not followed."""
    import asyncio
    import httpx

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url=f"http://127.0.0.1:{PORT}") as client:
            return [await client.request(method, path, headers=headers) for method, path in requests]
    return asyncio.run(main())


def test_the_class_is_that_of_the_route_the_router_would_run(http_app, monkeypatch):
    """The router runs the first route that takes the path AND the method, and only without one the first that takes the path
    (its 405): a classified route of another method, declared before, never lends its class to the one that runs."""
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    ran = []

    async def endpoint(request):
        ran.append(request.method + " " + request.url.path)
        return PlainTextResponse("served")
    monkeypatch.setitem(authorization.ROUTE_ACCESS, "/things/{name}", authorization.READ)
    register = http_app.app.user_middleware[0].kwargs["classes"].register
    http_app.app.router.routes += [register(Route("/things/{name}", endpoint, methods=["GET"])),
                                   Route("/things/all", endpoint, methods=["DELETE"])]
    auth = {"Authorization": "Bearer " + TOKEN}
    refused, served, other = asked(http_app, ("DELETE", "/things/all"), ("GET", "/things/all"), ("PUT", "/things/all"), headers=auth)
    assert (refused.status_code, refused.json()["error"]) == (404, "route_unclassified")
    assert served.text == "served" and other.status_code == 405
    assert ran == ["GET /things/all"]


def other(path, methods=None, ran=None):
    """A route of someone else (a mount without ``methods``), which says that it ran."""
    from starlette.responses import PlainTextResponse
    from starlette.routing import Mount, Route
    answer = PlainTextResponse("served")

    async def endpoint(request):
        ran.append(1)
        return answer

    async def app(scope, receive, send):
        ran.append(1)
        await answer(scope, receive, send)
    return Mount(path, app=app) if methods is None else Route(path, endpoint, methods=methods)


AUTH = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
REFUSED = (404, '{"error":"route_unclassified","outcome":"not_started"}')


# What the original answers: its status, and what only its body holds. ``/ready``: 503 when the source tree has changes (``build_unqualified``).
OURS = {"/health": ({200}, '"transport":"http"'), "/ready": ({200, 503}, '"encoding_profile":'), "/metrics": ({200}, "memory_os_")}


@pytest.mark.parametrize("path,methods,asking,after", [
    ("/health", ["GET"], ("GET", "/health"), "ours"), ("/health", ["GET"], ("HEAD", "/health"), "ours"),
    ("/ready", ["GET"], ("GET", "/ready"), "ours"), ("/metrics", ["GET"], ("GET", "/metrics"), "ours"),
    ("/health", ["GET", "POST"], ("GET", "/health"), "ours"), ("", None, ("GET", "/health"), "ours"), ("/mcp", None, ("GET", "/mcp/"), "ours"),
    ("/health", None, ("GET", "/health/deep"), "refused"), ("/health", ["POST"], ("POST", "/health"), "refused"),
    ("/metrics", ["DELETE"], ("DELETE", "/metrics"), "refused"), ("/mcp", ["GET"], ("GET", "/mcp"), "refused"),
    ("/ready", ["PUT", "GET"], ("PUT", "/ready"), "refused")])
def test_a_route_added_on_a_classified_path_is_never_served(http_app, path, methods, asking, after):
    """Codex, r2: the class is that of the route the server registered, the object, not that of its path. Declared before the
    original, the other one is what the router would run: refused. Declared after, the original answers, with its status and its
    body, or the other one is refused where it would not have answered."""
    routes, ran = http_app.app.router.routes, []
    added = other(path, methods, ran)

    def refused():
        [answer] = asked(http_app, asking, headers=AUTH)
        assert answer.status_code == 404 and (asking[0] == "HEAD" or answer.text == REFUSED[1])
    routes.insert(0, added)
    refused()
    routes.append(routes.pop(0))
    if after == "refused":
        refused()
    elif asking[1] == "/mcp/":      # the mount of the SDK, which only runs inside the lifespan of the application
        with pytest.raises(RuntimeError, match="Task group is not initialized"):
            asked(http_app, asking, headers=AUTH)
    else:
        [answer] = asked(http_app, asking, headers=AUTH)
        statuses, body = OURS[asking[1]]
        assert answer.status_code in statuses and answer.text != "served"
        assert body in answer.text or asking[0] == "HEAD"
        if asking[1] == "/ready":
            assert answer.json()["ready"] is (answer.status_code == 200)
            assert answer.status_code == 200 or answer.json()["reason"] == "build_unqualified"
    assert ran == []


def test_a_route_equal_to_ours_is_not_ours(http_app):
    """Starlette compares two routes by their path, endpoint and methods: the class goes by identity."""
    from starlette.routing import Route
    routes = http_app.app.router.routes
    [ours] = [route for route in routes if route.path == "/health"]
    for twin in (Route("/health", ours.endpoint), copy.copy(ours)):         # the copy shares every attribute
        assert twin == ours
        routes.insert(0, twin)
        [answer] = asked(http_app, ("GET", "/health"), headers=AUTH)
        assert (answer.status_code, answer.text) == REFUSED
        del routes[0]


@pytest.mark.parametrize("path", ["/health", "/mcp"])
def test_a_registered_route_that_was_changed_has_no_class_any_more(http_app, monkeypatch, path):
    [ours] = [route for route in http_app.app.router.routes if route.path == path]
    [classes] = [middleware.kwargs["classes"] for middleware in http_app.app.user_middleware]
    ran = []
    changed = other(path, None if path == "/mcp" else ["GET"], ran)
    asking = ("GET", path + "/" * (path == "/mcp"))
    needed = authorization.ROUTE_ACCESS[path]
    assert classes.of(ours) == needed
    for name in ("app", "handle", *(("endpoint",) if path == "/health" else ("_base_app",))):
        with monkeypatch.context() as patch:
            patch.setattr(ours, name, getattr(changed, name), raising=False)
            assert classes.of(ours) is None, name
            [answer] = asked(http_app, asking, headers=AUTH)
            assert (answer.status_code, answer.text) == REFUSED, name
        if name == "handle":            # an attribute of the class, not of the route: taken back by hand
            vars(ours).pop("handle", None)
        assert classes.of(ours) == needed, name
    if path == "/health":
        ours.methods.add("POST")        # in place: the same set, another content
        [answer] = asked(http_app, ("POST", path), headers=AUTH)
        assert (answer.status_code, answer.text) == REFUSED
    assert ran == []


def test_the_server_registers_each_path_once_and_only_what_its_table_describes(http_app):
    from starlette.routing import Mount, Route
    from memory_os_v4.http_security import RouteClasses
    [classes] = [middleware.kwargs["classes"] for middleware in http_app.app.user_middleware]
    assert {route.path: classes.of(route) for route in http_app.app.routes} == authorization.ROUTE_ACCESS
    for route in (other("/health", ["GET"], []), other("/mcp", None, [])):
        with pytest.raises(ValueError, match="no access class of its own"):
            classes.register(route)                     # a second one on the same path
        assert classes.of(route) is None
    for route in (other("/new", ["GET"], []), other("/health", ["GET", "POST"], []), other("/health", None, []),
                  other("/mcp", ["GET"], []), other("", None, [])):
        with pytest.raises(ValueError, match="no access class of its own"):
            RouteClasses().register(route)
    fresh = RouteClasses()
    nested = fresh.register(Mount("/mcp", routes=[Route("/more", lambda request: None)]))
    assert fresh.of(nested) is None                     # it carries routes that nobody classified


def test_a_default_answer_given_to_the_router_is_a_route_without_a_class(http_app):
    ran = []
    http_app.app.router.default = other("", None, ran).app
    [answer] = asked(http_app, ("GET", "/anything"), headers=AUTH)
    assert (answer.status_code, answer.text, ran) == (*REFUSED, [])


def test_no_route_is_served_when_nobody_named_the_caller(http_app):
    """The application without the guard in front of it (what a transport that forgot it would serve): nothing."""
    import contextvars
    routes = [("GET", "/health"), ("HEAD", "/health"), ("OPTIONS", "/ready"), ("GET", "/metrics"), ("GET", "/mcp/"),
              ("POST", "/mcp/"), ("DELETE", "/mcp/anything")]
    for (method, path), answer in zip(routes, contextvars.Context().run(asked, http_app.app, *routes)):
        assert answer.status_code == 403 and (method == "HEAD" or answer.json()["error"] == "caller_undefined"), (method, path)
    [bar] = contextvars.Context().run(asked, http_app.app, ("GET", "/health/"))
    assert bar.status_code == 307 and bar.content == b""        # the redirection of the router, nothing served


def test_a_notification_is_handled_only_when_it_is_classified_and_its_caller_holds_the_class(engine, monkeypatch):
    """Through a real session; a method without a handler stays "Method not found", and a task operation is an operation."""
    import anyio
    from mcp import types
    from mcp.shared.exceptions import McpError
    from mcp.shared.memory import create_connected_server_and_client_session
    ran = []

    async def moved(notification):
        ran.append(authorization.principal.get().name)

    async def tasks(request):
        ran.append("tasks")
        return types.ServerResult(types.ListTasksResult(tasks=[]))
    monkeypatch.setitem(server.server.notification_handlers, types.RootsListChangedNotification, moved)
    monkeypatch.setitem(server.server.request_handlers, types.ListTasksRequest, tasks)

    async def session(caller):
        authorization.principal.set(caller)
        async with create_connected_server_and_client_session(server.server) as client:
            await client.send_roots_list_changed()
            for request, code in ((types.ListTasksRequest(), server.OPERATION_REFUSED), (types.ListPromptsRequest(), types.METHOD_NOT_FOUND)):
                with pytest.raises(McpError) as caught:         # after the notification: the session reads them in order
                    await client.send_request(types.ClientRequest(request), types.EmptyResult)
                assert caught.value.error.code == code
    reader = authorization.Principal("reader", frozenset({authorization.READ}))
    anyio.run(session, authorization.LOCAL_OWNER)
    assert ran == []                                            # no class: the owner itself is not served
    monkeypatch.setitem(authorization.OPERATION_ACCESS, "notifications/roots/list_changed", authorization.WRITE)
    anyio.run(session, authorization.LOCAL_OWNER)
    assert ran == []                                            # its name in the table: not enough
    monkeypatch.setattr(server.server, "_classified", {**server.server._classified, types.RootsListChangedNotification: moved})
    anyio.run(session, reader)
    anyio.run(session, None)
    assert ran == []
    anyio.run(session, authorization.LOCAL_OWNER)
    assert ran == ["local-owner"]


def test_an_operation_without_a_class_is_never_handled_and_a_caller_without_its_class_is_refused(engine, monkeypatch):
    """Through a real MCP session (the SDK's own handling of each request), in memory."""
    import json
    import anyio
    from mcp import types
    from mcp.shared.exceptions import McpError
    from mcp.shared.memory import create_connected_server_and_client_session
    ran = []

    async def prompts(request):
        ran.append(1)
        return types.ServerResult(types.ListPromptsResult(prompts=[]))
    monkeypatch.setitem(server.server.request_handlers, types.ListPromptsRequest, prompts)

    async def refused(call):
        with pytest.raises(McpError) as caught:
            await call
        assert caught.value.error.code == server.OPERATION_REFUSED
        return caught.value.error.message

    async def session(caller, check):
        authorization.principal.set(caller)             # what a transport names; the session's tasks inherit it
        async with create_connected_server_and_client_session(server.server) as client:
            await check(client)

    async def status(client):       # the bare request: ``call_tool`` also lists the tools, whose refusal would hide this one's
        return await client.send_request(types.ClientRequest(types.CallToolRequest(
            params=types.CallToolRequestParams(name="memory_status", arguments={}))), types.CallToolResult)

    async def owner(client):
        assert {tool.name for tool in (await client.list_tools()).tools} == set(server.TOOL_MODELS) - mcp_app.UI_TOOLS
        assert await refused(client.list_prompts()) == "operation_unclassified"
        assert (await client.call_tool("memory_status", {})).isError is not True

    async def nobody(client):
        for call in (client.list_tools(), client.send_ping(), client.list_resources()):
            assert await refused(call) == "access_denied"
        called = await status(client)
        assert json.loads(called.content[0].text)["code"] == "access_denied"        # decided tool by tool

    async def undefined(client):
        for call in (client.list_tools(), status(client)):
            assert await refused(call) == "caller_undefined"
    anyio.run(session, authorization.LOCAL_OWNER, owner)
    anyio.run(session, authorization.Principal("nobody", frozenset()), nobody)
    anyio.run(session, None, undefined)
    assert ran == []
