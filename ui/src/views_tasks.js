// views_tasks.js: the Tasks view (memory_task_list) and the status transitions by compare-and-set
// (memory_task_update with the task's ETag and a fresh request_id; a conflict overwrites nothing, never retried).
function ownerText(task) {
  var o = isPlainObject(task.owner) ? task.owner : null;
  if (!o) return "";
  return String(o.actor_label || o.client_id || "").slice(0, 64);
}

function statusTone(status) {
  return status === "open" ? "ok" : status === "blocked" ? "err" : null;
}

function replaceTask(task) {
  if (!isPlainObject(task) || typeof task.task_id !== "string") return;
  var items = A.tasks.items;
  var at = -1;
  items.forEach(function (t, i) { if (t.task_id === task.task_id) at = i; });
  if (at >= 0) items[at] = task;
  else items.push(task);
  if (A.drawer && A.drawer.type === "task" && A.drawer.value && A.drawer.value.task_id === task.task_id) {
    A.drawer.value = task;
    A.drawer.history = null;
    renderDrawer();
  }
}

// The row of a task becomes the selected one; with `focus`, it also gets the focus.
function selectTask(taskId, focus) {
  A.rowData.forEach(function (entry, i) {
    if (entry.type === "task" && entry.value.task_id === taskId) select(i, focus);
  });
}

function cancelForm() {
  var taskId = A.tasks.form.task_id;
  A.tasks.form = null;
  renderPanel();
  selectTask(taskId, true);
}

function reloadTask(taskId) {
  var t = A.tasks;
  call("taskGet", {project: A.project, task_id: taskId}).then(function (r) {
    // A reply that arrives after a project switch (resetData replaced A.tasks) belongs to the old project: ignored,
    // as in submitTransition (Codex review of Lot 3, round 1).
    if (A.tasks !== t) return;
    if (r.ok) {
      delete t.notes[taskId];
      replaceTask(taskOf(r.value));
      announce("Task reloaded: " + r.value.status + ", rev #" + r.value.revision);
    } else {
      t.notes[taskId] = r.error;
    }
    if (A.view === "tasks") renderPanel();
  });
}

function startTransition(task, transition) {
  if (A.view === "tasks") selectTask(task.task_id, false);
  if (!transition.form) {
    submitTransition(task, transition.to, {});
    return;
  }
  if (A.drawer && A.narrow && A.narrow.matches) closeDrawer(false);
  A.tasks.form = {task_id: task.task_id, to: transition.to, error: null,
    fields: {next_action: task.next_action || "", evidence_type: "artifact"}};
  renderPanel();
  var first = document.getElementById("mo-form-first");
  if (first) first.focus();
}

function submitTransition(task, to, fields) {
  var t = A.tasks;
  if (t.busy[task.task_id]) return;
  var requestId = newRequestId(A.random);
  if (!requestId) {
    t.notes[task.task_id] = apiError("no_random");
    renderPanel();
    return;
  }
  var args = taskUpdateArgs(A.project, task, to, fields, requestId);
  if (!args) {
    if (t.form) t.form.error = "Fill in the required fields.";
    renderPanel();
    return;
  }
  t.busy[task.task_id] = true;
  delete t.notes[task.task_id];
  renderPanel();
  call("taskUpdate", args).then(function (r) {
    delete t.busy[task.task_id];
    if (A.tasks !== t) return;
    var formOpen = t.form && t.form.task_id === task.task_id;
    if (r.ok) {
      if (formOpen) t.form = null;
      replaceTask(taskOf(r.value));
      announce(r.value.unchanged ? "Task unchanged" : "Task updated: " + r.value.status + ", rev #" + r.value.revision);
    } else if (formOpen && ["revision_conflict", "identity_changed", "uncertain", "not_found"].indexOf(r.error.code) < 0) {
      // A refusal of what was typed: said in the form, which keeps the text for a corrected attempt.
      t.form.error = r.error.message + (r.error.fields && r.error.fields.length ? " Fields: " + r.error.fields.join(", ") + "." : "");
    } else {
      // The task changed, or the outcome is unknown: a banner with Reload; an open form keeps what was typed.
      if (formOpen) t.form.error = null;
      t.notes[task.task_id] = r.error;
    }
    if (A.view === "tasks") renderPanel();
  });
}

