"""4.5.0, Lot 4: the server under many agents, and the bounds of its HTTP guard, with real processes on throwaway ports.

A bench, never a test. The INVARIANTS decide its exit code, each one proved where it would show: no acknowledged write lost
(every identifier the agents were given is in the store, once), no write executed twice (one receipt per ``request_id``,
one change event per acknowledged write, none of them a "no change": what a deduplicated second execution leaves), no
"database is locked" (in the answers and in the exception types of the log), nothing left uncertain (every receipt
complete). Two WITNESSES first: a server that executes some writes twice, then one that meets a locked database once; the
bench must see both, or it proves nothing. The durations are published as measures of one machine, never as thresholds.

    python v4/bench/load_450.py [--out report.json] [--only calibrate|agents|body] [--agents 50,200] [--rounds 6]

- ``calibrate``: how many HTTP requests a REAL ``memory-os-relay`` sends for its start, a read, a write; then ``--relays``
  relays in a loop without any pause (far beyond a person at work): what rate they reach, and how many 429 they get;
- ``agents``: N agents (HTTP, one request in flight each, started together) write facts, chats and tasks, ask some of
  them twice with the same ``request_id``, search in between; a 429 is waited for and asked again with the SAME
  ``request_id``. The store is then opened and counted;
- ``body``: the largest body accepted, with the time it takes; 1 GiB in fragments: refused, and the memory the server gained
  (the high-water mark of its resident memory, which cannot go down between two readings).

The agents do not go through a relay each (200 processes would measure the machine, not the server): the relay's own part is
``calibrate`` and ``resilience_450.py``. Lexical profile: no model is read."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import random
import re
import socket
import subprocess
import sys
import tempfile
import time

import anyio
import httpx
from mcp import ClientSession
from mcp.client.stdio import stdio_client

import resilience_450 as resilience

LAUNCHER = """
import os, resource, sqlite3, sys, threading, time
def watch(path=os.environ["BENCH_RSS"]):
    while True:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        with open(path + ".new", "w") as fh:
            fh.write(str(peak if sys.platform == "darwin" else peak * 1024))
        os.replace(path + ".new", path)
        time.sleep(0.02)
threading.Thread(target=watch, daemon=True).start()
from memory_os_v4 import server
witness, executed = os.environ.get("BENCH_WITNESS"), set()
if witness:
    dispatch = server.dispatch
    def faulty(name, arguments):
        rid = (arguments or {}).get("request_id", "")
        if witness == "twice" and rid.endswith("-0") and rid in executed:
            arguments = {k: v for k, v in arguments.items() if k != "request_id"}     # its receipt forgotten: run again
        if witness == "locked" and rid == "load-1-1" and rid not in executed:
            executed.add(rid)
            handler = server.TOOL_HANDLERS[name]
            def locked(engine, args):
                server.TOOL_HANDLERS[name] = handler
                raise sqlite3.OperationalError("database is locked")
            server.TOOL_HANDLERS[name] = locked
        executed.add(rid)
        return dispatch(name, arguments)
    server.dispatch = faulty
