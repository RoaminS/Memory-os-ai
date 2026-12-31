"""4.5.0, Lot 2: the DURATIONS of the start and of the reconnection, with real processes on throwaway ephemeral ports.

A bench, never a test: it reports numbers and says whether the thresholds of the 4.5.0 contract hold on this machine;
the tests prove the order of the events (``test_startup_450.py``, ``test_relay_resilience_450.py``).

    python v4/bench/resilience_450.py [--out report.json] [--launches 20] [--held 30] [--absent 60] [--cuts 100]

- ``port``: process created -> TCP accepted, ``--launches`` times, for the lexical and the semantic profile (a synthetic
  encoder: no model is read), on a store of ``--items`` items; and -> ``/ready`` 200;
- ``held``: the synthetic encoder takes ``--held`` s; the latency of ``/health``, ``tools/list``, a refused search and a
  served task list meanwhile;
- ``relay``: ``memory-os-relay`` created -> ``initialize`` answered, without any server;
- ``absent``: the server is started ``--absent`` s after the relay; the next call, same client;
- ``cuts``: ``--cuts`` mutations through a proxy that cuts the connection before or after the server ran them, or while
  the server is killed and started again; every one asked twice with the same ``request_id``; the store is then counted.

Everything lives in one temporary directory; no port of an installed service is ever used."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SRC = Path(__file__).resolve().parents[1] / "src"
LAUNCHER = """
import os
from memory_os_v4 import server          # nothing more before the port: the engine is imported by the product itself
if os.environ["MEMORY_V4_RETRIEVAL_PROFILE"] == "semantic":
    opened = server._open_engine
    def open_engine(aborted):
        import time
        from memory_os_v4 import memory
        from memory_os_v4.embed import HashEmbedder
        def make(config):
            time.sleep(float(os.environ.get("BENCH_HELD_S", "0")))
            class Synthetic(HashEmbedder):
                model_name, _model = "synthetic-bench", "loaded"
            return Synthetic(dim=32)
        memory._make_embedder = make
        return opened(aborted)
    server._open_engine = open_engine
    server._own_the_model = lambda: None