function transitionButtons(task) {
  if (A.boot.actions.indexOf("task.transition") < 0) return null;
  var pending = !!A.tasks.busy[task.task_id];
  var out = allowedTransitions(task).map(function (tr) {
    return button(tr.label + (tr.form ? "\u2026" : ""), function () { startTransition(task, tr); },
      {class: "btn small", disabled: pending, title: tr.form ? "Opens a short form" : "Applies now, with compare-and-set"});
  });
  if (pending) out.push(h("span", {class: "count", role: "status"}, "Saving\u2026"));
  return out.length ? h("div", {class: "row-actions"}, out) : null;
}

function noteBanner(task, error) {
  var text = error.message;
  if (error.code === "revision_conflict" && error.current && typeof error.current.status === "string") {
    text += " It is now " + error.current.status + ".";
  }
  if (error.fields && error.fields.length) text += " Fields: " + error.fields.join(", ") + ".";
  var dismiss = h("button", {type: "button", class: "icon-btn", "aria-label": "Dismiss"}, icon("x"));
  dismiss.addEventListener("click", function () {
    delete A.tasks.notes[task.task_id];
    renderPanel();
  });
  return h("div", {class: "banner", role: "alert", "data-tone": error.code === "uncertain" ? "warn" : "err"}, icon("alert"),
    h("p", null, text), button([icon("refresh"), "Reload task"], function () { reloadTask(task.task_id); },
      {class: "btn small"}), dismiss);
}

function formField(form, name, label, kind, first) {
  var id = first ? "mo-form-first" : "mo-form-" + name;
  var input;
  if (kind === "area") {
    input = h("textarea", {class: "field", id: id, rows: "2", maxlength: name === "resolution" ? "2000" : "1000"});
  } else if (kind === "evidence") {
    input = h("select", {class: "field", id: id},
      h("option", {value: "artifact"}, "Artifact (file, commit, link)"), h("option", {value: "item"}, "Memory item id"),
      h("option", {value: "decision"}, "Decision"));
  } else {
    input = h("input", {class: "field", id: id, type: "text", maxlength: "1000", autocomplete: "off"});
  }
  input.value = form.fields[name] || (kind === "evidence" ? "artifact" : "");
  input.addEventListener(kind === "evidence" ? "change" : "input", function () { form.fields[name] = input.value; });
  if (kind === "text") {
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        var task = A.tasks.items.filter(function (t) { return t.task_id === form.task_id; })[0];
        if (task) submitTransition(task, form.to, form.fields);
      }
    });
  }
  return h("label", {for: id}, label, input);
}

function transitionForm(task) {
  var form = A.tasks.form;
  var parts = [];
  if (form.to === "blocked") {
    parts.push(formField(form, "blocked_reason", "Why is it blocked?", "area", true));
    parts.push(formField(form, "next_action", "Next action", "text", false));
  } else {
    parts.push(formField(form, "resolution", "Resolution", "area", true));
    if (!(Array.isArray(task.evidence) && task.evidence.length)) {
      parts.push(formField(form, "evidence_type", "Evidence type", "evidence", false));
      parts.push(formField(form, "evidence_ref", "Evidence reference", "text", false));
      parts.push(formField(form, "evidence_note", "Evidence note (optional)", "text", false));
    }
  }
  var pending = !!A.tasks.busy[task.task_id];
  return h("div", {class: "form", role: "group", "aria-label": form.to === "done" ? "Mark the task done" : "Block the task"},
    parts, form.error ? h("p", {class: "form-error", role: "alert"}, form.error) : null,
    h("div", {class: "row-actions"},
      button(form.to === "done" ? "Mark done" : "Block task", function () { submitTransition(task, form.to, form.fields); },
        {class: "btn small primary", disabled: pending}),
      button("Cancel", cancelForm, {class: "btn small"})));
}

