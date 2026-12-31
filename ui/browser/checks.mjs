// 4.5.0, Lot 4: what the two pages must do in a REAL browser, whatever drives it. Each check gets `page`:
//   press(key, times)         a trusted key ("Tab", "Shift+Tab", "Enter", "ArrowDown", "/")
//   type(text)                trusted typing
//   view(fn, arg)             fn(arg) evaluated in the dashboard (the sandboxed frame); fn must be self-contained
//   host(fn, arg)             the same in the page of memory-os-admin ui
//   size(width, height)       CSS pixels: zoom 200% of 1280x720 is 640x360, 320 px is WCAG 1.4.10
//   media({colorScheme, reducedMotion, forcedColors})
//   axe(where)                the WCAG 2.1 A and AA violations of axe-core, or null when this driver has no axe-core
//   problems                  console errors, exceptions and CSP violations seen so far
import assert from "node:assert/strict";

const WAIT_MS = 15000;
const nap = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function until(page, fn, arg, what) {
  const limit = Date.now() + WAIT_MS;
  for (;;) {
    const value = await page.view(fn, arg).catch(() => null);
    if (value) return value;
    if (Date.now() > limit) throw new Error("never: " + (what || fn));
    await nap(25);
  }
}

// ---------------------------------------------------------------------------------- evaluated in the dashboard
const focused = () => {
  const el = document.activeElement;
  return {id: el.id, tag: el.tagName, cls: String(el.className), text: (el.textContent || "").trim().slice(0, 60)};
};
const ready = (view) => document.getElementById("mo-tab-" + view).getAttribute("aria-selected") === "true"
  && document.getElementById("mo-scroll").getAttribute("aria-busy") === "false"
  && document.querySelectorAll(".row > .row-main").length > 0;
const drawerOpen = () => !document.getElementById("mo-drawer").hidden;
const drawerClosed = () => document.getElementById("mo-drawer").hidden;

// What the keyboard must reach: rendered, enabled, not inert, and the one tab stop of a tablist. How many; `last` focuses the last.
const reachable = (last) => {
  const all = [...document.querySelectorAll("button, input, select, textarea, summary, [tabindex]")].filter((el) =>
    !el.disabled && el.tabIndex >= 0 && !el.closest("[inert]") && el.getClientRects().length > 0);
  if (last) all[all.length - 1].focus();
  return all.length;
};

// The name, the focus indicator and the place of what has the focus.
const stop = () => {
  const el = document.activeElement;
  if (!el || el === document.body || !document.hasFocus()) return null;
  if (!el.dataset.stop) {
    window.stops = (window.stops || 0) + 1;
    el.dataset.stop = String(window.stops);
  }
  const style = getComputedStyle(el);
  const box = el.getBoundingClientRect();
  const label = el.labels && el.labels.length ? el.labels[0].textContent : "";
  return {key: el.dataset.stop, name: (el.getAttribute("aria-label") || label || el.textContent || el.title || "").trim(),
    outline: style.outlineStyle === "none" ? 0 : parseFloat(style.outlineWidth), what: el.tagName + "#" + el.id + "." + el.className,
    seen: box.bottom > 0 && box.top < innerHeight && box.right > 0 && box.left < innerWidth};
};

// WCAG 1.4.3 on every rendered text, the opacity of the ancestors included (axe-core computes it again in CI).
const lowContrast = () => {
  const parse = (text) => {
    const n = text.match(/[\d.]+/g).map(Number);
    return {r: n[0], g: n[1], b: n[2], a: n.length > 3 ? n[3] : 1};
  };
  const over = (top, under, a) => ({r: top.r * a + under.r * (1 - a), g: top.g * a + under.g * (1 - a),
    b: top.b * a + under.b * (1 - a), a: 1});
  const light = (c) => {
    const f = [c.r, c.g, c.b].map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
  };
  const bad = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const el = walker.currentNode.parentElement;
    if (!walker.currentNode.textContent.trim() || !el.getClientRects().length || el.closest(".sr-only, :disabled, noscript, datalist, option")) continue;
    const chain = [];
    for (let at = el; at; at = at.parentElement) chain.unshift(at);
    let back = {r: 255, g: 255, b: 255, a: 1};
    const groups = [];                                  // the backdrop under each translucent ancestor
    for (const at of chain) {
      const style = getComputedStyle(at);
      if (Number(style.opacity) < 1) groups.push([Number(style.opacity), back]);
      const own = parse(style.backgroundColor);
      back = over(own, back, own.a);
    }
    const style = getComputedStyle(el);
    const ink = parse(style.color);
    let fore = over(ink, back, ink.a);
    for (const [opacity, under] of groups.reverse()) {
      fore = over(fore, under, opacity);
      back = over(back, under, opacity);
    }
    const [a, b] = [light(fore), light(back)].sort((x, y) => y - x);
    const ratio = (a + 0.05) / (b + 0.05);
    const size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) bad.push(el.className + " " + ratio.toFixed(2) + ": " + walker.currentNode.textContent.trim().slice(0, 40));
  }
  return [...new Set(bad)].slice(0, 12);
};

