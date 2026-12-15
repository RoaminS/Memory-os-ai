// UIB1: the dependency-free, deterministic build of the MCP App pages of memory-os-ai (4.4.0, Lot 3; D6, A9-A11,
// A21, A26). Each target of manifest.json becomes ONE self-contained HTML file, a pure function of the sources:
// no date, no path, no environment, no randomness, no package version. Python never runs Node: the built files are
// versioned in v4/src/memory_os_v4/resources/ui/ and pinned by sha256 in memory_os_v4/mcp_app.py (UI_FILES).
//
//   node build.mjs           write <target>.html when its bytes differ (temporary file, then rename)
//   node build.mjs --check   write nothing; exit 0 when every file is identical, 1 when one is stale
//
// Exit 2 on any error (arguments, Node version, manifest, sources, output folder); messages go to stderr with paths
// relative to the repository root only. The algorithm is mirrored, byte for byte, by v4/tests/test_ui_build_440.py.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, realpathSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const UI_ROOT = dirname(fileURLToPath(import.meta.url));
export const OUT_REL = "v4/src/memory_os_v4/resources/ui";
export const MARKERS = ["<!--@@CSP@@-->", "<!--@@STYLE@@-->", "<!--@@SCRIPT@@-->"];
// The only directives a target may add to the fixed policy: the dashboard (a view) connects nowhere; the admin host
// page talks to its own origin and frames its own origin.
export const POLICIES = {
  view: "connect-src 'none'",
  host: "connect-src 'self'; frame-src 'self'",
};
const TARGET_KEYS = ["name", "policy", "scripts", "styles", "template"];
const NAME = /^[a-z][a-z0-9_]{0,31}$/;
const SOURCE = { template: /^src\/[a-z0-9_]+\.html$/, styles: /^src\/[a-z0-9_]+\.css$/, scripts: /^src\/[a-z0-9_]+\.js$/ };

export class BuildError extends Error {}

