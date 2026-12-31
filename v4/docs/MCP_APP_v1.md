# The local dashboard as an MCP App (4.4.0, SEP-1865)

From 4.4.0 the server serves a local dashboard as an **MCP App** (SEP-1865, "MCP Apps"): one self-contained HTML
resource, `ui://memory-os/dashboard.html` (`mimeType` exactly `text/html;profile=mcp-app`), that a host able to display
apps shows next to the conversation, plus two read tools for the UI (`memory_open_dashboard`, which the model may call to
open it, and the app-only `memory_list_items`). The HTML holds no data: everything it shows comes
from tool calls. Source of the contract: `v4/src/memory_os_v4/mcp_app.py` (the only copy; the server, the relay and
`memory-os-admin ui` import it). Sealed control of the plain catalog: `v4/tests/fixtures/mcp_app/plain_catalog_v1.json`.

## What the server declares and serves

- `initialize` declares, statically, on stdio and HTTP alike: `tools`, `resources` (`subscribe: false`,
  `listChanged: false`) and the extension `extensions["io.modelcontextprotocol/ui"] = {}`. A client that does not know
  the extension ignores it.
- `resources/list`: the dashboard, to a client that announces the UI capability (below); an empty list otherwise.
  `resources/templates/list`: always empty (no URI template, no path from the caller).
- `resources/read`: served to **every** client, for the one URI only; any other URI is refused with `-32002`
  ("Resource not found", the URI is not echoed). The HTML is read from the installed package
  (`memory_os_v4/resources/ui/dashboard.html`, `importlib.resources`) and served only if it is exactly the pinned bytes:
  size at most 256 KiB, sha256 equal to the constant `mcp_app.UI_FILES`, strict UTF-8. Anything else is refused
  (`-32603`, "Dashboard resource unavailable") and logged with a fixed message, never a byte of the file.
- `memory-os-v4 --selfcheck` has a `dashboard_resource` line: `ok`, or `error: missing or altered` when the packaged
  HTML is missing or altered (then `RESULT: FAIL`, exit 1).
- `memory_status` (and `/ready`) carry the additive key `capabilities.mcp_app` = `{extension, resource, mime_type,
  sha256, ui_metadata: "client_capability", http: "delegated"}` (constants, no file read). A 4.3.x server has no such
  key.

## The gate: UI metadata only for a client that asks for it (D24)

A client announces the capability in its `initialize`, in this exact form:

```json
{"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}}}
```

Anything else counts as no announcement, as a block: no `extensions`, a malformed one, `mimeTypes` as a string or
without that MIME type, an announcement under `experimental` only.

| Path | Capability known? | What the client sees |
|---|---|---|
| stdio (one session per process: plugins, tests) | yes | with the announcement: 25 tools, the UI `_meta`, the resource; without it: the 4.3.1 catalog (23 tools, no `_meta`), `resources/list` empty |
| through the relay (every configured client) | yes, in the relay | the relay applies the same functions (`client_supports_ui`, `present_tools`, `present_resources`) for its own downstream client |
| shared HTTP server (stateless) | never: each POST is its own session | the whole catalog and the resource: the gate is **delegated** to its only supported clients, the relay (which filters) and `memory-os-admin ui` (a UI host by construction) |

- The only difference a client without the capability sees, compared with 4.3.1, is one optional property of
  `memory_forget`: `expected_revision` (below).
- **No gate on calls**: `tools/call` and `resources/read` are served to everyone, on every transport. The capability
  and `clientInfo` are declarative, not authenticated: the gate is a presentation (fewer tools and tokens for a client
  that cannot display an app), not a security boundary. What an app may do is bounded by construction (next section).
- A hidden tool called anyway over stdio works; `mcp` then logs a third-party warning ("not listed"), whose message the
  server log withholds.
- The HTTP delegation is an interpretation of D24 to be confirmed at Point B: a direct HTTP client holding the token
  (classified as an anomaly, `direct-http`) sees the UI metadata without having asked for it.

### Through the relay (`memory-os-relay`, D9)

- `tools/list`: `present_tools` of the upstream catalog for the relay's own client (its stdio `initialize`), plus the
  relay's local `memory_request_status`; `resources/list`: the upstream's list for a UI client, empty otherwise
  (nothing is asked upstream).
