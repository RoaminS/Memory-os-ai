// host.js: the page of `memory-os-admin ui` (D7). Same origin as the admin process on 127.0.0.1; it never sees the
// service's credential (it stays in the admin process). Routes (served by ops/admin_ui.py, documented in ui/README.md):
//   POST /s/<nonce>  {}  -> {ok, key, open_arguments}; spends the one-time link; sets the session cookie
//   POST /rpc        JSON-RPC 2.0 tools/call | resources/read, with the cookie and the tab key header
//   POST /bye        {}  -> ends the session (sent only if the frame navigates away)
//   GET  /app/dashboard.html  the pinned dashboard, framed with sandbox="allow-scripts" (opaque origin)
// No automatic retry; a 401, 403 or 410 from /rpc ends the session in this page.
var HOST_PATHS = {rpc: "/rpc", bye: "/bye", app: "/app/dashboard.html"};
var HOST_KEY_HEADER = "X-MOS-UI-Key";
var HOST_STORE = {key: "memory-os-ui-key", open: "memory-os-ui-open"};
var HOST_OPEN_TOOL = "memory_open_dashboard";
var HOST_INFO = {name: "memory-os-admin-ui", version: "1.0.0"};

function hostMain(win, doc) {
  var status = doc.getElementById("host-status");
  var box = doc.getElementById("host");
  var dark = win.matchMedia ? win.matchMedia("(prefers-color-scheme: dark)") : null;
  var key = null;
  var openArgs = {};
  var frame = null;
  var bridge = null;
  var loads = 0;
  var ended = false;
  var nextId = 1;

  function say(text) {
    status.textContent = text;
    status.hidden = false;
  }

  function theme() {
    return dark && dark.matches ? "dark" : "light";
  }

  function post(path, body) {
    var headers = {"Content-Type": "application/json"};
    if (key) headers[HOST_KEY_HEADER] = key;
    return win.fetch(path, {method: "POST", headers: headers, body: JSON.stringify(body), credentials: "same-origin",
      cache: "no-store", redirect: "error", referrerPolicy: "no-referrer"});
  }

  function end(text, bye) {
    if (ended) return;
    ended = true;
    if (bridge) bridge.close();
    if (frame && frame.parentNode) frame.parentNode.removeChild(frame);
    frame = null;
    say(text);
    if (bye) post(HOST_PATHS.bye, {}).catch(function () { return null; });
  }

  function rpc(method, params) {
    if (ended) return Promise.reject({code: -32000, message: "Session ended"});
    var id = nextId;
    nextId += 1;
    return post(HOST_PATHS.rpc, {jsonrpc: "2.0", id: id, method: method, params: params}).then(function (res) {
      if (res.status === 401 || res.status === 403 || res.status === 410) {
        end("The dashboard session ended. Run memory-os-admin ui again to open a new one.", false);
        throw {code: -32000, message: "Session ended"};
      }
      if (!res.ok) throw {code: -32603, message: "Host request failed (HTTP " + res.status + ")"};
      return res.json();
    }).then(function (body) {
      if (!hostObject(body) || body.jsonrpc !== "2.0" || body.id !== id) throw {code: -32603, message: "Invalid answer"};
      if (hostObject(body.error)) throw hostError(body.error);
      return body.result;
    }, function (error) {
      throw hostError(error);
    });
  }

  function hostContext() {
    var zone = "";
    try {
      zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    } catch (ignored) {
      zone = "";
    }
    return {theme: theme(), displayMode: "fullscreen", availableDisplayModes: ["fullscreen"], platform: "web",
      locale: win.navigator.language || "en", timeZone: zone, toolInfo: {tool: {name: HOST_OPEN_TOOL}}};
  }

  function initialize(params) {
    if (params.protocolVersion !== HOST_PROTOCOL) return {error: {code: -32602, message: "Unsupported protocol version"}};
    return {result: {protocolVersion: HOST_PROTOCOL, hostInfo: HOST_INFO,
      hostCapabilities: {serverTools: {}, serverResources: {}}, hostContext: hostContext()}};
  }

  // As an MCP client that opened the tool: tool-input, then the tool's result (the bootstrap), once.
  function initialized() {
    bridge.notify("ui/notifications/tool-input", {arguments: openArgs});
    rpc("tools/call", {name: HOST_OPEN_TOOL, arguments: openArgs}).then(function (result) {
      bridge.notify("ui/notifications/tool-result", result);
    }, function (error) {
      bridge.notify("ui/notifications/tool-result", {isError: true,
        content: [{type: "text", text: "The dashboard could not be opened: " + error.message}]});
    });
  }

  function start() {
    frame = doc.createElement("iframe");
    frame.setAttribute("sandbox", "allow-scripts");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.setAttribute("title", "Memory OS ai dashboard");
    frame.className = "view";
    frame.addEventListener("load", function () {
      loads += 1;
      if (loads > 1) end("The dashboard frame navigated away: the session was closed for safety.", true);
    });
    bridge = createHostBridge(win, frame, {initialize: initialize, initialized: initialized, rpc: rpc,
      canPost: function () { return loads <= 1 && !ended; }});
    frame.src = HOST_PATHS.app;
    box.appendChild(frame);
    status.hidden = true;
    if (dark && dark.addEventListener) {
      dark.addEventListener("change", function () {
        if (bridge) bridge.notify("ui/notifications/host-context-changed", {theme: theme()});
      });
    }
  }

  function exchange() {
    post(win.location.pathname, {}).then(function (res) {
      if (res.status === 410 || res.status === 404) {
        end("This one-time link was already used or has expired. Run memory-os-admin ui again.", false);
        return null;
      }
      if (res.status !== 200) {
        end("The dashboard session could not be opened (HTTP " + res.status + ").", false);
        return null;
      }
      return res.json().then(function (body) {
        if (!hostObject(body) || body.ok !== true || typeof body.key !== "string" || body.key.length < 16
            || body.key.length > 256) {
          throw new Error("invalid exchange answer");
        }
        key = body.key;
        openArgs = hostObject(body.open_arguments) ? body.open_arguments : {};
        win.sessionStorage.setItem(HOST_STORE.key, key);
        win.sessionStorage.setItem(HOST_STORE.open, JSON.stringify(openArgs));
        win.history.replaceState(null, "", "/");
        start();
      });
    }).catch(function () {
      end("The dashboard session could not be opened.", false);
    });
  }

  function whenVisible(fn) {
    function ready() {
      return doc.visibilityState === "visible" && doc.prerendering !== true;
    }
    function check() {
      if (!ready()) return;
      doc.removeEventListener("visibilitychange", check);
      doc.removeEventListener("prerenderingchange", check);
      fn();
    }
    if (ready()) {
      fn();
      return;
    }
    doc.addEventListener("visibilitychange", check);
    doc.addEventListener("prerenderingchange", check);
  }

  var path = win.location.pathname;
  if (/^\/s\/[A-Za-z0-9_-]{43}$/.test(path)) {
    say("Opening the dashboard session\u2026");
    whenVisible(exchange);
  } else if (path === "/") {
    try {
      key = win.sessionStorage.getItem(HOST_STORE.key);
      openArgs = JSON.parse(win.sessionStorage.getItem(HOST_STORE.open) || "{}");
    } catch (ignored) {
      openArgs = {};
    }
    if (!hostObject(openArgs)) openArgs = {};
    if (key) start();
    else end("No dashboard session in this tab. Run memory-os-admin ui and open its one-time link.", false);
  } else {
    end("Unknown page. Run memory-os-admin ui and open its one-time link.", false);
  }
}

hostMain(window, document);
