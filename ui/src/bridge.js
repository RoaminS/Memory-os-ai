// bridge.js: the view side of the MCP Apps bridge (SEP-1865), written by hand (decision "D6 without network"). THE
// only file of the dashboard that talks to the host window. Subset (memory_os_v4.mcp_app.BRIDGE_*): requests
// ui/initialize, tools/call, resources/read; notifications ui/notifications/initialized and size-changed out;
// tool-input, tool-result and host-context-changed in; host ping answered. Everything else from the host is
// ignored (notifications) or answered -32601 (requests). To be replaced by @modelcontextprotocol/ext-apps 1.1.2
// behind the same interface at Point B.
var BRIDGE_PROTOCOL = "2026-01-26";
var BRIDGE_APP = {name: "memory-os-dashboard", version: "1.0.0"};
var BRIDGE_TIMEOUTS = {"ui/initialize": 10000, "tools/call": 45000, "resources/read": 15000};
var BRIDGE_MAX_PENDING = 16;

function isPlainObject(value) {
  return Object.prototype.toString.call(value) === "[object Object]";
}

function bridgeError(kind, method, message, code) {
  var error = {kind: kind, method: method, message: String(message || kind).slice(0, 200)};
  if (typeof code === "number") error.code = code;
  return error;
}

function createBridge(win, options) {
  var opts = options || {};
  var setT = opts.setTimeout || function (fn, ms) { return win.setTimeout(fn, ms); };
  var clearT = opts.clearTimeout || function (timer) { win.clearTimeout(timer); };
  var host = win.parent;
  var hasHost = !!host && host !== win;
  var nextId = 1;
  var origin = null;
  var closed = false;
  var context = {};
  var connecting = null;
  var lastHeight = 0;
  var pending = new Map();
  var subscribers = {};
  var seen = {};
  var counts = {sent: 0, received: 0, dropped: 0};

  function emit(name, value) {
    seen[name] = value;
    (subscribers[name] || []).slice().forEach(function (fn) {
      try {
        fn(value);
      } catch (ignored) {
        /* a subscriber never breaks the bridge */
      }
    });
  }

  function post(message) {
    host.postMessage(message, origin || "*");
    counts.sent += 1;
  }

  function settle(id) {
    var entry = pending.get(id);
    if (entry) {
      pending.delete(id);
      clearT(entry.timer);
    }
    return entry;
  }

  function request(method, params) {
    if (closed) return Promise.reject(bridgeError("closed", method, "bridge closed"));
    if (!hasHost) return Promise.reject(bridgeError("no-host", method, "no host window"));
    if (pending.size >= BRIDGE_MAX_PENDING) return Promise.reject(bridgeError("busy", method, "too many requests"));
    var id = nextId;
    nextId += 1;
    return new Promise(function (resolve, reject) {
      var timer = setT(function () {
        if (settle(id)) reject(bridgeError("timeout", method, "no answer in time"));
      }, BRIDGE_TIMEOUTS[method] || 15000);
      pending.set(id, {method: method, resolve: resolve, reject: reject, timer: timer});
      try {
        post({jsonrpc: "2.0", id: id, method: method, params: params});
      } catch (error) {
        settle(id);
        reject(bridgeError("send", method, "message not sent"));
      }
    });
  }

  function notify(method, params) {
    if (closed || !hasHost) return false;
    try {
      post({jsonrpc: "2.0", method: method, params: params});
      return true;
    } catch (error) {
      return false;
    }
  }

  function answer(id, result, error) {
    try {
      post(error ? {jsonrpc: "2.0", id: id, error: error} : {jsonrpc: "2.0", id: id, result: result});
    } catch (ignored) {
      counts.dropped += 1;
    }
  }

  function onHostMessage(ev) {
    if (closed || !hasHost || ev.source !== host) return;
    if (origin !== null && origin !== "*" && ev.origin !== origin) {
      counts.dropped += 1;
      return;
    }
    var m = ev.data;
    if (!isPlainObject(m) || m.jsonrpc !== "2.0") {
      counts.dropped += 1;
      return;
    }
    counts.received += 1;
    var hasId = typeof m.id === "number" || typeof m.id === "string";
    if (typeof m.method === "string") {
      if (m.method.length > 128 || (m.params !== undefined && !isPlainObject(m.params))) {
        counts.dropped += 1;
        return;
      }
      var params = m.params || {};
      if (hasId) {
        if (m.method === "ping") answer(m.id, {});
        else answer(m.id, null, {code: -32601, message: "Method not found"});
      } else if (m.method === "ui/notifications/tool-input") {
        emit("tool-input", isPlainObject(params.arguments) ? params.arguments : {});
      } else if (m.method === "ui/notifications/tool-result") {
        emit("tool-result", params);
      } else if (m.method === "ui/notifications/host-context-changed") {
        context = Object.assign({}, context, params);
        emit("host-context", context);
      } else {
        counts.dropped += 1;
      }
      return;
    }
    if (m.method !== undefined || !hasId) {
      counts.dropped += 1;
      return;
    }
    var hasResult = Object.prototype.hasOwnProperty.call(m, "result");
    var hasError = Object.prototype.hasOwnProperty.call(m, "error");
    var entry = pending.get(m.id);
    if (hasResult === hasError || !entry
        || (hasError && !(isPlainObject(m.error) && Number.isInteger(m.error.code) && typeof m.error.message === "string"))) {
      counts.dropped += 1;
      return;
    }
    settle(m.id);
    if (entry.method === "ui/initialize" && origin === null && hasResult) origin = ev.origin === "null" ? "*" : ev.origin;
    if (hasError) entry.reject(bridgeError("rpc", entry.method, m.error.message, m.error.code));
    else entry.resolve(m.result);
  }

  win.addEventListener("message", onHostMessage);

  return {
    connect: function () {
      if (!connecting) {
        connecting = request("ui/initialize", {protocolVersion: BRIDGE_PROTOCOL, appInfo: BRIDGE_APP,
          appCapabilities: {availableDisplayModes: ["inline", "fullscreen"]}}).then(function (result) {
          if (!isPlainObject(result)) throw bridgeError("protocol", "ui/initialize", "invalid initialize result");
          context = isPlainObject(result.hostContext) ? Object.assign({}, result.hostContext) : {};
          notify("ui/notifications/initialized", {});
          return {protocolVersion: result.protocolVersion, hostInfo: result.hostInfo,
            hostCapabilities: result.hostCapabilities, hostContext: context,
            versionWarning: result.protocolVersion !== BRIDGE_PROTOCOL};
        });
      }
      return connecting;
    },
    callTool: function (name, args) {
      if (typeof name !== "string" || !/^memory_[a-z_]{1,60}$/.test(name) || !isPlainObject(args)) {
        return Promise.reject(bridgeError("refused", "tools/call", "invalid tool call"));
      }
      return request("tools/call", {name: name, arguments: args});
    },
    readResource: function (uri) {
      if (typeof uri !== "string" || uri.length > 256 || uri.indexOf("ui://memory-os/") !== 0) {
        return Promise.reject(bridgeError("refused", "resources/read", "resource not allowed"));
      }
      return request("resources/read", {uri: uri});
    },
    notifySize: function (size) {
      var height = size && size.height;
      if (!Number.isInteger(height) || height < 1 || height > 10000 || height === lastHeight) return false;
      lastHeight = height;
      return notify("ui/notifications/size-changed", {height: height});
    },
    on: function (name, fn) {
      (subscribers[name] = subscribers[name] || []).push(fn);
      return function () {
        subscribers[name] = (subscribers[name] || []).filter(function (other) { return other !== fn; });
      };
    },
    last: function (name) {
      return seen[name];
    },
    hostContext: function () {
      return context;
    },
    hasHost: function () {
      return hasHost;
    },
    close: function () {
      if (closed) return;
      closed = true;
      win.removeEventListener("message", onHostMessage);
      pending.forEach(function (entry) {
        clearT(entry.timer);
        entry.reject(bridgeError("closed", entry.method, "bridge closed"));
      });
      pending.clear();
    },
    stats: function () {
      return {sent: counts.sent, received: counts.received, dropped: counts.dropped, pending: pending.size};
    }
  };
}
