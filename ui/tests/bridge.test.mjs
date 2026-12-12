// The view side of the bridge (ui/src/bridge.js): handshake, origin pinning, correlation, timeouts, limits, refusals.
import { test } from "node:test";
import assert from "node:assert/strict";
import { fakeWindow, load, plain, rejection, tick } from "./harness.mjs";

const { createBridge } = load(["bridge.js"], ["createBridge"]);

async function connected(origin = "http://host.test", result = {}) {
  const w = fakeWindow();
  const bridge = createBridge(w.win, w.options);
  const ready = bridge.connect();
  const init = w.host.sent[0];
  w.fire({ jsonrpc: "2.0", id: init.message.id, result: { protocolVersion: "2026-01-26", hostInfo: { name: "h" },
    hostCapabilities: {}, hostContext: { theme: "dark", toolInfo: { tool: { name: "memory_open_dashboard" } } }, ...result } },
  { origin });
  const info = await ready;
  return { w, bridge, info };
}

test("connect sends ui/initialize to any origin, then initialized to the pinned origin", async () => {
  const { w, info } = await connected();
  assert.deepEqual(w.host.sent[0], { origin: "*", message: { jsonrpc: "2.0", id: 1, method: "ui/initialize", params: {
    protocolVersion: "2026-01-26", appInfo: { name: "memory-os-dashboard", version: "1.0.0" },
    appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] } } } });
  assert.deepEqual(w.host.sent[1], { origin: "http://host.test",
    message: { jsonrpc: "2.0", method: "ui/notifications/initialized", params: {} } });
  assert.equal(info.versionWarning, false);
  assert.deepEqual(plain(info.hostContext), { theme: "dark", toolInfo: { tool: { name: "memory_open_dashboard" } } });
});

test("connect is one promise; another protocol version is a warning, not a failure", async () => {
  const { w, bridge, info } = await connected("http://host.test", { protocolVersion: "2099-01-01" });
  assert.equal(info.versionWarning, true);
  assert.equal(await bridge.connect(), info);
  assert.equal(w.host.sent.filter((s) => s.message.method === "ui/initialize").length, 1);
});

test("an opaque host origin pins nothing: later messages still go to *", async () => {
  const { w, bridge } = await connected("null");
  bridge.callTool("memory_task_list", { project: "p" });
  assert.equal(w.host.sent.at(-1).origin, "*");
});

test("a message from another window or, once pinned, another origin is ignored", async () => {
  const { w, bridge } = await connected();
  const call = bridge.callTool("memory_list_items", {});
  const id = w.host.sent.at(-1).message.id;
  w.fire({ jsonrpc: "2.0", id, result: { forged: 1 } }, { source: {} });
  w.fire({ jsonrpc: "2.0", id, result: { forged: 2 } }, { origin: "http://evil.test" });
  w.fire({ jsonrpc: "2.0", id, result: { genuine: true } });
  assert.deepEqual(plain(await call), { genuine: true });
  assert.equal(bridge.stats().dropped, 1);
});

test("answers are correlated by id, out of order", async () => {
  const { w, bridge } = await connected();
  const a = bridge.callTool("memory_task_get", { project: "p", task_id: "a" });
  const b = bridge.callTool("memory_task_get", { project: "p", task_id: "b" });
  const [ida, idb] = w.host.sent.slice(-2).map((s) => s.message.id);
  assert.notEqual(ida, idb);
  w.fire({ jsonrpc: "2.0", id: idb, result: "B" });
  w.fire({ jsonrpc: "2.0", id: ida, result: "A" });
  assert.deepEqual([await a, await b], ["A", "B"]);
});

test("unknown ids, result-and-error and malformed errors are dropped", async () => {
  const { w, bridge } = await connected();
  const call = bridge.callTool("memory_task_list", { project: "p" });
  const id = w.host.sent.at(-1).message.id;
  w.fire({ jsonrpc: "2.0", id: 999, result: 1 });
  w.fire({ jsonrpc: "2.0", id, result: 1, error: { code: 1, message: "x" } });
  w.fire({ jsonrpc: "2.0", id, error: { code: "1", message: "x" } });
  w.fire({ jsonrpc: "2.0", id });
  w.fire([1, 2]);
  w.fire({ id, result: 1 });
  assert.equal(bridge.stats().pending, 1);
  w.fire({ jsonrpc: "2.0", id, error: { code: -32000, message: "refused" } });
  assert.deepEqual(await rejection(call), { kind: "rpc", method: "tools/call", message: "refused", code: -32000 });
  assert.equal(bridge.stats().pending, 0);
});

test("a timeout rejects with kind timeout and a late answer is ignored", async () => {
  const { w, bridge } = await connected();
  const call = bridge.callTool("memory_timeline", { view: "changes", project: "p" });
  const id = w.host.sent.at(-1).message.id;
  assert.equal(w.timers.at(-1).ms, 45000);
  w.expire();
  assert.equal((await rejection(call)).kind, "timeout");
  const before = bridge.stats().dropped;
  w.fire({ jsonrpc: "2.0", id, result: "late" });
  assert.equal(bridge.stats().dropped, before + 1);
});

