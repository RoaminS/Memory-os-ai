// format.js: pure formatting (dates, ids, labels). No DOM, no I/O.
function pad2(n) {
  return (n < 10 ? "0" : "") + String(n);
}

function localOffset(ms) {
  return -new Date(ms).getTimezoneOffset();
}

function offsetText(minutes) {
  var m = Math.abs(minutes);
  return (minutes < 0 ? "-" : "+") + pad2(Math.floor(m / 60)) + ":" + pad2(m % 60);
}

// The wall clock of an instant at a fixed offset (minutes east of UTC), read with the UTC getters.
function wallClock(ms, offset) {
  var d = new Date(ms + offset * 60000);
  return {y: d.getUTCFullYear(), mo: d.getUTCMonth() + 1, d: d.getUTCDate(), h: d.getUTCHours(), mi: d.getUTCMinutes(),
    s: d.getUTCSeconds()};
}

function offsetFor(ms, offset) {
  return typeof offset === "number" ? offset : localOffset(ms);
}

function fmtDay(ms, offset) {
  var w = wallClock(ms, offsetFor(ms, offset));
  return String(w.y).padStart(4, "0") + "-" + pad2(w.mo) + "-" + pad2(w.d);
}

function fmtClock(ms, offset) {
  var w = wallClock(ms, offsetFor(ms, offset));
  return pad2(w.h) + ":" + pad2(w.mi);
}

// Absolute date: "YYYY-MM-DD HH:MM +HH:MM" in the viewer's zone (or the given offset).
function fmtStamp(ms, offset) {
  var o = offsetFor(ms, offset);
  return fmtDay(ms, o) + " " + fmtClock(ms, o) + " " + offsetText(o);
}

function isoMs(value) {
  if (typeof value !== "string" || value.length < 4 || value.length > 64) return NaN;
  return Date.parse(value);
}

// An ISO date of the server, shown absolute; anything unreadable is shown as given (never dropped).
function fmtIso(value, offset) {
  var ms = isoMs(value);
  if (!isFinite(ms)) return value === null || value === undefined ? "" : String(value);
  return fmtStamp(ms, offset);
}

function fmtEpoch(seconds, offset) {
  if (typeof seconds !== "number" || !isFinite(seconds)) return "";
  return fmtStamp(Math.round(seconds * 1000), offset);
}

// "As of" a local day: the end of that day (23:59:59 local) as ISO UTC "YYYY-MM-DDTHH:MM:SSZ"; null if invalid.
function endOfDayUtc(day, offset) {
  var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(typeof day === "string" ? day : "");
  if (!m) return null;
  var y = Number(m[1]);
  var mo = Number(m[2]);
  var d = Number(m[3]);
  var wall = Date.UTC(y, mo - 1, d, 23, 59, 59);
  var check = new Date(wall);
  if (check.getUTCFullYear() !== y || check.getUTCMonth() !== mo - 1 || check.getUTCDate() !== d) return null;
  var real = typeof offset === "number" ? wall - offset * 60000 : new Date(y, mo - 1, d, 23, 59, 59).getTime();
  var w = wallClock(real, 0);
  return String(w.y).padStart(4, "0") + "-" + pad2(w.mo) + "-" + pad2(w.d) + "T" + pad2(w.h) + ":" + pad2(w.mi) + ":"
    + pad2(w.s) + "Z";
}

function id8(id) {
  return typeof id === "string" ? id.slice(0, 8) : "";
}

function shortHash(value) {
  return typeof value === "string" && value.length > 14 ? value.slice(0, 12) + "\u2026" : String(value || "");
}

// Labels of the operations of the change feed, keyed WITHOUT the "memory_" prefix: the page names no tool it may
// not call (the policy test reads every memory_* name of the page as a tool).
var OP_LABELS = {
  chat_save: "Chat saved",
  add_facts: "Facts added",
  forget: "Forgotten",
  ingest: "Ingested",
  migrate_v3: "Migrated",
  consolidate: "Consolidated",
  compact: "Compacted",
  block_set: "Block set",
  block_compare_and_set: "Block updated",
  task_create: "Task created",
  task_update: "Task updated"
};

function opLabel(operation) {
  if (typeof operation !== "string") return "Change";
  var name = operation.replace(/^memory_/, "");
  if (Object.prototype.hasOwnProperty.call(OP_LABELS, name)) return OP_LABELS[name];
  return name.replace(/_/g, " ");
}

// Who wrote it, as declared by the client (never authenticated).
function actorLabel(changedBy) {
  var c = changedBy && typeof changedBy === "object" ? changedBy : {};
  var name = typeof c.client_id === "string" && c.client_id ? c.client_id
    : typeof c.actor_label === "string" && c.actor_label ? c.actor_label : "unknown";
  return name.length > 64 ? name.slice(0, 63) + "\u2026" : name;
}

function plural(n, one, many) {
  return String(n) + " " + (n === 1 ? one : many);
}

// A code anchor of any reasonable shape: a string, or {path|file, line, symbol, commit}. Lot 4 (K3, K8): the server
// sends {path, symbol?, line?, commit?} (code_anchors.render: validated, masked); the commit is shown short (12).
function anchorText(anchor) {
  if (typeof anchor === "string") return anchor;
  if (!anchor || typeof anchor !== "object") return String(anchor);
  var path = typeof anchor.path === "string" ? anchor.path : typeof anchor.file === "string" ? anchor.file : "";
  if (!path) return JSON.stringify(anchor).slice(0, 200);
  var line = typeof anchor.line === "number" || typeof anchor.line === "string" ? ":" + anchor.line : "";
  var symbol = typeof anchor.symbol === "string" && anchor.symbol ? " " + anchor.symbol : "";
  var commit = typeof anchor.commit === "string" && anchor.commit ? " @" + anchor.commit.slice(0, 12) : "";
  return path + line + symbol + commit;
}

function valueText(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}
