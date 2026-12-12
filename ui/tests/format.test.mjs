// format.js: absolute dates at an injected offset (never the machine's zone), "As of" in ISO UTC, labels.
import { test } from "node:test";
import assert from "node:assert/strict";
import { load } from "./harness.mjs";

const f = load(["format.js"], ["fmtStamp", "fmtIso", "fmtEpoch", "fmtDay", "fmtClock", "endOfDayUtc", "id8", "shortHash",
  "opLabel", "actorLabel", "plural", "anchorText", "valueText", "offsetText"]);
const MS = Date.UTC(2026, 0, 2, 3, 4, 5);

test("absolute dates: YYYY-MM-DD HH:MM +HH:MM at the given offset", () => {
  assert.equal(f.fmtStamp(MS, 60), "2026-01-02 04:04 +01:00");
  assert.equal(f.fmtStamp(MS, -330), "2026-01-01 21:34 -05:30");
  assert.equal(f.fmtStamp(MS, 0), "2026-01-02 03:04 +00:00");
  assert.equal(f.fmtIso("2026-01-02T03:04:05+00:00", 840), "2026-01-02 17:04 +14:00");
  assert.equal(f.fmtEpoch(MS / 1000, 0), "2026-01-02 03:04 +00:00");
  assert.equal(f.fmtDay(MS, -240), "2026-01-01");
  assert.equal(f.fmtClock(MS, 0), "03:04");
  assert.equal(f.offsetText(-570), "-09:30");
});

test("unreadable dates are shown as given, never dropped", () => {
  assert.equal(f.fmtIso("yesterday-ish", 0), "yesterday-ish");
  assert.equal(f.fmtIso(null, 0), "");
  assert.equal(f.fmtIso(undefined, 0), "");
  assert.equal(f.fmtEpoch("12", 0), "");
});

test("As of: the end of the local day, in ISO UTC without milliseconds", () => {
  assert.equal(f.endOfDayUtc("2026-03-05", 60), "2026-03-05T22:59:59Z");
  assert.equal(f.endOfDayUtc("2026-03-05", -300), "2026-03-06T04:59:59Z");
  assert.equal(f.endOfDayUtc("2026-03-05", 0), "2026-03-05T23:59:59Z");
  assert.match(f.endOfDayUtc("2026-03-05"), /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:59Z$/);
  for (const bad of ["2026-02-30", "2026-13-01", "26-03-05", "", null, "2026-03-05T00:00"]) {
    assert.equal(f.endOfDayUtc(bad, 0), null);
  }
});

test("ids, hashes, labels and declared actors", () => {
  assert.equal(f.id8("0123456789abcdef"), "01234567");
  assert.equal(f.id8(null), "");
  assert.equal(f.shortHash("a".repeat(64)), "a".repeat(12) + "\u2026");
  assert.equal(f.opLabel("memory_task_update"), "Task updated");
  assert.equal(f.opLabel("memory_something_new"), "something new");
  assert.equal(f.opLabel("constructor"), "constructor");
  assert.equal(f.opLabel(null), "Change");
  assert.equal(f.actorLabel({ client_id: "codex", actor_label: "x" }), "codex");
  assert.equal(f.actorLabel({ actor_label: "build laptop" }), "build laptop");
  assert.equal(f.actorLabel(null), "unknown");
  assert.equal(f.actorLabel({ client_id: "c".repeat(100) }).length, 64);
  assert.equal(f.plural(1, "item", "items"), "1 item");
  assert.equal(f.plural(0, "item", "items"), "0 items");
});

test("code anchors of any reasonable shape, and plain values", () => {
  assert.equal(f.anchorText("ui/build.mjs:12"), "ui/build.mjs:12");
  assert.equal(f.anchorText({ path: "a.py", line: 3, symbol: "main" }), "a.py:3 main");
  // Lot 4 (K3): the form of code_anchors.render, commit shown short.
  assert.equal(f.anchorText({ path: "src/app.py", symbol: "App.main", line: 12, commit: "0123abcdef456789" }),
    "src/app.py:12 App.main @0123abcdef45");
  assert.equal(f.anchorText({ path: "src/app.py", commit: "abcdef0" }), "src/app.py @abcdef0");
  assert.equal(f.anchorText({ file: "b.py" }), "b.py");
  assert.equal(f.anchorText({ other: 1 }), "{\"other\":1}");
  assert.equal(f.anchorText(7), "7");
  assert.equal(f.valueText({ a: 1 }), "{\"a\":1}");
  assert.equal(f.valueText(null), "");
  assert.equal(f.valueText(false), "false");
});
