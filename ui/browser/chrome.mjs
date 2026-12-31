// 4.5.0, Lot 4: the checks in ONE Chromium already on this machine, over the DevTools protocol, without any package: what a
// developer runs when Playwright is not installed. No axe-core here (the contrast check of checks.mjs still runs).
//   CHROME=<path of the browser> node ui/browser/chrome.mjs [words of one check]
// A throwaway profile, headless, background networking off; the browser ends with the script.
// NETLOG=<file>: what the browser itself tried to reach (Chromium's own network log). CHROME_OPEN=1: without the resolver rule
// below, to see in that log what the browser would look for; only inside a sandbox that has no network.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { run } from "./checks.mjs";
import { start } from "./start.mjs";

const KEYS = {Tab: 9, Enter: 13, Escape: 27, Space: 32, End: 35, Home: 36, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40};
const TEXT = {Enter: "\r", Space: " "};

async function launch(binary, profile) {
  const child = spawn(binary, ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run",
    "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--disable-features=IsolateSandboxedIframes,AutofillServerCommunication", "--no-sandbox", "--password-store=basic", "--use-mock-keychain",
    ...(process.env.CHROME_OPEN ? [] : ["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"]),
    ...(process.env.NETLOG ? ["--log-net-log=" + process.env.NETLOG] : []), "about:blank"],
  {stdio: ["ignore", "ignore", "pipe"]});
  let said = "";
  const url = await new Promise((resolve, reject) => {
    child.stderr.on("data", (data) => {
      said += data;
      const found = /DevTools listening on (ws:\S+)/.exec(said);
      if (found) resolve(found[1]);
    });
    child.once("exit", (code) => reject(new Error("the browser ended with " + code + "\n" + said.slice(-800))));
  });
  return {child, url};
}

class Protocol {
  constructor(url) {
    this.socket = new WebSocket(url);
    this.opened = new Promise((resolve, reject) => { this.socket.onopen = resolve; this.socket.onerror = reject; });
    this.waiting = new Map();
    this.heard = [];
    this.next = 1;
    this.socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const {resolve, reject} = this.waiting.get(message.id);
        this.waiting.delete(message.id);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result);
      } else this.heard.forEach((listen) => listen(message));
    };
  }

  send(method, params = {}, sessionId) {
    const id = this.next++;
    this.socket.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})}));
    return new Promise((resolve, reject) => this.waiting.set(id, {resolve, reject}));
  }
}

async function open(protocol, url) {
  const {targetId} = await protocol.send("Target.createTarget", {url: "about:blank"});
  const {sessionId} = await protocol.send("Target.attachToTarget", {targetId, flatten: true});
  const send = (method, params) => protocol.send(method, params, sessionId);
  const contexts = new Map();
  const problems = [];
  protocol.heard.push((message) => {
    const {method, params} = message;
    if (method === "Runtime.executionContextCreated" && params.context.auxData.isDefault) {
      contexts.set(params.context.auxData.frameId, params.context.id);
    } else if (method === "Runtime.exceptionThrown") problems.push("exception: " + params.exceptionDetails.text);
    else if (method === "Runtime.consoleAPICalled" && params.type === "error") problems.push("console.error");
    else if (method === "Log.entryAdded" && params.entry.level === "error") problems.push(params.entry.text);
  });
  for (const domain of ["Page", "Runtime", "Log"]) await send(domain + ".enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  const frames = async () => (await send("Page.getFrameTree")).frameTree;
  const evaluate = async (frameId, fn, arg) => {
    const answer = await send("Runtime.evaluate", {expression: "(" + fn + ")(" + JSON.stringify(arg) + ")", returnByValue: true,
      userGesture: true, awaitPromise: true, contextId: contexts.get(frameId)});
    if (answer.exceptionDetails) throw new Error(answer.exceptionDetails.exception.description);
    return answer.result.value;
  };
  const page = {
    problems,
    view: async (fn, arg) => evaluate((await frames()).childFrames[0].frame.id, fn, arg),
    host: async (fn, arg) => evaluate((await frames()).frame.id, fn, arg),
    axe: async () => null,
    async press(key, times = 1) {
      const name = key.replace("Shift+", "");
      const code = KEYS[name] || name.toUpperCase().charCodeAt(0);
      const text = KEYS[name] ? TEXT[name] : name;
      const common = {key: name === "Space" ? " " : name, code: KEYS[name] ? name : undefined, windowsVirtualKeyCode: code,
        modifiers: key.startsWith("Shift+") ? 8 : 0};
      for (let i = 0; i < times; i += 1) {
        await send("Input.dispatchKeyEvent", {type: text ? "keyDown" : "rawKeyDown", text, ...common});
        await send("Input.dispatchKeyEvent", {type: "keyUp", ...common});
      }
    },
    type: (text) => send("Input.insertText", {text}),
    size: (width, height) => send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false}),
    media: ({colorScheme = "light", reducedMotion = "no-preference", forcedColors = "none"}) => send("Emulation.setEmulatedMedia",
      {features: [{name: "prefers-color-scheme", value: colorScheme}, {name: "prefers-reduced-motion", value: reducedMotion},
        {name: "forced-colors", value: forcedColors}]}),
    async go(to) {
      const loaded = new Promise((resolve) => protocol.heard.push((m) => { if (m.method === "Page.loadEventFired") resolve(); }));
      if (to) await send("Page.navigate", {url: to});
      else await send("Page.reload");
      await loaded;
    },
    reload: () => page.go(null),
  };
  await page.size(1280, 720);
  await page.media({});
  await page.go(url);
  return page;
}

const server = await start();
const profile = mkdtempSync(join(tmpdir(), "mos-chrome-"));
let failed = 1;
try {
  const {child, url} = await launch(process.env.CHROME, profile);
  const gone = new Promise((resolve) => child.once("exit", resolve));
  try {
    const protocol = new Protocol(url);
    await protocol.opened;
    console.log((await protocol.send("Browser.getVersion")).product);
    failed = await run(await open(protocol, server.url), console.log, process.argv[2]);
    console.log("NOT CHECKED by this script: axe-core, Firefox, WebKit (playwright.mjs does)");
    await protocol.send("Browser.close");
  } finally {
    child.kill();
    await gone;
  }
} finally {
  await server.stop();
  rmSync(profile, {recursive: true, force: true, maxRetries: 10});
}
process.exit(failed ? 1 : 0);
