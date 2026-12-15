// api.js: the tools, the decoding of answers, fixed error texts and the arguments of the two CAS mutations.
import { test } from "node:test";
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { load, plain } from "./harness.mjs";

const api = load(["format.js", "bridge.js", "api.js"], ["TOOLS", "MUTATING", "MESSAGES", "decodeResult", "bridgeFailure",
  "newRequestId", "readBootstrap", "allowedTransitions", "taskUpdateArgs", "forgetArgs", "taskOf", "isConcrete"]);

// memory_os_v4.mcp_app.APP_TOOLS and APP_PATCH_KEYS (the Python test pins the HTML against the module itself).
const APP_TOOLS = ["memory_open_dashboard", "memory_list_items", "memory_task_list", "memory_task_get", "memory_task_update",
  "memory_timeline", "memory_search", "memory_forget"];
const APP_PATCH_KEYS = ["status", "reopen", "blocked_reason", "next_action", "resolution", "evidence"];
const ETAG = "w1:store:" + "e".repeat(64);
const RID = "ui-" + "0".repeat(32);

test("the dashboard calls exactly the app tools, and mutates only through task_update and forget", () => {
  assert.deepEqual(Object.values(api.TOOLS).sort(), [...APP_TOOLS].sort());
  assert.deepEqual(Object.keys(api.MUTATING).map((k) => api.TOOLS[k]).sort(), ["memory_forget", "memory_task_update"]);
});

test("structuredContent wins, else the JSON text; ok:false and isError are errors with FIXED texts", () => {
  assert.deepEqual(plain(api.decodeResult({ structuredContent: { ok: true, a: 1 }, content: [{ type: "text", text: "{}" }] })),
    { ok: true, value: { ok: true, a: 1 } });
  assert.deepEqual(plain(api.decodeResult({ content: [{ type: "text", text: "{\"items\":[]}" }] })), { ok: true, value: { items: [] } });
  const conflict = plain(api.decodeResult({ content: [{ type: "text", text: JSON.stringify({ ok: false, code: "revision_conflict",
    current_summary: { title: "t", status: "done" }, error: "<b>server text</b>" }) }] }));
  assert.equal(conflict.ok, false);
  assert.equal(conflict.error.code, "revision_conflict");
  assert.equal(conflict.error.message, api.MESSAGES.revision_conflict);
  assert.ok(!conflict.error.message.includes("server text"));
  assert.ok(conflict.error.details.includes("server text"));
  assert.deepEqual(conflict.error.current, { title: "t", status: "done" });
  const isError = plain(api.decodeResult({ isError: true, content: [{ type: "text", text: "boom: token=abc" }] }));
  assert.equal(isError.error.code, "refused");
  assert.equal(isError.error.message, api.MESSAGES.refused);
  for (const bad of [null, [], "x", { content: [{ type: "text", text: "not json" }] }, { content: [{ type: "image" }] },
    { content: [{ type: "text", text: "[1]" }] }]) {
    assert.equal(plain(api.decodeResult(bad)).error.code, "protocol");
  }
  const unknown = plain(api.decodeResult({ content: [{ type: "text", text: "{\"ok\":false,\"error\":\"x\"}" }] }));
  assert.equal(unknown.error.code, "refused");
});

test("secret refusals expose field paths, never a value", () => {
  const refused = plain(api.decodeResult({ content: [{ type: "text", text: JSON.stringify({ ok: false, code: "secret_detected",
    outcome: "not_started", findings: [{ field: "patch.resolution", pattern: "github_token" }, { field: "evidence[0].note" }],
    error: "fixed" }) }] })).error;
  assert.equal(refused.message, api.MESSAGES.secret_detected);
  assert.deepEqual(refused.fields, ["patch.resolution", "evidence[0].note"]);
});

test("bridge refusals: a lost answer of a mutation is UNCERTAIN, never retried", () => {
  const f = (kind, mutating, code) => plain(api.bridgeFailure({ kind, method: "tools/call", message: "m", code }, mutating)).code;
  assert.equal(f("timeout", false), "timeout");
  assert.equal(f("timeout", true), "uncertain");
  assert.equal(f("closed", true), "uncertain");
  assert.equal(f("send", true), "not_sent");
  assert.equal(f("busy", false), "busy");
  assert.equal(f("no-host", false), "no_host");
  assert.equal(f("rpc", false, -32601), "host_no_tools");
  assert.equal(f("rpc", true, -32000), "uncertain");
  assert.equal(f("rpc", false, -32000), "refused");
});

test("request ids: ui- and 32 hex from the secure source, unique; none without a source", () => {
  const ids = new Set();
  for (let i = 0; i < 1000; i += 1) {
    const id = api.newRequestId(webcrypto);
    assert.match(id, /^ui-[0-9a-f]{32}$/);
    ids.add(id);
  }
  assert.equal(ids.size, 1000);
  assert.equal(api.newRequestId(null), null);
  assert.equal(api.newRequestId({}), null);
});

