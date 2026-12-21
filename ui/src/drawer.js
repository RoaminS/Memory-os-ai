// drawer.js: the inspection panel (Esc closes, arrows follow the list). Safe actions only (D8/D24): select to copy,
// navigate, task transitions, and the soft-delete by compare-and-set when the bootstrap grants it. No text editing.
function setModal(on) {
  var el = A.el.drawer;
  if (on) {
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
  } else {
    el.removeAttribute("role");
    el.removeAttribute("aria-modal");
  }
  A.el.panel.inert = on;
  A.el.bar.inert = on;
}

function openDrawer(type, value) {
  var wasOpen = !!A.drawer;
  A.drawer = {type: type, value: value, id: value && (value.id || value.task_id || value.event_id), status: "ready",
    error: null, history: null, confirm: false, pending: false, note: null};
  if (!wasOpen) rememberOrigin();
  renderDrawer();
  if (!wasOpen) announce("Inspector open. Escape closes it.");
}

function rememberOrigin() {
  A.cameFrom = document.activeElement ? document.activeElement.id : "";
}

function closeDrawer(returnFocus) {
  A.drawer = null;
  A.el.drawer.hidden = true;
  clear(A.el.drawer);
  setModal(false);
  if (returnFocus) {
    (rowButtons()[A.sel[A.view]] || document.getElementById(A.cameFrom) || A.el.scroll).focus();
  }
}

function openById(type, id) {
  if (!A.drawer) rememberOrigin();
  var d = A.drawer = {type: type, value: null, id: id, status: "loading", error: null, history: null, confirm: false,
    pending: false, note: null};
  renderDrawer();
  var request = type === "task" ? call("taskGet", {project: A.project, task_id: id})
    : call("items", {project: A.project, ids: [id], limit: 1});
  request.then(function (r) {
    if (A.drawer !== d) return;
    var value = null;
    if (r.ok && type === "task") value = taskOf(r.value);
    if (r.ok && type === "item") value = (Array.isArray(r.value.items) ? r.value.items : []).filter(isPlainObject)[0] || null;
    if (value) {
      d.value = value;
      d.status = "ready";
    } else {
      d.status = "error";
      d.error = r.ok ? apiError("not_found") : r.error;
    }
    renderDrawer();
  });
}

function openItemById(id) {
  openById("item", id);
}

function itemLink(id) {
  var b = h("button", {type: "button", class: "link", title: "Show item " + id}, id8(id), icon("arrowRight"));
  b.addEventListener("click", function () { openItemById(id); });
  return b;
}

function definitions(rows) {
  var out = [];
  rows.forEach(function (row) {
    var value = row[1];
    if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) return;
    out.push(h("dt", null, row[0]), h("dd", null, value));
  });
  return h("dl", {class: "dl"}, out);
}

function identityText(identity) {
  if (!isPlainObject(identity)) return valueText(identity);
  return [identity.subject_id, identity.predicate, identity.cardinality].filter(function (v) { return v; }).join(" \u00b7 ");
}

function submitForget(d) {
  var requestId = newRequestId(A.random);
  var args = requestId ? forgetArgs(A.project, d.value, requestId) : null;
  if (!args) {
    d.note = apiError(requestId ? "refused" : "no_random");
    d.confirm = false;
    renderDrawer();
    return;
  }
  d.pending = true;
  renderDrawer();
  call("forget", args).then(function (r) {
    d.pending = false;
    d.confirm = false;
    var id = d.value.id;
    if (r.ok && Array.isArray(r.value.forgotten) && r.value.forgotten.indexOf(id) >= 0) {
      [A.facts, A.search].forEach(function (list) {
        list.items = list.items.filter(function (it) { return it.id !== id; });
      });
      var at = A.sel.facts;
      if (A.drawer === d) closeDrawer(false);
      if (A.view === "facts") {
        renderPanel();
        if (A.rowData.length) select(Math.min(Math.max(at, 0), A.rowData.length - 1), true);
      }
      announce("Forgotten: " + id8(id));
      return;
    }
    d.note = r.ok ? apiError("not_found") : r.error;
    if (A.drawer === d) renderDrawer();
  });
}

