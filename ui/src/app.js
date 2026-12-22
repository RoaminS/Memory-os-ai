// app.js: boot, the shell (bar, tabs, theme, project, search, keyboard, height) and the loading of each view.
// Data come ONLY from the tools of api.js; facts' texts ONLY from memory_list_items (A15).
var A = {
  bridge: null, boot: null, context: {}, theme: "auto", view: "facts", project: "", known: [], atDay: "", atTime: null,
  dark: null, narrow: null, random: null, el: {}, gens: createGenerations(), rowData: [], drawer: null, connected: false,
  facts: null, search: null, tasks: null, timeline: null, cameFrom: "", away: null, shortcuts: true,
  sel: {facts: -1, tasks: -1, timeline: -1}, scrollTops: {facts: 0, tasks: 0, timeline: 0}
};

function resetData() {
  A.facts = {items: [], next: null, more: false, status: "idle", error: null, tag: A.facts ? A.facts.tag : null,
    hideReplaced: A.facts ? A.facts.hideReplaced : false};
  A.search = {query: "", status: "idle", items: [], error: null};
  A.tasks = {items: [], next: null, more: false, status: "idle", error: null, showDone: false, form: null, notes: {},
    busy: {}};
  A.timeline = {events: [], next: null, more: false, status: "idle", error: null, snippets: {}, coverage: null, epoch: 0};
  A.sel = {facts: -1, tasks: -1, timeline: -1};
}

function call(key, args) {
  var mutating = MUTATING[key] === true;
  return A.bridge.callTool(TOOLS[key], args).then(decodeResult, function (error) {
    return {ok: false, error: bridgeFailure(error, mutating)};
  });
}

// ------------------------------------------------------------------------------------------------ shared pieces
function setState(tone, text, title) {
  A.el.state.setAttribute("data-tone", tone);
  A.el.stateText.textContent = text;
  A.el.state.title = title || text;
}

function storeLabel(backend) {
  if (backend === "sqlite_s1") return "SQLite \u00b7 Local";
  if (backend === "jsonl") return "JSONL \u00b7 Local";
  return "Local";
}

function busy(on) {
  A.el.scroll.setAttribute("aria-busy", on ? "true" : "false");
}

function skeletons(n) {
  var out = [];
  for (var i = 0; i < (n || 5); i += 1) out.push(h("div", {class: "skeleton", "aria-hidden": "true"}));
  return h("div", {"aria-hidden": "true"}, out);
}

function detailsOf(error) {
  if (!error || !error.details) return null;
  return h("details", {class: "details"}, h("summary", null, "Details"), h("pre", null, error.details));
}

function button(label, onClick, attrs) {
  var b = h("button", Object.assign({type: "button", class: "btn"}, attrs || {}), label);
  b.addEventListener("click", onClick);
  return b;
}

function errorBox(error, retry, title) {
  var actions = retry ? h("div", {class: "actions"}, button([icon("refresh"), "Retry"], retry)) : null;
  return h("div", {class: "box", role: "alert"}, icon("alert"), h("h2", null, title || "Could not load"),
    h("p", null, error.message), actions, detailsOf(error));
}

function emptyBox(title, text, actions) {
  return h("div", {class: "box"}, icon("inbox"), h("h2", null, title), text ? h("p", null, text) : null,
    actions && actions.length ? h("div", {class: "actions"}, actions) : null);
}

function moreButton(label, loading, onClick) {
  if (loading) return h("div", {class: "more"}, h("span", {class: "count", role: "status"}, "Loading\u2026"));
  return h("div", {class: "more"}, button(label, onClick, {id: "mo-more"}));
}

function inlineError(error, retry) {
  return h("div", {class: "banner", role: "alert"}, icon("alert"), h("p", null, error.message),
    retry ? button([icon("refresh"), "Retry"], retry, {class: "btn small"}) : null);
}

function projectPicker(text) {
  var options = A.known.filter(isConcrete).slice(0, 12).map(function (p) {
    return button(p, function () { setProject(p); }, {class: "btn small", title: "Use project " + p});
  });
  return emptyBox("Choose a project", text + " Type its name in the Project field" + (options.length ? " or pick one:" : "."),
    options);
}

function timeNode(iso) {
  if (typeof iso !== "string" || !iso) return null;
  return h("time", {class: "mono", datetime: iso}, fmtIso(iso));
}