// WCAG 1.4.10: nothing wider than the window, no control cut, and every control can be brought into view.
const cut = () => {
  const bad = [];
  const root = document.documentElement;
  if (root.scrollWidth > innerWidth) bad.push("the page scrolls sideways: " + root.scrollWidth);
  for (const box of document.querySelectorAll(".bar, .toolbar, .scroll, .panel, .drawer, .row, .form")) {
    if (box.getClientRects().length && box.scrollWidth > box.clientWidth + 1) bad.push(box.className + " " + box.scrollWidth + " > " + box.clientWidth);
  }
  for (const el of document.querySelectorAll("button, input, select, textarea")) {
    if (!el.getClientRects().length || el.closest("[inert]")) continue;
    el.scrollIntoView({block: "nearest"});
    const r = el.getBoundingClientRect();
    const x = (r.left + r.right) / 2;
    const y = (r.top + Math.min(r.bottom, r.top + 40)) / 2;
    const hit = document.elementFromPoint(x, y);
    if (r.left < -1 || r.right > innerWidth + 1 || !hit || !(el.contains(hit) || hit.contains(el))) {
      bad.push("out of reach: " + el.tagName + "#" + el.id + " " + el.textContent.slice(0, 30) + " " + [r.left, r.top, r.right, r.bottom].map(Math.round));
    }
  }
  return bad.slice(0, 12);
};

// From the last row to the first, as Shift+Tab does: what is seen at the top of the one that has just taken the focus.
const covered = () => {
  const bad = [];
  for (const el of [...document.querySelectorAll(".row > .row-main")].reverse()) {
    el.focus();
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint((r.left + r.right) / 2, r.top + 2);
    if (!hit || !el.contains(hit)) bad.push(el.id + " " + Math.round(r.top) + " under " + (hit ? hit.tagName + "." + hit.className : "nothing"));
  }
  return bad.slice(0, 6);
};

// --------------------------------------------------------------------------------------------------- the checks
async function open(page, view) {
  await page.view((v) => document.getElementById("mo-tab-" + v).click(), view);
  await until(page, ready, view);
}

async function clickIn(page, selector) {
  await page.view((s) => {
    const el = document.querySelector(s);
    el.focus();
    el.click();
  }, selector);
}

async function accessible(page, where) {
  assert.deepEqual(await page.view(lowContrast), [], where + ": contrast");
  const found = await page.axe("view");
  if (found) assert.deepEqual(found, [], where + ": axe-core");
}

