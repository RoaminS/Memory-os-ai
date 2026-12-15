// host_bridge.js: the HOST side of the MCP Apps bridge (SEP-1865) for the page of `memory-os-admin ui`. THE only
// file of that page that talks to the dashboard frame. It answers ui/initialize and ping itself, forwards tools/call
// and resources/read to the page (which relays them to the admin process), refuses every other request (-32601)
// and ignores every other notification. A message is taken only from OUR frame's window.
var HOST_PROTOCOL = "2026-01-26";

function hostObject(value) {
  return Object.prototype.toString.call(value) === "[object Object]";
}

function hostError(error) {
  if (hostObject(error) && Number.isInteger(error.code) && typeof error.message === "string") {
    return {code: error.code, message: error.message.slice(0, 200)};
  }
  return {code: -32603, message: "Host error"};
}

// handlers: initialize(params) -> {result} | {error}; initialized(); rpc(method, params) -> Promise; canPost() -> bool.
function createHostBridge(win, frame, handlers) {
  var closed = false;
  var initialized = false;

  function post(message) {
    var view = frame.contentWindow;
    if (closed || !view || !handlers.canPost()) return false;
    view.postMessage(message, "*");
    return true;
  }

  function respond(id, result, error) {
    post(error ? {jsonrpc: "2.0", id: id, error: hostError(error)} : {jsonrpc: "2.0", id: id, result: result});
  }

  function onViewMessage(ev) {
    if (closed || !frame.contentWindow || ev.source !== frame.contentWindow) return;
    var m = ev.data;
    if (!hostObject(m) || m.jsonrpc !== "2.0" || typeof m.method !== "string" || m.method.length > 128) return;
    if (m.params !== undefined && !hostObject(m.params)) return;
    var params = m.params || {};
    if (typeof m.id !== "number" && typeof m.id !== "string") {
      if (m.method === "ui/notifications/initialized" && !initialized) {
        initialized = true;
        handlers.initialized();
      }
      return;
    }
    if (m.method === "ui/initialize") {
      var answer = handlers.initialize(params);
      respond(m.id, answer.result, answer.error);
    } else if (m.method === "ping") {
      respond(m.id, {});
    } else if (m.method === "tools/call" || m.method === "resources/read") {
      handlers.rpc(m.method, params).then(function (result) {
        respond(m.id, result);
      }, function (error) {
        respond(m.id, null, error);
      });
    } else {
      respond(m.id, null, {code: -32601, message: "Method not found"});
    }
  }

  win.addEventListener("message", onViewMessage);
  return {
    notify: function (method, params) {
      return post({jsonrpc: "2.0", method: method, params: params});
    },
    close: function () {
      closed = true;
      win.removeEventListener("message", onViewMessage);
    }
  };
}