function learnProjects(items) {
  var next = deriveProjects(A.known, items);
  if (next.join("\n") !== A.known.join("\n")) {
    A.known = next;
    fill(A.el.projects, next.map(function (p) { return h("option", {value: p}); }));
  }
}

// ------------------------------------------------------------------------------------------- views and panel
function tasksReady() {
  return A.boot.workState && isConcrete(A.project);
}

function timelineReady() {
  return A.boot.backend === "sqlite_s1" && isConcrete(A.project);
}

function ensureLoaded(view) {
  if (!A.boot) return;
  if (view === "facts" && A.facts.status === "idle") loadFacts(true);
  if (view === "tasks" && A.tasks.status === "idle" && tasksReady()) loadTasks(true);
  if (view === "timeline" && A.timeline.status === "idle" && timelineReady()) loadTimeline(true);
}

// The control that had the focus keeps it (by id). When it is gone, the focus goes to the selected row, else to the list,
// never to the top of the page; a control that is only away while loading (Load more) gets it back when it returns.
function renderPanel() {
  if (!A.boot) return;
  var active = document.activeElement;
  var inside = A.el.panel.contains(active);
  var wanted = !inside ? "" : A.away && A.away.at === active.id ? A.away.id : active.id;
  if (A.view === "facts") renderFacts();
  else if (A.view === "tasks") renderTasks();
  else renderTimeline();
  markSelection();
  A.away = null;
  if (!inside) return;
  var again = wanted ? document.getElementById(wanted) : null;
  if (!again || again.disabled) {
    again = rowButtons()[A.sel[A.view]] || A.el.scroll;
    A.away = {id: wanted, at: again.id};
  }
  again.focus();
}

function rowButtons() {
  return Array.prototype.slice.call(A.el.scroll.querySelectorAll(".row > .row-main"));
}

function markSelection() {
  var index = A.sel[A.view];
  rowButtons().forEach(function (b, i) {
    if (i === index) b.parentNode.setAttribute("aria-current", "true");
    else b.parentNode.removeAttribute("aria-current");
  });
}

function select(index, focus) {
  A.sel[A.view] = index;
  markSelection();
  var target = rowButtons()[index];
  if (target) {
    if (focus) target.focus();
    target.scrollIntoView({block: "nearest"});
  }
}

function openRow(index) {
  var entry = A.rowData[index];
  if (entry) openDrawer(entry.type, entry.value);
}

function setView(view, focusTab) {
  if (VIEWS.indexOf(view) < 0) return;
  if (A.view !== view) A.scrollTops[A.view] = A.el.scroll.scrollTop;
  A.view = view;
  VIEWS.forEach(function (v) {
    var on = v === view;
    A.el.tabs[v].setAttribute("aria-selected", on ? "true" : "false");
    A.el.tabs[v].tabIndex = on ? 0 : -1;
  });
  A.el.panel.setAttribute("aria-labelledby", "mo-tab-" + view);
  if (focusTab) A.el.tabs[view].focus();
  if (A.drawer) closeDrawer(false);
  renderPanel();
  A.el.scroll.scrollTop = A.scrollTops[view] || 0;
  ensureLoaded(view);
}

function setProject(value) {
  var p = typeof value === "string" ? value.trim() : "";
  if (!p) p = A.boot.project;
  A.el.project.value = p;
  if (p === A.project) return;
  A.project = p;
  resetData();
  A.el.search.value = "";
  if (A.drawer) closeDrawer(false);
  A.scrollTops = {facts: 0, tasks: 0, timeline: 0};
  A.el.scroll.scrollTop = 0;
  renderPanel();
  ensureLoaded(A.view);
  announce("Project " + p);
}

function setAsOf(day) {
  var at = day ? endOfDayUtc(day) : null;
  A.atDay = at ? day : "";
  A.atTime = at;
  loadFacts(true);
  if (A.search.query) runSearch(A.search.query);
}

