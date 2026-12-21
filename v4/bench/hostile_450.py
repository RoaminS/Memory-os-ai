"""4.5.0, Lot 4: what one bad client costs the others, with real processes on throwaway ports (``load_450.py`` says the rest).

A bench, never a test. Its thresholds are the ones the orchestration of 4.5.0 set after the review of Lot 4:

    python v4/bench/hostile_450.py [--only runaway|strangers] [--source <another v4/src>] [--out report.json]

- ``runaway``: a client that HAS the token asks again at once, whatever it is answered, over 1, 4 or 64 connections, kept or
  made anew for each request; next to it, ``--relays`` REAL relays, one call per second each. Wanted: every one of their
  calls is served;
- ``strangers``: processes WITHOUT the token send a body in fragments of one byte that never ends, and come back when they are
  closed; the median of ``/health`` and of ``memory_search`` for a client of the owner meanwhile;
- ``mute``: one process WITHOUT the token keeps 1 100 connections open and silent, and opens again every one that is closed,
  against a server limited to 256 then 1 024 descriptors; meanwhile 15 ``/health`` on new connections and ``--relays`` relays.

``--source``: the same bad clients against the code of another tree (4.4.1, for a comparison)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

import anyio
from mcp import ClientSession
from mcp.client.stdio import stdio_client

import resilience_450 as resilience

RUNAWAY = """
import socket, sys, threading, time
port, token, connections, kept, seconds = int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4] == "kept", float(sys.argv[5])
head = ("POST /mcp/ HTTP/1.1\\r\\nHost: 127.0.0.1:%d\\r\\nAuthorization: Bearer %s\\r\\nContent-Type: application/json\\r\\n"
        "Accept: application/json, text/event-stream\\r\\nContent-Length: 5\\r\\n%s\\r\\n{bad}" % (port, token, "" if kept else "Connection: close\\r\\n")).encode()
until, seen, lock = time.monotonic() + seconds, {}, threading.Lock()
def loop():
    sock = None
    while time.monotonic() < until:
        try:
            if sock is None:
                sock = socket.create_connection(("127.0.0.1", port), timeout=30)
            sock.sendall(head)
            status = sock.recv(65536)[9:12].decode() or "closed"
        except OSError:
            status = "error"
        if not kept or status in ("closed", "error"):
            sock and sock.close()
            sock = None
        with lock:
            seen[status] = seen.get(status, 0) + 1
threads = [threading.Thread(target=loop) for _ in range(connections)]
[t.start() for t in threads]
[t.join() for t in threads]
print(__import__("json").dumps(seen))
"""
STRANGER = """
import socket, sys, time
port, size, seconds = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
head = b"POST /mcp/ HTTP/1.1\\r\\nHost: 127.0.0.1:%d\\r\\nContent-Type: application/json\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n" % port
block = (b"%x\\r\\n" % size + b"x" * size + b"\\r\\n") * (65536 // (size + 5))
until, came = time.monotonic() + seconds, 0
while time.monotonic() < until:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=30) as sock:
            came += 1
            sock.sendall(head)
            while time.monotonic() < until:
                sock.sendall(block)
    except OSError:
        pass
print(came)
"""


MUTE = """
import asyncio, sys, time
port, count, seconds = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
opened = 0
async def keep(until):
    global opened
    while time.monotonic() < until:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 5)
            opened += 1
            await asyncio.wait_for(reader.read(1), max(0.0, until - time.monotonic()))    # silent until closed
            writer.close()
        except (OSError, asyncio.TimeoutError):
            pass
        await asyncio.sleep(0.05)
async def main():
    until = time.monotonic() + seconds
    await asyncio.gather(*(keep(until) for _ in range(count)))
