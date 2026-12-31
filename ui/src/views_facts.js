// views_facts.js: the Facts view (memory_list_items) and the fact search (memory_search -> ids -> memory_list_items).
function factsToolbar() {
  var f = A.facts;
  if (A.search.query) {
    var found = A.search.status === "ready" ? plural(A.search.items.length, "result", "results")
      : A.search.status === "error" ? "Search failed" : "Searching\u2026";
    return [h("span", {class: "count"}, "Search: \u201c" + A.search.query + "\u201d"), h("span", {class: "count"}, found),
      h("span", {class: "spacer"}), button([icon("x"), "Clear search"], clearSearch, {class: "btn small"})];
  }
  var all = h("button", {type: "button", class: "chip-btn", id: "mo-filter-all",
    "aria-pressed": f.tag ? "false" : "true"}, "All");
  var decisions = h("button", {type: "button", class: "chip-btn", id: "mo-filter-decisions",
    "aria-pressed": f.tag === "decision" ? "true" : "false",
    title: "Facts tagged decision"}, "Decisions");
  all.addEventListener("click", function () {
    if (f.tag) {
      f.tag = null;
      loadFacts(true);
    }
  });
  decisions.addEventListener("click", function () {
    if (f.tag !== "decision") {
      f.tag = "decision";
      loadFacts(true);
    }
  });
  var hide = h("input", {type: "checkbox", id: "mo-hide-replaced"});
  hide.checked = f.hideReplaced;
  hide.addEventListener("change", function () {
    f.hideReplaced = hide.checked;
    A.sel.facts = -1;
    renderPanel();
  });
  var day = h("input", {type: "date", class: "field date", id: "mo-asof", title: "Show what was valid at the end of that day"});
  day.value = A.atDay;
  day.addEventListener("change", function () { setAsOf(day.value); });
  var clearDay = A.atDay ? h("button", {type: "button", class: "icon-btn", "aria-label": "Clear the As of date",
    title: "Clear the As of date"}, icon("x")) : null;
  if (clearDay) clearDay.addEventListener("click", function () { setAsOf(""); });
  var count = f.status === "ready" ? plural(f.items.length, "item", "items") + (f.more ? "+" : "") : "";
  return [h("div", {class: "group", role: "group", "aria-label": "Filter"}, all, decisions),
    h("label", {class: "check", for: "mo-hide-replaced"}, hide, "Hide replaced"),
    h("label", {class: "asof", for: "mo-asof"}, "As of", day), clearDay,
    h("span", {class: "spacer"}), h("span", {class: "count"}, count)];
}

function chipsOf(values, limit, cls) {
  var list = Array.isArray(values) ? values.filter(function (v) { return typeof v === "string" && v; }) : [];
  var shown = limit ? list.slice(0, limit) : list;
  var out = shown.map(function (v) { return h("span", {class: cls || "chip", title: v}, v); });
  if (list.length > shown.length) out.push(h("span", {class: "chip"}, "+" + (list.length - shown.length)));
  return out;
}

function anchorsOf(item, limit) {
  var list = Array.isArray(item.code_anchors) ? item.code_anchors : [];
  var shown = limit ? list.slice(0, limit) : list;
  var out = shown.map(function (a) { return copyable(anchorText(a), "Code anchor"); });
  if (list.length > shown.length) out.push(h("span", {class: "chip"}, "+" + (list.length - shown.length)));
  return out;
}

function showItem(id) {
  var index = -1;
  A.rowData.forEach(function (entry, i) {
    if (index < 0 && entry.type === "item" && entry.value.id === id) index = i;
  });
  if (index >= 0) {
    select(index, false);
    openRow(index);
  } else {
    openItemById(id);
  }
}

function factRow(item, index) {
  var replaced = isReplaced(item, Date.now());
  var main = h("button", {type: "button", class: "row-main", id: "mo-row-" + index},
    h("span", {class: "text clamp2"}, item.text || ""),
    h("span", {class: "meta"},
      h("span", {class: "pill"}, item.kind || "item"),
      replaced ? h("span", {class: "pill"}, "replaced") : null,
      item.project ? h("span", {class: "badge", title: "Project " + item.project}, item.project) : null,
      item.event_time ? h("time", {class: "mono", datetime: item.event_time}, fmtIso(item.event_time)) : null,
      chipsOf(item.tags, 3)));
  main.addEventListener("click", function () {
    select(index, false);
    openRow(index);
  });
  var extra = [];
  if (Array.isArray(item.code_anchors) && item.code_anchors.length) extra = extra.concat(anchorsOf(item, 2));
  if (typeof item.invalidated_by === "string" && item.invalidated_by) {
    var link = h("button", {type: "button", class: "link", id: "mo-by-" + index, title: "Show the replacing item"},
      "Replaced by " + id8(item.invalidated_by), icon("arrowRight"));
    link.addEventListener("click", function () { showItem(item.invalidated_by); });
    extra.push(link);
  }
  return h("li", {class: "row" + (replaced ? " replaced" : ""), "data-index": String(index)}, main,
    extra.length ? h("div", {class: "row-extra"}, extra) : null);
}

function renderFacts() {
  fill(A.el.toolbar, factsToolbar());
  var searching = !!A.search.query;
  var state = searching ? A.search : A.facts;
  var items = searching ? A.search.items : A.facts.items;
  var now = Date.now();
  var visible = A.facts.hideReplaced ? items.filter(function (it) { return !isReplaced(it, now); }) : items;
  A.rowData = visible.map(function (it) { return {type: "item", value: it}; });
  busy(state.status === "loading");
  if (state.status === "error" && !items.length) {
    fill(A.el.scroll, errorBox(state.error, searching ? function () { runSearch(A.search.query); } : function () { loadFacts(true); }));
    return;
  }
  if (state.status === "loading" && !items.length) {
    fill(A.el.scroll, skeletons(5));
    return;
  }
  if (!visible.length) {
    var title = searching ? "No match" : A.facts.tag === "decision" ? "No decision recorded" : A.atDay
      ? "Nothing valid on " + A.atDay : "No facts yet";
    var text = searching ? "No fact, summary, procedure or belief of this project matches this search."
      : items.length ? "Every item here is replaced; untick Hide replaced to see them."
        : A.facts.tag === "decision" ? "Decisions are facts tagged decision."
          : "Facts appear here as your AI clients save them to this memory.";
    fill(A.el.scroll, emptyBox(title, text));
    return;
  }
  var list = h("ul", {class: "list", role: "list", "aria-label": searching ? "Search results" : "Facts"}, visible.map(factRow));
  var footer = null;
  if (!searching && A.facts.status === "error") footer = inlineError(A.facts.error, function () { loadFacts(false); });
  else if (!searching && (A.facts.more || A.facts.status === "loading")) {
    footer = moreButton("Load more", A.facts.status === "loading", function () { loadFacts(false); });
  }
  fill(A.el.scroll, list, footer);
}
