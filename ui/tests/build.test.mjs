// build.mjs (UIB1): deterministic, byte-for-byte check, fail-closed refusals (on throwaway copies only).
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { buildAll } from "../build.mjs";

const UI = fileURLToPath(new URL("..", import.meta.url));
const REPO = join(UI, "..");
const OUT = join(REPO, "v4", "src", "memory_os_v4", "resources", "ui");

function run(args, cwd, script = join(UI, "build.mjs")) {
  const result = spawnSync(process.execPath, [script, ...args], { cwd, encoding: "utf8", env: {} });
  return { code: result.status, out: result.stdout, err: result.stderr };
}

// A throwaway tree <tmp>/ui + <tmp>/v4/src/memory_os_v4/resources/ui (a copy of the built files).
function copyTree() {
  const root = mkdtempSync(join(tmpdir(), "mos-ui-build-"));
  cpSync(UI, join(root, "ui"), { recursive: true, filter: (src) => !src.includes("node_modules") });
  cpSync(OUT, join(root, "v4", "src", "memory_os_v4", "resources", "ui"), { recursive: true });
  return root;
}

function inCopy(mutate) {
  const root = copyTree();
  try {
    mutate(root);
    return run(["--check"], root, join(root, "ui", "build.mjs"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

test("--check is 0 from the repository root and from ui/, and writes nothing", () => {
  const before = readdirSync(OUT).map((name) => [name, readFileSync(join(OUT, name), "latin1")]);
  for (const cwd of [REPO, UI]) {
    const result = run(["--check"], cwd);
    assert.equal(result.code, 0, result.err);
    assert.match(result.out, /dashboard\.html [0-9a-f]{64} up to date/);
    assert.match(result.out, /admin_host\.html [0-9a-f]{64} up to date/);
    assert.ok(!result.out.includes(REPO) && !result.err.includes(REPO), "no absolute path in messages");
  }
  assert.deepEqual(readdirSync(OUT).map((name) => [name, readFileSync(join(OUT, name), "latin1")]), before);
});

test("two assemblies are identical, each page has one inline script that compiles and one style", () => {
  const first = buildAll();
  const second = buildAll();
  assert.deepEqual(first, second);
  assert.deepEqual(first.map((f) => f.name), ["dashboard.html", "admin_host.html"]);
  for (const file of first) {
    assert.equal(file.html.split("<script").length - 1, 1);
    assert.equal(file.html.split("<style").length - 1, 1);
    const script = /<script>([\s\S]*)<\/script>/.exec(file.html)[1];
    assert.doesNotThrow(() => new vm.Script(script, { filename: file.name }));
    assert.equal(readFileSync(join(OUT, file.name), "latin1"), file.html);
  }
});

const REFUSALS = {
  "CR in a source": (r) => writeFileSync(join(r, "ui/src/api.js"), readFileSync(join(r, "ui/src/api.js"), "latin1").replace("\n", "\r\n")),
  "tab in a source": (r) => writeFileSync(join(r, "ui/src/tokens.css"), "\t" + readFileSync(join(r, "ui/src/tokens.css"), "latin1")),
  "non-ASCII in a source": (r) => writeFileSync(join(r, "ui/src/format.js"), "// caf\u00e9\n" + readFileSync(join(r, "ui/src/format.js"), "utf8")),
  "BOM": (r) => writeFileSync(join(r, "ui/src/dom.js"), "\ufeff" + readFileSync(join(r, "ui/src/dom.js"), "utf8")),
  "no final line feed": (r) => writeFileSync(join(r, "ui/src/state.js"), readFileSync(join(r, "ui/src/state.js"), "latin1").trimEnd()),
  "two final line feeds": (r) => writeFileSync(join(r, "ui/src/state.js"), readFileSync(join(r, "ui/src/state.js"), "latin1") + "\n"),
  "marker missing": (r) => writeFileSync(join(r, "ui/src/dashboard.html"), readFileSync(join(r, "ui/src/dashboard.html"), "latin1").replace("<!--@@STYLE@@-->", "")),
  "marker twice": (r) => writeFileSync(join(r, "ui/src/admin_host.html"), readFileSync(join(r, "ui/src/admin_host.html"), "latin1").replace("<!--@@CSP@@-->", "<!--@@CSP@@--><!--@@CSP@@-->")),
  "unknown marker": (r) => writeFileSync(join(r, "ui/src/dashboard.html"), readFileSync(join(r, "ui/src/dashboard.html"), "latin1").replace("<body>", "<body><!--@@X@@-->")),
  "</script in a script": (r) => writeFileSync(join(r, "ui/src/app.js"), "var x = \"</scr\" + \"</script>\";\n" + readFileSync(join(r, "ui/src/app.js"), "latin1")),
  "<!-- in a style sheet": (r) => writeFileSync(join(r, "ui/src/base.css"), "<!-- -->\n" + readFileSync(join(r, "ui/src/base.css"), "latin1")),
  "unlisted file in src": (r) => writeFileSync(join(r, "ui/src/extra.js"), "var extra = 1;\n"),
  "duplicate manifest entry": (r) => editManifest(r, (m) => { m.targets[0].scripts.push("src/app.js"); }),
  "invalid target name": (r) => editManifest(r, (m) => { m.targets[1].name = "Admin-Host"; }),
  "unknown policy": (r) => editManifest(r, (m) => { m.targets[0].policy = "open"; }),
  "unknown manifest key": (r) => editManifest(r, (m) => { m.targets[0].csp = "x"; }),
  "unexpected file in the output folder": (r) => writeFileSync(join(r, "v4/src/memory_os_v4/resources/ui/dashboard.html.sha256"), "x\n"),
  "another Node version": (r) => {
    const pkg = JSON.parse(readFileSync(join(r, "ui/package.json"), "utf8"));
    pkg.engines.node = "0.0.0";
    writeFileSync(join(r, "ui/package.json"), JSON.stringify(pkg, null, 2) + "\n");
  },
};

function editManifest(root, change) {
  const path = join(root, "ui/manifest.json");
  const manifest = JSON.parse(readFileSync(path, "utf8"));
  change(manifest);
  writeFileSync(path, JSON.stringify(manifest, null, 2) + "\n");
}

for (const [name, mutate] of Object.entries(REFUSALS)) {
  test("refused with exit 2: " + name, () => {
    const result = inCopy(mutate);
    assert.equal(result.code, 2, result.out + result.err);
    assert.match(result.err, /^ui build: /);
  });
}

test("arguments other than --check are refused", () => {
  assert.equal(run(["--write"], UI).code, 2);
  assert.equal(run(["--check", "--check"], UI).code, 2);
});

test("a stale output gives exit 1 without writing; the write mode repairs it", () => {
  const root = copyTree();
  try {
    const path = join(root, "v4/src/memory_os_v4/resources/ui/admin_host.html");
    writeFileSync(path, "stale\n");
    const check = run(["--check"], root, join(root, "ui", "build.mjs"));
    assert.equal(check.code, 1);
    assert.match(check.err, /^stale: v4\/src\/memory_os_v4\/resources\/ui\/admin_host\.html$/m);
    assert.equal(readFileSync(path, "latin1"), "stale\n");
    assert.equal(run([], root, join(root, "ui", "build.mjs")).code, 0);
    assert.equal(readFileSync(path, "latin1"), readFileSync(join(OUT, "admin_host.html"), "latin1"));
    assert.equal(run(["--check"], root, join(root, "ui", "build.mjs")).code, 0);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("--check through a symbolic link finds a stale page even when Node preserves the link (exit 1, never 0)", () => {
  // Correction of the Lot 3 review: with --preserve-symlinks-main (or in NODE_OPTIONS) import.meta.url keeps the link;
  // the entry point must still be recognised, else --check would do nothing and exit 0.
  const root = copyTree();
  const link = root + "-link";
  try {
    symlinkSync(root, link, "dir");
    const path = join(root, "v4/src/memory_os_v4/resources/ui/admin_host.html");
    writeFileSync(path, readFileSync(path, "latin1") + "x", "latin1");
    const script = join(link, "ui", "build.mjs");
    for (const [args, env] of [[[script, "--check"], {}], [["--preserve-symlinks-main", script, "--check"], {}],
      [[script, "--check"], { NODE_OPTIONS: "--preserve-symlinks-main" }]]) {
      const result = spawnSync(process.execPath, args, { cwd: link, encoding: "utf8", env });
      assert.equal(result.status, 1, JSON.stringify([args.slice(0, -2), env]) + result.stdout + result.stderr);
      assert.match(result.stderr, /^stale: v4\/src\/memory_os_v4\/resources\/ui\/admin_host\.html$/m);
    }
  } finally {
    rmSync(link, { force: true });
    rmSync(root, { recursive: true, force: true });
  }
});

test("one source byte changes the CSP hash of its block", () => {
  const root = copyTree();
  try {
    const path = join(root, "ui/src/bridge.js");
    writeFileSync(path, readFileSync(path, "latin1").replace("1.0.0", "1.0.1"));
    const changed = buildAll(join(root, "ui")).find((f) => f.name === "dashboard.html").html;
    const genuine = buildAll().find((f) => f.name === "dashboard.html").html;
    const csp = (html) => /script-src ('sha256-[^']+')/.exec(html)[1];
    const style = (html) => /style-src ('sha256-[^']+')/.exec(html)[1];
    assert.notEqual(csp(changed), csp(genuine));
    assert.equal(style(changed), style(genuine));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