// ----------------------------------------------------------------------------------------------- the loaders
function loadFacts(reset) {
  var f = A.facts;
  var gen = A.gens.bump("facts");
  var args = {project: A.project, limit: 50};
  if (f.tag) args.tags = [f.tag];
  if (A.atTime) args.at_time = A.atTime;
  if (reset) {
    f.items = [];
    f.next = null;
    f.more = false;
    A.sel.facts = -1;
  } else if (f.next) {
    args.cursor = f.next;
  }
  f.status = "loading";
  f.error = null;
  if (A.view === "facts") renderPanel();
  call("items", args).then(function (r) {
    if (!A.gens.isCurrent("facts", gen)) return;
    if (r.ok) {
      var items = Array.isArray(r.value.items) ? r.value.items.filter(isPlainObject) : [];
      f.items = f.items.concat(items);
      f.next = typeof r.value.next_cursor === "string" ? r.value.next_cursor : null;
      f.more = r.value.has_more === true && f.next !== null;
      f.status = "ready";
      learnProjects(items);
      if (A.view === "facts" && !A.search.query) announce(plural(f.items.length, "item", "items") + (f.more ? ", more available" : ""));
    } else if (!reset && r.error.code === "cursor_invalid") {
      loadFacts(true);
      return;
    } else {
      f.status = "error";
      f.error = r.error;
    }
    if (A.view === "facts") renderPanel();
  });
}

function runSearch(text) {
  var query = typeof text === "string" ? text.trim().slice(0, 512) : "";
  if (!query) {
    clearSearch();
    return;
  }
  var s = A.search = {query: query, status: "loading", items: [], error: null};
  var gen = A.gens.bump("search");
  A.sel.facts = -1;
  if (A.view !== "facts") setView("facts", false);
  else renderPanel();
  var args = {query: query, top_k: 50, kinds: LIST_KINDS, project: A.project};
  if (A.atTime) args.at_time = A.atTime;
  call("search", args).then(function (r) {
    if (!A.gens.isCurrent("search", gen)) return null;
    if (!r.ok) return r;
    var ids = [];
    (Array.isArray(r.value.hits) ? r.value.hits : []).forEach(function (hit) {
      if (isPlainObject(hit) && typeof hit.id === "string" && ids.indexOf(hit.id) < 0) ids.push(hit.id);
    });
    if (!ids.length) return {ok: true, value: {items: []}, order: []};
    // A15: the search only identifies; the texts are read back through memory_list_items.
    var read = {project: A.project, ids: ids.slice(0, 100), limit: 100};
    if (A.atTime) read.at_time = A.atTime;
    return call("items", read).then(function (back) {
      back.order = ids;
      return back;
    });
  }).then(function (r) {
    if (!r || !A.gens.isCurrent("search", gen)) return;
    if (r.ok) {
      var byId = {};
      (Array.isArray(r.value.items) ? r.value.items : []).filter(isPlainObject).forEach(function (it) { byId[it.id] = it; });
      s.items = (r.order || []).filter(function (id) { return byId[id]; }).map(function (id) { return byId[id]; });
      s.status = "ready";
      learnProjects(s.items);
      announce(plural(s.items.length, "result", "results"));
    } else {
      s.status = "error";
      s.error = r.error;
    }
    if (A.view === "facts") renderPanel();
  });
}

function clearSearch() {
  A.gens.bump("search");
  A.search = {query: "", status: "idle", items: [], error: null};
  A.el.search.value = "";
  A.sel.facts = -1;
  if (A.view === "facts") renderPanel();
  announce("Search cleared");
}

function loadTasks(reset) {
  var t = A.tasks;
  var gen = A.gens.bump("tasks");
  var args = {project: A.project, status: ["open", "blocked", "done"], limit: 100};
  if (reset) {
    t.items = [];
    t.next = null;
    t.more = false;
    A.sel.tasks = -1;
  } else if (t.next) {
    args.cursor = t.next;
  }
  t.status = "loading";
  t.error = null;
  if (A.view === "tasks") renderPanel();
  call("taskList", args).then(function (r) {
    if (!A.gens.isCurrent("tasks", gen)) return;
    if (r.ok) {
      var known = {};
      t.items.forEach(function (task) { known[task.task_id] = true; });
      (Array.isArray(r.value.tasks) ? r.value.tasks : []).filter(isPlainObject).forEach(function (task) {
        if (!known[task.task_id]) t.items.push(taskOf(task));
      });
      t.next = typeof r.value.cursor === "string" ? r.value.cursor : null;
      t.more = t.next !== null;
      t.status = "ready";
      if (A.view === "tasks") announce(plural(t.items.length, "task", "tasks"));
    } else if (!reset && r.error.code === "cursor_stale") {
      loadTasks(true);
      return;
    } else {
      t.status = "error";
      t.error = r.error;
    }
    if (A.view === "tasks") renderPanel();
  });
}

