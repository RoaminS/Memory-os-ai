// The host side of the bridge (ui/src/host_bridge.js), used by the page of memory-os-admin ui.
import { test } from "node:test";
import assert from "node:assert/strict";
import { load, plain, tick } from "./harness.mjs";

const { createHostBridge } = load(["host_bridge.js"], ["createHostBridge"]);

function setup({ canPost = () => true, rpc } = {}) {
  const listeners = new Set();
  const view = { sent: [], postMessage(message, origin) { this.sent.push({ message: plain(message), origin }); } };
  const frame = { contentWindow: view };
  const win = {
    addEventListener(type, fn) { if (type === "message") listeners.add(fn); },
    removeEventListener(type, fn) { listeners.delete(fn); },
  };
  const calls = { initialized: 0, rpc: [] };
  const bridge = createHostBridge(win, frame, {
    initialize: (params) => (params.protocolVersion === "2026-01-26"
      ? { result: { protocolVersion: "2026-01-26", hostContext: { theme: "light" } } }
      : { error: { code: -32602, message: "Unsupported protocol version" } }),
    initialized: () => { calls.initialized += 1; },
    rpc: rpc || ((method, params) => { calls.rpc.push([method, plain(params)]); return Promise.resolve({ content: [] }); }),
    canPost,
  });
  const fire = (data, source = view) => { for (const fn of [...listeners]) fn({ data, source, origin: "null" }); };
  return { bridge, view, frame, fire, calls, listeners };
}

test("only messages of our frame are taken", async () => {
  const s = setup();
  s.fire({ jsonrpc: "2.0", id: 1, method: "ping" }, {});
  s.fire({ jsonrpc: "2.0", id: 1, method: "ping" }, null);
  assert.equal(s.view.sent.length, 0);
  s.fire({ jsonrpc: "2.0", id: 1, method: "ping" });
  assert.deepEqual(s.view.sent, [{ origin: "*", message: { jsonrpc: "2.0", id: 1, result: {} } }]);
});

test("ui/initialize is answered by the page's handler, a wrong version refused", () => {
  const s = setup();
  s.fire({ jsonrpc: "2.0", id: 1, method: "ui/initialize", params: { protocolVersion: "2026-01-26" } });
  s.fire({ jsonrpc: "2.0", id: 2, method: "ui/initialize", params: { protocolVersion: "1999-01-01" } });
  assert.deepEqual(s.view.sent.map((x) => x.message), [
    { jsonrpc: "2.0", id: 1, result: { protocolVersion: "2026-01-26", hostContext: { theme: "light" } } },
    { jsonrpc: "2.0", id: 2, error: { code: -32602, message: "Unsupported protocol version" } },
  ]);
});

test("tools/call and resources/read go to the page's relay; its errors are normalized", async () => {
  let fail = false;
  const s = setup({ rpc: (method, params) => (fail
    ? Promise.reject({ code: -32000, message: "Session ended", data: { secret: "never forwarded" } })
    : Promise.resolve({ method, params })) });
  s.fire({ jsonrpc: "2.0", id: 5, method: "tools/call", params: { name: "memory_task_list", arguments: { project: "p" } } });
  await tick();
  fail = true;
  s.fire({ jsonrpc: "2.0", id: 6, method: "resources/read", params: { uri: "ui://memory-os/dashboard.html" } });
  await tick();
  assert.deepEqual(s.view.sent.map((x) => x.message), [
    { jsonrpc: "2.0", id: 5, result: { method: "tools/call", params: { name: "memory_task_list", arguments: { project: "p" } } } },
    { jsonrpc: "2.0", id: 6, error: { code: -32000, message: "Session ended" } },
  ]);
});

test("any other request is -32601 (no open-link, message, model context, sampling)", () => {
  const s = setup();
  ["ui/open-link", "ui/message", "ui/update-model-context", "sampling/createMessage", "tools/list"].forEach((method, i) => {
    s.fire({ jsonrpc: "2.0", id: i, method, params: {} });
  });
  assert.equal(s.view.sent.length, 5);
  assert.ok(s.view.sent.every((x) => x.message.error.code === -32601));
});

test("initialized is handled once; other notifications and malformed messages are ignored", () => {
  const s = setup();
  s.fire({ jsonrpc: "2.0", method: "ui/notifications/initialized", params: {} });
  s.fire({ jsonrpc: "2.0", method: "ui/notifications/initialized", params: {} });
  s.fire({ jsonrpc: "2.0", method: "ui/notifications/size-changed", params: { height: 10 } });
  s.fire({ jsonrpc: "2.0", id: 1, method: "tools/call", params: [1] });
  s.fire({ jsonrpc: "1.0", id: 2, method: "ping" });
  s.fire("ping");
  assert.equal(s.calls.initialized, 1);
  assert.equal(s.view.sent.length, 0);
  assert.equal(s.calls.rpc.length, 0);
});

test("nothing is posted when the page forbids it (frame navigated) and close detaches", () => {
  let allowed = false;
  const s = setup({ canPost: () => allowed });
  s.fire({ jsonrpc: "2.0", id: 1, method: "ping" });
  assert.equal(s.bridge.notify("ui/notifications/tool-input", { arguments: {} }), false);
  assert.equal(s.view.sent.length, 0);
  allowed = true;
  assert.equal(s.bridge.notify("ui/notifications/tool-input", { arguments: {} }), true);
  s.bridge.close();
  assert.equal(s.listeners.size, 0);
  assert.equal(s.bridge.notify("ui/notifications/tool-result", {}), false);
});