asyncio.run(main())
print(opened)
"""
LIMITED = """
import os, resource, sys
n = int(os.environ["BENCH_NOFILE"])
resource.setrlimit(resource.RLIMIT_NOFILE, (n, n))
exec(compile(sys.argv.pop(1), "launcher", "exec"))
"""


class Machine(resilience.Machine):
    def __init__(self, root: Path, source: Path, descriptors: int | None = None):
        super().__init__(root, "lexical")
        self.env["PYTHONPATH"] = str(source)
        self.descriptors = descriptors

    def start(self, *, held: float = 0.0) -> float:
        if self.descriptors is None:
            return super().start(held=held)
        started = time.perf_counter()
        self.process = subprocess.Popen(
            [sys.executable, "-c", LIMITED, resilience.LAUNCHER, "--transport", "http", "--port", str(self.port), "--warm"],
            env={**self.env, "BENCH_NOFILE": str(self.descriptors)}, stdout=subprocess.DEVNULL,
            stderr=open(self.root / "server.err", "wb"))
        return started

    def up(self):
        self.fill(1000)
        self.start()
        self.accepted()
        while True:                 # not ``/ready``: the sources of another version have no build identity
            answer = self.call("memory_search", {"query": "topic 1", "project": "p"})[0]
            if answer.get("ok") is not False:
                return self
            time.sleep(0.1)


def program(code, *arguments):
    return subprocess.Popen([sys.executable, "-c", code, *map(str, arguments)], stdout=subprocess.PIPE, text=True)


async def relays_at_work(machine, relays: int, seconds: float) -> dict:
    """``relays`` real relays that start and work DURING the trouble, one search or write per second each."""
    served, failed, times, texts = 0, [], [], []

    async def one(index):
        nonlocal served
        async with stdio_client(machine.relay()) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            until, turn = time.perf_counter() + seconds, 0
            while time.perf_counter() < until:
                started, turn = time.perf_counter(), turn + 1
                name, arguments = (("memory_search", {"query": f"topic {turn}", "project": "p"}) if turn % 3 else
                                   ("memory_add_facts", {"facts": [{"text": f"Relay {index} wrote its line number {turn}."}], "project": "p"}))
                answer = await client.call_tool(name, arguments)
                took = time.perf_counter() - started
                if answer.isError:
                    failed.append(str((answer.structuredContent or {}).get("code"))[:60])
                    texts.append(" ".join(c.text for c in answer.content if hasattr(c, "text"))[:160])
                else:
                    served += 1
                    times.append(took)
                await anyio.sleep(max(0.0, 1 - took))
    async with anyio.create_task_group() as group:
        for index in range(relays):
            group.start_soon(one, index)
    out = {"relays": relays, "served": served, "failed": len(failed), "failures": sorted(set(failed)), "said": sorted(set(texts))[:4]}
    return {**out, "latency": resilience.summary(times)} if times else out


def bench_runaway(root: Path, source: Path, relays: int, seconds: float) -> dict:
    out = {}
    for connections, kept in ((0, True), (1, True), (4, True), (64, True), (4, False), (64, False)):
        name = f"{connections}-{'kept' if kept else 'anew'}" if connections else "quiet"
        machine = Machine(root / f"runaway-{name}", source).up()
        try:
            bad = program(RUNAWAY, machine.port, machine.token, connections, "kept" if kept else "anew", seconds + 15) if connections else None
            time.sleep(8 if connections else 0)         # it has spent every reserve before the relays come
            out[name] = anyio.run(relays_at_work, machine, relays, seconds)
            if bad is not None:
                out[name]["runaway_answers"] = json.loads(bad.communicate(timeout=120)[0])
        finally:
            machine.stop()
        print(name, json.dumps(out[name]), file=sys.stderr, flush=True)
    out["ok"] = all(row["failed"] == 0 and row["served"] for row in out.values())
    return out


def bench_strangers(root: Path, source: Path) -> dict:
    machine = Machine(root / "strangers", source).up()
    out = {}
    try:
        for processes, size in ((0, 1), (1, 1), (4, 1), (4, 16), (16, 1)):
            bad = [program(STRANGER, machine.port, size, 12) for _ in range(processes)]
            time.sleep(1.5)
            health, search, until = [], [], time.monotonic() + 9
            while time.monotonic() < until:
                health.append(machine.request("GET", "/health")[2])
                search.append(machine.call("memory_search", {"query": "topic 12", "project": "p"})[1])
            came = sum(int(one.communicate(timeout=60)[0]) for one in bad)
            name = f"{processes} x {size} byte" if processes else "quiet"
            out[name] = {"health_median_ms": round(1000 * statistics.median(health), 1), "search_median_ms": round(1000 * statistics.median(search), 1),
                         "search_max_ms": round(1000 * max(search), 1), "samples": len(search), "connections_made": came}
            print(name, json.dumps(out[name]), file=sys.stderr, flush=True)
    finally:
        machine.stop()
    return out


def bench_mute(root: Path, source: Path, relays: int, seconds: float) -> dict:
    out = {}
    for descriptors in (256, 1024):
        machine = Machine(root / f"mute-{descriptors}", source, descriptors).up()
        try:
            bad = program(MUTE, machine.port, 1100, seconds + 25)
            time.sleep(6)
            health = 0
            for _ in range(15):
                try:
                    health += machine.request("GET", "/health")[0] == 200
                except OSError:
                    pass
            row = anyio.run(relays_at_work, machine, relays, seconds)
            out[str(descriptors)] = {"health": f"{health}/15", **row, "mute_connections_opened": int(bad.communicate(timeout=120)[0])}
            said = (machine.root / "server.err").read_text(errors="replace").splitlines()
            out[str(descriptors)]["server_said"] = sorted({line[:120] for line in said if "WARNING" in line or "ERROR" in line})[:8]
        finally:
            machine.stop()
        print(descriptors, json.dumps(out[str(descriptors)]), file=sys.stderr, flush=True)
    out["ok"] = all(row["health"] == "15/15" and row["failed"] == 0 and row["served"] for row in out.values())
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", choices=["runaway", "strangers", "mute"])
    parser.add_argument("--source", type=Path, default=resilience.SRC)
    parser.add_argument("--relays", type=int, default=10)
    parser.add_argument("--seconds", type=float, default=12.0)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = {"platform": sys.platform, "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None}
    with tempfile.TemporaryDirectory(prefix="hostile-450-") as tmp:
        root = Path(tmp)
        if args.only in (None, "strangers"):
            report["strangers"] = bench_strangers(root, args.source.resolve())
        if args.only in (None, "mute"):
            report["mute"] = bench_mute(root, args.source.resolve(), args.relays, args.seconds)
        if args.only in (None, "runaway"):
            report["runaway"] = bench_runaway(root, args.source.resolve(), args.relays, args.seconds)
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0 if all(report.get(name, {"ok": True})["ok"] for name in ("runaway", "mute")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
