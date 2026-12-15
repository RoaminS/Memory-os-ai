// Loads classic scripts of ui/src into a fresh node:vm context (no dependency, no DOM): the pure modules are
// tested as they are concatenated by the build (one shared scope), with injected doubles for the window.
import { readFileSync } from "node:fs";
import vm from "node:vm";

export const SRC = new URL("../src/", import.meta.url);

export function load(files, names, globals = {}) {
  const code = files.map((file) => readFileSync(new URL(file, SRC), "latin1")).join("");
  const context = vm.createContext({ ...globals });
  return vm.runInContext("\"use strict\";\n" + code + "\n;({" + names.join(", ") + "});\n", context, { filename: "ui-src.js" });
}

// Objects of the vm realm compared as JSON values (deepStrictEqual also compares prototypes, which differ by realm).
export function plain(value) {
  return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
}

export async function rejection(promise) {
  try {
    await promise;
  } catch (error) {
    return plain(error);
  }
  throw new Error("expected a rejection");
}

// A window whose parent is a host double: posted messages are recorded; fire() delivers a message event.
export function fakeWindow({ withHost = true } = {}) {
  const listeners = new Set();
  const host = {
    sent: [],
    fail: false,
    postMessage(message, origin) {
      if (this.fail) throw new Error("postMessage failed");
      this.sent.push({ message: plain(message), origin });
    },
  };
  const win = {
    addEventListener(type, fn) { if (type === "message") listeners.add(fn); },
    removeEventListener(type, fn) { if (type === "message") listeners.delete(fn); },
  };
  win.parent = withHost ? host : win;
  const timers = [];
  const options = {
    setTimeout(fn, ms) { timers.push({ fn, ms, live: true }); return timers.length - 1; },
    clearTimeout(id) { if (timers[id]) timers[id].live = false; },
  };
  return {
    win, host, options, timers, listeners,
    fire(data, { source = host, origin = "http://host.test" } = {}) {
      for (const fn of [...listeners]) fn({ data, source, origin });
    },
    expire() {
      for (const timer of timers) {
        if (timer.live) {
          timer.live = false;
          timer.fn();
        }
      }
    },
  };
}

export const tick = () => new Promise((resolve) => setImmediate(resolve));
