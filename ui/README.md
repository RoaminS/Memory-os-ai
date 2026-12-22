# ui/ - the MCP App pages of memory-os-ai (sources, never shipped)

This folder holds the sources of the two HTML pages of the local dashboard (4.4.0, SEP-1865 "MCP Apps"):

| Target | Built file (versioned, shipped in the wheel) | Served as |
|---|---|---|
| `dashboard` | `v4/src/memory_os_v4/resources/ui/dashboard.html` | resource `ui://memory-os/dashboard.html` (`text/html;profile=mcp-app`), and `GET /app/dashboard.html` of `memory-os-admin ui` |
| `admin_host` | `v4/src/memory_os_v4/resources/ui/admin_host.html` | the page of `memory-os-admin ui` (`GET /`, `GET /s/<nonce>`) |

`ui/` itself is excluded from the wheel and from the sdist (no `MANIFEST.in` rule, outside `packages.find`). The
Python build never runs Node (D6): it ships the two built files, pinned by sha256 in
`memory_os_v4/mcp_app.py` (`UI_FILES`; no `.sha256` file). A page whose bytes differ is never served.

## Rules

- No dependency at all (`package.json` has none, the lock holds the root package only; audit: 0 dependency). No `npm`
  command is needed: Node 26.13.1 (exactly, `engines.node`) runs the build and the tests.
- Sources: printable ASCII and LF only (no CR, tab, BOM, non-ASCII: write `\u00b7` in JS, `&middot;` in HTML), not
  empty, exactly one final line feed. JS files are classic scripts sharing one function scope (no import/export).
- DOM only through `dom.js` (`h()`, closed lists of tags and attributes); text only through text nodes. No
  `innerHTML` or any other HTML sink, no `eval`, no inline handler, no `style` attribute (CSSOM `style.setProperty`
  only), no URL attribute, no external URL (the `SVG_NS` literal is the one exception), no font file.
- The logo of the dashboard's header is the 3D cube of the plugins' `assets/logo.svg`, redrawn for 28 px (three faces of
  nine square facets, no plate, no animation), with presentation attributes only: the CSP refuses a `style` attribute.
- `bridge.js` is the only dashboard file that talks to another window; `host_bridge.js` the only one of the host page.
- The dashboard calls exactly `mcp_app.APP_TOOLS` (D8/D24) and never shows the text of a fact that does not come from
  `memory_list_items` (A15): search and timeline only identify items, their texts are read back by ids. The timeline
  also shows each change's `reason`, which the server gives `[redacted]` when it looks like a credential (at write
  and, for events written by 4.3.x, at read); task texts and the reasons of a task's history are shown as stored.
- The policy is tested on the SHIPPED bytes by `v4/tests/test_ui_build_440.py` (its sole owner, A11).

## Commands

From the repository root (or from `ui/`, with `build.mjs`):

```
node ui/build.mjs            # write the pages whose bytes differ, print their sha256
node ui/build.mjs --check    # write nothing: 0 identical, 1 stale ("stale: <path>"), 2 error
cd ui && node --test "tests/*.test.mjs"
```

After a change of a source: build, copy the two printed sha256 into `mcp_app.UI_FILES` in the same change, then run
`v4/tests/test_ui_build_440.py` (and the server tests that read `UI_FILES`). The job `ui` of `.github/workflows/ci.yml`
plays the three commands at every push (4.5.0).

## Browser checks (4.5.0, `browser/`)

`browser/checks.mjs` is what the two pages must do in a real browser: every control reached by the keyboard in both
directions with a name and a visible focus, the focus never lost and returned after the inspector, single-key shortcuts
that can be turned off, 200% zoom and 320 px without loss, contrast in every theme and state, reduced motion, forced
colors, no CSP violation (and the proof that one would be seen). Two programs play the same checks against a throwaway server
(`browser/host.py`: ephemeral ports, synthetic data; `PYTHON` names an interpreter with the lexical packages and pytest):