server.run()
"""


class Machine(resilience.Machine):
    def __init__(self, root: Path, witness: str | None = None):
        super().__init__(root, "lexical")
        self.env.update(MEMORY_V4_METRICS="1", BENCH_RSS=str(root / "rss"), BENCH_WITNESS=witness or "",
                        MEMORY_V4_WORK_STATE="1")
        self.log = root / "server.err"

    def start(self, *, held: float = 0.0) -> float:
        started = time.perf_counter()
        with open(self.log, "ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-c", LAUNCHER, "--transport", "http", "--port", str(self.port), "--warm"],
                env=self.env, stdout=log, stderr=log)
        return started

    def up(self) -> "Machine":
        self.start()
        self.accepted()
        self.ready()
        return self

    def peak(self) -> int:
        time.sleep(0.1)
        return int((self.root / "rss").read_text())

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"}

    def counted(self, pattern: str) -> int:
        """The sum of the samples of ``/metrics`` that match."""
        text = httpx.get(f"http://127.0.0.1:{self.port}/metrics", headers=self.headers(), trust_env=False).text
        return sum(int(m[1]) for m in re.finditer(rf"^{pattern} (\d+)$", text, re.M))

    def posts(self) -> int:
        return self.counted(r'memory_os_http_requests_total\{route="mcp",status="\d+"\}')

    def limited(self) -> int:
        return self.counted(r'memory_os_http_refused_total\{reason="(?:rate|concurrency)"\}')

    def stored(self) -> dict:
        """What the store holds, read once the server has stopped: items, tasks, change events, receipts."""
        code = ("import json\nfrom memory_os_v4 import MemoryV4\nfrom memory_os_v4.config import Config\n"
                "with MemoryV4(config=Config.from_env()) as engine:\n"
                "    db = engine.store._connection\n"
                "    out = {'items': [[i.id, i.text] for i in engine.store.all()],\n"
                "           'tasks': [[json.loads(r[0])['task_id'], json.loads(r[0])['title']] for r in db.execute(\n"
                "               'SELECT v.record_json FROM task_current c JOIN task_versions v USING (task_id, revision)')],\n"
                "           'events': [[json.loads(r[0])['operation'], json.loads(r[0])['no_op']] for r in db.execute(\n"
                "               \"SELECT record_json FROM change_events WHERE project='project:load'\")],\n"
                "           'receipts': [[json.loads(r[0])['request_id'], json.loads(r[0])['state']] for r in db.execute(\n"
                "               'SELECT record_json FROM request_receipts')],\n"
                "           'pending': db.execute('SELECT count(*) FROM legacy_pending_requests').fetchone()[0]}\n"
                "print(json.dumps(out))")
        done = subprocess.run([sys.executable, "-c", code], env=self.env, stdout=subprocess.PIPE, text=True, check=True)
        return json.loads(done.stdout)


def milliseconds(values) -> dict:
    ordered = sorted(values)
    at = {p: round(1000 * ordered[max(0, -(-p * len(ordered) // 100) - 1)], 1) for p in (50, 95, 99)}
    return {"n": len(ordered), "p50_ms": at[50], "p95_ms": at[95], "p99_ms": at[99], "max_ms": round(1000 * ordered[-1], 1)}


# ------------------------------------------------------------------------------------------------ the relays
async def relay_costs(machine: Machine) -> dict:
    out = {}
    async with stdio_client(machine.relay()) as (read, write), ClientSession(read, write) as client:
        async def cost(name, call):
            before = await anyio.to_thread.run_sync(machine.posts)
            answer = await call()
            assert not getattr(answer, "isError", False), (name, answer)
            await anyio.sleep(0.3)              # what the relay sends after its answer is counted too
            out[name] = await anyio.to_thread.run_sync(machine.posts) - before
        await cost("start", client.initialize)
        await cost("tools_list", client.list_tools)
        await cost("read", lambda: client.call_tool("memory_search", {"query": "synthetic"}))
        await cost("write_first", lambda: client.call_tool("memory_add_facts", {"facts": [{"text": "Calibration one."}]}))
        await cost("write_next", lambda: client.call_tool("memory_add_facts", {"facts": [{"text": "Calibration two."}]}))
        await cost("brief", lambda: client.call_tool("memory_session_brief", {}))
    return out


async def relays_in_a_loop(machine: Machine, relays: int, seconds: float) -> dict:
    calls, refused, peak = [], [], []
    ready, go = [], anyio.Event()

    async def one(index):
        async with stdio_client(machine.relay()) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            ready.append(index)
            await go.wait()
            until, n = time.perf_counter() + seconds, 0
            while time.perf_counter() < until:
                n += 1
                answer = await (client.call_tool("memory_search", {"query": f"topic {n}"}) if n % 4 else
                                client.call_tool("memory_add_facts", {"facts": [{"text": f"Loop {index} number {n}."}]}))
                (refused if answer.isError else calls).append(1)

    async def rate():
        before = await anyio.to_thread.run_sync(machine.posts)
        while True:
            await anyio.sleep(1)
            now = await anyio.to_thread.run_sync(machine.posts)
            peak.append(now - before)
            before = now
    async with anyio.create_task_group() as everything:
        async with anyio.create_task_group() as group:
            for index in range(relays):
                group.start_soon(one, index)
            while len(ready) < relays:
                await anyio.sleep(0.05)
            everything.start_soon(rate)
            go.set()
        everything.cancel_scope.cancel()
    return {"relays": relays, "seconds": seconds, "calls": len(calls), "failed_calls": len(refused),
            "requests_per_s": peak, "limited": await anyio.to_thread.run_sync(machine.limited)}


async def bench_calibrate(root: Path, relays: int) -> dict:
    machine = Machine(root / "calibrate")
    machine.fill(1000)
    await anyio.to_thread.run_sync(machine.up)
    try:
        costs = await relay_costs(machine)
        loop = await relays_in_a_loop(machine, relays, 8.0)
    finally:
        await anyio.to_thread.run_sync(machine.stop)
    return {"requests_per_call": costs, "loop_without_pause": loop, "ok": True}


# ------------------------------------------------------------------------------------------------ the agents
def given(name: str, answer: dict) -> list[str]:
    """The identifiers an acknowledged write gave its agent."""
    if name == "memory_task_create":
        return [answer["task"]["task_id"] if isinstance(answer.get("task"), dict) else answer["task_id"]]
    added = answer["facts"]["added"] if name == "memory_chat_save" else answer["added"]
    return [one if isinstance(one, str) else one["id"] for one in added]


async def bench_agents(root: Path, agents: int, rounds: int, witness: str | None = None) -> dict:
    machine = Machine(root / f"agents-{agents}-{witness or 'real'}", witness)
    machine.fill(1000)
    await anyio.to_thread.run_sync(machine.up)
    expected, problems, waits, broken, times = [], [], [], [], {"write": [], "search": [], "replay": [], "with_waits": []}
    url = f"http://127.0.0.1:{machine.port}/mcp/"

    async def call(client, kind, name, arguments):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        first = time.perf_counter()
        while True:
            started = time.perf_counter()
            try:
                answer = await client.post(url, json=body)
            except httpx.TransportError as exc:         # e.g. a kept-alive connection closed under the request
                broken.append(type(exc).__name__)
                assert machine.process.poll() is None and len(broken) < agents, "the server is gone"
                continue                                # asked again as it is: the same request_id, executed once
            if answer.status_code == 429:
                waits.append(answer.json()["outcome"])
                await anyio.sleep(int(answer.headers["Retry-After"]) * random.uniform(1, 1.5))
                continue
            assert answer.status_code == 200, (answer.status_code, answer.text[:200])
            line = next(line[6:] for line in answer.text.splitlines() if line.startswith("data: "))
            result = json.loads(json.loads(line)["result"]["content"][0]["text"])
            times[kind].append(time.perf_counter() - started)
            times["with_waits"].append(time.perf_counter() - first)
            if result.get("ok") is False:
                problems.append((name, result.get("code"), str(result.get("error"))[:200]))
            return result

    async def agent(index, client):
        rng = random.Random(index)
        for turn in range(rounds):
            rid, text = f"load-{index}-{turn}", f"Synthetic agent {index} recorded the measure number {turn}."
            name, arguments = [
                ("memory_add_facts", {"facts": [{"text": text}], "project": "load", "request_id": rid}),
                ("memory_chat_save", {"messages": [{"role": "user", "content": f"Turn {turn} of agent {index}."}],
                                      "facts": [{"text": text}], "project_label": "load", "request_id": rid}),
                ("memory_task_create", {"project": "load", "title": text, "request_id": rid})][turn % 3]
            saved = await call(client, "write", name, arguments)
            if saved.get("ok") is not False:
                expected.append((rid, name, given(name, saved)))
            await call(client, "search", "memory_search", {"query": f"measure {rng.randrange(1000)}", "project": "load"})
            if turn % 2 == 0:                   # the same request again: the recorded answer, nothing written
                again = await call(client, "replay", name, arguments)
                if again != saved:
                    problems.append((name, "replay_differs", rid))

    started = time.perf_counter()
    # Shorter than the 5 s after which uvicorn closes an idle connection: otherwise both ends race for it.
    limits = httpx.Limits(max_connections=agents, max_keepalive_connections=agents, keepalive_expiry=2)
    try:
        async with httpx.AsyncClient(headers=machine.headers(), limits=limits, timeout=300, trust_env=False) as client:
            async with anyio.create_task_group() as group:
                for index in range(agents):
                    group.start_soon(agent, index, client)
        elapsed = time.perf_counter() - started
        peak = await anyio.to_thread.run_sync(machine.peak)
    finally:                                    # never a server left behind, whatever happened
        await anyio.to_thread.run_sync(machine.stop)
    stored = await anyio.to_thread.run_sync(machine.stored)
    held = {}
    for ident, _ in stored["items"] + stored["tasks"]:
        held[ident] = held.get(ident, 0) + 1
    ids = [ident for _, _, idents in expected for ident in idents]
    receipts = {}
    for rid, state in stored["receipts"]:
        if rid.startswith("load-"):
            receipts.setdefault(rid, []).append(state)
    writes = [event for event in stored["events"] if event[0] in ("memory_add_facts", "memory_chat_save", "memory_task_create")]
    log = machine.log.read_text(errors="replace")
    locked = log.count("OperationalError") + sum("database is locked" in str(problem) for problem in problems)
    out = {"agents": agents, "rounds": rounds, "witness": witness, "acknowledged_writes": len(expected),
           "elapsed_s": round(elapsed, 2), "lost": sum(held.get(ident, 0) == 0 for ident in ids),
           "duplicates": (len(ids) - len(set(ids)) + sum(held.get(ident, 0) > 1 for ident in ids)
                          + sum(len(states) > 1 for states in receipts.values())
                          + sum(no_op for _, no_op in writes) + abs(len(writes) - len(expected))),
           "uncertain": stored["pending"] + sum(state != "complete" for states in receipts.values() for state in states)
           + len({rid for rid, _, _ in expected} - set(receipts)),
           "database_is_locked": locked, "other_errors": problems[:10], "errors": len(problems),
           "answers_429": len(waits), "broken_connections": broken, "rss_peak_mib": round(peak / 2 ** 20, 1),
           "exit_code": machine.process.returncode, **{kind: milliseconds(values) for kind, values in times.items()}}
    out["ok"] = (out["lost"] == out["duplicates"] == out["uncertain"] == locked == len(problems) == 0
                 and len(expected) == agents * rounds and set(waits) <= {"not_started"})
    return out


# ------------------------------------------------------------------------------------------------ the body
def fragments(machine: Machine, total: int, size: int) -> dict:
    """``total`` bytes announced by nothing, in fragments of ``size``: how much was sent when the answer came."""
    head = (f"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1:{machine.port}\r\nAuthorization: Bearer {machine.token}\r\n"
            "Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n"
            "Transfer-Encoding: chunked\r\n\r\n").encode()
    chunk = b"%x\r\n" % size + b"x" * size + b"\r\n"
    block = chunk * max(1, 65536 // len(chunk))
    sent, per_block = 0, block.count(b"\r\n") // 2 * size
    started = time.perf_counter()
    with socket.create_connection(("127.0.0.1", machine.port), timeout=60) as sock:
        sock.sendall(head)
        try:
            while sent < total:
                sock.sendall(block)
                sent += per_block
            sock.sendall(b"0\r\n\r\n")
        except OSError:
            pass
        try:
            answer = sock.recv(65536)
        except OSError:
            answer = b""
    return {"fragment_bytes": size, "sent_bytes": sent, "status": int(answer.split(b" ", 2)[1]) if answer else None,
            "seconds": round(time.perf_counter() - started, 2)}


def bench_body(root: Path) -> dict:
    machine = Machine(root / "body").up()
    try:
        machine.request("POST", "/mcp/", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        before = machine.peak()
        refused = fragments(machine, 2 ** 30, 65536)
        refused["memory_gained_mib"] = round((machine.peak() - before) / 2 ** 20, 2)
        small = fragments(machine, 2 ** 20, 1)          # one byte each: 1 MiB of them, below the limit: read, then no JSON (400)
        health = machine.request("GET", "/health")
        accepted = []
        for mib in (0.25, 1, 2, 4, 7.9):
            text = ("Synthetic sentence about the harbour and the lighthouse. " * 20000)[:int(mib * 2 ** 20 / 8) - 60]
            messages = [{"role": "user", "content": f"{n} {text}"} for n in range(8)]
            result, seconds = machine.call("memory_chat_save", {"messages": messages, "project_label": "body"})
            accepted.append({"mib": mib, "ok": result.get("ok") is not False, "seconds": round(seconds, 2)})
        peak = machine.peak()
    finally:
        machine.stop()
    return {"one_gib_in_fragments": refused, "one_byte_fragments": small, "health_after": health[0], "accepted": accepted,
            "rss_peak_after_accepted_mib": round(peak / 2 ** 20, 1), "rss_before_mib": round(before / 2 ** 20, 1),
            "ok": refused["status"] == 413 and refused["memory_gained_mib"] < 16 and health[0] == 200
            and all(row["ok"] for row in accepted)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", action="append", choices=["calibrate", "agents", "body"])
    parser.add_argument("--agents", default="50,200")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--relays", type=int, default=10)
    args = parser.parse_args()
    chosen = args.only or ["calibrate", "agents", "body"]
    report = {"platform": sys.platform, "python": sys.version.split()[0],
              "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None}
    with tempfile.TemporaryDirectory(prefix="load-450-") as tmp:
        root = Path(tmp)
        if "calibrate" in chosen:
            report["calibrate"] = anyio.run(bench_calibrate, root, args.relays)
            print(json.dumps(report), file=sys.stderr, flush=True)
        if "agents" in chosen:
            for witness in ("twice", "locked"):      # the bench must see what it is meant to see
                seen = anyio.run(bench_agents, root, 8, 3, witness)
                key = "duplicates" if witness == "twice" else "database_is_locked"
                report[f"witness_{witness}"] = {key: seen[key], "ok": not seen["ok"] and seen[key] > 0}
                print(json.dumps(report), file=sys.stderr, flush=True)
            for count in (int(value) for value in args.agents.split(",")):
                report[f"agents_{count}"] = anyio.run(bench_agents, root, count, args.rounds)
                print(json.dumps(report), file=sys.stderr, flush=True)
        if "body" in chosen:
            report["body"] = bench_body(root)
    report["ok"] = all(value["ok"] for value in report.values() if isinstance(value, dict))
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
