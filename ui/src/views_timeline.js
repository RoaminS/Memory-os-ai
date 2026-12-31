// views_timeline.js: the Timeline view, the provenance feed of one project (memory_timeline, view "changes"), oldest
// first as the server records it (A8). Who wrote it is DECLARED by the client, never authenticated.
function refsSummary(refs) {
  if (!refs.length) return "no item";
  if (refs.length === 1) return refs[0].kind + " " + id8(refs[0].id);
  return plural(refs.length, "item", "items");
}

function eventRefs(ev) {
  return (Array.isArray(ev.refs) ? ev.refs : []).filter(function (r) { return isPlainObject(r) && typeof r.id === "string"; });
}

function eventRow(ev, index) {
  var refs = eventRefs(ev);
  var ms = typeof ev.committed_at === "number" ? ev.committed_at * 1000 : NaN;
  var snippet = null;
  refs.forEach(function (r) {
    if (snippet === null && Object.prototype.hasOwnProperty.call(A.timeline.snippets, r.id)) snippet = A.timeline.snippets[r.id];
  });
  var main = h("button", {type: "button", class: "row-main", id: "mo-row-" + index},
    h("span", {class: "meta"},
      isFinite(ms) ? h("time", {class: "mono", datetime: new Date(ms).toISOString(), title: fmtStamp(ms)}, fmtClock(ms)) : null,
      h("strong", null, opLabel(ev.operation)),
      h("span", {class: "declared", title: "Client identity is declared, not authenticated"}, actorLabel(ev.changed_by)),
      h("span", {class: "sr-only"}, "(declared)"),
      h("span", {class: "chip"}, refsSummary(refs))),
    snippet ? h("span", {class: "text clamp2"}, snippet) : null,
    typeof ev.reason === "string" && ev.reason ? h("span", {class: "secondary clamp2"}, "Reason: " + ev.reason) : null);
  main.addEventListener("click", function () {
    select(index, false);
    openRow(index);
  });
  return h("li", {class: "row event", "data-index": String(index)}, main);
}

function renderTimeline() {
  var t = A.timeline;
  function reload() {
    return button([icon("refresh"), "Reload"], function () { loadTimeline(true); }, {class: "btn small", id: "mo-refresh"});
  }
  fill(A.el.toolbar, timelineReady() ? [h("span", {class: "count"}, "Oldest first" + (t.coverage
    ? " \u00b7 recorded since " + fmtEpoch(t.coverage) : "")), h("span", {class: "spacer"}),
  h("span", {class: "count"}, t.status === "ready" ? plural(t.events.length, "change", "changes") : ""), reload()] : null);
  A.rowData = [];
  busy(t.status === "loading");
  if (A.boot.backend !== "sqlite_s1") {
    fill(A.el.scroll, emptyBox("No timeline on this store", "Changes are recorded by the SQLite store only."));
    return;
  }
  if (!isConcrete(A.project)) {
    fill(A.el.scroll, projectPicker("The timeline shows the changes of one project."));
    return;
  }
  if (t.status === "error" && !t.events.length) {
    fill(A.el.scroll, errorBox(t.error, function () { loadTimeline(true); }));
    return;
  }
  if (t.status !== "ready" && !t.events.length) {
    fill(A.el.scroll, skeletons(5));
    return;
  }
  if (!t.events.length) {
    fill(A.el.scroll, emptyBox("No recorded change yet", "Changes of " + A.project + " appear here as AI clients write to "
      + "this memory (recorded from the moment the change journal started).", [reload()]));
    return;
  }
  var nodes = [];
  groupByDay(t.events).forEach(function (group) {
    nodes.push(h("h3", {class: "day"}, h("time", {datetime: group.day}, group.day)));
    nodes.push(h("ul", {class: "list", role: "list", "aria-label": "Changes of " + group.day}, group.events.map(function (ev) {
      var index = A.rowData.length;
      A.rowData.push({type: "event", value: ev});
      return eventRow(ev, index);
    })));
  });
  if (t.status === "error") nodes.push(inlineError(t.error, function () { loadTimeline(false); }));
  else nodes.push(moreButton(t.more ? "Load more" : "Check for newer changes", t.status === "loading", function () { loadTimeline(false); }));
  fill(A.el.scroll, nodes);
}