function fail(message) {
  throw new BuildError(message);
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function sameKeys(value, keys) {
  const found = Object.keys(value).sort();
  return found.length === keys.length && found.every((key, index) => key === keys[index]);
}

// A source: printable ASCII and LF only (no CR, tab, BOM or non-ASCII), not empty, ending with exactly one LF.
export function readSource(root, rel) {
  const data = readFileSync(join(root, rel));
  if (data.length === 0) fail("empty source: ui/" + rel);
  for (const byte of data) {
    if (byte !== 0x0a && (byte < 0x20 || byte > 0x7e)) fail("non-ASCII or control byte in ui/" + rel);
  }
  if (data[data.length - 1] !== 0x0a || (data.length > 1 && data[data.length - 2] === 0x0a)) {
    fail("ui/" + rel + " must end with exactly one line feed");
  }
  return data.toString("latin1");
}

export function loadManifest(root) {
  let manifest;
  try {
    manifest = JSON.parse(readSource(root, "manifest.json"));
  } catch (error) {
    if (error instanceof BuildError) throw error;
    fail("ui/manifest.json is not valid JSON");
  }
  if (!isObject(manifest) || !sameKeys(manifest, ["schema", "targets"]) || manifest.schema !== 1
      || !Array.isArray(manifest.targets) || manifest.targets.length === 0) {
    fail("ui/manifest.json: exactly the keys schema (1) and targets (non-empty)");
  }
  const names = new Set();
  const used = new Set();
  for (const target of manifest.targets) {
    if (!isObject(target) || !sameKeys(target, TARGET_KEYS)) fail("ui/manifest.json: a target has exactly " + TARGET_KEYS.join(", "));
    if (typeof target.name !== "string" || !NAME.test(target.name) || names.has(target.name)) fail("ui/manifest.json: invalid or duplicate target name");
    names.add(target.name);
    if (typeof target.policy !== "string" || !Object.hasOwn(POLICIES, target.policy)) fail("ui/manifest.json: unknown policy of " + target.name);
    if (!Array.isArray(target.styles) || !Array.isArray(target.scripts) || !target.styles.length || !target.scripts.length) {
      fail("ui/manifest.json: " + target.name + " needs styles and scripts");
    }
    const files = [["template", target.template], ...target.styles.map((f) => ["styles", f]), ...target.scripts.map((f) => ["scripts", f])];
    const own = new Set();
    for (const [role, file] of files) {
      if (typeof file !== "string" || !SOURCE[role].test(file)) fail("ui/manifest.json: invalid " + role + " entry of " + target.name);
      if (own.has(file)) fail("ui/manifest.json: duplicate entry in " + target.name);
      own.add(file);
      used.add(file);
    }
  }
  const present = new Set();
  for (const entry of readdirSync(join(root, "src"), { withFileTypes: true })) {
    if (!entry.isFile()) fail("not a regular file: ui/src/" + entry.name);
    present.add("src/" + entry.name);
  }
  if (present.size !== used.size || [...used].some((file) => !present.has(file))) {
    fail("ui/src must hold exactly the files of ui/manifest.json");
  }
  return manifest;
}

export function cspHash(text) {
  return "'sha256-" + createHash("sha256").update(text, "latin1").digest("base64") + "'";
}

export function assemble(root, target) {
  const template = readSource(root, target.template);
  let last = -1;
  for (const marker of MARKERS) {
    const at = template.indexOf(marker);
    if (at < 0 || at < last || template.indexOf(marker, at + 1) >= 0) fail("ui/" + target.template + ": each marker exactly once, in order");
    last = at;
  }
  if (template.split("<!--@@").length - 1 !== MARKERS.length) fail("ui/" + target.template + ": unknown marker");
  const styles = target.styles.map((rel) => {
    const css = readSource(root, rel);
    if (/<\/style|<!--/i.test(css)) fail("ui/" + rel + ": </style or <!-- in a style sheet");
    return css;
  });
  const scripts = target.scripts.map((rel) => {
    const js = readSource(root, rel);
    if (/<\/script|<script|<!--/i.test(js)) fail("ui/" + rel + ": <script, </script or <!-- in a script");
    return js;
  });
  const style = "\n" + styles.join("");
  const script = "\n(function () {\n\"use strict\";\n" + scripts.join("") + "}());\n";
  const csp = "default-src 'none'; " + POLICIES[target.policy] + "; script-src " + cspHash(script) + "; style-src "
    + cspHash(style) + "; base-uri 'none'; form-action 'none'; require-trusted-types-for 'script'; trusted-types 'none'";
  // Literal replacement (split/join): String.prototype.replace would interpret $& and $' in the inserted text.
  return template.split(MARKERS[0]).join("<meta http-equiv=\"Content-Security-Policy\" content=\"" + csp + "\">")
    .split(MARKERS[1]).join("<style>" + style + "</style>")
    .split(MARKERS[2]).join("<script>" + script + "</script>");
}

export function buildAll(root = UI_ROOT) {
  const manifest = loadManifest(root);
  return manifest.targets.map((target) => ({ name: target.name + ".html", html: assemble(root, target) }));
}

export function main(argv, root = UI_ROOT, out = process.stdout, err = process.stderr) {
  try {
    if (argv.length > 1 || (argv.length === 1 && argv[0] !== "--check")) fail("usage: node build.mjs [--check]");
    const check = argv.length === 1;
    let pkg;
    try {
      pkg = JSON.parse(readSource(root, "package.json"));
    } catch (error) {
      if (error instanceof BuildError) throw error;
      fail("ui/package.json is not valid JSON");
    }
    const wanted = isObject(pkg) && isObject(pkg.engines) ? pkg.engines.node : undefined;
    if (typeof wanted !== "string" || process.versions.node !== wanted) fail("Node " + wanted + " required (engines.node), not " + process.versions.node);
    const built = buildAll(root);
    const folder = join(root, "..", OUT_REL);
    const expected = new Set(built.map((file) => file.name));
    for (const entry of readdirSync(folder, { withFileTypes: true })) {
      if (!expected.has(entry.name) || !entry.isFile()) fail("unexpected entry in " + OUT_REL + ": " + entry.name);
    }
    let stale = 0;
    for (const file of built) {
      const rel = OUT_REL + "/" + file.name;
      const path = join(folder, file.name);
      const digest = createHash("sha256").update(file.html, "latin1").digest("hex");
      const current = existsSync(path) ? readFileSync(path).toString("latin1") : null;
      if (current === file.html) {
        out.write(rel + " " + digest + " up to date\n");
      } else if (check) {
        err.write("stale: " + rel + "\n");
        stale += 1;
      } else {
        writeFileSync(path + ".tmp-ui", file.html, "latin1");
        renameSync(path + ".tmp-ui", path);
        out.write(rel + " " + digest + " written\n");
      }
    }
    return stale ? 1 : 0;
  } catch (error) {
    err.write("ui build: " + (error instanceof BuildError ? error.message : "error " + (error && error.code ? error.code : "unexpected")) + "\n");
    return 2;
  }
}

// Run when executed (not when imported by the tests). The entry point may be reached through symbolic links (macOS
// /var -> /private/var), and Node keeps them in import.meta.url with --preserve-symlinks-main (also via NODE_OPTIONS):
// compare the real paths of BOTH sides, or a --check under such a path would silently do nothing and exit 0.
function isEntryPoint() {
  try {
    return typeof process.argv[1] === "string"
      && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
  } catch (error) {
    return false;
  }
}

if (isEntryPoint()) {
  process.exitCode = main(process.argv.slice(2));
}