server.run()
"""


def free_port() -> int:
    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port != 8765:
            return port


def p95(values) -> float:
    ordered = sorted(values)
    return ordered[max(0, -(-95 * len(ordered) // 100) - 1)]


def summary(values) -> dict:
    return {"n": len(values), "p50_s": round(sorted(values)[len(values) // 2], 4), "p95_s": round(p95(values), 4),
            "max_s": round(max(values), 4)}


class Machine:
    def __init__(self, root: Path, profile: str):
        self.root, self.profile, self.process = root, profile, None
        self.port, self.token = free_port(), secrets.token_urlsafe(32)
        (root / "home").mkdir(parents=True)
        (root / "token").write_text(self.token + "\n")
        (root / "token").chmod(0o600)
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("MEMORY_") and key != "PYTHONDONTWRITEBYTECODE"}
        self.env.update(
            HOME=str(root / "home"), USERPROFILE=str(root / "home"), PYTHONPATH=str(SRC),
            PYTHONPYCACHEPREFIX=str(root.parent / "bytecode"),       # compiled once, as an installed wheel is
            MEMORY_V4_DIR=str(root / "store"), MEMORY_V4_OPS_DIR=str(root / "ops"), MEMORY_V4_LOG_FILE="-",
            MEMORY_V4_RELAY_JOURNAL_DIR=str(root / "relay"), MEMORY_V4_TOKEN_FILE=str(root / "token"),
            MEMORY_V4_URL=f"http://127.0.0.1:{self.port}/mcp/", MEMORY_V4_STORE_BACKEND="sqlite_s1",
            MEMORY_V4_WORK_STATE="1", MEMORY_V4_BUILD_COMMIT="a" * 40, MEMORY_V4_RETRIEVAL_PROFILE=profile,
            HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        if profile == "semantic":
            self.env["MEMORY_V4_EMBED_MODEL"] = "synthetic-bench"

    def fill(self, items: int) -> None:
        code = ("import os\nfrom memory_os_v4 import memory, MemoryV4\nfrom memory_os_v4.embed import HashEmbedder\n"
                "memory._make_embedder = lambda config: HashEmbedder(dim=32)\n"
                "with MemoryV4() as engine:\n"
                f"    engine.add_episodes_bulk([{{'text': f'Synthetic bench episode {{n}} about topic {{n % 97}}', 'project': 'p'}} for n in range({items})])\n")
        subprocess.run([sys.executable, "-c", code], env=self.env, check=True)

    def start(self, *, held: float = 0.0) -> float:
        started = time.perf_counter()
        self.process = subprocess.Popen(
            [sys.executable, "-c", LAUNCHER, "--transport", "http", "--port", str(self.port), "--warm"],
            env={**self.env, "BENCH_HELD_S": str(held)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return started

    def accepted(self) -> None:
        while True:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                if self.process.poll() is not None:
                    raise SystemExit(f"the server ended with {self.process.returncode}") from None
                time.sleep(0.001)

    def request(self, method: str, path: str, body=None) -> tuple[int, dict, float]:
        started = time.perf_counter()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request(method, path, None if body is None else json.dumps(body), {
                "Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"})
            answer = connection.getresponse()
            raw = answer.read().decode()
        finally:
            connection.close()
        elapsed = time.perf_counter() - started
        line = next((line[5:] for line in raw.splitlines() if line.startswith("data:")), raw)
        return answer.status, json.loads(line), elapsed

    def call(self, name: str, arguments: dict) -> tuple[dict, float]:
        _, body, elapsed = self.request("POST", "/mcp/", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                           "params": {"name": name, "arguments": arguments}})
        return json.loads(body["result"]["content"][0]["text"]), elapsed

    def ready(self) -> None:
        while self.request("GET", "/ready")[0] != 200:
            time.sleep(0.005)

    def stop(self, *, kill: bool = False) -> float:
        started = time.perf_counter()
        (self.process.kill if kill else self.process.terminate)()
        self.process.wait(60)
        return time.perf_counter() - started

    def relay(self, url: str | None = None) -> StdioServerParameters:
        env = {**self.env, **({} if url is None else {"MEMORY_V4_URL": url})}
        return StdioServerParameters(command=sys.executable, args=["-m", "memory_os_v4.ops.relay"], env=env)


def bench_port(root: Path, launches: int, items: int) -> dict:
    out = {}
    for profile in ("lexical", "semantic"):
        machine = Machine(root / f"port-{profile}", profile)
        machine.fill(items)
        port, ready, stop, health = [], [], [], []
        machine.start()                          # compiles the sources, as an installed wheel is
        machine.accepted()
        machine.ready()
        machine.stop()
        for _ in range(launches):
            started = machine.start()
            machine.accepted()
            port.append(time.perf_counter() - started)
            # The port is worth nothing if nobody answers on it: the first /health, then /health for as long as the
            # engine is being imported and opened in the background.
            while True:
                _, body, elapsed = machine.request("GET", "/health")
                health.append(elapsed)
                if body["engine_state"] == "ready":
                    break
                time.sleep(0.002)
            machine.ready()
            ready.append(time.perf_counter() - started)
            stop.append(machine.stop())
        out[profile] = {"port": summary(port), "health_while_starting": summary(health), "ready": summary(ready), "stop": summary(stop)}
    out["load_average"] = os.getloadavg() if hasattr(os, "getloadavg") else None
    out["ok"] = all(out[profile]["port"]["p95_s"] < 1.0 and out[profile]["health_while_starting"]["max_s"] < 0.25
                    for profile in ("lexical", "semantic"))
    return out


def bench_held(root: Path, held: float) -> dict:
    machine = Machine(root / "held", "semantic")
    started = machine.start(held=held)
    machine.accepted()
    while machine.request("GET", "/health")[1]["engine_state"] != "retrieval_loading":
        time.sleep(0.005)
    times = {"health": [], "tools_list": [], "search_refused": [], "task_list": [], "ready_503": []}
    while time.perf_counter() - started < held * 0.9:
        times["health"].append(machine.request("GET", "/health")[2])
        times["tools_list"].append(machine.request("POST", "/mcp/", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[2])
        refused, elapsed = machine.call("memory_search", {"query": "q"})
        assert refused["code"] == "engine_initializing", refused
        times["search_refused"].append(elapsed)
        listed, elapsed = machine.call("memory_task_list", {"project": "p"})
        assert listed["count"] == 0, listed
        times["task_list"].append(elapsed)
        status, body, elapsed = machine.request("GET", "/ready")
        assert (status, body["reason"]) == (503, "retrieval_loading"), body
        times["ready_503"].append(elapsed)
        time.sleep(0.1)
    stopped = machine.stop()                    # SIGTERM while the encoder is still held
    out = {name: summary(values) for name, values in times.items()}
    return {**out, "held_s": held, "stop_while_held_s": round(stopped, 3), "exit_code": machine.process.returncode,
            "ok": all(out[name]["max_s"] < 0.25 for name in ("health", "tools_list", "search_refused")) and stopped < 10}


async def bench_relay(root: Path, runs: int = 20) -> dict:
    machine = Machine(root / "relay", "lexical")
    times = []
    for _ in range(runs + 1):
        started = time.perf_counter()
        async with stdio_client(machine.relay()) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            times.append(time.perf_counter() - started)
    # The first one compiles the sources (an installed wheel comes compiled): reported apart, never hidden.
    first, times = times[0], times[1:]
    return {"first_compiling_s": round(first, 4), "initialize": summary(times), "ok": p95(times) < 1.0}


async def bench_absent(root: Path, absent: float) -> dict:
    machine = Machine(root / "absent", "lexical")
    heard = []

    async def note(message):
        heard.append((time.perf_counter(), getattr(getattr(message, "root", None), "method", "")))
    async with stdio_client(machine.relay()) as (read, write):
        async with ClientSession(read, write, message_handler=note) as client:
            started = time.perf_counter()
            await client.initialize()
            away = await client.call_tool("memory_search", {"query": "q"})
            refused = time.perf_counter()
            await anyio.sleep(max(0.0, absent - (time.perf_counter() - started)))
            machine.start()
            await anyio.to_thread.run_sync(machine.accepted)
            opened = time.perf_counter()
            answer = await client.call_tool("memory_search", {"query": "q"})
            served = time.perf_counter()
            with anyio.move_on_after(20):
                while not heard:
                    await anyio.sleep(0.01)
    await anyio.to_thread.run_sync(machine.stop)
    return {"absent_s": absent, "refused": away.structuredContent, "refusal_took_s": round(refused - started, 3),
            "next_call_error": answer.isError, "next_call_after_port_s": round(served - opened, 3),
            "notifications": [method for _, method in heard],
            "ok": away.isError and not answer.isError and [m for _, m in heard] == ["notifications/tools/list_changed"]}


def cutting_proxy(machine: Machine, plan: dict, counts: dict) -> ThreadingHTTPServer:
    """HTTP/1.1 in front of the server; ``plan``: request_id -> "before" | "after" (one cut each, then honest)."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def forward(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            rid, kind = None, None
            try:
                message = json.loads(body)
                if message["method"] == "tools/call" and message["params"]["name"] == "memory_task_create":
                    rid = message["params"]["arguments"]["request_id"]
                    counts[rid] = counts.get(rid, 0) + 1
                    kind = plan.pop(rid, None)
            except (ValueError, KeyError, TypeError):
                pass
            if kind == "before":
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            try:
                connection = http.client.HTTPConnection("127.0.0.1", machine.port, timeout=30)
                headers = {key: value for key, value in self.headers.items() if key.lower() not in ("host", "connection")}
                connection.request(self.command, self.path, body, {**headers, "Host": f"127.0.0.1:{machine.port}"})
                answer = connection.getresponse()
                data = answer.read()
                connection.close()
            except OSError:
                kind = "after"
            if kind == "after":
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            self.send_response(answer.status)
            for key, value in answer.getheaders():
                if key.lower() not in ("transfer-encoding", "content-length", "connection", "date", "server"):
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET = do_DELETE = forward

    class Quiet(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass
    proxy = Quiet(("127.0.0.1", 0), Handler)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    return proxy


async def bench_cuts(root: Path, cuts: int, seed: int = 450) -> dict:
    machine = Machine(root / "cuts", "lexical")
    machine.start()
    machine.accepted()
    machine.ready()
    plan, counts, rng, kinds, told = {}, {}, random.Random(seed), {}, {}
    proxy = cutting_proxy(machine, plan, counts)
    url = f"http://127.0.0.1:{proxy.server_address[1]}/mcp/"
    started = time.perf_counter()
    async with stdio_client(machine.relay(url)) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        for index in range(cuts):
            rid = f"cut-{index}"
            kinds[rid] = kind = rng.choice(["before", "after", "before", "after", "killed"])
            if kind == "killed":
                await anyio.to_thread.run_sync(lambda: machine.stop(kill=True))
            else:
                plan[rid] = kind
            arguments = {"project": "p", "title": rid, "request_id": rid}
            first = await client.call_tool("memory_task_create", arguments)
            if kind == "killed":
                machine.start()
                await anyio.to_thread.run_sync(machine.accepted)
                await anyio.to_thread.run_sync(machine.ready)
            again = await client.call_tool("memory_task_create", arguments)
            told[rid] = (first.isError, again.isError)
    tasks: dict = {}
    cursor = None
    while True:
        page, _ = machine.call("memory_task_list", {"project": "p", "limit": 50, **({"cursor": cursor} if cursor else {})})
        for task in page["tasks"]:
            tasks[task["title"]] = tasks.get(task["title"], 0) + 1
        cursor = page["cursor"]
        if not cursor:
            break
    machine.stop()
    proxy.shutdown()
    expected = {rid: 0 if kind == "before" else 1 for rid, kind in kinds.items()}
    return {"cuts": cuts, "kinds": {kind: list(kinds.values()).count(kind) for kind in set(kinds.values())},
            "duplicates": sum(count > 1 for count in tasks.values()),
            "sent_more_than_once": sum(count > 1 for count in counts.values()),
            "as_expected": sum(tasks.get(rid, 0) == expected[rid] for rid in kinds),
            "answers": {str(key): list(told.values()).count(key) for key in set(told.values())},
            "elapsed_s": round(time.perf_counter() - started, 1),
            "ok": all(count == 1 for count in tasks.values()) and all(count == 1 for count in counts.values())
            and all(tasks.get(rid, 0) == expected[rid] for rid in kinds)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", action="append", choices=["port", "held", "relay", "absent", "cuts"])
    parser.add_argument("--launches", type=int, default=20)
    parser.add_argument("--items", type=int, default=1000)
    parser.add_argument("--held", type=float, default=30.0)
    parser.add_argument("--absent", type=float, default=60.0)
    parser.add_argument("--cuts", type=int, default=100)
    args = parser.parse_args()
    chosen = args.only or ["port", "held", "relay", "absent", "cuts"]
    report = {"platform": sys.platform, "python": sys.version.split()[0]}
    with tempfile.TemporaryDirectory(prefix="resilience-450-") as tmp:
        root = Path(tmp)
        for name in chosen:
            print(name, file=sys.stderr, flush=True)
            report[name] = {"port": lambda: bench_port(root, args.launches, args.items),
                            "held": lambda: bench_held(root, args.held),
                            "relay": lambda: anyio.run(bench_relay, root),
                            "absent": lambda: anyio.run(bench_absent, root, args.absent),
                            "cuts": lambda: anyio.run(bench_cuts, root, args.cuts)}[name]()
    report["ok"] = all(report[name]["ok"] for name in chosen)
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