function loadTimeline(reset) {
  var t = A.timeline;
  var gen = A.gens.bump("timeline");
  var args = {view: "changes", project: A.project, limit: 50};
  if (reset) {
    t.events = [];
    t.next = null;
    t.more = false;
    t.snippets = {};
    t.epoch += 1;
    A.sel.timeline = -1;
  } else if (t.next) {
    args.since_cursor = t.next;
  }
  var epoch = t.epoch;
  t.status = "loading";
  t.error = null;
  if (A.view === "timeline") renderPanel();
  call("timeline", args).then(function (r) {
    if (!A.gens.isCurrent("timeline", gen)) return;
    if (r.ok) {
      var events = (Array.isArray(r.value.events) ? r.value.events : []).filter(isPlainObject);
      t.events = t.events.concat(events);
      if (typeof r.value.next_cursor === "string") t.next = r.value.next_cursor;
      t.more = r.value.has_more === true;
      t.coverage = typeof r.value.coverage_start === "number" ? r.value.coverage_start : t.coverage;
      t.status = "ready";
      if (A.view === "timeline") announce(plural(t.events.length, "change", "changes"));
      readSnippets(events, epoch);
    } else if (!reset && (r.error.code === "cursor_invalid" || r.error.code === "cursor_expired")) {
      loadTimeline(true);
      return;
    } else {
      t.status = "error";
      t.error = r.error;
    }
    if (A.view === "timeline") renderPanel();
  });
}

// A15: what an event wrote is shown only as memory_list_items returns it (masked), never from the feed itself.
function readSnippets(events, epoch) {
  var t = A.timeline;
  var ids = eventItemIds(events, 100).filter(function (id) { return !Object.prototype.hasOwnProperty.call(t.snippets, id); });
  if (!ids.length) return;
  call("items", {project: A.project, ids: ids, limit: 100}).then(function (r) {
    if (!r.ok || A.timeline !== t || t.epoch !== epoch) return;
    (Array.isArray(r.value.items) ? r.value.items : []).filter(isPlainObject).forEach(function (it) {
      if (typeof it.id === "string") t.snippets[it.id] = typeof it.text === "string" ? it.text : "";
    });
    if (A.view === "timeline") renderPanel();
  });
}

// ------------------------------------------------------------------------------------------ theme and height
function applyTheme() {
  var hostTheme = A.context.theme === "light" || A.context.theme === "dark" ? A.context.theme : null;
  var effective = effectiveTheme(A.theme, hostTheme, !!(A.dark && A.dark.matches));
  var root = document.documentElement;
  root.dataset.theme = A.theme === "auto" && !hostTheme ? "auto" : effective;
  Object.keys(HOST_VARIABLES).forEach(function (name) { root.style.removeProperty(HOST_VARIABLES[name]); });
  hostVariables(A.context, effective).forEach(function (pair) { root.style.setProperty(pair[0], pair[1]); });
  fill(A.el.theme, icon(A.theme === "light" ? "sun" : A.theme === "dark" ? "moon" : "monitor"));
  A.el.theme.setAttribute("aria-label", "Theme: " + A.theme + ". Change theme");
  A.el.theme.title = "Theme: " + A.theme;
}

function applyHeight() {
  var size = appHeight(A.context);
  var root = document.documentElement;
  if (size.fill || !A.bridge.hasHost()) {
    root.style.setProperty("--mo-app-h", "100vh");
  } else {
    root.style.setProperty("--mo-app-h", size.px + "px");
    if (A.connected) A.bridge.notifySize({height: size.px});
  }
}

// ---------------------------------------------------------------------------------------------- the keyboard
function isEditable(el) {
  if (!el || !el.tagName) return false;
  if (el.tagName === "TEXTAREA" || el.tagName === "SELECT") return true;
  if (el.tagName === "INPUT") return ["button", "checkbox", "radio", "submit", "reset"].indexOf(el.type) < 0;
  return el.isContentEditable === true;
}

