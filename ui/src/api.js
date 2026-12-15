// api.js: the tools the dashboard may call (exactly memory_os_v4.mcp_app.APP_TOOLS, D8/D24), the decoding of their
// answers, fixed error texts, and the arguments of the two compare-and-set mutations. Pure: no DOM, no I/O.
var TOOLS = {
  open: "memory_open_dashboard",
  items: "memory_list_items",
  search: "memory_search",
  timeline: "memory_timeline",
  taskList: "memory_task_list",
  taskGet: "memory_task_get",
  taskUpdate: "memory_task_update",
  forget: "memory_forget"
};
var MUTATING = {taskUpdate: true, forget: true};
var DASHBOARD_SCHEMA = "memory_os.dashboard/1";
var VIEWS = ["facts", "tasks", "timeline"];
var ACTIONS = ["task.transition", "fact.forget"];
var LIST_KINDS = ["fact", "summary", "procedure", "belief"];
var REVISION = /^[0-9a-f]{64}$/;

// Fixed texts: a server or host message is never shown as such (only under "Details").
var MESSAGES = {
  revision_conflict: "Not applied: this changed since you loaded it. Nothing was overwritten.",
  identity_changed: "Not applied: the memory store is not the one you loaded. Reload the dashboard.",
  invalid_transition: "Not applied: this status change is not allowed for the task as it is now.",
  reopen_required: "Not applied: a done task must be reopened explicitly.",
  secret_detected: "Refused: part of the text looks like a secret. Nothing was written.",
  secret_scan_failed: "Refused: the secret check could not run. Nothing was written.",
  not_found: "Not found: it may have been removed.",
  capability_disabled: "Work state is not enabled on this store.",
  backend_unsupported: "This needs the SQLite store, which this server does not use.",
  cursor_stale: "The list changed while paging. Reload it.",
  cursor_invalid: "The list position is no longer valid. Reload it.",
  cursor_expired: "Older changes were pruned. Reload the timeline.",
  invalid_project: "Choose a concrete project.",
  project_unknown: "Unknown project: use an approved project name or alias.",
  command_too_large: "The request is too large.",
  retrieval_unavailable: "Search is not available on this server right now.",
  maintenance_window: "Not applied: the server is read-only for now. Reads still work.",
  maintenance_denied: "Not applied: not allowed by the server's maintenance policy.",
  timeout: "No answer in time. Retry when the server is ready.",
  uncertain: "Outcome unknown: nothing will be retried automatically. Reload to see what happened.",
  not_sent: "Not sent: the host could not be reached. Nothing was changed.",
  closed: "The connection to the host is closed. Reopen the dashboard.",
  busy: "Too many requests at once. Try again.",
  host_no_tools: "This host does not let the dashboard call tools.",
  no_host: "Open this dashboard from an MCP client that supports MCP Apps, or run memory-os-admin ui.",
  no_random: "Not sent: this browser offers no secure random source for the request id.",
  protocol: "The answer could not be read.",
  refused: "The server refused the request."
};

function apiError(code, raw) {
  var error = {code: code, message: MESSAGES[code] || MESSAGES.refused, details: ""};
  if (isPlainObject(raw)) {
    var parts = [];
    if (typeof raw.code === "string") parts.push("code: " + raw.code);
    if (typeof raw.error === "string") parts.push(raw.error);
    if (typeof raw.outcome === "string") parts.push("outcome: " + raw.outcome);
    error.details = parts.join("\n").slice(0, 600);
    if (Array.isArray(raw.findings)) {
      error.fields = raw.findings.filter(isPlainObject).map(function (f) { return String(f.field || "?").slice(0, 120); })
        .slice(0, 10);
    }
    if (isPlainObject(raw.current_summary)) error.current = raw.current_summary;
    if (typeof raw.current_revision === "string") error.currentRevision = raw.current_revision;
  } else if (typeof raw === "string") {
    error.details = raw.slice(0, 600);
  }
  return error;
}

// A CallToolResult -> {ok: true, value} or {ok: false, error}. structuredContent first, else the JSON text.
function decodeResult(result) {
  if (!isPlainObject(result)) return {ok: false, error: apiError("protocol")};
  var value = null;
  var text = null;
  if (isPlainObject(result.structuredContent)) {
    value = result.structuredContent;
  } else if (Array.isArray(result.content) && isPlainObject(result.content[0]) && result.content[0].type === "text"
      && typeof result.content[0].text === "string") {
    text = result.content[0].text;
    try {
      value = JSON.parse(text);
    } catch (ignored) {
      value = null;
    }
  }
  if (result.isError === true) {
    return {ok: false, error: apiError(isPlainObject(value) && typeof value.code === "string" ? value.code : "refused",
      isPlainObject(value) ? value : text)};
  }
  if (!isPlainObject(value)) return {ok: false, error: apiError("protocol", text)};
  if (value.ok === false) return {ok: false, error: apiError(typeof value.code === "string" ? value.code : "refused", value)};
  return {ok: true, value: value};
}