```
CHROME=<path of a Chromium> node ui/browser/chrome.mjs     # no package: one engine, no axe-core
cd ui/browser && npm ci && npx playwright install && cd ../.. && node ui/browser/playwright.mjs   # 3 engines, axe-core
```

On your own machine, launch either of them inside a sandbox without any network but the loopback: a browser talks to its maker.
Chrome 159, with a new empty profile and background networking off, still tried `clients2.google.com` (time),
`accounts.google.com`, `www.google.com`, `www.gstatic.com` and `content-autofill.googleapis.com` (signatures of the form fields of the page);
`chrome.mjs` now refuses every name but ours. What Firefox and WebKit try has not been observed.

Playwright and axe-core are development tools of that folder alone, locked with their integrity; nothing of `ui/` enters the
wheel nor the sdist. The job `ui-browser` of the CI plays the second program at every run. A
screen reader is a check made by a person: `v4/docs/CONTROLE_VOICEOVER_450.md`.

## UIB1, the build (normative; mirrored byte for byte in `test_ui_build_440.py`)

1. Node version = `package.json` `engines.node`, else exit 2. Imports: `node:crypto`, `node:fs`, `node:path`,
   `node:url` only; no date, environment, working directory or randomness.
2. `manifest.json`: exactly `{schema: 1, targets: [...]}`; a target is exactly `{name, policy, template, styles,
   scripts}`; `name` matches `^[a-z][a-z0-9_]{0,31}$`, unique; `policy` is `view` or `host`; entries are
   `src/<n>.html|css|js` by role, no duplicate in a target; `src/` holds exactly the referenced files (regular files).
3. Every source as in Rules above.
4. The template holds `<!--@@CSP@@-->`, `<!--@@STYLE@@-->`, `<!--@@SCRIPT@@-->` once each, in this order, and no
   other `<!--@@`; no style sheet contains `</style` or `<!--`; no script contains `<script`, `</script` or `<!--`.
5. `style = "\n" + styles joined`; `script = "\n(function () {\n\"use strict\";\n" + scripts joined + "}());\n"`.
6. CSP = `default-src 'none'; <policy>; script-src 'sha256-<b64>'; style-src 'sha256-<b64>'; base-uri 'none';
   form-action 'none'; require-trusted-types-for 'script'; trusted-types 'none'` with `view` = `connect-src 'none'`
   and `host` = `connect-src 'self'; frame-src 'self'`.
7. Literal replacement (split/join, never `String.prototype.replace`): the CSP `<meta http-equiv>`, `<style>`,
   `<script>`.
8. Output `<name>.html` in `v4/src/memory_os_v4/resources/ui/` (a constant, not an argument); any other entry there is
   an error (nothing is deleted). Write mode: temporary file then rename, only when the bytes differ.

## The bridge subset (hand-written, `mcp_app.BRIDGE_*`, protocol `2026-01-26`)

| Direction | Message | Dashboard (`bridge.js`) | Host page (`host_bridge.js`, `host.js`) |
|---|---|---|---|
| view -> host | `ui/initialize` (10 s) | sends `{protocolVersion, appInfo, appCapabilities}` | answers `{protocolVersion, hostInfo, hostCapabilities, hostContext}`; another version: -32602 |
| view -> host | `ui/notifications/initialized` | sends once | calls `memory_open_dashboard`, then sends tool-input and tool-result |
| view -> host | `tools/call` (45 s), `resources/read` (15 s) | sends | relays to `POST /rpc` |
| view -> host | `ui/notifications/size-changed` | inline mode only | ignored (fullscreen) |
| host -> view | `ui/notifications/tool-input`, `tool-result`, `host-context-changed` | handled | sent |
| either | `ping` | answers `{}` | answers `{}` |
| anything else | requests / notifications | -32601 / ignored | -32601 / ignored |