function onKeyDown(ev) {
  var target = ev.target;
  if (ev.key === "Escape") {
    if (A.drawer) {
      ev.preventDefault();
      closeDrawer(true);
    } else if (target === A.el.search && (A.el.search.value || A.search.query)) {
      ev.preventDefault();
      clearSearch();
    } else if (A.view === "tasks" && A.tasks.form) {
      ev.preventDefault();
      cancelForm();
    }
    return;
  }
  if (!A.boot || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey || isEditable(target)) return;
  if (!A.shortcuts && ev.key.length === 1) return;
  if (ev.key === "/") {
    ev.preventDefault();
    A.el.search.focus();
    A.el.search.select();
  } else if (ev.key === "1" || ev.key === "2" || ev.key === "3") {
    ev.preventDefault();
    setView(VIEWS[Number(ev.key) - 1], false);
  } else if (["ArrowDown", "ArrowUp", "Home", "End"].indexOf(ev.key) >= 0 && !(target && target.getAttribute
      && target.getAttribute("role") === "tab")) {
    if (!A.rowData.length) return;
    ev.preventDefault();
    var index = moveIndex(A.sel[A.view], A.rowData.length, ev.key);
    select(index, !(A.drawer && A.narrow && A.narrow.matches));
    if (A.drawer) openRow(index);
  }
}

function onTabKey(ev) {
  var i = VIEWS.indexOf(A.view);
  var next = ev.key === "ArrowRight" ? (i + 1) % VIEWS.length : ev.key === "ArrowLeft" ? (i + VIEWS.length - 1) % VIEWS.length
    : ev.key === "Home" ? 0 : ev.key === "End" ? VIEWS.length - 1 : -1;
  if (next < 0) return;
  ev.preventDefault();
  setView(VIEWS[next], true);
}

// WCAG 2.1.4: a shortcut made of one character can be turned off (speech input would trigger it).
function shortcutsControl() {
  var box = h("input", {type: "checkbox", id: "mo-shortcuts"});
  box.checked = true;
  box.addEventListener("change", function () {
    A.shortcuts = box.checked;
    [[A.el.search, "/"], [A.el.tabs.facts, "1"], [A.el.tabs.tasks, "2"], [A.el.tabs.timeline, "3"]].forEach(function (pair) {
      if (box.checked) pair[0].setAttribute("aria-keyshortcuts", pair[1]);
      else pair[0].removeAttribute("aria-keyshortcuts");
    });
  });
  return h("label", {class: "check foot", for: "mo-shortcuts"}, box, "Single-key shortcuts (/ 1 2 3)");
}

// --------------------------------------------------------------------------------------------------- the boot
function showFatal(error) {
  A.boot = null;
  setState("warn", "Unavailable", error.message);
  clear(A.el.toolbar);
  busy(false);
  var retry = error.code === "no_host" ? null : retryBoot;
  fill(A.el.scroll, error.code === "no_host"
    ? emptyBox("Memory OS ai dashboard", error.message)
    : errorBox(error, retry, "Dashboard unavailable"));
}

function openArguments(raw) {
  var args = {};
  if (isPlainObject(raw) && typeof raw.project === "string" && raw.project && raw.project.length <= 512) args.project = raw.project;
  if (isPlainObject(raw) && VIEWS.indexOf(raw.view) >= 0) args.view = raw.view;
  return args;
}

function start(result) {
  if (!result.ok) {
    showFatal(result.error);
    return;
  }
  var boot = readBootstrap(result.value);
  if (!boot) {
    showFatal(apiError("protocol", "memory_open_dashboard did not answer a dashboard this version understands."));
    return;
  }
  A.boot = boot;
  A.project = boot.project;
  resetData();
  learnProjects([{project: "*"}, {project: boot.project}]);
  A.el.project.value = boot.project;
  setState("ok", storeLabel(boot.backend), "Local memory store (" + boot.backend + "); nothing leaves this machine");
  A.view = boot.view;
  setView(boot.view, false);
}

function retryBoot() {
  setState("idle", "Connecting\u2026");
  fill(A.el.scroll, skeletons(3));
  call("open", openArguments(A.bridge.last("tool-input"))).then(start);
}