test("at most 16 requests in flight: the 17th is refused as busy", async () => {
  const { bridge } = await connected();
  for (let i = 0; i < 16; i += 1) bridge.callTool("memory_task_list", { project: "p" });
  assert.equal((await rejection(bridge.callTool("memory_task_list", { project: "p" }))).kind, "busy");
});

test("a postMessage that throws gives kind send (nothing left)", async () => {
  const { w, bridge } = await connected();
  w.host.fail = true;
  assert.equal((await rejection(bridge.callTool("memory_task_list", { project: "p" }))).kind, "send");
  assert.equal(bridge.stats().pending, 0);
});

test("host requests: ping answered {}, anything else -32601", async () => {
  const { w } = await connected();
  w.fire({ jsonrpc: "2.0", id: "p1", method: "ping" });
  w.fire({ jsonrpc: "2.0", id: 7, method: "ui/resource-teardown", params: {} });
  w.fire({ jsonrpc: "2.0", id: 8, method: "sampling/createMessage", params: {} });
  assert.deepEqual(w.host.sent.slice(-3).map((s) => s.message), [
    { jsonrpc: "2.0", id: "p1", result: {} },
    { jsonrpc: "2.0", id: 7, error: { code: -32601, message: "Method not found" } },
    { jsonrpc: "2.0", id: 8, error: { code: -32601, message: "Method not found" } },
  ]);
});

test("host notifications: tool-input, tool-result and a merged host context; others dropped", async () => {
  const { w, bridge } = await connected();
  const seen = [];
  bridge.on("tool-input", (v) => seen.push(["input", plain(v)]));
  const off = bridge.on("tool-result", (v) => seen.push(["result", plain(v)]));
  bridge.on("host-context", (v) => seen.push(["context", plain(v)]));
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { project: "p" } } });
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: [1] } });
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { ok: true } } });
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: { theme: "light" } });
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-cancelled", params: {} });
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: [1] });
  off();
  w.fire({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { again: true } });
  assert.deepEqual(seen, [["input", { project: "p" }], ["input", {}], ["result", { structuredContent: { ok: true } }],
    ["context", { theme: "light", toolInfo: { tool: { name: "memory_open_dashboard" } } }]]);
  assert.deepEqual(plain(bridge.last("tool-result")), { again: true });
  assert.deepEqual(plain(bridge.hostContext()), { theme: "light", toolInfo: { tool: { name: "memory_open_dashboard" } } });
});

test("invalid tool calls and resources outside ui://memory-os/ are refused locally", async () => {
  const { w, bridge } = await connected();
  const sent = w.host.sent.length;
  for (const [name, args] of [["memory_Status", {}], ["rm", {}], ["memory_task_list", [1]], ["memory_x", null]]) {
    assert.equal((await rejection(bridge.callTool(name, args))).kind, "refused");
  }
  assert.equal((await rejection(bridge.readResource("https://example.invalid/x"))).kind, "refused");
  assert.equal((await rejection(bridge.readResource("ui://other/dashboard.html"))).kind, "refused");
  assert.equal(w.host.sent.length, sent);
  bridge.readResource("ui://memory-os/dashboard.html");
  assert.deepEqual(w.host.sent.at(-1).message.params, { uri: "ui://memory-os/dashboard.html" });
  assert.equal(w.timers.at(-1).ms, 15000);
});

test("size notifications: integers 1..10000, never twice the same", async () => {
  const { w, bridge } = await connected();
  assert.equal(bridge.notifySize({ height: 640 }), true);
  assert.equal(bridge.notifySize({ height: 640 }), false);
  assert.equal(bridge.notifySize({ height: 0 }), false);
  assert.equal(bridge.notifySize({ height: 1.5 }), false);
  assert.equal(bridge.notifySize({ height: 20000 }), false);
  assert.deepEqual(w.host.sent.filter((s) => s.message.method === "ui/notifications/size-changed").map((s) => s.message.params),
    [{ height: 640 }]);
});

test("without a host window everything is refused as no-host", async () => {
  const w = fakeWindow({ withHost: false });
  const bridge = createBridge(w.win, w.options);
  assert.equal(bridge.hasHost(), false);
  assert.equal((await rejection(bridge.connect())).kind, "no-host");
  assert.equal((await rejection(bridge.callTool("memory_task_list", {}))).kind, "no-host");
  assert.equal(w.host.sent.length, 0);
});

test("close rejects what is pending, removes the listener and is idempotent", async () => {
  const { w, bridge } = await connected();
  const call = bridge.callTool("memory_task_update", { project: "p" });
  bridge.close();
  bridge.close();
  assert.equal((await rejection(call)).kind, "closed");
  assert.equal(w.listeners.size, 0);
  assert.equal((await rejection(bridge.callTool("memory_task_list", {}))).kind, "closed");
  await tick();
});
