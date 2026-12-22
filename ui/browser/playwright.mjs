// 4.5.0, Lot 4: the checks of checks.mjs in the three engines of Playwright, with axe-core (WCAG 2.1 A and AA). In CI, and on a
// machine where `npm ci` and `npx playwright install` were run in this folder. Nothing of it is shipped.
//   node ui/browser/playwright.mjs [chromium|firefox|webkit ...]
// One throwaway server and one page per engine and per pass: the first pass runs the pages under their own CSP; the second one,
// with the CSP bypassed, exists only because axe-core cannot be injected under it.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import * as playwright from "playwright";
import { run } from "./checks.mjs";
import { start } from "./start.mjs";

const AXE = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

async function open(browser, url, bypassCSP) {
  const context = await browser.newContext({bypassCSP, viewport: {width: 1280, height: 720}, colorScheme: "light"});
  const tab = await context.newPage();
  const problems = [];
  // Firefox itself looks for /favicon.ico, and the CSP of the page refuses it, as it must: this one message is not a defect.
  const favicon = (text) => text.includes("FaviconLoader.sys.mjs") && text.includes("(img-src) at " + new URL(url).origin + "/favicon.ico ");
  tab.on("console", (message) => { if (message.type() === "error" && !favicon(message.text())) problems.push(message.text()); });
  tab.on("pageerror", (error) => problems.push("exception: " + error.message));
  const frame = () => tab.frames().find((f) => f !== tab.mainFrame());
  await tab.goto(url);
  return {
    problems,
    // async: before the page is there, a refused promise (what `until` waits through), never an exception.
    view: async (fn, arg) => frame().evaluate(fn, arg),
    host: (fn, arg) => tab.evaluate(fn, arg),
    async press(key, times = 1) {
      for (let i = 0; i < times; i += 1) await tab.keyboard.press(key);
    },
    type: (text) => tab.keyboard.type(text),
    size: (width, height) => tab.setViewportSize({width, height}),
    async media({colorScheme = "light", reducedMotion = "no-preference", forcedColors = "none"}) {
      await tab.emulateMedia({colorScheme, reducedMotion, forcedColors});
      return forcedColors === "none" || tab.evaluate(() => matchMedia("(forced-colors: active)").matches);
    },
    reload: () => tab.reload(),
    async axe(where) {
      if (!bypassCSP) return null;
      const target = where === "host" ? tab.mainFrame() : frame();
      await target.evaluate(AXE);
      const found = await target.evaluate(async (values) => {
        const result = await window.axe.run(document, {iframes: false, runOnly: {type: "tag", values}});
        return {ran: result.passes.length, violations: result.violations.map((v) => v.id + " (" + v.impact + "): "
          + v.nodes.slice(0, 4).map((n) => n.target.join(" ") + " " + n.failureSummary).join(" | "))};
      }, TAGS);
      if (!found.ran) throw new Error("axe-core ran no rule on " + where);
      return found.violations;
    },
  };
}

let failed = 0;
for (const engine of process.argv.length > 2 ? process.argv.slice(2) : ["chromium", "firefox", "webkit"]) {
  for (const bypassCSP of [false, true]) {
    const server = await start();
    // A branded Chrome asks five Google services at each start (seen in chrome.mjs, NETLOG): no name but ours is resolved.
    const args = engine === "chromium" ? ["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"] : [];
    const browser = await playwright[engine].launch({args});
    try {
      console.log("== " + engine + " " + browser.version() + (bypassCSP ? ", axe-core (CSP bypassed)" : ", under the CSP of the pages"));
      const page = await open(browser, server.url, bypassCSP);
      failed += await run(page, console.log, process.env.ONLY, bypassCSP);
    } finally {
      await browser.close();
      await server.stop();
    }
  }
}
process.exit(failed ? 1 : 0);