function taskRow(task, index) {
  var owner = ownerText(task);
  var main = h("button", {type: "button", class: "row-main", id: "mo-row-" + index},
    h("span", {class: "title"}, task.title || "(untitled)"),
    task.status === "blocked" && task.blocked_reason ? h("span", {class: "secondary clamp2"}, "Blocked: " + task.blocked_reason) : null,
    task.status !== "done" && task.next_action ? h("span", {class: "secondary clamp2"}, "Next: " + task.next_action) : null,
    task.status === "done" && task.resolution ? h("span", {class: "secondary clamp2"}, "Resolved: " + task.resolution) : null,
    h("span", {class: "meta"},
      h("span", {class: "pill", "data-tone": statusTone(task.status)}, task.status),
      task.stale ? h("span", {class: "pill", "data-tone": "warn", title: "Not updated for 14 days"}, "stale") : null,
      h("span", {class: "mono", title: "Revision (compare-and-set)"}, "rev #" + task.revision),
      owner ? h("span", {class: "declared", title: "Owner declared by a client, not authenticated"}, owner) : null,
      timeNode(task.updated_at)));
  main.addEventListener("click", function () {
    select(index, false);
    openRow(index);
  });
  var note = A.tasks.notes[task.task_id];
  var form = A.tasks.form && A.tasks.form.task_id === task.task_id ? transitionForm(task) : null;
  return h("li", {class: "row", "data-index": String(index)}, main, form ? null : transitionButtons(task),
    note ? noteBanner(task, note) : null, form);
}

function renderTasks() {
  var t = A.tasks;
  var refresh = button([icon("refresh"), "Refresh"], function () { loadTasks(true); }, {class: "btn small", id: "mo-refresh"});
  fill(A.el.toolbar, tasksReady() ? [h("span", {class: "count"}, t.status === "ready" ? plural(t.items.length, "task", "tasks")
    + (t.more ? "+" : "") : ""), h("span", {class: "spacer"}), refresh] : null);
  A.rowData = [];
  busy(t.status === "loading");
  if (!A.boot.workState) {
    fill(A.el.scroll, emptyBox("Tasks are not enabled", "Work state is not enabled on this store: it needs the SQLite store "
      + "with work state on. Ask the person who runs the memory server."));
    return;
  }
  if (!isConcrete(A.project)) {
    fill(A.el.scroll, projectPicker("Tasks belong to one project."));
    return;
  }
  if (t.status === "error" && !t.items.length) {
    fill(A.el.scroll, errorBox(t.error, function () { loadTasks(true); }));
    return;
  }
  if (t.status !== "ready" && !t.items.length) {
    fill(A.el.scroll, skeletons(4));
    return;
  }
  if (!t.items.length) {
    fill(A.el.scroll, emptyBox("No tasks in " + A.project, "Tasks appear here when an AI client creates them for this project."));
    return;
  }
  var groups = splitTasks(t.items);
  var nodes = [];
  function section(label, tasks, collapsible) {
    if (!tasks.length) return;
    if (collapsible) {
      var toggle = h("button", {type: "button", class: "section-head", id: "mo-done",
        "aria-expanded": t.showDone ? "true" : "false"},
        icon(t.showDone ? "chevronDown" : "chevronRight"), label + " \u00b7 " + tasks.length);
      toggle.addEventListener("click", function () {
        t.showDone = !t.showDone;
        A.sel.tasks = -1;
        renderPanel();
      });
      nodes.push(h("h3", null, toggle));
      if (!t.showDone) return;
    } else {
      nodes.push(h("h3", {class: "section-head"}, label + " \u00b7 " + tasks.length));
    }
    nodes.push(h("ul", {class: "list", role: "list", "aria-label": label + " tasks"}, tasks.map(function (task) {
      var index = A.rowData.length;
      A.rowData.push({type: "task", value: task});
      return taskRow(task, index);
    })));
  }
  section("Open", groups.open, false);
  section("Blocked", groups.blocked, false);
  section("Done", groups.done, true);
  if (t.status === "error") nodes.push(inlineError(t.error, function () { loadTasks(false); }));
  else if (t.more || t.status === "loading") nodes.push(moreButton("Load more", t.status === "loading", function () { loadTasks(false); }));
  fill(A.el.scroll, nodes);
}
