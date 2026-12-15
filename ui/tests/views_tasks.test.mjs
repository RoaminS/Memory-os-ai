// views_tasks.js: a task reloaded after a project switch never lands in the new project's view (Codex Lot 3, round 1).
import { test } from "node:test";
import assert from "node:assert/strict";
import { load, plain } from "./harness.mjs";

function setup() {
  let resolve;
  const calls = [];
  const A = { project: "P", view: "tasks", drawer: null, tasks: { items: [], notes: {}, busy: {} } };
  const globals = {
    A,
    call(key, args) { calls.push({ key, args: plain(args) }); return new Promise((r) => { resolve = r; }); },
    announce() {}, renderPanel() {}, renderDrawer() {},
  };
  const v = load(["format.js", "bridge.js", "api.js", "views_tasks.js"], ["reloadTask"], globals);
  return { v, A, calls, reply: (value) => resolve(value) };
}

test("a reply for the current project replaces the task", async () => {
  const { v, A, calls, reply } = setup();
  v.reloadTask("t1");
  assert.deepEqual(calls, [{ key: "taskGet", args: { project: "P", task_id: "t1" } }]);
  reply({ ok: true, value: { ok: true, task_id: "t1", status: "open", revision: 2 } });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(A.tasks.items), [{ task_id: "t1", status: "open", revision: 2 }]);
});

test("a reply that arrives after a project switch is ignored", async () => {
  const { v, A, reply } = setup();
  v.reloadTask("t1");
  A.project = "Q";
  A.tasks = { items: [], notes: {}, busy: {} };          // what resetData does on a project switch
  reply({ ok: true, value: { ok: true, task_id: "t1", status: "open", revision: 2 } });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(A.tasks.items), []);
  assert.deepEqual(plain(A.tasks.notes), {});
});

test("an error after a project switch is not written into the new project's notes", async () => {
  const { v, A, reply } = setup();
  v.reloadTask("t1");
  A.tasks = { items: [], notes: {}, busy: {} };
  reply({ ok: false, error: { code: "task_not_found" } });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(A.tasks.notes), {});
});