function forgetSection(d) {
  var it = d.value;
  if (A.boot.actions.indexOf("fact.forget") < 0 || !REVISION.test(it.revision || "")) return null;
  var parts = [];
  if (d.note) {
    parts.push(h("div", {class: "banner", role: "alert", "data-tone": d.note.code === "uncertain" ? "warn" : "err"},
      icon("alert"), h("p", null, d.note.message), button([icon("refresh"), "Reload item"], function () { openItemById(it.id); },
        {class: "btn small"})));
  }
  if (!d.confirm) {
    parts.push(button("Forget\u2026", function () {
      d.confirm = true;
      d.note = null;
      renderDrawer();
      var confirm = document.getElementById("mo-forget-confirm");
      if (confirm) confirm.focus();
    }, {class: "btn danger", id: "mo-forget", title: "Soft-delete this item (compare-and-set on its revision)"}));
  } else {
    parts.push(h("p", {class: "note"}, "Forget this item? It is soft-deleted: it leaves every listing and search and stays "
      + "in the store's history. Only this revision is forgotten; if it changed meanwhile, nothing happens."));
    parts.push(button(d.pending ? "Forgetting\u2026" : "Forget", function () { submitForget(d); },
      {class: "btn danger primary", id: "mo-forget-confirm", disabled: d.pending}));
    parts.push(button("Cancel", function () {
      d.confirm = false;
      renderDrawer();
      document.getElementById("mo-forget").focus();
    }, {class: "btn", id: "mo-forget-cancel", disabled: d.pending}));
  }
  return h("div", {class: "drawer-actions"}, parts);
}

function itemDetails(d) {
  var it = d.value;
  var anchors = anchorsOf(it, 0);
  return [h("p", {class: "statement"}, it.text || ""),
    definitions([
      ["ID", copyable(it.id, "Item id")],
      ["Kind", h("span", {class: "pill"}, it.kind || "item")],
      ["Project", it.project ? h("span", {class: "badge"}, it.project) : null],
      ["Event", timeNode(it.event_time)],
      ["Created", timeNode(it.created_at)],
      ["Valid from", timeNode(it.valid_from)],
      ["Valid until", timeNode(it.valid_until)],
      ["Revision", typeof it.revision === "string" ? h("code", {class: "mono", title: it.revision}, shortHash(it.revision)) : null],
      ["Replaces", (Array.isArray(it.replaces) ? it.replaces : []).filter(function (x) { return typeof x === "string"; }).map(itemLink)],
      ["Replaced by", typeof it.invalidated_by === "string" && it.invalidated_by ? itemLink(it.invalidated_by) : null],
      ["Tags", chipsOf(it.tags, 0)],
      ["Entities", chipsOf(it.entities, 0)],
      ["Keywords", chipsOf(it.keywords, 0)],
      ["Identity", identityText(it.identity)],
      ["Source", valueText(it.source)],
      ["Origin", it.origin ? h("span", {class: "declared", title: "Declared by the writing client, not authenticated"},
        valueText(it.origin)) : null],
      ["Confidence", typeof it.confidence === "number" ? String(it.confidence) : null],
      ["Code anchors", anchors]
    ]),
    h("p", {class: "note"}, "Click an id or an anchor to select it, then press Ctrl+C or Cmd+C. Provenance is declared "
      + "by the clients, not authenticated."),
    forgetSection(d)];
}

function loadHistory(d) {
  d.history = "loading";
  renderDrawer();
  call("taskGet", {project: A.project, task_id: d.value.task_id, include_history: true}).then(function (r) {
    if (A.drawer !== d) return;
    d.history = r.ok && Array.isArray(r.value.history) ? r.value.history.filter(isPlainObject) : {error: r.ok ? apiError("protocol") : r.error};
    renderDrawer();
  });
}

function historyList(d) {
  if (d.history === null) return button("Show history", function () { loadHistory(d); }, {class: "btn small"});
  if (d.history === "loading") return h("p", {class: "note", role: "status"}, "Loading history\u2026");
  if (!Array.isArray(d.history)) return h("p", {class: "form-error", role: "alert"}, d.history.error.message);
  return h("ul", {class: "history", "aria-label": "Revisions"}, d.history.slice().reverse().map(function (v) {
    var prov = isPlainObject(v.provenance) ? v.provenance : {};
    return h("li", null, h("span", {class: "meta"}, h("span", {class: "mono"}, "rev #" + v.revision),
      h("span", {class: "pill", "data-tone": statusTone(v.status)}, v.status), timeNode(v.updated_at)),
    typeof prov.reason === "string" ? h("span", {class: "secondary"}, "Reason: " + prov.reason) : null,
    isPlainObject(prov.client) ? h("span", {class: "secondary declared", title: "Declared, not authenticated"},
      "By " + actorLabel(prov.client)) : null);
  }));
}