test("the bootstrap is validated; unknown actions and keys are ignored", () => {
  const good = { ok: true, schema: "memory_os.dashboard/1", dashboard: "ui://memory-os/dashboard.html", project: "demo",
    view: "tasks", store: { backend: "sqlite_s1", work_state: true }, actions: ["fact.forget", "task.transition", "fact.edit"],
    text: "fallback", extra: 1 };
  assert.deepEqual(plain(api.readBootstrap(good)), { project: "demo", view: "tasks", backend: "sqlite_s1", workState: true,
    actions: ["task.transition", "fact.forget"], text: "fallback" });
  assert.equal(api.readBootstrap({ ...good, schema: "memory_os.dashboard/2" }), null);
  assert.equal(api.readBootstrap({ ...good, ok: false }), null);
  assert.equal(api.readBootstrap({ ...good, project: "" }), null);
  assert.equal(plain(api.readBootstrap({ ...good, view: "admin", store: null, actions: "all" })).view, "facts");
  assert.deepEqual(plain(api.readBootstrap({ ...good, store: { backend: "jsonl", work_state: "yes" } })).workState, false);
});

test("transitions follow work_state.update: 3 statuses, reopen explicit", () => {
  const to = (status) => plain(api.allowedTransitions({ status })).map((t) => t.to);
  assert.deepEqual(to("open"), ["blocked", "done"]);
  assert.deepEqual(to("blocked"), ["open", "done"]);
  assert.deepEqual(to("done"), ["open"]);
  assert.deepEqual(to("in_progress"), []);
});

test("task updates: ETag of the last read, fresh request id, fixed reason, patch keys within APP_PATCH_KEYS", () => {
  const task = (status, extra = {}) => ({ task_id: "t1", status, etag: ETAG, next_action: "n", evidence: [], ...extra });
  const unblock = plain(api.taskUpdateArgs("demo", task("blocked"), "open", {}, RID));
  assert.deepEqual(unblock, { project: "demo", task_id: "t1", expected_etag: ETAG, request_id: RID,
    reason: "dashboard: blocked -> open", patch: { status: "open" } });
  assert.deepEqual(plain(api.taskUpdateArgs("demo", task("done"), "open", {}, RID)).patch, { status: "open", reopen: true });
  assert.equal(api.taskUpdateArgs("demo", task("open"), "blocked", { blocked_reason: " ", next_action: "x" }, RID), null);
  assert.deepEqual(plain(api.taskUpdateArgs("demo", task("open"), "blocked", { blocked_reason: " why ", next_action: "do" }, RID)).patch,
    { status: "blocked", blocked_reason: "why", next_action: "do" });
  assert.equal(api.taskUpdateArgs("demo", task("open"), "done", { resolution: "r" }, RID), null);
  const done = plain(api.taskUpdateArgs("demo", task("open"), "done", { resolution: "r", evidence_type: "artifact",
    evidence_ref: "ui/build.mjs", evidence_note: "" }, RID));
  assert.deepEqual([done.patch, done.evidence], [{ status: "done", resolution: "r" }, [{ type: "artifact", ref: "ui/build.mjs" }]]);
  const kept = plain(api.taskUpdateArgs("demo", task("blocked", { evidence: [{ type: "item", ref: "x" }] }), "done",
    { resolution: "r" }, RID));
  assert.equal("evidence" in kept, false);
  for (const args of [unblock, done, kept]) {
    assert.ok(Object.keys(args.patch).every((k) => APP_PATCH_KEYS.includes(k)));
    assert.equal("client_provenance" in args, false);
  }
  assert.equal(api.taskUpdateArgs("demo", task("done"), "blocked", { blocked_reason: "a", next_action: "b" }, RID), null);
  assert.equal(api.taskUpdateArgs("*", task("blocked"), "open", {}, RID), null);
  assert.equal(api.taskUpdateArgs("demo", task("blocked"), "open", {}, null), null);
  assert.equal(api.taskUpdateArgs("demo", { task_id: "t1", status: "blocked" }, "open", {}, RID), null);
});

test("forget is by item id with its revision and a request id, never by query", () => {
  const item = { id: "it1", revision: "a".repeat(64), text: "x" };
  assert.deepEqual(plain(api.forgetArgs("demo", item, RID)), { item_id: "it1", expected_revision: "a".repeat(64),
    request_id: RID, reason: "dashboard: forget", project: "demo" });
  assert.equal("project" in plain(api.forgetArgs("", item, RID)), false);
  assert.equal(api.forgetArgs("demo", { ...item, revision: "A".repeat(64) }, RID), null);
  assert.equal(api.forgetArgs("demo", { ...item, revision: undefined }, RID), null);
  assert.equal(api.forgetArgs("demo", item, null), null);
});

test("taskOf drops the envelope keys; isConcrete refuses * and blanks", () => {
  assert.deepEqual(plain(api.taskOf({ ok: true, unchanged: true, task_id: "t", history: [], possible_duplicates: [] })), { task_id: "t" });
  assert.deepEqual(["demo", "*", " ", "", null].map((p) => api.isConcrete(p)), [true, false, false, false, false]);
});