Checks: a message is taken only from the expected window (`event.source`); the view pins the host origin on the
answer to `ui/initialize` (an opaque origin keeps `*`); ids are integers never reused; at most 16 requests in flight;
a late answer is dropped; a lost answer of a mutation is reported as "outcome unknown" and never retried.
Not implemented on purpose: `ui/open-link`, `ui/message`, `ui/update-model-context`, display-mode requests, teardown,
sampling. To be checked against the primary sources and `@modelcontextprotocol/ext-apps` 1.1.2 at Point B, then
`bridge.js` may be replaced behind the same interface (`createBridge(win)`: `connect`, `callTool`, `readResource`,
`notifySize`, `on`, `last`, `hostContext`, `hasHost`, `close`, `stats`).

## The page of `memory-os-admin ui` and its routes (contract with `ops/admin_ui.py`)

The admin process serves both pages from the packaged, pinned bytes on `127.0.0.1` and keeps the service credential
to itself (D7). The page uses only these routes, same origin, `credentials: "same-origin"`, `cache: "no-store"`,
`redirect: "error"`, JSON bodies (`Content-Type: application/json`):

| Route | Page behaviour |
|---|---|
| `GET /`, `GET /s/<nonce>` (43 chars `[A-Za-z0-9_-]`) | this page (`admin_host.html`) |
| `POST /s/<nonce>` body `{}` | sent once the tab is visible and not prerendered; expects 200 `{ok: true, key, open_arguments}` and the session cookie; stores `key` and `open_arguments` in `sessionStorage` (`memory-os-ui-key`, `memory-os-ui-open`), then `history.replaceState(null, "", "/")`; 404 or 410: "link already used or expired" |
| `POST /rpc` | JSON-RPC 2.0 `{jsonrpc, id, method: "tools/call" or "resources/read", params}` with header `X-MOS-UI-Key: <key>`; expects `{jsonrpc, id, result}` or `{jsonrpc, id, error: {code, message}}`; 401, 403 or 410 end the session in the page |
| `POST /bye` body `{}` | sent only if the dashboard frame navigates away (second `load`) |
| `GET /app/dashboard.html` | the dashboard, framed with `sandbox="allow-scripts"` only (opaque origin), no `allow` attribute |

`GET /` without a key in `sessionStorage` shows "No dashboard session in this tab". The host context sent to the view
is `{theme, displayMode: "fullscreen", availableDisplayModes: ["fullscreen"], platform: "web", locale, timeZone,
toolInfo: {tool: {name: "memory_open_dashboard"}}}`; the view therefore waits for the tool-result pushed by the page
(20 s) instead of calling the bootstrap twice. Headers (CSP with `frame-ancestors`, `X-Frame-Options`, ...) are the
admin's; the meta CSP of each page applies in addition (intersection).

## Manual check-list (with `memory-os-admin ui`, Lot 3/Point B)

Always with throwaway `MEMORY_V4_URL` (ephemeral port, never 8765), `MEMORY_V4_TOKEN_FILE`, `MEMORY_V4_OPS_DIR` and
`HOME`. Widths 380, 460 and 1280 px; themes auto, light, dark; keyboard only (`/`, `1` `2` `3`, arrows, Home/End,
Enter, Esc); a compare-and-set conflict provoked by a concurrent update (banner, nothing overwritten, Reload task);
browser console free of CSP or Trusted Types violations.

## Known limits (4.4.0)

Top bar: one row of 44 px from 720 px wide; narrower, two rows of 44 px + 36 px (brand, tabs and theme on the first;
state, project and search on the second); below 420 px, three rows (4.5.0: the two rows need up to 379 px with a wide font). This is an interpretation of the addendum
("compact 44px top bar"); a one-row narrow variant (search behind an icon, state as a dot) is a Point B decision. Three
task statuses (`open`, `blocked`, `done`; `in_progress` of the addendum is a Point B decision, A14). The
timeline is the change feed of one project, oldest first ("Load more"; a newest-first order is not implemented, A8); "As of"
applies to facts. Copy is by selection (click, then Ctrl/Cmd+C; no clipboard permission, A28). Task texts are shown
as stored (guarded at write time since Lot 2; display masking of tasks is a Point B decision, A15).
