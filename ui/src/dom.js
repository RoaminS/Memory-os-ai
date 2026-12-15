// dom.js: the ONLY way the dashboard builds DOM. Tags and attributes from closed lists; text through text nodes
// only (no HTML parsing anywhere: Trusted Types and the hash-based CSP would refuse it anyway).
var SVG_NS = "http://www.w3.org/2000/svg";
var H_TAGS = {div: 1, span: 1, button: 1, ul: 1, li: 1, dl: 1, dt: 1, dd: 1, input: 1, select: 1, option: 1, label: 1,
  textarea: 1, h2: 1, h3: 1, p: 1, time: 1, code: 1, kbd: 1, strong: 1, section: 1, details: 1, summary: 1, pre: 1};
var H_ATTRS = {class: 1, id: 1, role: 1, tabindex: 1, type: 1, value: 1, placeholder: 1, title: 1, hidden: 1, disabled: 1,
  for: 1, name: 1, datetime: 1, maxlength: 1, required: 1, autocomplete: 1, spellcheck: 1, rows: 1};
// 16 px icons, stroke 1.5 (addendum): path data only.
var ICONS = {
  search: ["M7 2.75a4.25 4.25 0 1 0 0 8.5a4.25 4.25 0 1 0 0-8.5z", "M10.25 10.25L13.5 13.5"],
  x: ["M4 4l8 8", "M12 4l-8 8"],
  chevronDown: ["M4 6l4 4 4-4"],
  chevronRight: ["M6 4l4 4-4 4"],
  sun: ["M8 5.25a2.75 2.75 0 1 0 0 5.5a2.75 2.75 0 1 0 0-5.5z", "M8 1.5v1.25M8 13.25v1.25M1.5 8h1.25M13.25 8h1.25",
    "M3.4 3.4l.9.9M11.7 11.7l.9.9M3.4 12.6l.9-.9M11.7 4.3l.9-.9"],
  moon: ["M13.25 9.6A5.5 5.5 0 0 1 6.4 2.75a5.5 5.5 0 1 0 6.85 6.85z"],
  monitor: ["M2 3h12v8H2z", "M6 14h4", "M8 11v3"],
  refresh: ["M13 8a5 5 0 1 1-1.46-3.54", "M13 2.5v2.75h-2.75"],
  alert: ["M8 2.25L14.25 13.25H1.75z", "M8 6.5v3", "M8 11.5v.01"],
  check: ["M3 8.5l3 3 7-7"],
  arrowRight: ["M3 8h10", "M9 4l4 4-4 4"],
  clock: ["M8 2a6 6 0 1 0 0 12a6 6 0 1 0 0-12z", "M8 4.75V8l2.25 1.5"],
  inbox: ["M2 9.5l2-6h8l2 6", "M2 9.5V13h12V9.5H10.5a2.5 2.5 0 0 1-5 0z"]
};

function hAppend(el, child) {
  if (child === null || child === undefined || child === false) return;
  if (Array.isArray(child)) {
    child.forEach(function (c) { hAppend(el, c); });
  } else if (typeof child === "string" || typeof child === "number") {
    el.appendChild(document.createTextNode(String(child)));
  } else {
    el.appendChild(child);
  }
}

// h("button", {class: "btn", "aria-label": "Close"}, icon("x"), "Close")
function h(tag, attrs) {
  if (!Object.prototype.hasOwnProperty.call(H_TAGS, tag)) throw new Error("dom: tag not allowed");
  var el = document.createElement(tag);
  if (attrs) {
    Object.keys(attrs).forEach(function (key) {
      var value = attrs[key];
      if (value === null || value === undefined || value === false) return;
      if (!Object.prototype.hasOwnProperty.call(H_ATTRS, key) && !/^(aria|data)-[a-z][a-z-]*$/.test(key)) {
        throw new Error("dom: attribute not allowed");
      }
      el.setAttribute(key, value === true ? "" : String(value));
    });
  }
  for (var i = 2; i < arguments.length; i += 1) hAppend(el, arguments[i]);
  return el;
}

function icon(name) {
  var svg = document.createElementNS(SVG_NS, "svg");
  var attrs = {class: "icon", viewBox: "0 0 16 16", width: "16", height: "16", fill: "none", stroke: "currentColor",
    "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
    focusable: "false"};
  Object.keys(attrs).forEach(function (key) { svg.setAttribute(key, attrs[key]); });
  (ICONS[name] || []).forEach(function (d) {
    var path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
  });
  return svg;
}

function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

function fill(el) {
  clear(el);
  for (var i = 1; i < arguments.length; i += 1) hAppend(el, arguments[i]);
  return el;
}

// Select the whole text of an element so that Ctrl/Cmd+C copies it (A28: no editing command, no clipboard permission).
function selectText(el) {
  var selection = window.getSelection ? window.getSelection() : null;
  if (!selection) return false;
  selection.removeAllRanges();
  var range = document.createRange();
  range.selectNodeContents(el);
  selection.addRange(range);
  return true;
}

function copyable(text, label) {
  var code = h("code", {class: "copy", tabindex: "0", title: "Click to select, then press Ctrl+C or Cmd+C",
    "aria-label": (label || "Value") + ": " + text + ". Press Enter to select it for copying."}, text);
  code.addEventListener("click", function () { selectText(code); });
  code.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      selectText(code);
      announce("Selected. Press Ctrl+C or Cmd+C to copy.");
    }
  });
  return code;
}

function announce(text) {
  var live = document.getElementById("mo-live");
  if (!live) return;
  live.textContent = "";
  live.textContent = text;
}
