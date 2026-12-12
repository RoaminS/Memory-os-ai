// state.js: selection, theme priority, host variables, height, generations, projects, grouping.
import { test } from "node:test";
import assert from "node:assert/strict";
import { load, plain } from "./harness.mjs";

const s = load(["format.js", "bridge.js", "api.js", "state.js"], ["moveIndex", "nextTheme", "effectiveTheme", "safeCssValue",
  "hostVariables", "appHeight", "createGenerations", "deriveProjects", "splitTasks", "groupByDay", "eventItemIds", "isReplaced"]);

test("selection moves within bounds; Home and End", () => {
  assert.equal(s.moveIndex(-1, 3, "ArrowDown"), 0);
  assert.equal(s.moveIndex(0, 3, "ArrowDown"), 1);
  assert.equal(s.moveIndex(2, 3, "ArrowDown"), 2);
  assert.equal(s.moveIndex(0, 3, "ArrowUp"), 0);
  assert.equal(s.moveIndex(2, 3, "ArrowUp"), 1);
  assert.equal(s.moveIndex(1, 3, "Home"), 0);
  assert.equal(s.moveIndex(1, 3, "End"), 2);
  assert.equal(s.moveIndex(5, 3, "ArrowUp"), 0);
  assert.equal(s.moveIndex(0, 0, "ArrowDown"), -1);
});

test("theme: the user's choice, then the host's, then the system", () => {
  assert.deepEqual(["auto", "light", "dark"].map(s.nextTheme), ["light", "dark", "auto"]);
  assert.equal(s.effectiveTheme("dark", "light", false), "dark");
  assert.equal(s.effectiveTheme("auto", "light", true), "light");
  assert.equal(s.effectiveTheme("auto", null, true), "dark");
  assert.equal(s.effectiveTheme("auto", "sepia", false), "light");
});

test("host variables: a closed list, only for the host's own theme, values checked; never the accent", () => {
  const context = { theme: "dark", styles: { variables: {
    "--color-background-primary": "#101010", "--color-text-primary": "rgb(1, 2, 3)", "--font-sans": "Inter, system-ui",
    "--color-border-primary": "url(https://x.invalid/a.png)", "--color-text-secondary": "red; background: blue",
    "--color-background-secondary": "x".repeat(129), "--color-background-tertiary": "caf\u00e9",
    "--color-accent": "#ff0000", "--border-radius-md": "expression(alert(1))" } } };
  assert.deepEqual(plain(s.hostVariables(context, "dark")), [["--mo-bg", "#101010"], ["--mo-text", "rgb(1, 2, 3)"],
    ["--mo-font-sans", "Inter, system-ui"]]);
  assert.deepEqual(plain(s.hostVariables(context, "light")), []);
  assert.deepEqual(plain(s.hostVariables({ theme: "dark" }, "dark")), []);
  for (const bad of ["", "a{b}", "a<b", "a\\b", "@import x", "image-set(x)", 7]) assert.equal(s.safeCssValue(bad), false);
});

test("height: fill when fullscreen, pip or a fixed container; inline at most 640 px", () => {
  assert.deepEqual(plain(s.appHeight({ displayMode: "fullscreen" })), { fill: true });
  assert.deepEqual(plain(s.appHeight({ displayMode: "pip" })), { fill: true });
  assert.deepEqual(plain(s.appHeight({ containerDimensions: { height: 300 } })), { fill: true });
  assert.deepEqual(plain(s.appHeight({ containerDimensions: { maxHeight: 500.7 } })), { fill: false, px: 500 });
  assert.deepEqual(plain(s.appHeight({ containerDimensions: { maxHeight: 4000 } })), { fill: false, px: 640 });
  assert.deepEqual(plain(s.appHeight({ containerDimensions: { maxHeight: 50 } })), { fill: false, px: 640 });
  assert.deepEqual(plain(s.appHeight(null)), { fill: false, px: 640 });
});

test("generations: only the latest request of a view is current", () => {
  const g = s.createGenerations();
  const first = g.bump("facts");
  const second = g.bump("facts");
  const other = g.bump("tasks");
  assert.deepEqual([g.isCurrent("facts", first), g.isCurrent("facts", second), g.isCurrent("tasks", other)], [false, true, true]);
});

test("projects: unique, sorted, * first, at most 500", () => {
  assert.deepEqual(plain(s.deriveProjects(["demo", "*"], [{ project: "alpha" }, { project: "demo" }, { project: "" }, null])),
    ["*", "alpha", "demo"]);
  const many = Array.from({ length: 600 }, (_, i) => ({ project: "p" + String(i).padStart(3, "0") }));
  assert.equal(s.deriveProjects([], many).length, 500);
});

test("tasks split by status; events grouped by local day, in order", () => {
  const groups = plain(s.splitTasks([{ status: "open" }, { status: "done" }, { status: "blocked" }, { status: "x" }, null]));
  assert.deepEqual([groups.open.length, groups.blocked.length, groups.done.length], [1, 1, 1]);
  const day = Date.UTC(2026, 4, 1, 23, 30) / 1000;
  const days = plain(s.groupByDay([{ committed_at: day }, { committed_at: day + 3600 }, { committed_at: "x" }], 0));
  assert.deepEqual(days.map((g) => [g.day, g.events.length]), [["2026-05-01", 1], ["2026-05-02", 1], ["unknown", 1]]);
  assert.deepEqual(plain(s.groupByDay([{ committed_at: day }, { committed_at: day + 3600 }], 120)).map((g) => g.day), ["2026-05-02"]);
});

test("timeline read-back ids: listable kinds only, unique, bounded", () => {
  const events = [{ refs: [{ id: "a", kind: "fact" }, { id: "t", kind: "task" }, { id: "b", kind: "block" }] },
    { refs: [{ id: "a", kind: "fact" }, { id: "c", kind: "belief" }, { id: "e", kind: "episode" }, "x"] }, { refs: null }];
  assert.deepEqual(plain(s.eventItemIds(events)), ["a", "c"]);
  assert.deepEqual(plain(s.eventItemIds(events, 1)), ["a"]);
});

test("replaced: invalidated by another item, or no longer valid", () => {
  const now = Date.UTC(2026, 0, 1);
  assert.equal(s.isReplaced({ invalidated_by: "x" }, now), true);
  assert.equal(s.isReplaced({ valid_until: "2025-12-31T00:00:00Z" }, now), true);
  assert.equal(s.isReplaced({ valid_until: "2026-06-01T00:00:00Z" }, now), false);
  assert.equal(s.isReplaced({ valid_until: null, invalidated_by: null }, now), false);
});