export const CHECKS = [
  ["the dashboard opens, connected, with its data", async (page) => {
    await until(page, () => document.getElementById("mo-state").getAttribute("data-tone") === "ok");
    await until(page, ready, "facts");
    assert.equal(await page.view(() => document.querySelectorAll(".row").length), 50);
    assert.deepEqual(await page.host(() => [...document.querySelectorAll("iframe")].map((f) => f.title)), ["Memory OS ai dashboard"]);
  }],
  ["the keyboard goes through every control, in both directions, and sees where it is", async (page) => {
    await page.size(1280, 720);
    await clickIn(page, "#mo-row-0");
    await until(page, drawerOpen);
    const expected = await page.view(reachable);
    // What is outside the frame: one button before it, one after it. A walk ends on the one of its side (no trap, WCAG 2.1.2).
    await page.host(() => {
      const [before, after] = ["before", "after"].map((id) => Object.assign(document.createElement("button"), {id, textContent: id}));
      document.body.prepend(before);
      document.body.append(after);
    });
    const back = () => page.host(() => document.querySelector("iframe").focus());
    const walk = async (way, key, outside) => {
      const seen = new Map();
      let left = false;
      for (let i = 0; i < expected + 12 && !left; i += 1) {
        const at = await page.view(stop);
        left = seen.size === expected && await page.host((id) => document.activeElement.id === id, outside);
        if (at) {
          seen.set(at.key, at);
          assert.ok(at.name, "no name: " + at.what);
          assert.ok(at.outline >= 2, "no visible focus: " + JSON.stringify(at));
          assert.ok(at.seen, "the focus is out of sight: " + at.what);
        }
        await page.press(key);
      }
      assert.equal(seen.size, expected, way + ": " + seen.size + " of " + expected + " controls, "
        + [...seen.values()].map((at) => at.what).slice(-12).join(" "));
      assert.ok(left, way + ": the focus never leaves the frame (WCAG 2.1.2)");
    };
    await page.view(() => document.getElementById("mo-project").focus());
    await page.press("Shift+Tab");
    await walk("forward", "Tab", "after");
    // From the last control, not from wherever the first walk ended: Firefox under Playwright, once the focus has left a page
    // backwards by a text field, comes back to that field and never to the end, even on a page of one <input> and two <button>.
    await back();
    await page.view(reachable, true);
    await walk("backward", "Shift+Tab", "before");
    await page.host(() => ["before", "after"].forEach((id) => document.getElementById(id).remove()));
    await back();
    await page.view(() => document.getElementById("mo-drawer-close").focus());
    await page.press("Enter");
    await until(page, drawerClosed);
  }],
  ["arrows, Home and End move between the views and take the focus with them", async (page) => {
    await page.view(() => document.getElementById("mo-tab-facts").focus());
    for (const [key, id] of [["ArrowRight", "tasks"], ["ArrowRight", "timeline"], ["ArrowRight", "facts"], ["ArrowLeft", "timeline"],
      ["Home", "facts"], ["End", "timeline"], ["Home", "facts"]]) {
      await page.press(key);
      assert.equal((await page.view(focused)).id, "mo-tab-" + id, key);
      assert.equal(await page.view((v) => document.getElementById("mo-tab-" + v).getAttribute("aria-selected"), id), "true");
      assert.deepEqual(await page.view(() => [...document.querySelectorAll("[role=tab]")].filter((t) => t.tabIndex === 0)
        .map((t) => t.id)), ["mo-tab-" + id], "one tab stop");
    }
    await until(page, ready, "facts");
  }],
  ["a row opens the inspector, Escape closes it, and the focus comes back to the row", async (page) => {
    for (const width of [1280, 500]) {
      await page.size(width, 720);
      await page.view(() => document.getElementById("mo-tab-facts").focus());
      await page.press("Tab");
      await page.view(() => document.getElementById("mo-row-2").focus());
      await page.press("Enter");
      await until(page, drawerOpen);
      const modal = await page.view(() => document.getElementById("mo-drawer").getAttribute("aria-modal"));
      assert.equal(modal, width < 720 ? "true" : null);
      if (modal) {
        assert.equal((await page.view(focused)).id, "mo-drawer-close");
        for (let i = 0; i < 12; i += 1) {                       // what is behind is never reached
          await page.press("Tab");
          assert.ok(await page.view(() => document.activeElement === document.body
            || document.getElementById("mo-drawer").contains(document.activeElement)), "behind the dialog");
        }
        await page.view(() => document.getElementById("mo-drawer-close").focus());
      }
      await page.press("Escape");
      await until(page, drawerClosed);
      assert.equal((await page.view(focused)).id, "mo-row-2", "width " + width);
    }
    await page.size(1280, 720);
  }],
  ["the focus is never lost when a control rewrites the page around it", async (page) => {
    const lost = async (what) => assert.notEqual((await page.view(focused)).tag, "BODY", what);
    const keeps = async (selector, settled, what) => {
      await page.view((s) => document.querySelector(s).focus(), selector);
      await page.press("Enter");
      await lost(what + ", at once");
      await until(page, settled, undefined, what);
      await lost(what);
    };
    const idle = () => document.getElementById("mo-scroll").getAttribute("aria-busy") === "false";
    await keeps("#mo-filter-decisions", () => document.querySelectorAll(".row").length === 7, "Decisions");
    assert.equal((await page.view(focused)).id, "mo-filter-decisions");
    await keeps("#mo-filter-all", () => document.querySelectorAll(".row").length === 50, "All");
    await keeps("#mo-more", () => document.querySelectorAll(".row").length === 62, "Load more");
    await keeps("#mo-row-0", () => !document.getElementById("mo-drawer").hidden, "a row");
    await keeps("#mo-forget", () => document.getElementById("mo-forget-confirm"), "Forget");
    assert.equal((await page.view(focused)).id, "mo-forget-confirm");
    await keeps("#mo-forget-cancel", () => document.getElementById("mo-forget"), "Cancel");
    assert.equal((await page.view(focused)).id, "mo-forget");
    await page.press("Escape");
    await until(page, drawerClosed);
    await keeps(".row-extra .link", () => !document.getElementById("mo-drawer").hidden, "a link to another item");
    await page.press("Escape");
    await until(page, drawerClosed);
    await lost("Escape after a link");
    await open(page, "tasks");
    await keeps("#mo-refresh", idle, "Refresh");
    await page.view(() => {
      const button = [...document.querySelectorAll(".row-actions .btn")].find((b) => b.textContent.startsWith("Block"));
      button.id = "check-block";
    });
    await keeps("#check-block", () => document.getElementById("mo-form-first"), "Block");
    assert.equal((await page.view(focused)).id, "mo-form-first");
    await page.press("Escape");
    await until(page, () => !document.getElementById("mo-form-first"));
    assert.match((await page.view(focused)).id, /^mo-row-/);
    await open(page, "facts");
  }],
  ["the single-key shortcuts work, and can be turned off (WCAG 2.1.4)", async (page) => {
    const tab = () => document.querySelector("[role=tab][aria-selected=true]").id;
    await page.view(() => document.getElementById("mo-tab-facts").focus());
    await page.press("2");
    assert.equal(await page.view(tab), "mo-tab-tasks");
    await page.press("1");
    await until(page, ready, "facts");
    await page.press("/");
    assert.equal((await page.view(focused)).id, "mo-search");
    await page.type("harbour");
    await page.press("Enter");
    await until(page, () => /results?$/.test(document.querySelectorAll("#mo-toolbar .count")[1].textContent));
    await page.press("Escape");
    assert.equal(await page.view(() => document.getElementById("mo-search").value), "");
    await page.view(() => document.getElementById("mo-shortcuts").focus());
    await page.press("Space");
    assert.equal(await page.view(() => document.getElementById("mo-shortcuts").checked), false);
    for (const key of ["2", "/"]) {
      await page.press(key);
      assert.equal(await page.view(tab), "mo-tab-facts", key);
      assert.equal((await page.view(focused)).id, "mo-shortcuts", key);
    }
    await page.press("Space");
    await page.press("3");
    assert.equal(await page.view(tab), "mo-tab-timeline");
    await open(page, "facts");
  }],
  ["zoom 200% and 320 px: nothing is cut, nothing scrolls sideways", async (page) => {
    for (const [width, height] of [[1280, 720], [640, 360], [420, 640], [360, 640], [320, 640], [320, 256]]) {
      await page.size(width, height);
      for (const view of ["facts", "tasks", "timeline"]) {
        await open(page, view);
        assert.deepEqual(await page.view(cut), [], view + " " + width + "x" + height);
      }
      await open(page, "facts");
      await clickIn(page, "#mo-row-1");
      await until(page, drawerOpen);
      assert.deepEqual(await page.view(cut), [], "inspector " + width + "x" + height);
      await page.press("Escape");
      await until(page, drawerClosed);
    }
    // Going back up, the row that takes the focus is never under the day that stays at the top (seen in Firefox, trial r2).
    for (const [width, height] of [[1280, 720], [320, 640], [320, 256]]) {
      await page.size(width, height);
      await open(page, "timeline");
      assert.deepEqual(await page.view(covered), [], "timeline, upwards " + width + "x" + height);
    }
    await open(page, "facts");
    await page.size(1280, 720);
  }],
  ["every theme and every state: contrast, and axe-core when this pass has it", async (page) => {
    for (const colorScheme of ["light", "dark"]) {
      await page.media({colorScheme});
      await until(page, (want) => matchMedia("(prefers-color-scheme: " + want + ")").matches, colorScheme);
      const seen = [];
      for (let i = 0; i < 3; i += 1) {                          // auto, light, dark: the button of the page
        await clickIn(page, "#mo-theme");
        seen.push(await page.view(() => document.getElementById("mo-theme").title));
        const where = colorScheme + " system, " + seen[i];
        await open(page, "facts");
        await page.view(() => document.querySelector(".row.replaced").scrollIntoView());
        await accessible(page, where + ", facts");
        await clickIn(page, "#mo-row-0");
        await until(page, drawerOpen);
        await clickIn(page, "#mo-forget");
        await accessible(page, where + ", inspector");
        await page.press("Escape");
        await open(page, "tasks");
        await clickIn(page, ".row-actions .btn:last-child");
        await accessible(page, where + ", tasks");
        await page.press("Escape");
        await open(page, "timeline");
        await accessible(page, where + ", timeline");
      }
      assert.equal(new Set(seen).size, 3);
    }
    await page.media({colorScheme: "light"});
  }],
  ["reduced motion: nothing moves; forced colors: the focus stays visible", async (page) => {
    const pulse = () => {
      const el = document.createElement("div");
      el.className = "skeleton";
      document.body.appendChild(el);
      const name = getComputedStyle(el).animationName;
      el.remove();
      return name;
    };
    assert.notEqual(await page.view(pulse), "none");             // the check sees the animation when there is one
    await page.media({colorScheme: "light", reducedMotion: "reduce"});
    await until(page, () => matchMedia("(prefers-reduced-motion: reduce)").matches);
    assert.equal(await page.view(pulse), "none");
    await page.media({colorScheme: "light"});
    if (await page.media({colorScheme: "light", forcedColors: "active"}) !== false) {
      await page.view(() => document.getElementById("mo-tab-facts").focus());
      await page.press("ArrowRight");
      assert.ok((await page.view(stop)).outline >= 2);
      await page.press("ArrowLeft");
      await page.media({colorScheme: "light", forcedColors: "none"});
    }
  }],
  ["the page of memory-os-admin ui says when its session is over (axe-core when this pass has it)", async (page) => {
    const opened = await page.axe("host");
    if (opened) assert.deepEqual(opened, []);
    await page.host(() => sessionStorage.clear());
    await page.reload();
    const said = await page.host(() => document.getElementById("host-status").textContent);
    assert.match(said, /No dashboard session in this tab/);
    const alone = await page.axe("host");
    if (alone) assert.deepEqual(alone, []);
  }],
  ["no error, no CSP violation; and a violation would have been seen", async (page) => {
    assert.deepEqual(page.problems, []);
    await page.host(() => document.body.setAttribute("style", "color: red"));
    const limit = Date.now() + WAIT_MS;
    while (!page.problems.length && Date.now() < limit) await nap(25);
    assert.match(page.problems.join("\n"), /Content.Security.Policy|style-src/i);
    page.problems.length = 0;
  }],
];

// `only`: the checks whose name contains it (after the first one, which opens the dashboard). `bypassed`: the CSP is not
// applied in this pass, its own check (the last one) would prove nothing.
export async function run(page, log, only, bypassed) {
  let failed = 0;
  for (const [name, check] of CHECKS.filter(([name], i) => (!only || i === 0 || name.includes(only))
      && !(bypassed && i === CHECKS.length - 1))) {
    try {
      await check(page);
      log("ok    " + name);
    } catch (error) {
      failed += 1;
      log("FAIL  " + name + "\n      " + String(error && error.message).split("\n").slice(0, 30).join("\n      "));
    }
  }
  return failed;
}
