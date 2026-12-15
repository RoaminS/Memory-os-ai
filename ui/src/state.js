// state.js: pure decisions of the dashboard (selection, theme, host variables, height, generations, grouping).
var THEMES = ["auto", "light", "dark"];
// Host variables (SEP-1865 hostContext.styles.variables) we take, onto ours. Never the accent nor the semantic
// colors (addendum: one cobalt accent, fixed ok/warn/err).
var HOST_VARIABLES = {
  "--color-background-primary": "--mo-bg",
  "--color-background-secondary": "--mo-surface",
  "--color-background-tertiary": "--mo-hover",
  "--color-text-primary": "--mo-text",
  "--color-text-secondary": "--mo-text-2",
  "--color-border-primary": "--mo-border",
  "--font-sans": "--mo-font-sans",
  "--font-mono": "--mo-font-mono",
  "--border-radius-md": "--mo-radius"
};

function moveIndex(index, count, key) {
  if (count <= 0) return -1;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  if (index < 0 || index >= count) return 0;
  if (key === "ArrowDown") return Math.min(count - 1, index + 1);
  if (key === "ArrowUp") return Math.max(0, index - 1);
  return index;
}

function nextTheme(theme) {
  return THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
}

// The user's choice first, then the host's theme, then the system preference.
function effectiveTheme(user, hostTheme, prefersDark) {
  if (user === "light" || user === "dark") return user;
  if (hostTheme === "light" || hostTheme === "dark") return hostTheme;
  return prefersDark ? "dark" : "light";
}

function safeCssValue(value) {
  return typeof value === "string" && value.length >= 1 && value.length <= 128 && /^[\x20-\x7e]+$/.test(value)
    && !/[;{}<>\\@]/.test(value) && !/(url|image-set|expression)\s*\(/i.test(value);
}

// [[our variable, value], ...] to apply; nothing unless the effective theme is the host's own theme.
function hostVariables(context, effective) {
  if (!isPlainObject(context) || context.theme !== effective) return [];
  var styles = isPlainObject(context.styles) ? context.styles : {};
  var vars = isPlainObject(styles.variables) ? styles.variables : {};
  var out = [];
  Object.keys(HOST_VARIABLES).forEach(function (name) {
    if (safeCssValue(vars[name])) out.push([HOST_VARIABLES[name], vars[name]]);
  });
  return out;
}

// Fullscreen, picture-in-picture or a fixed container: fill it; inline: 640 px at most (or the host's maximum).
function appHeight(context) {
  var c = isPlainObject(context) ? context : {};
  var dims = isPlainObject(c.containerDimensions) ? c.containerDimensions : {};
  if (c.displayMode === "fullscreen" || c.displayMode === "pip" || typeof dims.height === "number") return {fill: true};
  var max = typeof dims.maxHeight === "number" && dims.maxHeight >= 200 ? Math.floor(dims.maxHeight) : 640;
  return {fill: false, px: Math.min(640, max)};
}

// One counter per view: an answer that is not the latest request of its view is dropped.
function createGenerations() {
  var current = {};
  return {
    bump: function (name) {
      current[name] = (current[name] || 0) + 1;
      return current[name];
    },
    isCurrent: function (name, ticket) {
      return current[name] === ticket;
    }
  };
}

// Project suggestions: the given labels plus those of loaded items, unique, sorted, "*" first, at most 500.
function deriveProjects(known, items) {
  var seen = {};
  var out = [];
  (known || []).concat((items || []).map(function (it) { return it && it.project; })).forEach(function (p) {
    if (typeof p === "string" && p && p.length <= 512 && !seen[p]) {
      seen[p] = true;
      out.push(p);
    }
  });
  out.sort(function (a, b) {
    if (a === "*" || b === "*") return a === "*" ? -1 : 1;
    return a < b ? -1 : a > b ? 1 : 0;
  });
  return out.slice(0, 500);
}

function splitTasks(tasks) {
  var groups = {open: [], blocked: [], done: []};
  (tasks || []).forEach(function (t) {
    if (t && groups[t.status]) groups[t.status].push(t);
  });
  return groups;
}

// Timeline events grouped by local day, in the feed's order (oldest first).
function groupByDay(events, offset) {
  var groups = [];
  (events || []).forEach(function (ev) {
    var day = typeof ev.committed_at === "number" ? fmtDay(ev.committed_at * 1000, offset) : "unknown";
    var last = groups[groups.length - 1];
    if (!last || last.day !== day) groups.push({day: day, events: [ev]});
    else last.events.push(ev);
  });
  return groups;
}

// Item ids a page of events refers to, for one read-back by memory_list_items (A15: texts come only from there).
function eventItemIds(events, limit) {
  var seen = {};
  var out = [];
  (events || []).forEach(function (ev) {
    (Array.isArray(ev.refs) ? ev.refs : []).forEach(function (ref) {
      if (isPlainObject(ref) && LIST_KINDS.indexOf(ref.kind) >= 0 && typeof ref.id === "string" && !seen[ref.id]) {
        seen[ref.id] = true;
        out.push(ref.id);
      }
    });
  });
  return out.slice(0, limit || 100);
}

function isReplaced(item, nowMs) {
  if (!isPlainObject(item)) return false;
  if (typeof item.invalidated_by === "string" && item.invalidated_by) return true;
  var until = isoMs(item.valid_until);
  return isFinite(until) && until <= nowMs;
}