// With a host that opened the dashboard through the tool (hostContext.toolInfo), its tool-result is the bootstrap;
// otherwise (or if it does not come within 20 s, or is not a dashboard) the dashboard asks for it itself.
function obtainBootstrap(win, fromHost) {
  function direct() {
    return call("open", openArguments(A.bridge.last("tool-input")));
  }
  if (!fromHost) return direct();
  return new Promise(function (resolve) {
    var done = false;
    var off = null;
    var timer = null;
    function settleWith(result) {
      if (done) return;
      done = true;
      if (off) off();
      if (timer !== null) win.clearTimeout(timer);
      var decoded = result === null ? null : decodeResult(result);
      resolve(decoded && decoded.ok && readBootstrap(decoded.value) ? decoded : null);
    }
    off = A.bridge.on("tool-result", settleWith);
    timer = win.setTimeout(function () { settleWith(null); }, 20000);
    if (A.bridge.last("tool-result") !== undefined) settleWith(A.bridge.last("tool-result"));
  }).then(function (decoded) {
    return decoded || direct();
  });
}

function boot(win, doc) {
  var get = function (id) { return doc.getElementById(id); };
  A.random = win.crypto || null;
  A.el = {bar: get("mo-bar"), state: get("mo-state"), stateText: get("mo-state-text"), project: get("mo-project"),
    projects: get("mo-projects"), search: get("mo-search"), tabsBox: get("mo-tabs"), theme: get("mo-theme"),
    panel: get("mo-panel"), toolbar: get("mo-toolbar"), scroll: get("mo-scroll"), drawer: get("mo-drawer"),
    tabs: {facts: get("mo-tab-facts"), tasks: get("mo-tab-tasks"), timeline: get("mo-tab-timeline")}};
  var searchBox = get("mo-search-box");
  searchBox.insertBefore(icon("search"), searchBox.firstChild);
  A.el.scroll.tabIndex = -1;
  A.el.panel.appendChild(shortcutsControl());
  resetData();
  A.dark = win.matchMedia ? win.matchMedia("(prefers-color-scheme: dark)") : null;
  A.narrow = win.matchMedia ? win.matchMedia("(max-width: 719px)") : null;
  if (A.dark && A.dark.addEventListener) A.dark.addEventListener("change", applyTheme);
  if (A.narrow && A.narrow.addEventListener) A.narrow.addEventListener("change", function () { if (A.drawer) renderDrawer(); });
  VIEWS.forEach(function (v) {
    A.el.tabs[v].addEventListener("click", function () { setView(v, false); });
  });
  A.el.tabsBox.addEventListener("keydown", onTabKey);
  A.el.theme.addEventListener("click", function () {
    A.theme = nextTheme(A.theme);
    applyTheme();
    announce("Theme " + A.theme);
  });
  A.el.project.addEventListener("change", function () { if (A.boot) setProject(A.el.project.value); });
  A.el.project.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && A.boot) {
      ev.preventDefault();
      setProject(A.el.project.value);
    }
  });
  A.el.search.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && A.boot) {
      ev.preventDefault();
      runSearch(A.el.search.value);
    }
  });
  A.el.search.addEventListener("input", function () {
    if (!A.el.search.value && A.search.query) clearSearch();
  });
  // A row that takes the focus by Tab comes whole into view, as with the arrows: Firefox does not scroll to a row it already
  // shows in part. Never on a click: the list would move under the pointer.
  A.el.scroll.addEventListener("focusin", function (ev) {
    if (ev.target.matches(".row > .row-main:focus-visible")) ev.target.scrollIntoView({block: "nearest"});
  });
  doc.addEventListener("keydown", onKeyDown);
  A.bridge = createBridge(win);
  A.bridge.on("host-context", function (context) {
    A.context = context;
    applyTheme();
    applyHeight();
  });
  applyTheme();
  applyHeight();
  if (!A.bridge.hasHost()) {
    showFatal(apiError("no_host"));
    return;
  }
  A.bridge.connect().then(function (info) {
    A.connected = true;
    A.context = info.hostContext;
    applyTheme();
    applyHeight();
    if (info.versionWarning) A.el.state.title = "This host speaks another MCP Apps version; reads should still work.";
    return obtainBootstrap(win, isPlainObject(info.hostContext.toolInfo));
  }, function (error) {
    return {ok: false, error: bridgeFailure(error, false)};
  }).then(start);
}

boot(window, document);