// A refusal of the bridge -> the same error shape. A mutation whose answer is lost has an UNKNOWN outcome.
function bridgeFailure(error, mutating) {
  var kind = isPlainObject(error) ? error.kind : "";
  var code = "refused";
  if (kind === "timeout") code = mutating ? "uncertain" : "timeout";
  else if (kind === "closed") code = mutating ? "uncertain" : "closed";
  else if (kind === "send") code = "not_sent";
  else if (kind === "busy") code = "busy";
  else if (kind === "no-host") code = "no_host";
  else if (kind === "protocol") code = "protocol";
  else if (kind === "rpc" && error.code === -32601) code = "host_no_tools";
  else if (kind === "rpc") code = mutating ? "uncertain" : "refused";
  var out = apiError(code);
  if (isPlainObject(error)) out.details = ("bridge: " + kind + (typeof error.code === "number" ? " " + error.code : "")
    + (error.message ? "\n" + error.message : "")).slice(0, 600);
  return out;
}

// A retry key: "ui-" + 32 hex from the platform's secure random source; null without one (mutations refused).
function newRequestId(source) {
  if (!source || typeof source.getRandomValues !== "function") return null;
  var bytes = new Uint8Array(16);
  source.getRandomValues(bytes);
  var out = "ui-";
  for (var i = 0; i < bytes.length; i += 1) out += (bytes[i] < 16 ? "0" : "") + bytes[i].toString(16);
  return out;
}

// The answer of memory_open_dashboard, normalized; null when it is not a dashboard this version understands.
function readBootstrap(value) {
  if (!isPlainObject(value) || value.ok !== true || value.schema !== DASHBOARD_SCHEMA) return null;
  if (typeof value.project !== "string" || !value.project || value.project.length > 512) return null;
  var store = isPlainObject(value.store) ? value.store : {};
  return {
    project: value.project,
    view: VIEWS.indexOf(value.view) >= 0 ? value.view : "facts",
    backend: typeof store.backend === "string" && store.backend.length <= 32 ? store.backend : "unknown",
    workState: store.work_state === true,
    actions: Array.isArray(value.actions) ? ACTIONS.filter(function (a) { return value.actions.indexOf(a) >= 0; }) : [],
    text: typeof value.text === "string" ? value.text.slice(0, 2000) : ""
  };
}

function isConcrete(project) {
  return typeof project === "string" && project.trim() !== "" && project !== "*";
}

// Transitions the server allows (work_state.update): done -> open needs reopen; -> blocked needs a reason and a
// next action; -> done needs a resolution and evidence (kept if the task already has some).
function allowedTransitions(task) {
  if (!isPlainObject(task)) return [];
  if (task.status === "open") return [{to: "blocked", label: "Block", form: true}, {to: "done", label: "Done", form: true}];
  if (task.status === "blocked") return [{to: "open", label: "Unblock", form: false}, {to: "done", label: "Done", form: true}];
  if (task.status === "done") return [{to: "open", label: "Reopen", form: false}];
  return [];
}

function filled(value, max) {
  return typeof value === "string" && value.trim() !== "" && value.length <= max;
}

// The arguments of one status transition (patch keys within mcp_app.APP_PATCH_KEYS); null if a field is missing.
function taskUpdateArgs(project, task, to, fields, requestId) {
  var f = fields || {};
  if (!isConcrete(project) || !isPlainObject(task) || typeof task.etag !== "string" || !requestId) return null;
  var allowed = allowedTransitions(task).some(function (t) { return t.to === to; });
  if (!allowed) return null;
  var patch = {status: to};
  if (task.status === "done" && to === "open") patch.reopen = true;
  if (to === "blocked") {
    if (!filled(f.blocked_reason, 1000) || !filled(f.next_action, 1000)) return null;
    patch.blocked_reason = f.blocked_reason.trim();
    patch.next_action = f.next_action.trim();
  }
  var args = {project: project, task_id: task.task_id, expected_etag: task.etag, request_id: requestId,
    reason: "dashboard: " + task.status + " -> " + to, patch: patch};
  if (to === "done") {
    if (!filled(f.resolution, 2000)) return null;
    patch.resolution = f.resolution.trim();
    var has = Array.isArray(task.evidence) && task.evidence.length > 0;
    if (!has) {
      if (["item", "artifact", "decision"].indexOf(f.evidence_type) < 0 || !filled(f.evidence_ref, 1024)) return null;
      var evidence = {type: f.evidence_type, ref: f.evidence_ref.trim()};
      if (filled(f.evidence_note, 1000)) evidence.note = f.evidence_note.trim();
      args.evidence = [evidence];
    }
  }
  return args;
}

// The controlled soft-delete (A5): one known item, its revision as last read, a fresh request id; never a query.
function forgetArgs(project, item, requestId) {
  if (!isPlainObject(item) || typeof item.id !== "string" || !REVISION.test(item.revision || "") || !requestId) return null;
  var args = {item_id: item.id, expected_revision: item.revision, request_id: requestId, reason: "dashboard: forget"};
  if (typeof project === "string" && project) args.project = project;
  return args;
}

// A task as the server answered it, without the envelope keys.
function taskOf(value) {
  var task = Object.assign({}, value);
  ["ok", "unchanged", "possible_duplicates", "history", "change_event"].forEach(function (k) { delete task[k]; });
  return task;
}