function taskDetails(d) {
  var task = d.value;
  var evidence = (Array.isArray(task.evidence) ? task.evidence : []).filter(isPlainObject).map(function (e) {
    return h("span", {class: "chip", title: valueText(e.note)}, (e.type || "?") + ": " + valueText(e.ref));
  });
  var actions = allowedTransitions(task).length && A.boot.actions.indexOf("task.transition") >= 0
    ? h("div", {class: "drawer-actions"}, allowedTransitions(task).map(function (tr) {
      return button(tr.label + (tr.form ? "\u2026" : ""), function () { startTransition(task, tr); },
        {class: "btn small", disabled: !!A.tasks.busy[task.task_id]});
    })) : null;
  return [h("p", {class: "statement"}, task.title || ""),
    definitions([
      ["Status", h("span", {class: "pill", "data-tone": statusTone(task.status)}, task.status)],
      ["Revision", h("span", {class: "mono"}, "rev #" + task.revision)],
      ["ETag", typeof task.etag === "string" ? h("code", {class: "mono", title: task.etag}, shortHash(task.etag)) : null],
      ["Task id", copyable(task.task_id, "Task id")],
      ["Project", h("span", {class: "badge"}, task.project)],
      ["Owner", ownerText(task) ? h("span", {class: "declared", title: "Declared, not authenticated"}, ownerText(task)) : null],
      ["Next action", task.next_action || null],
      ["Blocked", task.blocked_reason || null],
      ["Resolution", task.resolution || null],
      ["Evidence", evidence],
      ["Created", timeNode(task.created_at)],
      ["Updated", timeNode(task.updated_at)],
      ["Stale", task.stale ? "yes, not updated for 14 days" : null]
    ]),
    actions,
    h("div", {class: "drawer-actions"}, historyList(d))];
}

function eventDetails(d) {
  var ev = d.value;
  var by = isPlainObject(ev.changed_by) ? ev.changed_by : {};
  var refs = eventRefs(ev).map(function (r) {
    var label = r.kind + " " + id8(r.id);
    if (r.kind === "task") {
      var t = h("button", {type: "button", class: "link"}, label, icon("arrowRight"));
      t.addEventListener("click", function () { openById("task", r.id); });
      return t;
    }
    if (LIST_KINDS.indexOf(r.kind) >= 0) {
      var b = h("button", {type: "button", class: "link"}, label, icon("arrowRight"));
      b.addEventListener("click", function () { openItemById(r.id); });
      return b;
    }
    return h("span", {class: "chip", title: r.id}, label);
  });
  return [h("p", {class: "statement"}, opLabel(ev.operation)),
    definitions([
      ["When", typeof ev.committed_at === "number" ? h("time", {class: "mono"}, fmtEpoch(ev.committed_at)) : null],
      ["Client", h("span", {class: "declared", title: "Declared, not authenticated"}, actorLabel(by)
        + (typeof by.client_version === "string" && by.client_version ? " " + by.client_version : ""))],
      ["Operation", h("code", {class: "mono"}, valueText(ev.operation))],
      ["Project", ev.project ? h("span", {class: "badge"}, ev.project) : null],
      ["Reason", typeof ev.reason === "string" ? ev.reason : null],
      ["Changed", refs],
      ["Impacts", Array.isArray(ev.impacts) && ev.impacts.length ? String(ev.impacts.length) : null],
      ["Sequence", typeof ev.sequence === "number" ? h("span", {class: "mono"}, "#" + ev.sequence) : null],
      ["Event id", typeof ev.event_id === "string" ? copyable(ev.event_id, "Event id") : null]
    ]),
    h("p", {class: "note"}, "The client name is declared by the client, not authenticated.")];
}

function renderDrawer() {
  var d = A.drawer;
  if (!d) {
    closeDrawer(false);
    return;
  }
  var title = d.type === "task" ? "Task" : d.type === "event" ? "Change" : d.value && d.value.kind
    ? d.value.kind.charAt(0).toUpperCase() + d.value.kind.slice(1) : "Item";
  var close = h("button", {type: "button", class: "icon-btn", id: "mo-drawer-close", "aria-label": "Close the inspector",
    title: "Close (Esc)"}, icon("x"));
  close.addEventListener("click", function () { closeDrawer(true); });
  var body;
  if (d.status === "loading") body = skeletons(3);
  else if (d.status === "error") body = errorBox(d.error, null, "Not available");
  else if (d.type === "task") body = taskDetails(d);
  else if (d.type === "event") body = eventDetails(d);
  else body = itemDetails(d);
  var inside = A.el.drawer.contains(document.activeElement);
  var keep = inside ? document.activeElement.id : "";
  fill(A.el.drawer, h("div", {class: "drawer-head"}, h("h2", {id: "mo-drawer-title"}, title), close),
    h("div", {class: "drawer-body"}, body));
  A.el.drawer.setAttribute("aria-labelledby", "mo-drawer-title");
  A.el.drawer.hidden = false;
  var modal = !!(A.narrow && A.narrow.matches);
  setModal(modal);
  // The focus stays where it was; on a control that is gone, or behind the dialog, it goes to the Close button.
  if (inside || modal) {
    var again = keep ? document.getElementById(keep) : null;
    (again && !again.disabled ? again : close).focus();
  }
}