- `resources/list`, `resources/templates/list` and `resources/read` are relayed as READS: bounded like the other
  control reads (4 s), replayed once after a lost connection, never journaled, never preflighted, never reported as
  "uncertain"; results pass exactly as the server sent them (each content's `uri`, the exact `mimeType`, `_meta`).
  An error answered by the server is final (no replay, no reconnection); a read that got no answer fails with a fixed
  message naming the relay's code (`upstream_unavailable`, `control_timeout`, `token_missing`, `identity_changed`...)
  and saying that reading again later is safe. The non-replay rule of mutations is unchanged.
- The relay declares `resources` (without `subscribe` nor `listChanged`, neither is relayed) and the UI extension
  downstream only if the server declares them; it relays them only then. It never announces the extension upstream
  and never copies another extension nor `experimental`. Subscriptions and prompts are not relayed. The `_meta` of
  tool RESULTS is not relayed in 4.4.0 (no producer).
- The local `memory_request_status` report gains, in `connection`: `resources` (`relayed` or `not_offered_upstream`)
  and `ui_extension` (whether the extension is declared to the client).

| Relay | Server | What a client gets |
|---|---|---|
| 4.4.0 | 4.4.0 | the gate above; the dashboard rendered by a UI host |
| 4.4.0 | 4.3.x or older | the 4.3.1 catalog; no `resources` declared, `resources/*` answered "method not found" by the relay at once (definitive, nothing sent upstream); no dashboard |
| 4.3.x | 4.4.0 | every tool and its UI `_meta` to every client (the 4.3.x relay filters nothing), but `resources/read` is "method not found": no dashboard, the text fallback only. The 4.3.x relay does not know the two app reads (a lost connection during one answers "outcome uncertain", never replayed: read again) nor the `memory_forget` compare-and-set (a `revision_conflict` stays `blocked` in its journal, an "uncertain operation" of the brief, until `memory_request_status` with its `request_id` reads the final receipt). Update the relay with the service, then restart every client (a running relay keeps its code) |

### Through `memory-os-admin ui` (D7)

A UI host by construction, in front of the stateless HTTP service through the relay's own code (`ops/admin_ui.py`;
operations in `OPERATIONS.md`, "Local dashboard"). It serves both pages from the local pinned bytes (never an upstream
`resources/read`), answers the bridge (`admin_host.html` frames the dashboard `sandbox="allow-scripts"`, sets
`hostContext.toolInfo` and pushes `tool-input`/`tool-result`), and relays to the service only `tools/call` of
`mcp_app.APP_TOOLS` (task patch keys within `APP_PATCH_KEYS`, `memory_forget` by `item_id` with `expected_revision`
and the page's `request_id`). It refuses to start unless the service is `memory-os-v4` of its own version offering
every `APP_TOOLS` in its unfiltered catalog. Its changes are journaled by `DurableRelay` under the label `admin-ui`.

## The tools of the app (D8)

`mcp_app.APP_TOOLS` is the exact list the dashboard (its bridge) and `memory-os-admin ui` may call:

- reads: `memory_open_dashboard` (visible to the model and the app, so that any host can open the dashboard),
  `memory_list_items` (app-only: `_meta.ui.visibility: ["app"]`),
  `memory_task_list`, `memory_task_get`, `memory_timeline` (view `changes` for the provenance feed), `memory_search`;
- mutations, both already guarded: `memory_task_update` (compare-and-set on the task's ETag, `request_id`,
  `secret_guard`) and `memory_forget` (soft-delete by compare-and-set, below). `memory-os-admin ui` also restricts the
  keys of a task `patch` to `mcp_app.APP_PATCH_KEYS`.
- Never: free editing of a fact's text (`memory_add_facts`, `memory_chat_save`, blocks, ingest, migration), task
  creation, `memory_status`, `memory_request_status`. No new mutation exists: `MUTATIONS` and the `secret_guard`
  partition are those of the Lot 2.

### `memory_open_dashboard` (bootstrap)

Arguments, all optional: `project`, `view` (`facts`, `tasks` or `timeline`; default `facts`). It never opens the
store nor loads a model (it runs before every policy; through a 4.4.0 relay, the store identity probe that
precedes every relayed request does open the server's store, see `OPERATIONS.md`, "Relay reconnection, identity and
timing"), and returns:

```json
{"ok": true, "schema": "memory_os.dashboard/1", "dashboard": "ui://memory-os/dashboard.html",
 "project": "<label>", "view": "facts", "store": {"backend": "sqlite_s1", "work_state": true},
 "actions": ["fact.forget", "task.transition"], "text": "<readable English fallback>"}
```

`project` is echoed as given (default `MEMORY_V4_PROJECT`; `*` on a shared server: Tasks and Timeline then ask for a
concrete project). `actions`: `fact.forget` always, `task.transition` with the SQLite work state only. The tool result
carries `text` as its text content (for a client that cannot display the app) and the whole object as
`structuredContent`. `_meta`: `ui.resourceUri` = the dashboard (no `visibility`: model and app), and the Antigravity
entrypoints `{"type": "aux_pane"}` and `{"type": "global"}` (no flat `ui/resourceUri` key).

### `memory_list_items` (the dashboard's listing)

Lists the stored statements (`fact`, `summary`, `procedure`, `belief`; never episodes nor documents) of a project
without a query, newest `event_time` first (then id), by pages of `limit` (1-100, default 50) with an opaque
`next_cursor`. Optional filters, combined: `kinds`, `tags` (at least one, case-insensitive; the Decisions view is
`tags: ["decision"]`), `ids` (at most 100: read back the texts of items that `memory_search` or the timeline only
identify), `at_time` (only items valid at that instant, the rule of `memory_search`; without it every item not deleted,
superseded ones included with their `valid_until` and `invalidated_by`).

Each item is a fixed list of fields: `id`, `kind`, `text`, `project`, `tags`, `keywords`, `entities`, `identity`,
`replaces`, `invalidated_by`, `source`, `origin` (declared client, never authenticated), `event_time`, `valid_from`,
`valid_until`, `created_at` (ISO 8601 with offset), `confidence`, `revision` (the compare-and-set value of
`memory_forget`), and `code_anchors` (4.4.0, Lot 4) only when the item has anchors to show: `[{path, symbol?, line?,
commit?}]`, at most 8, in the stored order, read from the item itself (JSONL and SQLite alike) by
`code_anchors.render`, which validates each stored anchor again, then masks it (an invalid one is left out).

- **Masking for display**: what `secret_guard` would refuse at write time is masked (`[secret:<rule id>]`) in every
  free-text field of an item (`text`, `tags`, `keywords`, `entities`, `identity`, `source`, `origin`, `code_anchors`);
  identifiers are left as they are. The dashboard never shows the text of a fact that does not come from this tool.
  Stored data are never rewritten.
- The Timeline shows each change's `reason` (`memory_timeline`, view `changes`): the server writes `[redacted]` for a
  reason that looks like a credential and, from 4.4.0, applies the same rule (`compensation.secret_like`: the b4
  heuristic or the write guard's catalog) again when reading, for events written by 4.3.x (whose writer knew the b4
  heuristic only). Task texts (and the reasons of a task's history) are shown as stored (limits).
- A pure read: no receipt, no transaction, no access count; available in a read-only window and, on a cold server,
  without loading a model. It walks the store in memory (fine for a local store; no indexed query is implemented).

### Soft-delete by compare-and-set: `memory_forget` with `expected_revision`

`expected_revision` (64 lowercase hex) requires `item_id` and `request_id` and refuses `query`. Inside the usual
request (lock, transaction, durable receipt): a current revision that differs forgets nothing and answers
`{"ok": false, "code": "revision_conflict", "outcome": "not_started", "forgotten": [], "current_revision": "<hex>"}`;
the receipt is completed (a retry with the same `request_id` replays the conflict) and nothing reaches the change
journal. Without the field the tool behaves exactly as in 4.3.1, and its request fingerprint is unchanged (a receipt
written before the upgrade replays). The dashboard and `memory-os-admin ui` always send it. Through the relay
(`DurableRelay`, the stdio relay and `memory-os-admin ui` alike), a refusal of `memory_forget` is resolved by reading
its receipt (`memory_request_status`, never a replay), as the task and block compare-and-set refusals already were: a
`revision_conflict` is journaled `completed` with its final answer, not left `blocked` (unresolved).

## Packaging

The HTML is built outside the Python build (D6, `ui/`, Node, never run by the Python build) and committed as
`v4/src/memory_os_v4/resources/ui/dashboard.html` and `admin_host.html` (the page of `memory-os-admin ui`). Their
sha256 are constants of `mcp_app.py` (no `.sha256` file in the package). `pyproject.toml` package-data:
`resources/ui/*.html`; `MANIFEST.in`: `recursive-include v4/src/memory_os_v4/resources/ui *.html`.

## Limits of 4.4.0

- The bridge names (`ui/initialize` and the notifications) and `protocolVersion` (`mcp_app.APPS_PROTOCOL_VERSION`)
  are a hand-written subset, to be checked against `@modelcontextprotocol/ext-apps` 1.1.2 and the specification at
  Point B.
- Whether real hosts announce the capability is to be verified at Point B (the strict gate hides the dashboard from a
  host that does not announce it).
- `memory_open_dashboard` is visible to the model and the app (no `visibility`): a SEP-1865 host opens the dashboard
  when the model calls it, Antigravity also from its `aux_pane`/`global` entrypoints. It stays hidden, like
  `memory_list_items`, from a client that does not announce the UI capability (the gate above).
- In a read-only window (`MEMORY_V4_WRITE_MODE=read_only`) the bootstrap still lists `fact.forget` (and
  `task.transition`), as A6 defines `actions`: the dashboard offers the change and the server refuses it
  (`maintenance_window`, `not_started`, nothing written; the page says the server is read-only). An additive
  `writes: false` in the bootstrap, hiding these actions, is a Point B decision.
- Top bar: one row of 44 px from 720 px wide; narrower (an `aux_pane` of 380-460 px), two rows of 44 px + 36 px. An
  interpretation of the addendum's compact 44px bar; a one-row narrow variant is a Point B decision.
- Timeline: the `changes` feed in increasing order ("Load more"), `at_time` on facts; a newest-first feed is not implemented.
- Task statuses: `open`, `blocked`, `done` (no `in_progress`). Task texts are not masked for display (they are guarded
  at write time since the Lot 2).
