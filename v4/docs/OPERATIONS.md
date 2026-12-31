# Operating a local memory-os-v4 ALPHA

Scope: one user, one machine, several AI clients (Claude Code, Claude Desktop, Codex…) sharing **one** server.
4.0.1 is an **intermediate ALPHA operations candidate**: one writer, authenticated loopback HTTP, encrypted
backups with read-back verification and restore drills, a daily health report and runbooks. Industrial
transaction and durability guarantees (no acknowledged write lost under process/system failures) await the
transactional SQLite store, stages S2–S5 of ADR-001: the JSONL store and request receipts are not atomic across
files.
Install the ops extra: `pip install 'memory-os-ai[ops]'` (adds `cryptography` for encrypted backups).

## 1. Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `MEMORY_V4_DIR` | `~/.memory-os-v4` | Store (the server is its only writer) |
| `MEMORY_V4_URL` | `http://127.0.0.1:8765/mcp/` | Server URL used by the relay, hooks and tools |
| `MEMORY_V4_TOKEN_FILE` | `~/.config/memory-os/http.token` | Bearer token file, regular, owner-only, mode 0600; never printed |
| `MEMORY_V4_BACKUP_DIR` | `~/memory-os-backups` | Encrypted archives (`*.mosb`) |
| `MEMORY_V4_BACKUP_KEY` | `~/.config/memory-os/backup.key` | 32-byte AES-256-GCM key, mode 0600 — created by `memory-os-admin backup-key create` (or by `quickstart --apply` on a new SQLite install); **keep a copy off the machine** |
| `MEMORY_V4_OPS_DIR` | `~/.local/state/memory-os` | Logs, reports, hook state |
| `MEMORY_V4_LOG_LEVEL` | `WARNING` | Server log level (a `logging` level name); other libraries log at `WARNING` and above only, their message withheld (4.4.0) |
| `MEMORY_V4_LOG_FILE` | `$OPS/logs/server.log` (HTTP server with `MEMORY_V4_OPS_DIR` set) | 4.4.0: the shared HTTP server's own log, rotated by size; `-` keeps it on standard error; an explicit value must be absolute. Without `MEMORY_V4_OPS_DIR` (a manual `--transport http`), standard error (code `no_ops_dir`). stdio servers always log to standard error |
| `MEMORY_V4_LOG_MAX_BYTES` | `10485760` (10 MiB) | 4.4.0: size that triggers a rotation, 65536 to 1073741824 |
| `MEMORY_V4_LOG_BACKUPS` | `5` | 4.4.0: archives kept (`server.log.1` … `.N`), 1 to 20 |
| `MEMORY_V4_LOG_FORMAT` | `text` | 4.5.0: `json` writes one JSON object per line, under the same rules |
| `MEMORY_V4_METRICS` | `0` | 4.5.0: `1` adds `GET /metrics` (Prometheus), with the token; otherwise the route does not exist (404) |
| `MEMORY_V4_OTLP_ENDPOINT` | unset | 4.5.0: `http://127.0.0.1:<port>` of an OpenTelemetry collector of THIS machine (OTLP/HTTP, JSON); any other address refuses the start |
| `MEMORY_V4_SERVICE_LABEL` | unset | launchd label; required for consistent (server-stopped) backups |
| `MEMORY_V4_SUPERSEDE_COS` | `0.80` | Set to `1.01` to confine automatic fact supersession (INC-001) |
| `MEMORY_V4_DEDUP_COS` | `0.92` | Set to `1.01` to confine similarity deduplication on 4.0.0 servers (INC-002) |
| `MEMORY_NUDGE_THRESHOLD` | `20` | Tool calls without a save before the Stop hook asks for one |

### Model cache

Semantic profile only. The catalogue model (Granite, pinned revision) lives in a cache owned by Memory OS ai, on every
system: `~/.local/share/memory-os/models/hf-cache`. It is never the Hugging Face cache of your other projects, which
any of them, or a cleaner of `~/.cache`, may empty or move to another revision.

| Priority | Where the model goes | Notes |
|---|---|---|
| 1 | `memory-os-admin provision --cache-dir <folder>` | absolute, no `..`; on Windows on a local drive |
| 2 | `MEMORY_V4_MODEL_CACHE` | same rules; refused when set but empty; written into the service definition |
| 3 | the owned cache | not moved by `HF_HUB_CACHE`, `HF_HOME`, `XDG_DATA_HOME` or `LOCALAPPDATA` |

**`HF_HUB_CACHE` is only read**, wherever it points: nothing tells a dedicated folder from a shared one. It is a source
of a verified copy, and what the services of 4.1 to 4.4.1 load from until they have their own copy.

- `quickstart` and `setup` always write the absolute folder into the service (`HF_HUB_CACHE`, also read by older
  releases).
- An installed service keeps its definition. If `MEMORY_V4_MODEL_CACHE` names a folder that this definition does not
  declare, `quickstart` refuses (`model_cache_conflict`) instead of filling a folder that the service would not use.
- **Local copy.** When the model is missing, it is looked for in the Hugging Face caches (`HF_HUB_CACHE`, `$HF_HOME/hub`,
  `~/.cache/huggingface/hub`), read-only. A copy is used only if its `refs/main` is the pinned revision, no link leaves
  the model folder, and the size and SHA-256 of all 10 files match. Files are copied, never linked, and checked again
  while copied; no network, no `--download-approved`. Anything else is ignored and left as is.
- **Older installations.** `quickstart`, `provision`, or simply the next start of the server makes that copy (about
  220 MB); the service definition is not changed. If the copy is not possible (disk full, for example), the server starts
  from the old cache as before, with the same checks and a warning.
- **Which one is loaded:** a chosen cache (1, 2) is the only one ever used. Else the owned cache; while it is not in
  place (no `refs/main`), the old one; and when it is damaged, the one that the service itself declares, if that one is
  intact. Otherwise the start is refused.
- **`doctor`, area `model-cache`:** PASS on a verified owned or chosen cache; WARN when the model is loaded from a cache
  that other projects may empty, or when the chosen one is shared; FAIL when the next start would not find the model. The
  printed commands never write into a shared cache.
- Other models chosen by the operator (`MEMORY_V4_RERANK_MODEL`…) stay in the Hugging Face cache.
- `uninstall` keeps the model: remove `~/.local/share/memory-os/models` by hand if you no longer want it (about 210 MB).

### Experimental: the ONNX encoder (4.5.0)
`memory-os-ai[onnx]` computes the vectors of the semantic profile with onnxruntime on the CPU, without PyTorch. It is
**experimental**: measured on one Mac only, no qualified package lock, vectors that differ from those of PyTorch. It is
chosen only by its exact name in `MEMORY_V4_EMBED_MODEL`, never installed by `quickstart` nor started by `serve`, and
its files (`provision --resources granite-onnx`) sit in their own folder of the model cache. onnxruntime sends telemetry
by default: the product sets `ORT_DISABLE_TELEMETRY=1` before it loads and accepts onnxruntime 1.32.0 only; this was
checked on macOS, not on Linux nor Windows. A store written with one encoder and opened with the other has its vectors
computed again, never mixed. **Every start encodes the whole store again** (extrapolated from one Mac, not measured:
about 50 s for 1,000 memories, 8 min for 10,000); `doctor` says it too (`encoder-runtime`). Everything else:
`ONNX_ENCODER_v1.md`.

### Windows: start at logon (4.5.0, experimental, not qualified)
`memory-os-admin logon-task` creates, on request only, a scheduled task that starts the service at the logon of your account,
with your own token, least privilege and no administrator right; the qualified mode on Windows stays the foreground `memory-os-admin serve`. Its
16 native tests passed on a Windows machine of GitHub only; no real logon was tried. `backup` never falls back to launchd on Windows (`service_manager_unavailable`).
Preview, creation, state, stop and removal: [`docs/WINDOWS_LOGON_TASK.md`](../../docs/WINDOWS_LOGON_TASK.md).

## 2. Installation (macOS)
```bash
pip install 'memory-os-ai[ops]'
memory-os-admin setup --write-launchd ~/memory-os-launchd   # creates the 0600 token if missing (never displayed)
cp ~/memory-os-launchd/*.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.memory-os-v4.plist
memory-os-admin doctor                                       # read-only check of everything, exit 1 on failure
```
`doctor` checks the token and backup key files, the server (`/health` 200 with the token, 401 without), `/ready`
and the build identity, the launchd job, the strict structure of the store, the last verified backup, and every
known AI client configuration (Claude Code, Claude Desktop, Codex, VS Code / GitHub Copilot, Cursor, Antigravity,
Gemini CLI, Grok CLI, Windsurf): `relay` is OK; `direct-http` will get 401 from a secured server; `legacy-v3` is a
separate old memory. `--json` gives machine-readable output.
Clients configured by hand from a fragment (below: Hermes Agent, Goose, OpenCode, Cline, the hosts of 4.5.0, any stdio client) are neither
checked by `doctor` nor removed by `uninstall` (which names them as `fragment-clients`, to remove by hand).

`setup` prints the client configuration. All clients go through the relay (stdio,
`<python> -m memory_os_v4.ops.relay`; the `memory-os-relay` console script runs the same code), which reads the token
file itself, so no secret is ever written into a client configuration:
- **Claude Code** `~/.mcp.json` and **Claude Desktop** `claude_desktop_config.json` →
  `{"mcpServers": {"memory-os-ai": {"command": "<python>", "args": ["-m", "memory_os_v4.ops.relay"]}}}`.
  Claude Desktop rewrites its config from memory: edit it **with the app closed**.
- **VS Code / GitHub Copilot, Cursor, Antigravity, Gemini CLI, Windsurf, Grok** → snippets printed by `setup`
  (each points to the same relay).
- **Codex** → `codex mcp add memory-os-ai -- <python> -m memory_os_v4.ops.relay`; optionally
  `default_tools_approval_mode = "approve"` under `[mcp_servers.memory-os-ai]` to skip per-call approval.
- **Hermes Agent, Goose, OpenCode, Cline, any stdio client** (4.4.0), **LibreChat, AnythingLLM, LM Studio, Jan, Cherry
  Studio, llama.cpp** (4.5.0) → fragment only, pasted by hand:
  `memory-os-admin snippet hermes|goose|opencode|cline|librechat|anythingllm|lm-studio|jan|cherry-studio|llama-cpp|stdio`
  (also section `1b` of `setup`); nothing is read or
  written and the token stays in its file. **Antigravity on Windows**: fragment printed by `setup` (no documented
  Windows path). Where each client reads it: `docs/CLIENTS.md`.
- **Claude Code hooks, optional** (printed by `setup`; merge them by hand into `~/.claude/settings.json`, no installer
  writes them): `SessionStart` → `memory-os-admin hook session-start` injects the compact project brief (framed as
  data, never instructions); `Stop` → `memory-os-admin hook stop-nudge` asks for a save with atomic facts after
  `MEMORY_NUDGE_THRESHOLD` tool calls without one.
- Shared agent rules (opt-in): `memory-os-admin snippet agents-md` prints a versioned block (`agents-md v1`) to paste
  into a project's `AGENTS.md`, or `CLAUDE.md` / `GEMINI.md`; it writes no file, reads no setting and wires nothing.
  POSIX: `memory-os-admin snippet agents-md >> AGENTS.md` (run it once; to update, replace the whole block between its
  markers). Windows PowerShell 5.1: `>`/`>>` write UTF-16; paste the block, or pipe it to
  `Add-Content -Encoding ascii -Path AGENTS.md`. The repository's own `AGENTS.md` carries the same block.

The relay never replays a tool call after a connection loss: the result is reported as *uncertain* (the server may
already have applied it). Do not repeat a mutation until its status is resolved.

### Restarting or updating the server while clients are open (4.5.0)
A restart of the service no longer disconnects anyone, and an update no longer needs every client to be restarted.

**The server** (`--transport http --warm`, what every installed service uses) binds its port first, then opens its store,
then loads its model. `/health` answers 200 from the first moment; `engine_state` (in `/health` and `/ready`) says where
it is, and `/ready` answers 503 with a `reason` until everything is served:

| `engine_state` | `/ready` | What is served |
|---|---|---|
| `starting` | 503 `starting` | `tools/list`, resources; every tool call is refused at once |
| `store_ready`, `retrieval_loading` | 503 (the same word) | also everything that needs no model: tasks, blocks, documents, occurrences, status, the compact brief, the dashboard's reads, the timeline of changes |
| `ready` | 200 `ready` | everything (the lexical profile comes here at once) |
| `failed` | 503 `retrieval_unavailable` | the model could not be loaded: the process stays up, the operations without a model are served; a call that needs the model starts another load, at most one every 30 s |
| `failed` | 503 `purge_registry_...` | nothing: a purge forbids this store (section "Physical purge"). The process stays up and says so in `/ready`, in its log and in every answer, instead of being started again for ever. It never tries to open that store again, with or without `--warm`: finish the purge, then restart the service |
| null | 503 `engine_not_loaded` | a server started WITHOUT `--warm`: nothing is loading, the first call opens the engine and waits for it, as before. A refusal of a purge, seen at the start or by that first opening, makes it `failed`, as above |

- A refused call says `{"ok": false, "code": "engine_initializing", "outcome": "not_started", "retryable": true}`:
  this call was not executed, no receipt was written. With a failed model the code is `retrieval_unavailable`.
- **A mutation with a `request_id` is never refused over its own receipt.** As soon as the store is open, a request that
  was already executed gives its recorded result back, while the model loads or after it failed. Before that, nobody can
  tell: the answer says `outcome: "unknown"`, `same_request_id: true`, and asks to try again with the SAME `request_id`.
  Never change the identifier after such an answer: it could write twice. Through the relay the answer carries that
  `request_id`, which the relay makes up when the client gave none.
- A store that cannot be opened still ends the process with its error (the service manager starts it again), except the
  store that a purge forbids (`purge_registry_...`, above). Until it has ended, its calls are refused with
  `store_failed`. These refusals say `"retryable": false`, the cause and the remedy: waiting changes nothing.
- A stop signal is served at every phase: the store is closed and its writer lease released, and a model being loaded
  is not waited for. The first copy of the model into its own cache stops at its next block and removes what it wrote;
  if the process had to be killed, the next start removes it (only what a starting server left, and only once that
  server is dead). A store being opened gives up at once,
  whatever it is doing, on both backends: its files are read line by line, its indexes built item by item and its SQL
  statements interrupted (its connections are then closed, and its lease released last). The same holds for the
  indexes that a loaded model installs. The JSONL store loads its model before it takes its lease: a stop during that
  load ends the process at once, with nothing of the store open. Declared limit, waited for: a single native call, that
  is the reading of one derived file or record, a sort, the gathering of the vectors in one array, the end of a SQLite
  connection, and the vectors that a JSONL store has to compute again.
- The JSONL store loads its model while it opens: it goes from `starting` to `ready`, and a model it cannot load is a
  start that fails. The direct stdio transport is unchanged: `initialize` and `tools/list` never waited for the engine,
  and its only client waits for the first call that opens it. A store that a purge forbids is refused there too for the
  life of the process: after the purge, restart the client.
- `memory-os-admin backup` waits for `/ready` after it restarted the service (older servers are judged as before). If the
  service came back but `/ready` still answers 503 after that wait, the backup is a SUCCESS with a warning in its report
  (`warnings`, `service_ready_reason`): the archive is not concerned. `doctor` and `health` keep reporting the 503. Only
  these reasons warn: `store_ready`, `retrieval_loading`, `retrieval_unavailable`, `model_not_loaded`,
  `indexes_not_ready`, and only when the same answer says `store_checked: true` (it proved the writer lease and the
  integrity of the store, its blocks and its receipts). Every other one is a failure (the store refusals,
  `purge_registry_...` included, `starting`, `store_transaction_active`, `engine_busy`, a reason this version does not
  know), and so are a store not proved, a closed port and another process. While the model loads or after it failed,
  `/ready` checks the store at each answer: a defect of the store is said with its own reason (`store_integrity`...),
  never as the state of the model.

**The relay** (`memory-os-relay`) keeps its stdio session open while the server is away:

- Without a server, `initialize` is answered at once, with the name, the instructions and the tools of this installation
  (`tools.listChanged` true). A tool call first tries the bounded sequence below, then answers an error with its code
  (`upstream_unavailable`, `connect_timeout`, `control_timeout`, `upstream_not_ready` while the store is being opened...)
  and "nothing was sent". "Unreachable" means that nobody answered; a server that answers with an HTTP error is said so,
  with its status (`http_status`, also in `connection.last_error`). `memory_request_status` without ID works throughout.
- A server that does not serve its store until an operator acts (`purge_registry_...`, `store_failed`) is never called
  "starting": reads, mutations and the session brief give that code, `"retryable": false`, the cause and the remedy in one
  line. The relay stays alive, keeps trying by itself, and serves the same session as soon as the server is sound.
- Meanwhile the relay tries again by itself, one attempt at a time, after growing pauses (0.5 s doubled up to 15 s, with
  jitter; not configurable). A call never waits for those pauses: it connects at once, unless the server asked its
  clients to wait (`Retry-After`, respected up to 60 s: the call is then answered `rate_limited` or
  `upstream_unavailable`, nothing sent). Every failure has its pause, whatever its step. When the server is back, the
  relay verifies it and sends `notifications/tools/list_changed`, only if the server had been away or its tools differ.
- A server that does not list its tools does not cost the session its calls: the relay shows the last known tools, else
  those of this installation, and asks for the list again later.
- **The token and the port of a stopped server.** Before every connection attempt (the first one, those in the
  background and those a call asks for), and before every new TCP connection that its HTTP client opens by itself
  (when the server closed the previous one), the relay first sends `GET /health` WITHOUT the token and goes on only if
  the answer is the one of a memory server's guard (HTTP 401 `Bearer`). This is a filter, not a proof of identity: it keeps
  the token from a service that merely took the port, not from a local process that imitates the guard. Declared limit:
  on a machine shared with people you do not trust, stop the clients while the server is stopped. Another service on
  the port of a server already verified in this session is looked at again later; before any verified server, it is
  closed (below). `memory-os-admin ui` and `bridge verify` do not use this filter (unchanged since 4.4.0).
- **Another version of the server on the same store** is verified again entirely (name, then the store), then served.
  Another store, or another server name, still locks the session (`identity_changed`).
- Only TRANSIENT failures are outlived: nobody listens, a lost connection, no answer within a bound, HTTP 429 and every
  5xx however long it lasts, a server that is starting or does not serve its store, a connection cut before its
  answer. Everything else is closed as before, a malformed HTTP answer included, and an answer that is not the
  JSON-RPC one expected. A redirect is never followed, not even to the same address: a mutation is posted once.
  At the start: exit 1 (no token or an invalid one, whether somebody listens or not: the file is judged first, at every
  attempt; 401, 403, the Host check, an answer that does not attest a store, another service that answers on the port).
  The same holds for a session started without a server, as long as no server was verified in it: the first such failure
  ends it (exit 1, the same line on standard error). In a session whose server was verified: a definitive refusal, and
  no attempt in the background until the next call.
- A mutation that finds no server is answered "nothing was sent"; if the journals hold an earlier attempt of its
  `request_id`, the answer also says `logical_status_required: true` and is not `retryable`: read its status first.
- `memory-os-admin ui` and `memory-os-admin bridge verify` keep the fail-closed start of 4.4.0, and lock on another version.
- **Mutations** are never replayed, as before. A mutation that its server says it did not execute is final, never
  "uncertain", and its `request_id` can be used again (always the same one: an earlier attempt, perhaps of another relay,
  may have been executed, and its receipt is then given back): an HTTP 429 (`rate_limited`) or 413 (`payload_too_large`) of that
  very request, or an answer with `outcome: not_started` confirmed by the absence of a receipt in the same store. It is
  journaled `blocked`, the state of 4.4.0, with a fixed `result_sha256` (no new state, no new file), and shown with
  `outcome: not_started` in `recent_completed`. A relay or a `doctor` of 4.4.x that reads these journals ignores that
  field: for it the attempt stays uncertain, as it always was after a refusal, and never resolves another attempt of the
  same request. Any other answer, or none, leaves the entry unresolved.
- **Expected store.** The mutation carries the header `Memory-OS-Expected-Store` (the SHA-256 of the verified
  `store_instance_id`). A server of 4.5.0 that serves another store refuses it before any execution (HTTP 412; 400 for a
  malformed header), which closes the window between the preflight and the mutation described below. An older server
  ignores the header: `connection.expected_store` in the local status says `enforced` or `not_offered_upstream`.

### Relay reconnection, identity and timing (4.4.0)
What follows still holds in 4.5.0, except, for `memory-os-relay` only, what the section above changes: the fail-closed
start and the absence of a background loop (for transient failures), and the lock on another version of the server.
One more change, for every relay: a mutation that the server refused after it was sent is no longer always "uncertain"
(previous section, "Mutations").

Every relay (`memory-os-relay`, `memory-os-admin ui`, the identity read of `memory-os-admin bridge verify`) uses one
wiring and these six variables of its own process. They are not client settings: `setup`, `snippet` and `quickstart`
never write them, and a client entry that carries one becomes a hand-edited entry for `quickstart` (never replaced on
its own, `client_entry_conflict`).

| Variable | Default | Bounds | Meaning |
|---|---|---|---|
| `MEMORY_V4_RELAY_CONNECT_TIMEOUT_S` | 3 | 0.5-120 | Seconds for the initialize of one connection attempt |
| `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` | 4 | 0.5-120 | A control read (`memory_status`, a status with `request_id`, resources) and the identity probe of a connection (at start, or triggered by a control read) |
| `MEMORY_V4_RELAY_CALL_TIMEOUT_S` | 300 | 1-3600 | Every upstream request, twice: its hand-over to the HTTP transport, then its answer (`call_timeout`) |
| `MEMORY_V4_RELAY_RECONNECT_ATTEMPTS` | 4 | 1-10 | Attempts of one reconnection sequence (`1`: the single attempt of 4.3.1) |
| `MEMORY_V4_RELAY_BACKOFF_BASE_S` | 0.25 | 0.05-10 | Cap of the first pause, doubled at each attempt |
| `MEMORY_V4_RELAY_BACKOFF_MAX_S` | 2 | 0.05-60 | Largest cap (a base above it refuses both names) |

- **Validation.** Plain decimal digits only (seconds: at most 4 digits and 3 decimals; attempts: at most 2 digits; no
  sign, exponent, unit or space). Every invalid variable is refused at once, by NAME only, before anything is
  contacted: `memory-os relay: refused: relay_settings_invalid: <NAMES>; nothing was contacted` (exit 2);
  `memory-os-admin ui` and `bridge` answer the JSON code `relay_settings_invalid` (exit 2).
- **Bounded reconnection.** The first connection, and the next request after a failure, run up to
  `MEMORY_V4_RELAY_RECONNECT_ATTEMPTS` attempts with a pause before each new one (between half the cap and the cap:
  0.875 to 1.75 s in all with the defaults). No background loop. A definitive code (`token_missing`, `token_invalid`,
  `authentication_rejected`, `host_rejected`, `identity_changed`) stops at once. When the sequence fails, the request
  and the requests already queued are answered "nothing was sent".
- **Every upstream request is bounded** twice by `MEMORY_V4_RELAY_CALL_TIMEOUT_S`: each request the relay sends to the
  server (a probe, a call, the catalog read by which the MCP SDK validates a result, a preflight, a mutation, the read
  of a receipt) is bounded at its hand-over to the HTTP transport (a server that slips a `ping` into an answer, then
  holds the client's answer to it, holds the transport: every later hand-over waits), then at its answer: at most 600 s
  per upstream request with the defaults (2 x 300 s), then 5 s to leave the connection. One tool call chains several of
  them; with the defaults, on a connection already established, once the requests queued before it are served: a call
  that is neither a journaled mutation nor a control read, its probe (bounded as a whole: 300 s), the call, then that
  catalog read when the tool is missing from the session's catalog: at most 1500 s (5 x 300 s); a journaled mutation,
  its preflight then the mutation (or, for a `request_id` already journaled, the read of its receipt), each with that
  catalog read: at most 2400 s (8 x 300 s); `memory_task_create`, `memory_task_update`, `memory_block_compare_and_set`
  and `memory_forget` whose answer is not a success (an error, `ok` false, not a JSON object) add the read of their
  receipt, with its catalog read: at most 3600 s (12 x 300 s). A request that triggers a reconnection first waits for
  that sequence, then is served without a second probe. Triggered by a request other than a control read, the
  sequence costs, for each attempt, its connection (3 s), its probe (300 s: a probe that fails before that bound leads
  to the next attempt) and its exit (5 s), plus the pauses (1.75 s at most): at most 1233.75 s with the defaults (4 x
  308 s + 1.75 s). A read lost once sent is replayed once: after leaving the connection (5 s at most) and such a
  sequence, the replayed read itself adds at most 1200 s (4 x 300 s), so a read replayed once lasts at most 3938.75 s
  (1500 + 5 + 1233.75 + 1200) when it was first sent on an established connection, and at most 4877.5 s
  (5 + 1233.75 + 1200 + 5 + 1233.75 + 1200) when it first waited for its own reconnection sequence (after the exit of
  the connection found lost, 5 s at most, then served without a second probe, 1200 s at most). These figures assume
  an unchanged token file: a token rotation seen before a relayed call is sent makes it leave the connection and wait
  for a new sequence first (5 + 1233.75 s more, at most once per relayed call: one sending of a tool call to the
  relay's connection, a journaled mutation with its preflight, the mutation and the read of its receipt being one; a
  second rotation for the same call: nothing sent; a read replayed once is two relayed calls, its first sending and
  its replay, so it may pay two rotations). A control read is bounded as a whole by
  `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`. Through an SSH tunnel the listener always accepts, so a dead or hostile remote
  server can no longer hold a call forever.
  `call_timeout`: the connection is treated as lost (the next request reconnects); a hand-over held on the connection
  ends it once the request in progress is answered, even when that request absorbed the failure (the read of the
  receipt of a refused compare-and-set mutation: the refusal is answered, the next request reconnects); a mutation is
  never replayed: one whose preflight failed (not handed over, not answered, a coded
  answer: `preflight_unavailable`; refused: the code of the refusal, see "Local status") was not sent ("No mutation sent
  on this attempt"); once the mutation itself is being handed over to the transport, a lost transport, a bound reached
  or a coded answer leaves it *uncertain*; a read is replayed once (a read lost twice is unavailable; reading again is
  safe).
- **Answers.** The relay asks for `Accept-Encoding: identity` and refuses, at its headers, an answer that declares
  another content coding (the memory server never compresses; decoding is synchronous and uncapped: a few hundred bytes
  can become gigabytes): its body is never read, the request fails as a lost transport, `upstream_unavailable` (at a
  connection: that attempt of the sequence, so a server that compresses never starts a relay, about 2 s with the
  defaults; in a session: a read replayed once; a mutation as above: a coded preflight, not sent; a coded answer to
  the mutation itself, *uncertain*). Not bounded: the volume of an answer in plain
  text (the MCP SDK reads an answer whole, without a size cap): a hostile server can send as much as its throughput
  allows within the bounds above, in memory and processing time (Point B).
- **Identity** = `serverInfo` (name, version) + `store_instance_id`. At each connection, a `serverInfo` other than the
  first one locks at once; then `memory_request_status {}` (contract `l3-v2`, a read without receipt) attests the
  store within `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` (within `MEMORY_V4_RELAY_CALL_TIMEOUT_S` when a request other than
  a control read triggered the reconnection: a busy server holds it as an established connection would; that bound
  spent, the request is answered "nothing was sent" without a new attempt). The same probe runs before every request, on the same session, except
  a journaled mutation, whose preflight attests the store and is compared to the verified one (the first mutation of a
  session included), and the session's catalog (`tools/list` reads no store). A failed probe: `identity_unverified`,
  nothing sent. Another store: `identity_changed`, every request refused until the client restarts. The server
  version is compared at each **connection** of the relay only: a server restarted in another version on the same
  store while the relay stays connected is served until the relay's next reconnection, then `identity_changed`. Check
  the store (a restore, a rollback, an upgrade of the server), then **restart the client** (its app or session). Cost:
  one more round trip per request, and the probe makes the server open its store (resource reads included, which
  never write there). Residual windows, not seen: a reconnection between the probe and its request (a
  read is then served by the new upstream); and between a journaled mutation's preflight and the mutation itself
  (two requests, a journal scan and two fsyncs apart): a mutation that reaches another store in that window is
  applied there and journaled `completed` under the verified identity; the next request locks the relay
  (`identity_changed`). Never switch the target of a tunnel under running clients.
- **Fail-closed start.** A relay that cannot verify its server within the sequence does not start: `memory-os relay:
  cannot reach <URL>: <code>` on standard error, exit 1 (`host_rejected` adds the hint: the same port number on both
  ends of a tunnel). With the defaults its sequence gives up after about 30 s at most (4 x (3 + 4) s plus the pauses,
  29.75 s; 4.3.1: one attempt of 3 s), not counting the closing of each failed attempt's connection (5 s at most
  each, against a server that holds it), and the relay exits within 39.75 s at most however slowly the server answers
  or holds its answers (the wait for a first verified connection, that bound plus a margin of 5 s, then 5 s for its
  owner task to leave the connection; the processing of what it sends comes on top, see "Answers"); a client with a
  shorter startup timeout reports its own error first. A server without `l3-v2` (older than 4.0.5) is refused
  (`identity_unverified`): reads included, unlike 4.3.1; so is such a server that also holds the closing of its
  sessions, unless it drips its answers so slowly that the attempts and their closings outlast that wait (then
  `connect_timeout`, exit 1 within the same 39.75 s). Another service on the port is refused too, with the code of its
  answer: `upstream_unavailable` (an HTTP error, a coded answer), `connect_timeout` (an `initialize` never answered),
  `authentication_rejected` (a 401 that is not the memory server's).
- **Bounded stop.** When its client closes standard input, the relay closes its journal, then gives its owner task 5 s
  to leave the connection: past that bound the closing of the MCP session (its `DELETE`) is cut, so a server that never
  answers it cannot hold the relay. The bound cuts the network only, never a journal write.
- **Leaving a connection.** The same 5 s bound (`OWNER_CLOSE_S`) applies each time the relay leaves a connection
  (a refused probe, a lost connection, a token rotation, a failed attempt): a server that never answers the closing
  `DELETE` delays the next request by 5 s at most before its bounded sequence, never holds it; each attempt of that
  sequence that fails against such a server adds its own closing, 5 s at most. The request then goes on as without
  the hold (served after the reconnection, or answered "nothing was sent" if the sequence fails), except a status or
  resource read (`memory_status`, the status of a journaled request, the resources: bounded by
  `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`, 4 s by default, below these 5 s), which may end `control_timeout` meanwhile
  (a read: reading again is safe). The answers are unchanged: a mutation whose answer was lost stays *uncertain*
  (journaled `sending`, never replayed). Only the closing is bounded: a connection kept idle, or a request that takes
  longer than 5 s, is never cut by it.
- **Cold or busy server.** A semantic server started without `--warm`, or a server busy with another client's long
  operation (its engine lock held), may answer the probe of a relay that starts after
  `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S` (`identity_unverified`, then a new attempt; past the sequence, the relay does not
  start): start shared servers with `--warm`, or raise that variable.
- **Codes added in 4.4.0**: `identity_unverified`, `host_rejected` (HTTP 421: the server's Host check, never relaxed;
  see section 5), `connect_timeout` (no verified connection within the wait of the start: the port accepts and the
  initialize is not answered, a frozen tunnel or server; or a server that drips its answers and holds the closing of
  its sessions, see the fail-closed start above), `call_timeout`. A refused connection stays `upstream_unavailable`.
- **Local status.** `memory_request_status` without ID, through the relay, adds `connection.upstream`: `state`
  (`ready`, `unavailable`, `identity_changed`), the verified `identity`, `observed_identity`, `last_sequence`
  (attempts, code, pauses), `verifications`, `timing`; `control_deadline_s` is the bound in effect. A mutation refused
  by its preflight says "No mutation sent on this attempt" (`attempt_outcome` `not_sent`: `preflight_unavailable`, a
  preflight not handed over, not answered or answered with a coded answer included, `upstream_not_ready`, a store that is
  not served until an operator acts (`store_failed`, `purge_registry_not_applied`, `purge_registry_altered`,
  `purge_registry_missing`, `purge_registry_busy`, `purge_registry_full`, `purge_registry_unsynced`,
  `purge_registry_shared`, `purge_registry_conflict`), `legacy_unattested`, `preflight_invalid`,
  `maintenance_window`, `invalid_arguments`, `backend_unsupported`, `capability_disabled`, `authentication_rejected`,
  `token_*`, `identity_changed`); one refused after its preflight, before it was sent, says "mutation not sent on this
  attempt" (journal integrity, request conflict, an unresolved earlier attempt of the same `request_id`, journal not
  durable); a failure once the mutation itself was handed over to the transport, or sent, is "outcome uncertain".

### Text to paste (4.4.0): `memory-os-admin snippet TARGET`
The command prints one text on standard output and does nothing else: no file is written, no hook is installed, the
token is never read (a fragment names only the path of its file) and no connection is opened.
- `agents-md`: the rules block above. It reads no setting at all: it works without a service, even with an invalid
  `MEMORY_V4_URL`.
- `hermes`, `goose`, `opencode`, `cline`, `librechat`, `anythingllm`, `lm-studio`, `jan`, `cherry-studio`,
  `llama-cpp`, `stdio`: the MCP entry of a client configured by hand, **for this machine**
  (the absolute path of the running Python, then `MEMORY_V4_CLIENT_ID` = the target, `MEMORY_V4_URL`,
  `MEMORY_V4_TOKEN_FILE` and `MEMORY_V4_OPS_DIR` of the current settings): run it where the client runs. The fragment
  alone goes to standard output; where to paste it, why it is not automatic and the merge notes go to standard error
  as `# ` lines, so `memory-os-admin snippet goose > goose-entry.yaml` keeps the fragment only.
- Exit 0 when printed. Exit 2 when refused, with one line on standard error and nothing on standard output:
  `refused: settings_invalid: ...` (an invalid `MEMORY_V4_URL`), `refused: fragment_<reason>: ...` (a relative path,
  an ephemeral interpreter such as `uvx`, a control or invisible character, a value the secret guard flags: the
  message names the field or the rule, never the value), or an unknown target (usage error). The message of
  `settings_invalid` is fixed: it never quotes the URL.

### The backup key (4.2.0)
```bash
memory-os-admin backup-key create   # creates the 0600 key if missing; prints its path and a key id, never the key
```
- An existing key is validated (regular file of this user, mode 0600, one link, exactly 32 bytes) and never
  overwritten; an unsafe or malformed file is refused (exit 1) and left as it is.
- The **key id** (16 hexadecimal characters, a domain-separated SHA-256 of the key) identifies a copy without
  revealing it: run the command again on the machine that holds the copy, with `MEMORY_V4_BACKUP_KEY` pointing to it.
- `quickstart --apply` creates it for a NEW SQLite installation only: the preview announces it, the plan digest
  covers it, and `--undo` keeps it (like the token). Copy it off the machine at once: without it, no archive can be
  restored. On an EXISTING installation without its key, a reconfiguration never creates one: the preview says
  `backup_key_missing`; restore your copy, or create a new key explicitly (older archives then stay unreadable).
- Before a new key is created, every directory on its path is checked, and nothing is created otherwise:
  - the path must be absolute and contain no `..`;
  - a link on the path must be owned by root, like `/var` or `/tmp` on macOS. A link of a user is refused, even a
    legitimate one inside HOME or leading to HOME: point `MEMORY_V4_BACKUP_KEY` to the real path instead;
  - the real chain of directories (links resolved) must belong to this user or to root, and be writable by nobody
    else; a root-owned sticky directory such as `/tmp` is accepted;
  - the directory that receives the key, or the missing directories, must belong to this user and be writable by
    nobody else;
  - every directory and every link traversed is checked one step at a time, including those inside the
    target of a link;
  - each missing directory is created with mode 0700 at most: the umask may only make it stricter.
- When `quickstart` reuses an existing key, it must be the very file the preview recorded (device, inode, dates,
  size). A key replaced between the preview and the apply stops the apply (`backup_key_failed` or
  `preflight_changed`), and the file found is left as it is.
- The SQLite backup (`backup --backend sqlite --online --apply`) never creates the key; it refuses while it is missing.
  It also refuses a store that the server would refuse to open because of a purge (`purge_registry_...`, section "Physical
  purge"), server running or not: no archive, no clear copy. Finish the purge, then back up.
- On a SQLite store, the JSONL backup (`memory-os-admin backup` without `--backend sqlite`) refuses with
  `sqlite_store_needs_s4` **before** creating any key or stopping any service.

## 3. Daily operations
| Job | Command | Schedule (setup default) | Evidence |
|---|---|---|---|
| Encrypted backup | `memory-os-admin backup` | 04:00 (`<label>.backup`) | `$OPS/logs/backup.jsonl`; newest archive of 7 distinct days + 4 distinct weeks |
| Health report | `memory-os-admin health` | 08:30 (`<label>.health`) | `$OPS/reports/YYYY-MM-DD.md`, macOS notification on anomaly |
| Restore drill | `memory-os-admin restore-drill` | monthly and after every upgrade | `$OPS/logs/restore_drill.jsonl` |
| Markdown export (4.4.0) | `memory-os-admin export-md --project P --output PATH`, then `--apply` | on demand, never scheduled | JSON report on stdout (`sha256`, counts) |

Until the transactional SQLite store (ADR-001 S4) ships an online backup, a **qualified** backup needs positive
evidence that no writer runs. A free `writer.lock` is NOT proof of the absence of a legacy writer (4.0.0 ignores
it): a loaded service is booted out and verified gone (job, server process, port) before the copy, and the lock is
then held; an already-stopped service keeps its state and must show no writer process and a closed port. If a
writer that ignores the lock may be running and this proof is missing, the backup refuses and an attested
maintenance is required. Only a service stopped by the backup is restarted. The copied store must pass the
engine's strict structural checks (items, blocks, receipts, metadata) at capture and at read-back; rotation only
considers archives logged as verified and still intact, and never deletes the archive just verified. `--no-stop` produces a labelled, non-qualified diagnostic snapshot. Every archive is read back
(decrypt, safe extract, exact inventory, hashes, item counts) before rotation; SQLite stores are refused.
The health report flags: `/health` or `/ready` not OK (404 on a 4.0.0 server is informational), malformed or
truncated log, **new** fact supersessions while confined, no verified qualified backup (present, unchanged) in
26 h, free disk under 5 GiB.

### Pure reads, access counts and tool annotations (4.5.0)
- **A read writes nothing**, in every write mode and on both backends: no transaction, no receipt, no metadata, no item
  version, no write lock. Until 4.4.1 each search of a SQLite store wrote a receipt and one full version of every item it
  returned. Tested: 100 calls of every tool marked `readOnlyHint: true` leave `total_changes`, the rows of each table and
  the content of the store unchanged. What remains is not the read itself: the first call to a cold server opens the
  store; the relay keeps its own local journal. When a read loads the encoder of a SQLite store whose vector cache is
  incomplete, the vectors it computes serve the read and wait in memory: the next mutation, or a clean stop, stores
  them (a sudden stop only costs computing them again).
- **The accesses still count.** The number of times an item was returned feeds `consolidate` (its importance, hence the
  ranking). It is kept in memory, then stored by the next mutation, or by a clean stop, apart from the versions: one
  `access:<item id>` row of `store_metadata` per item (schema 8 unchanged), or `access.json` in a JSONL store. The
  scores and the ranking are those of 4.4.1 for the same calls as soon as the raw scores of each channel differ (next
  points), except after a sudden stop (below): the accesses it loses were written by 4.4.1 with each read, so a later
  importance may be lower.
- **Ties: two fixed orders**, on both backends, whatever the history of the store (restart, reads, rollback, `VACUUM`,
  purge of another item):
  1. **What a score ranks: by id.** `memory_search` (sub-queries, hypotheses and facets included), `memory_get_context`,
     `memory_timeline` (by date, then by rank in the search), the compact brief (the default) and the `focus` of the
     detailed one. The order holds in each channel (dense, BM25, entities) before the fusion, and again in the final
     ranking.
  2. **What is taken in the order of the store: creation time of the item, then time of its event, then id.** The 6
     procedures and the 6 pending items (`todo`, `pending`) of the detailed brief, the ties of date of its recent episodes
     and of value of its key facts, the ties of date of `memory_search_occurrences`, the name of a document in
     `memory_list_documents` (the tag of its first chunk), the existing duplicate a new fact is attached to, the 20 `todo`
     items proposed by `memory_task_preview` with `import_todos`, the ties of creation time of the deduplication of
     `consolidate` and its episode clusters, titles included (semantic profile). The detailed brief may therefore show
     other procedures than 4.4.1 on the same store.

  Three lists follow neither, as in 4.4.1: `memory_list_items` and `export-md` (by date, then id), and the items asked for
  with `expand` (by id). The neighbours of a document (`MEMORY_V4_NEIGHBOR_EXPANSION`, off by default) follow their date,
  then **the order of their first write**, whatever wrote them again: reads, `consolidate`, restart, purge of another item,
  export, migration to SQLite, backup and recovery. In SQLite that is the order of the rows of `item_versions`: SQLite puts
  a new row after the others; that `VACUUM` keeps their order is tested, not promised by SQLite.
- **Equal raw scores in a channel.** The ranking is unchanged since 4.4.1 as soon as the raw scores of each channel
  differ, but for the exceptions of the next point. All the vectors of the store count, those of other projects and of the
  chunks (`multi_vector`) included, because a tie at the cut decides which candidates enter. When two items have the same
  raw score in a channel, the order by id comes before the fusion, so it can give them different final scores: with
  `MEMORY_V4_FUSION=rrf`, which reads ranks, or with `cc` (min-max, the default) and `dbsf` (z-score) when the whole channel
  is tied. BM25 and the entities already followed that rule in 4.4.1; the dense channel followed the order of the index,
  hence of the writes and, in SQLite, of the reads. Two items with the same indexed text have the same dense score; two
  different vectors can have it too. The candidates tied at the cut of the dense channel are kept in id order (by item,
  then chunk, with `multi_vector`). No gain of recall is claimed.
- **What can rank otherwise than 4.4.1 although no raw scores are equal:**
  - **the neighbours of a document, in a SQLite store that 4.4.1 had read** (`MEMORY_V4_NEIGHBOR_EXPANSION`, off by default,
    refused by the lexical profile). The option adds the chunks before and after a result. `memory_ingest` of 4.4.1 gave one
    date to all the chunks of a document, and wrote a chunk again each time it was read or consolidated: at the next restart
    it came after the others, and the neighbours added were no longer the chunks before and after. 4.5.0 adds these again,
    as 4.4.1 did for a document not written again since, and always in JSONL;
  - a ranking after an applied `consolidate` that met two duplicates of one creation time: the one it keeps may be the
    other one, ranked with its own date and importance;
  - a ranking after a sudden stop (below), through the importance.

  Every other option, cut and stage that ranks again was compared with 4.4.1, on a synthetic store and with the hash
  encoder: the same ids and the same final scores. The real model was not compared.
- **The order of the store.** Until 4.4.1 it followed the history (in SQLite, the last version written, which every read
  changed; in JSONL, the order of the writes). A new item is created strictly after every item of the store (by a
  microsecond at least), so the items of one call, the messages of one conversation, keep their order. A creation date
  more than 60 s ahead of the clock (a clock that was ahead once) is not followed: new items take the time of the clock
  again; the items written while the clock was ahead keep their date, so they come after the newer ones in this order
  until they are written again. Whether that date is followed is decided once per call, before its first item: the dates
  of one call are strictly increasing whatever the clock does meanwhile. Items that 4.4.1 wrote in one call share their
  creation time: they follow the time of their event, then their id (not their order in the call), so `consolidate` may
  keep the other one of two such duplicates. Limit: an item without a creation time (written before 4.0) counts as
  created at 0.
- **A sudden stop loses the accesses counted since the last mutation, and nothing else.** A read-only window
  (`MEMORY_V4_WRITE_MODE=read_only`) keeps none. A mutation that fails does not lose those of the reads before it.
- **Upgrade and rollback.** The counts that 4.4.1 stored in the versions are taken over as they are. 4.4.1 opens a store
  used by 4.5.0, ignores the separate counts and sees those it had written itself: importances already computed stay,
  later ones may be lower. Back to 4.5.0, both are added; nothing is counted twice.
- **Annotations.** Every tool carries `readOnlyHint`, `destructiveHint` and `openWorldHint: false` (the memory is a closed
  local domain); the writes also carry `idempotentHint`. `memory_chat_save` and `memory_add_facts` say
  `destructiveHint: true`: `replaces` and a `single` identity close an existing fact, so a client may ask for a
  confirmation before saving. `memory_ingest`, `memory_task_create` and `memory_migrate_v3` only add. A hint informs the
  client; it authorizes nothing (the policies above do).
- **`memory_request_status` and projects.** With `project`, a receipt of another project (or of the whole store) gets the
  answer of a receipt that does not exist. Through the relay, whose local journals hold the calls of every client and
  project, an identifier alone tells what became of a call of an earlier session, without its result
  (`project_required_for_result`): add `project` (its id or an alias, which the relay has the server resolve) or
  `scope`. The calls of the current session need neither; with another `project`, they get the answer of an unknown
  identifier too. If the server cannot resolve the project now (unknown
  project, read-only window, no server), the answer says so (`project_unresolved` and its code), never `unknown`. A
  direct HTTP caller must give the `scope`, which names the project.
- **Limit (threat 6).** The token gives everything, so this filter protects a client from a mistake, not from another
  holder of the token. Without `project`, a direct caller that gives the scope, the exact digest of the arguments and the
  store id still gets the result; the relay's inventory without an identifier lists the identifiers and scopes of the
  calls of every client, so that two calls are enough. With a wrong digest the answer is `conflict` (or `purged`, for a
  receipt purged by Lot 5) when the receipt exists and `not_found` otherwise. Separate principals come with 5.0.0.
- **A damaged access count** (a row that is not `{count >= 1, last}`) is a damaged store: the integrity check (`/ready`)
  and the backup refuse it, as the reopening does. A purge removes the counts of the purged items, and the next mutation
  removes any count left by an item that no longer exists: an item created again under that id starts from nothing.

### Server log (4.4.0, I9)
The shared HTTP server writes its own log, `$OPS/logs/server.log` (`0600`, directory of this user that nobody else may
write), and rotates it itself by size into `server.log.1` … `server.log.5` (10 MiB each by default: about 60 MiB, up
to about 80 MiB while a rotation is deferred — the archives, a staged `server.log.0` and a live file of twice the size —,
a single record larger than the size being written alone; `MEMORY_V4_LOG_*` above). A rotation renames the live file first (`server.log.0`, then `.1`): a `server.log.0` left by a crash is
finished by the next rotation. It is attached once the port is bound: a server that cannot start leaves its error on
its standard error (`server.err`) and creates no file. One writer only (`server.log.lock`): a second server on the
same file keeps its log on standard error. Standard error keeps one JSON line per start (`{"log": "file", ...}` or
`{"log": "stderr", "code": ...}`), the rare notices of the log itself, uncaught exceptions and warnings. On Windows a
program that holds `server.log` open without sharing deletion delays the rotation (notice `rotation_deferred`), and no
archive moves until the live file can; beyond twice the size, records are dropped and their count is written once the
rotation succeeds, or when the server stops (else `{"log": "records_dropped", ...}` on standard error). The service
definitions are unchanged: the old `server.err` (or `server.log` in the store of a `setup` install) was never rotated
and is never touched by the product; when it is large, stop the service, move it away, start the service again. In a
container, `MEMORY_V4_LOG_FILE=-` keeps the log in `docker logs` (`serve` passes the `MEMORY_V4_LOG_*` variables to
the server); the image of the repository's `Dockerfile` sets it, and `-e MEMORY_V4_LOG_FILE=<absolute path>` at
`docker run` writes the rotated file there instead.

### JSON log, metrics and OpenTelemetry (4.5.0, off by default)
`MEMORY_V4_LOG_FORMAT=json` keeps the file, its rights, its rotation and what is withheld; each line is one object: `time`,
`level`, `logger`, `pid`, `message`, and during a call `request_id` (made by the server: the caller's own `request_id` is
never written), `tool`, `client` with `client_declared: true` (one of the known clients, else `other`: what the caller says,
never an authentication). At `MEMORY_V4_LOG_LEVEL=INFO`, each call adds one line `tool call` with `outcome` (`ok`, `refused`:
nothing was executed, `error`) and `duration_ms`.

`/metrics` and the export give the same counters since the start of the process: calls and durations per tool, HTTP answers per
route and status, refusals of the guard per reason, requests being served, state of the start. Every label comes from a closed
list. No query, project, request id, client name, unknown tool name nor error text is ever a label. The export goes every 60 s
to a collector of this machine, which decides what leaves it; a collector that is away costs one log line.
`memory-os-admin serve` hands these three variables to the server; the installed service definitions do not set them.

### Limits of the HTTP server (4.5.0)
Constants of the product (`http_security.Limits`), above what several clients of one person do. Every refusal is decided
before the tool: nothing was executed.

| Bound | Value | Beyond | Why this value |
|---|---|---|---|
| Body of a request | 8 MiB | 413 `payload_too_large` | the transport library stopped at 4 MiB until 4.4.1; a save of 7.9 MiB was served in 3.7 to 4.8 s (lexical profile, one Mac); the dashboard never sends more than 1 MiB |
| All the bodies being received | 128 MiB | 429 | 64 bodies of 8 MiB would hold 512 MiB |
| Time for a body to arrive | 120 s | 408, connection closed | a client that stalls would keep a place |
| Requests, all clients | 200 per second, reserve of 1000 | the request WAITS its turn, up to 1 s; then 429 `rate_limited`, itself sent after 1 s | measured with real relays: 5 requests to start, 2 per call. Ten clients at one call per second: 20 per second |
| Requests, one connection | 100 per second, reserve of 200 | the same | a client in a loop slows itself down before it meets the others; one relay in a loop: about 80 |
| Requests served at once | 64; 128 standing `GET /mcp` streams | a place is waited for, up to 1 s, first come first served; then 429 | a relay has one request in flight; tool calls run on 40 threads |
| Callers without the token | 20 answers per second, reserve of 50 | the answer (401, 400, 403, 421) waits up to 1 s; never a 429 | an old token is told that it is refused |
| Connections without a whole head | a quarter of the file descriptors, 8 to 1 024; 5 s each | the oldest that sent nothing is closed, else the oldest | the server raises its soft limit of descriptors at start, up to the hard one (never a service file); 256 descriptors leave 64 |
| Fragments of one body | 16 384 | 400 | parsing 1 MiB in fragments of one byte took 4.5 s of the whole server in 4.4.1 |

`/health` and `/ready` are never limited. A connection carries one request at a time: every connection has the same share,
and one that asks again at once gets nothing earlier. Measured on one Mac (`v4/bench/hostile_450.py`): a process with the token that asks again at once over
1, 4 or 64 connections, kept or made anew: ten real relays next to it, one call per second each, 120 calls served out of 120
in every case (median 0.03 s, 0.11 s with 4 connections, 0.74 s with 64); with 4.5.0 before this correction, 0 out of 32.
Processes WITHOUT the token sending endless bodies in fragments of one byte: a search kept its median of 12 to 19 ms
(4.4.1: 4.6 s with one such process).
One process WITHOUT the token keeping 1 100 connections open and silent, and opening again every one that is closed (about
6 000 connections a second): with 256 or 1 024 descriptors, `/health` 15 times out of 15; ten relays 113 calls of 118 and
110 of 120, the others refused by the full listen queue of the system ("unreachable", "nothing was sent"). Such a flood
fills what the system queues before any program sees a connection: no setting of the server removes that.
**Limit, measured**: with 256 descriptors (soft limit equal to the hard one, so that nothing could be raised), the same flood
still exhausted the descriptors for an instant, once in each run of about 22 s (30 000 to 190 000 connections): one
"Too many open files" in the log of the server, whatever the listen backlog (64 to 2 048); `/health` 10 times out of 10 and
the relays 100 calls of 100 meanwhile, with the backlog of 64. With 1 024 descriptors: never seen.
**Limit, measured**: a process that HAS the token and keeps about 200 connections asking again at once leaves the other clients
nothing (0 calls of 30 served; 100 connections are still shared). Every client shows the same token from the same address:
nothing tells them apart, and whoever holds the token can erase the memory anyway. A token per client (5.0.0) will. Such a
process can also hold the places with bodies that do not end. Through the relay, a
refused write says `refused_before_execution` or `not_sent`, is never repeated automatically, and can be sent again with
the SAME `request_id`.

**Refused by default.** Behind the token, every tool, MCP operation and HTTP route has a class (read, write,
administration). What has none, or a call whose caller nobody established, is refused before anything runs:
`tool_unclassified`, `operation_unclassified`, `route_unclassified` (HTTP 404), `caller_undefined`. The class belongs to
the route and to the handler that the server registered, not to their path or name: a route added later on a known path
has none. Nothing changes for the clients: the user of this machine is the one caller of 4.5.0 and holds every class.
Python code that calls the tools inside the process goes through `server.local_call`, as `--selfcheck` does on its
throwaway store; a direct `server.dispatch` is refused. A resource added later would share the class of
`resources/read`: today there is one, the page of the dashboard.

### Measures under load (4.5.0)
One Mac with an Apple M4 and 16 GB (macOS 15.3), lexical profile, a store of 1 000 items, agents over HTTP with one request in flight each,
the server and the agents on the same machine, other work running. Measures, not thresholds (`v4/bench/load_450.py`):

| 2026-12-18, load average 2.5 | 50 agents | 200 agents |
|---|---|---|
| Writes acknowledged / lost / executed twice / left uncertain | 300 / 0 / 0 / 0 | 1 200 / 0 / 0 / 0 |
| "database is locked" (answers and exception types) | 0 | 0 |
| Answers 429, all asked again with the same `request_id` | 0 | 77 |
| Write P50 / P95 / P99 | 0.20 / 0.81 / 1.41 s | 1.29 / 3.39 / 4.24 s |
| Search P50 / P95 / P99 | 0.26 / 0.61 / 0.86 s | 1.31 / 2.54 / 3.55 s |
| Including the waits of the 429, P50 / P95 / P99 | 0.23 / 0.70 / 1.33 s | 1.29 / 3.49 / 5.99 s |

Before the run, two witnesses: a server that executes some writes twice and one that meets a locked database once; the bench
saw both. The largest accepted save (7.9 MiB) took 3.0 s; 1 GiB in fragments was refused after 9.6 MiB, 6.6 MiB of memory
gained.

### Local dashboard (4.4.0): `memory-os-admin ui`
`memory-os-admin ui [--no-open] [--project P]` shows the local dashboard (the MCP App `ui://memory-os/dashboard.html`:
facts, tasks, timeline) in a browser of this machine. It needs the shared service running, of the **same version**
(the launchd/systemd service, or `memory-os-admin serve` in another terminal; on Windows, `serve`): the command never
starts or stops a service. It uses the relay's settings (`MEMORY_V4_URL`, `MEMORY_V4_TOKEN_FILE`, `MEMORY_V4_OPS_DIR`);
there is no other option and no variable of its own. It reaches the service through the relay's own wiring (the
relay timing variables, the bounded reconnection and the identity probe of "Relay reconnection, identity and timing"
above; the first connection is awaited at most the bound of one sequence plus 5 s, 34.75 s with the defaults; a
refusal then gives the relay's owner task 5 s to leave its connection: with the defaults, however slowly the service
answers or holds its answers, a refusal of the connection or of its identity is printed within 39.75 s at most, a later refusal (after
the catalog read, 5 s at most more) within 44.75 s). Nothing is bound or printed
before these checks pass: not in a container; the packaged pages are their pinned bytes; the service answers as
`memory-os-v4` of this exact version and offers every dashboard tool. Then it listens on `127.0.0.1` (an
ephemeral port; no host or port option exists, `MEMORY_V4_HOST` is ignored) and prints, on standard output only:
```
memory-os-admin ui: service memory-os-v4 <VERSION> at http://127.0.0.1:<SERVICE-PORT>/mcp/ (dashboard verified, sha256 <12 HEX>)
Open this one-time link in ONE browser within 120 s; it is spent at first use, never share it:
http://127.0.0.1:<PORT>/s/<ONE-TIME-NONCE>
<whether a browser is opened>
Ctrl+C stops the dashboard.
```
- **Security model (D7).** The bearer token stays in this process (read by the relay's code, as `memory-os-relay`
  does): never sent to the browser, never printed, logged nor put on a command line. The link is random (256 bits),
  valid 120 s after it is printed and spent once; opening it (a GET) spends nothing, the page spends it by a POST once
  the tab is visible, which sets a session cookie (`HttpOnly`, `SameSite=Strict`, `Path=/`, named after the port) and
  gives the tab a key kept in its `sessionStorage`; every later request needs both (cookies are shared by all the
  ports of 127.0.0.1, the key is not: a value another port sets under the same name is ignored, never a lockout).
  Host must be exactly `127.0.0.1:<PORT>` and Origin exactly
  `http://127.0.0.1:<PORT>` (required on every POST): DNS rebinding and other local pages are refused. GET serves only
  the two static pinned pages; every state change is an authenticated POST (`/s/<nonce>`, `/rpc`, `/bye`). Answers
  are `Cache-Control: no-store`, with a strict Content-Security-Policy (scripts and styles by hash, `frame-ancestors`;
  the dashboard framed `sandbox allow-scripts`, `connect-src 'none'`), no CORS header, no access log.
- **One browser, one session.** One session per process: another use of the link is refused (HTTP 410) and reported
  once on standard output (`refused another use of the one-time link...`): if it was not you, stop now (Ctrl+C). A
  second tab shows "No dashboard session in this tab". Never redirect standard output to a file (the link would stay
  there; it is spent or expired within 120 s anyway).
- **Limits (not configurable).** Link 120 s; session idle 30 min; session age 8 h. The process then stops by itself.
- **Browser.** The command never puts the link on a command line of its own. macOS: the default browser, the link
  given on `osascript`'s standard input. Windows: the default handler (`os.startfile`); Windows then starts the browser
  with the link on the browser's command line, readable by the same user, by administrators and by process-creation
  audit logs (the link is spent at first use, within 120 s, and a reuse is refused and reported); use `--no-open` and
  paste the link to avoid it. Elsewhere (Linux...) and whenever `BROWSER` is set, nothing is opened: the link would be
  on a command line, readable by other local users; paste it. `--no-open`: never.
- **What the page may do (D8, D24).** Exactly `mcp_app.APP_TOOLS` (reads; task status transitions by compare-and-set,
  patch keys within `mcp_app.APP_PATCH_KEYS`; the soft-delete of ONE fact by compare-and-set, `expected_revision`
  required, never by query); the `request_id` of a change is the page's, never generated here. No free text edit, no
  task creation, no other tool (refused before the service, `-32602`). `secret_guard` applies in the service as for
  any client. The dashboard resource itself is served from the local pinned bytes.
- **Journal and uncertainty.** Changes go through the relay's durable path (`l3-v2` preflight, no replay) and are
  journaled in `$OPS/relay/admin-ui-<uuid>.jsonl` (or `MEMORY_V4_RELAY_JOURNAL_DIR`), attributed to the client
  `memory-os-admin-ui`. A change whose answer was lost is reported "outcome unknown" and never retried: read its status
  (`memory_request_status` with its `request_id` from a relayed client, or `memory-os-admin doctor`). A compare-and-set
  conflict (`revision_conflict`, task ETag) is a final answer, not an uncertainty.
- **Refusals before service.** One JSON object on standard output, `{"ok": false, "code": "...", "error": "..."}`, exit
  1: `ui_in_container`, `ui_contract_inconsistent`, `ui_resource_invalid` (reinstall), `token_missing`,
  `token_invalid`, `authentication_rejected`, `upstream_unavailable`, `control_timeout`, `identity_changed`,
  `upstream_not_memory_os`, `upstream_version_mismatch` (restart the service after an upgrade), `upstream_without_ui`,
  `bind_failed`, `bind_not_loopback`, `invalid_settings`, `interrupted`, `ui_failed`; from the relay's wiring:
  `connect_timeout`, `host_rejected`, `identity_unverified`. Exit 2: `relay_settings_invalid` (a relay timing
  variable, named; as the relay and `bridge`).
- **End.** `stopped (<reason>).` on standard output: `closed_by_browser` (the page closed the session), `idle`,
  `max_age`, `signal` (Ctrl+C, `SIGTERM`; Ctrl+Break on Windows): exit 0; `link_expired` (never used): exit 1; a usage
  error: exit 2. After that line the process exits within 5 s (the relay's owner task leaves its connection, its
  closing `DELETE` cut past that bound).
- **Manual checks.** Always with a throwaway `MEMORY_V4_URL` (an ephemeral port, never the production one),
  `MEMORY_V4_TOKEN_FILE`, `MEMORY_V4_OPS_DIR` and `HOME`: widths 380, 460 and 1280 px; themes auto, light and dark;
  keyboard only (`/`, `1` `2` `3`, arrows, Home/End, Enter, Esc); a compare-and-set conflict provoked by a concurrent
  update (banner, nothing overwritten, Reload); a browser console free of Content-Security-Policy or Trusted Types
  violations. The same list is in `ui/README.md` of the source repository (not shipped in the wheel nor the sdist).

### Markdown export (4.4.0): `memory-os-admin export-md`
`memory-os-admin export-md (--project P | --all-projects) --output PATH [--at ISO] [--apply [--replace]]` exports, one
way, the memory of a project (its own blocks, the active decisions and facts, the tasks that are not done) to a
Markdown file such as a repository's `MEMORY.md`; SQLite stays the only source of truth and the file is never read
back. Preview by default: a JSON report on standard output (counts, `bytes`, `sha256`), nothing written. `--apply`
creates the file exclusively (mode 0600); `--apply --replace` replaces only a previous export (line 1 is
`<!-- memory-os-ai:export-md:v1 -->`), never a hand-written file (against another account; a process of the same
account is outside this guarantee, see `EXPORT_MD_v1.md`, Limits). The store is read read-only, like `doctor` does,
whether the service runs or not: no token, no network. The command reads `MEMORY_V4_DIR` (the store),
`MEMORY_V4_OPS_DIR` and `MEMORY_V4_BACKUP_DIR` (never a target, nor `~/.claude`) and `MEMORY_V4_PROJECT_REGISTRY`.
Every field is masked by the secret guard and escaped; `--at` defaults to now (compare two exports with a fixed
`--at`). Exit 0 (preview or written), 1 (a refusal: `{"ok": false, "code": ...}`), 2 (usage: neither or both of
`--project` and `--all-projects`, no `--output`, `--replace` without `--apply`, `--project '*'`; or the report
`settings_invalid`: export-md never uses `MEMORY_V4_URL`, but it is checked as for every command but `snippet`). A
failure AFTER the file is published (`written_not_synced`: the directory could not be synced; `published_unverified`:
the directory changed meanwhile, or NFS or overlayfs kept the replaced file linked) still exits 1, but its report holds `"published": true`: the file IS in place, check
it. A directory of `--output` (or a parent) that another account could change is refused (`target_parent_unsafe`). A
replacement is not previewed: on a previous export the preview answers `target_exists`; run `--apply --replace` and
compare the `sha256` of the report. Windows: refused in 4.4.0 (`readonly_open_unqualified_platform`). Format, codes
and limits: `EXPORT_MD_v1.md`.

### Physical purge (4.5.0): `memory-os-admin purge`
`memory_forget` hides an item and keeps every version of it. `memory-os-admin purge` erases, for an operator, in a
**SQLite** store whose **server is stopped** (it takes the writer lease for the whole run, or refuses:
`store_in_use`). It is not an MCP tool. Run it as the user who owns the store (`not_store_owner`). A JSONL store is
refused (`backend_unsupported`).

```
memory-os-admin purge --item ID [--include ID]... [--keep ID]...     # preview: writes nothing
memory-os-admin purge --project LABEL [--exact-label]                # preview; '*' is refused
nice -n 15 memory-os-admin purge <same selection> --apply --confirm <the preview's "confirm">
memory-os-admin purge --resume                                       # an older copy put back, or a purge that was cut
```

- **Preview.** One JSON report: identifiers and counts per support, never a text. Read its `notices`. `confirm` binds the
  apply to this selection AND to this exact store content: if anything was written since, the apply is refused
  (`preview_stale`; no new digest is given: preview again).
- **`--item`** follows the provenance: the item, its source episodes, and the summaries of the same sources (`closure`).
  A source or summary that something kept still cites is listed in `held` and **stays**: it may repeat the information,
  so add it with `--include`, or spare one with `--keep`. Tasks and blocks are purged with their project only; one chunk
  of a document is one item.
- **`--project`** takes facts, episodes, summaries, documents, blocks, tasks, change events with their `reason`, and
  receipts of one project, under every name a project registry gives it. Set `MEMORY_V4_PROJECT_REGISTRY` as the server
  has it: without it the report warns, and a `prj_...` identifier is refused (`project_registry_required`) unless
  `--exact-label` is given. Global blocks are never touched.
- **What stays elsewhere.** `same_text_elsewhere` names the kept records (any project, global blocks, receipts) that hold
  the whole text of something purged, word for word (case, accents, spacing and punctuation ignored); an extract or a
  rewording is not found.
  `cited_by` names what points to a purged item: its reference will lead nowhere.
- **What an apply does.** A verified encrypted backup first (nice 15 and the backup key, as for any SQLite backup), or
  a refusal (`backup_required`, without leaving its clear copy). Then a private copy of the database, next to it (about 3
  times its size is needed for a moment), is purged in one transaction, rewritten without free pages (`VACUUM`), and
  checked: integrity, schema 8 unchanged, every other record identical. One atomic rename publishes it. It erases all
  versions, the result and fingerprints of the receipts, the JSONL files a migration archived in the store when they hold
  the selection (they mix every project: all of them go, and `export --original` is no longer possible), the WAL and the
  free pages, and empties the whole vector cache, which the server computes again at its next start.
- **A purge that was cut** (crash, kill, power) leaves the store as before or as after. Run **the same command** again: it
  removes the interrupted copies, then finishes, or answers `already_purged`. `clear_copies_left` names every clear copy
  still around, including those of an ordinary backup or drill, which are yours to delete. If the cut came just before
  the publication, the purge is already recorded and **the server refuses to open the store**
  (`purge_registry_not_applied`, in `/ready` and in the server log) until that command, or `--resume`, has run; then
  restart the service, which does not try again by itself. A report
  `purge_not_finished` says the same of a disk error at that moment, with the exact command in `finish_with`.
- **The report says what was done, not which step failed.** `store_modified` and `purge_ids` are the truth about the
  store: a purge that was published and whose closing step then failed (the last inventory of the copies, the release of
  the lease) is still `ok: true`, with that step in `warnings`. A process that is killed gives no report: the registry
  and `--resume` tell.
- **Receipts** are kept, emptied: an old `request_id` is refused with `request_purged`, it inserts nothing again.
  `memory_request_status` answers `purged` (applied, then its content was erased). Calls without a `request_id` have
  receipts without a result: those of the project, of the engine and of calls on every project lose their fingerprint. The
  receipt of a call on every project is emptied only if its result names a purged item (`shared_receipts_emptied`).
- **ETags and task cursors** issued before a purge are all refused after it (`revision_conflict`, `cursor_stale`), in
  every project: read again. An object made again after a purge can therefore never be overwritten by an older client.
- **The purge registry**, `<MEMORY_V4_OPS_DIR>/purge-registry/<store>-<id>.json`, is kept outside the store. It names each
  purged row, version by version, by a salted digest of its identifier, revision and time of writing, never of its text,
  and lists the directories where a store that contains these purges was purged or opened. `restore-drill
  --reconcile-forgets` applies it to an older archive before reopening it, and refuses (`purge_registry_missing`,
  `purge_registry_altered`) without it. **Copy this directory wherever you copy the backup key**: without it, no purge and
  no reconciliation of an older archive is possible any more. A registry that would exceed 256 MiB is refused before
  anything is changed (`purge_registry_full`). Servers and purges write it one at a time, under a lock
  (`registry.lock`, never to be deleted): a purge that cannot get it within 10 s is refused and changes nothing
  (`purge_registry_busy`); a server starts and logs that it could not record its directory.
- **An older copy put back in the same directory** is refused (`purge_registry_not_applied`) while the service's
  `MEMORY_V4_OPS_DIR` holds the registry. `purge --resume` is a preview: `will_erase` lists what it ERASES for good, the
  versions the registry names. It keeps, and lists, everything written since (`kept_not_in_registry`), and keeps **whole**
  an item, a task, a block or a document that has changed since, the purged content included, with the events and receipts
  that name it (`kept_because_changed`): only a new `purge`, with its own preview and backup, erases those. It makes a
  verified backup first, or refuses; it does without only if the store is, row for row, the one the purge was decided on
  and the backup made then is intact (`backup_before` says which, and why). Several purges are published one by one,
  each atomically: if one fails after others were published, the report says `resume_incomplete`, `store_modified: true`,
  the purges published (`purge_ids`) and those that were not (`not_applied`); the server refuses the store until a new
  `--resume` (its preview, then its apply) has finished them.
- **Trying a purge on a copy.** Copy the store to another directory, with the server stopped, and point `MEMORY_V4_DIR` at
  the copy. That purge binds the copy only: the original keeps starting, and its reports name the other copy
  (`purges_of_other_copies`). Give the trial its own `MEMORY_V4_BACKUP_DIR` too: the rotation keeps one archive per day,
  whichever copy it comes from. If the purged copy then takes the place of the original, that directory is recorded at
  its first start: the former original is refused there.

**Limits, declared.** The backup made just before the purge, and the older ones, still contain the data until they
expire (7 days and 4 weeks). SSD blocks, APFS snapshots, Time Machine, Markdown exports and a former JSONL store are not
covered. Also: the project label stays in the scope of the emptied receipts, with their `request_id`; a kept record that
cites a purged item keeps its identifier and, for a correction, its `reason` and a digest of the corrected record; the
relay journals (outside the store) keep their unsalted digest of the arguments of each call; with `--item`, the receipt
of a call that names no purged identifier in its result (a refused correction, for example) keeps its fingerprint;
`migration.json` keeps the SHA-256 of each whole original file. The registry's salt is in its file: an identifier that
the v3 migration computed from a text (`v3ep-`, `v3sum-`) can be guessed by somebody who holds the registry and knows
nearly all of that text. The startup check needs `MEMORY_V4_OPS_DIR`, knows a store by its
directory (an older copy opened in a directory where no purged store was ever purged nor opened is not refused: a renamed
directory, a symbolic link turned to another copy; while such a store holds something that purge named, the server log and
the `notices` of `/ready` say `purge_decided_on_another_copy`; the original of a purged trial copy gets it too: nothing to
do there, and it stops once the original is purged of the same things), exists
from 4.5.0 on (a 4.4.1 server opens an older
copy, and accepts an ETag from before a purge), and does not detect a store and its registry put back together to an
earlier state. A purge does not prevent the same content from being saved again later.

## 4. Runbooks
Base commands: `U=gui/$(id -u)`; stop `launchctl bootout $U/<label>`; start `launchctl bootstrap $U <plist>`.
**After editing a plist, `launchctl kickstart -k` does NOT reload it: use bootout + bootstrap, then check the
process environment** (`ps eww -p <pid> | tr ' ' '\n' | grep MEMORY_V4_`).

- **RB-01 Server does not start / clients disconnected** — `launchctl print $U/<label>`, `tail` the server's
  standard error (`$OPS/logs/server.err`, or `server.log` in the store for a `setup` install: startup failures,
  port in use), then `$OPS/logs/server.log` (4.4.0: what the running server logged).
  Usual causes: port in use; token file missing or not 0600 (a SEC-1 server refuses to start); broken Python env;
  memory pressure. Fix, bootout + bootstrap, `memory-os-admin health`; restart the client app if the relay gave up.
- **RB-02 Inconsistent index** — compare `total`, `bm25_docs`, `vector_count` in `memory_status`. Stop, back up,
  move the derived index files (`embeddings.npy`, `ids.json`, `bm25.json`, `entities.json`, `chunk_map.json`) aside,
  restart (they are rebuilt). Never touch `items.jsonl`. `access.json` (4.5.0) is not derived: leave it.
- **RB-03 Disk almost full** — never delete the store or the last valid backup; free space elsewhere; check that
  `items.jsonl` ends with a newline (otherwise RB-08).
- **RB-04 Backup / restore** — drill: `memory-os-admin restore-drill` (temp dir + temp server on port 8799; use
  `--no-server` under memory pressure). Real restore (S1 incident only): stop; rename the store to
  `.failed-<date>`; extract the chosen archive (`memory_os_v4.ops.backup.extract`); `verify_manifest`; start;
  health + witness search; reconcile writes made after the backup from the failed copy — never overwrite blindly.
- **RB-05 Abusive supersession / deduplication** — confine both (`MEMORY_V4_SUPERSEDE_COS=1.01` and, on 4.0.0,
  `MEMORY_V4_DEDUP_COS=1.01` in the plist; bootout + bootstrap; check the process environment). Residual risk on
  4.0.0: the exact-hash deduplication path remains, and confinement does not recover captures already lost. List
  affected items from the health report; repair offline with the maintenance tooling (simulation first, exclusive
  lock, trace), never by rewriting the log.
- **RB-06 Version rollback** — consistent backup first; point the service back to the previous release; for a
  storage-format change follow ADR-001's rollback (never reopen newer data with older software without
  reconciliation). The relays of 4.5.0 accept another version of the server on the SAME store without a restart of the
  clients (section 2). Restart every client whose relay is older (a 4.4.x relay that reconnects to a server whose
  version changed during its session refuses it, `identity_changed`), and every client after a restore (another
  `store_instance_id`).
- **RB-07 Secret stored in memory** — (1) **rotate the secret at its source**: the only certain protection. (2)
  `memory_forget` immediately: it stops being served, but its text stays in the store. (3) SQLite store: stop the
  server, then erase it with `memory-os-admin purge` (section "Physical purge" above): preview, read `notices`, `held`
  and `same_text_elsewhere`, include what must go too, preview again, `--apply --confirm`. (4) Start the server, then
  make a backup. (5) Delete by hand what the purge does not cover if the case requires it: older archives, partial
  copies it names, Markdown exports, a former JSONL store, Time Machine. Keep the purge registry: without it no older
  archive can be reconciled.
- **RB-08 Truncated log / interrupted migration** — a truncated line means an **uncertain result**, not
  necessarily an unacknowledged write: freeze all writers, preserve a full copy of the store with its hashes,
  compare with the clients' witness logs / request receipts, then run an authorised recovery. Never delete or
  move the line automatically, never assume it was not acknowledged. Migrations never modify their source —
  restart from it; drill RB-04 before resuming heavy writes.
- **RB-09 Bridge clients disconnected (4.4.0)** — on the machine of the clients, with the relay's `MEMORY_V4_URL` and
  `MEMORY_V4_TOKEN_FILE`: `memory-os-admin bridge verify --expect-store-instance-id <ID>`. `tunnel_down`: ssh ended
  (`-L`: about 45 s after the link was lost): start the command printed by `bridge prepare` again; `tunnel_timeout`:
  the port accepts and nothing answers in time: a frozen tunnel or server, or (`-R`) a stale sshd session of the other
  machine that still holds the port: stop ssh, wait for sshd to drop the session (`ClientAliveInterval`) or end it
  there, then start ssh again; `tunnel_no_upstream`: the tunnel is up, start the server at its other end;
  `host_rejected`: the two ends use different port numbers; `authentication_rejected` or `token_*`: copy the token
  file again (out of band, 0600); `store_identity_mismatch`, or `identity_changed` in a client: another store answers
  behind the port: stop the clients and check before going on. Then restart the client apps whose relay gave up (a
  relay does not start without a verified server). Never repeat an uncertain mutation: `memory_request_status` first.
  Codes and limits: `SSH_BRIDGE_v1.md`.

Incidents: severity S1 (loss, corruption, leak, abusive invalidation) → confine immediately, freeze writes,
post-mortem within 48 h; S2 (prolonged outage, stale backup) → same day; S3/S4 → backlog.

## 5. SSH bridge to a server on another machine (4.4.0, macOS and Linux)
One store and one server, on ONE machine; the clients of the other machine reach that server through an `ssh` tunnel
that the operator starts. `memory-os-admin bridge` prepares and verifies it: it starts, stops and writes nothing, and
never prints the token it reads (`prepare` never reads it; a listener that already holds the token may send it back in
a form `verify` does not recognize, see below). Windows: refused (`bridge_unsupported_platform`, D14).
```bash
export MEMORY_V4_URL=http://127.0.0.1:8766/mcp/                                  # FIRST: the port of the tunnel
memory-os-admin bridge prepare --ssh user@vps --server-on remote --port 8766    # server on user@vps: ssh -L
memory-os-admin bridge prepare --ssh user@vps --server-on local --port 8766     # server on this machine: ssh -R
memory-os-admin bridge verify --expect-store-instance-id <ID>                   # on the machine of the clients
```
- **The same port number on both ends (D13).** The server accepts only the Host of its own port, and this check is
  never relaxed: the tunnel is `127.0.0.1:P:127.0.0.1:P`. When P is taken where the tunnel listens (8765: the local
  service), use another number on BOTH ends: `--port 8766`, the server listening on `127.0.0.1:8766`, the clients on
  `MEMORY_V4_URL=http://127.0.0.1:8766/mcp/`. Different numbers: HTTP 421, `host_rejected`.
- **`prepare`** prints the exact command (`ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o
  ServerAliveCountMax=3`, one `-L` or `-R` between loopback addresses, no remote command), the steps and the
  `client_env`. Set `MEMORY_V4_URL` before it: otherwise the default port 8765 is used and, when a service listens
  there, `prepare` sends it one unauthenticated `GET /health` to name the holder. On macOS, `-R` on 8765 is refused
  (`reverse_default_port_refused`): it would hand this machine's own service to the other one.
- **`verify`** runs on the machine of the clients and stops at the first failure: the token file (before any
  connection; read once: that one token is sent by every authenticated request of `verify`, the reconnections of its
  identity read included, and a rotation of the file during `verify` is not seen: the next `verify` reads the new
  token), the port, the listener (Linux, before the token is sent; not inspected on macOS), `/health` without
  then with the token, the identity (`serverInfo` + `store_instance_id`, read through the relay's wiring without any
  journal), compared to `--expect-store-instance-id` (run `verify` on the store's machine first to read it). One JSON
  report; exit 0, 1 (the tunnel or the server) or 2 (usage, platform, settings, arguments). `verify` ends within
  64.25 s with the default relay timing (`prepare`: 12.5 s) however slowly the listener answers or holds its answers:
  each wait and its bound are listed in `SSH_BRIDGE_v1.md`, section 9. A coded answer (any `Content-Encoding` but
  `identity`) is never read nor decoded: `health_unrecognized` for `/health`, `upstream_unavailable` for the identity
  read. Not bounded: the volume of a plain-text answer to the identity read (the MCP SDK reads an answer whole): a
  listener that floods it is limited only by its throughput within these bounds, in memory and processing time
  (Point B). A received value that carries the token back in a recognized form is refused, never printed. It is
  recognized by 24 consecutive characters of the token in order, case ignored, whatever lies between them (a whole
  copy, a truncated, prefixed or upper-cased one, one cut into pieces or interleaved with any other characters). Not
  recognized (declared limit, Point B, `SSH_BRIDGE_v1.md`, section 2): a copy reordered or encoded otherwise; a copy
  spread over several received values (each value is checked alone: the token then reads across the printed values);
  a copy deprived of one character in every 24 consecutive ones (for a token of 43 characters, all of it but one or
  two characters).
- **The token** is copied out of band into a 0600 file (a file of its own when the client machine runs its own
  server). On the client machine, configure the clients with `memory-os-admin snippet <client>` or `setup`; never
  `quickstart` there (a second server and a second store).
- **Through the tunnel**, the relay bounds the hand-over and the answer of every upstream request (one tool call
  chains several) and verifies the store before each tool call ("Relay reconnection, identity and timing", section
  2). With `-L`, ssh ends about 45 s after the link is
  lost and the port is free again: new requests fail fast ("nothing was sent"). With `-R`, the port of the clients is
  held by the sshd of the other machine until it drops the session (`ClientAliveInterval 15` and
  `ClientAliveCountMax 3` there, required: `SSH_BRIDGE_v1.md`, section 3); until then every request waits its bound (a
  control read `control_timeout`, any other request `identity_unverified` after `MEMORY_V4_RELAY_CALL_TIMEOUT_S`, a
  journaled mutation `preflight_unavailable`) and `verify` there answers `tunnel_timeout`. Runbook RB-09.
- Threat model, every code, limits and the manual run: `SSH_BRIDGE_v1.md`.


## Candidate 4.0.2 : diagnostic et limites de SQLite

`memory-os-admin doctor` fournit le diagnostic complet (HTTP loopback authentifié,
configuration de neuf clients, magasin, backups). `--json` expose les mêmes checks ;
`--store-only` conserve le diagnostic local S3 sans HTTP ni lecture de configs.
Une configuration relay détectée ne prouve pas un handshake ; absence de fichier = WARN.
Claude Code user scope : `~/.claude.json`, commande `claude mcp add --scope user` ;
les configurations local/projet/managed peuvent la supplanter. Les recettes Grok/
Antigravity doivent être vérifiées avec le client installé ; aucun CLI fournisseur exécuté
par setup. Setup crée exclusivement un jeton absent et refuse un existant invalide.

JSONL reste le défaut. SQLite S2/S3 est expérimental opt-in ; doctor/health reconnaissent
sa base et exposent la rétention/octet des reçus. La commande backup actuelle refuse
SQLite : sauvegarde via API backup et restore-drill S4 sont un prérequis de bascule.
C4 par défaut est une proposition du paquet, voir RELEASE_4_0_2_DECISIONS.md ;
installation, activation C4 et migration SQLite exigent chacune le GO opérateur.

## Candidate de développement : correction après audit production

La recommandation CPU du lot précédent est retirée : production est déjà
auto→MPS. La candidate préserve de nouveau `device=auto`. Un pin explicite
`MEMORY_V4_DEVICE=mps`, sans changement de précision/batch, est recommandé
après GO opérateur. Service installé et magasin restent inchangés.

La variante MPS **float32/batch4** reste distincte du profil natif/batch32 du
service : le lot BEAM complet a réussi
ses objectifs de performance, mais **échoué l'équivalence préenregistrée**.
Contrat complet, séparation/reconstruction des caches, retour CPU, gardes et
GO nécessaire : [MPS_PRODUCTION_ALIGNMENT_V1.md](MPS_PRODUCTION_ALIGNMENT_V1.md).
La candidate reconstruit les vecteurs JSONL sans profil complet avant recherche ;
qualification sur copie requise avant déploiement, même avec device inchangé.
Aucun basculement automatique.

## Candidate 4.0.4 — reçus et journaux du relais (L3 v2)

Non déployé par cette documentation. Le serveur compatible doit précéder le nouveau
relais : les mutations vers un serveur legacy sans `l3-v2` sont refusées, les
lectures restent possibles. Ne pas substituer le relais candidat à la production
4.0.3 avant qualification sur copie et GO. Une rotation de jeton ne rejoue jamais
une mutation ; les contrôles de permissions 0600 restent obligatoires.
**4.4.0 (amendement P5)** : un relais 4.4.0 ne démarre plus devant un serveur sans
`l3-v2`, lectures comprises (`identity_unverified`, sortie 1 ; 4.5.0 : sans changement,
seule une absence transitoire du serveur ne ferme plus le relais) ; voir « Relay
reconnection, identity and timing » (section 2) et `CONTRACTS_L3_L4_v2.md`, § 4.

Après une réponse incertaine : **ne pas répéter la mutation**, même si une recherche
ne trouve rien. Appeler `memory_request_status` sans ID via le relais pour obtenir
les identités locales non résolues, puis avec le `request_id`. Si plusieurs
identités correspondent, préciser les champs retournés (scope/hash/instance).
`completed` retourne le reçu sans réexécution ; `pending/not_found/unknown/conflict`
exigent une réconciliation opérateur. L'absence n'autorise jamais le rejeu.
Un appel direct sans ID au serveur expose seulement ses capacités : le serveur
ne lit pas les journaux locaux. Après panne au démarrage initial du relais,
utiliser `memory-os-admin doctor` pour consulter les journaux orphelins.

Les journaux sont privés, sous `$MEMORY_V4_OPS_DIR/relay` (défaut
`~/.local/state/memory-os/relay`), un fichier par instance. `MEMORY_V4_CLIENT_ID`
étiquette le client, sans servir d'ACL. Setup fournit désormais cet identifiant,
ainsi que les snippets Zed (`context_servers`, `source=custom`) et Devin Desktop
(`mcpServers`). Le registre conserve séparément le chemin historique Windsurf.
Doctor vérifie la **configuration**, pas une connexion/app authentifiée réelle.
Zed JSONC avec commentaires/virgules finales est pris en charge en lecture.
Aucun fichier client existant n'est réécrit par ces changements.

Rétention du journal actif : résolus, 30jours ou10MiB par défaut, configurables
par `MEMORY_V4_RELAY_JOURNAL_MAX_DAYS/MAX_BYTES`. Les entrées non résolues peuvent
dépasser la borne et ne sont jamais supprimées. La rotation d'un journal vivant
appartient uniquement à son propriétaire ; l'adopteur n'écrit jamais dans un
journal mort. Pour les journaux clos, entretien séparé **sur copie d'abord** :

```sh
# Simulation (sans serveur, sans accès au magasin).
python -m memory_os_v4.ops.request_journal --directory /chemin/copie-journaux
# Après vérification : rétention sur cette copie, sous locks ; incertains conservés.
python -m memory_os_v4.ops.request_journal --directory /chemin/copie-journaux --apply
```

Ne pas supprimer/réparer manuellement un journal incertain pour débloquer un ID.
Les journaux actifs sont ignorés par l'entretien. Doctor montre taille, âge,
orphelins incertains, erreurs et nombre de writers actifs non inspectés. Aucun
job automatique de rétention n'est installé par cet incrément ; Claude proposera
son raccordement local après qualification/GO. Le statut local expose aussi les
latences append/fsync/rotation par phase, sans conversations ni réponses.

Contrat complet, limites JSONL/restauration et matrice :
[CONTRACTS_L3_L4_v2.md](CONTRACTS_L3_L4_v2.md).


Correctif candidate incrément2b : une session de relais conserve désormais le
catalogue d'outils chargé au démarrage (attente maximale5s). Les redécouvertes
MCP nécessaires à la validation d'un statut local n'appellent plus le serveur.
Le statut local reste annoncé même si le préchargement échoue ; un catalogue
caché n'est pas une preuve de santé/authentification du serveur. Redémarrer la
session cliente pour adopter de nouvelles définitions d'outils. Les écritures
restent soumises aux contrôles habituels, sans rejeu automatique.

## 4.1.0 (en développement) — profil lexical : avertissements d'exploitation

Contrat : `LEXICAL_PROFILE_4_1_0.md`. Non publié, non qualifié ; `quickstart`, `provision` et `doctor` ne sont
pas déclarés compatibles avec le profil lexical.

- **Un store lexical n'a pas de retour arrière 4.0.x.** Une 4.0.x ouvre un store lexical sans avertir, encode
  tout le corpus et écrit `embed_model`, `dim`, `embed_compute_profile` et sa version. La 4.1.0 refuse ensuite ce
  store (`store_profile_contaminated`) dans les deux profils, sans le modifier ni le réparer : restaurer la
  dernière sauvegarde 4.1.0. Revenir à une 4.0.x suppose de reprendre le store sémantique ou la sauvegarde
  d'avant 4.1.0.
- **Sauvegarde obligatoire** avant de créer un store lexical à côté d'un store existant.
- **Aucune conversion** entre profils, dans aucun sens, et aucun outil de conversion : changer de profil = créer
  un store neuf et y réécrire les sources par les API publiques.
- Refus à l'ouverture (`ValueError` avec attribut `code`), toujours avant toute écriture :
  `store_profile_mismatch` (store de l'autre profil ou marqueur invalide), `store_profile_contaminated`,
  `store_profile_unverifiable` (profil illisible : fichier qui n'est pas une base, métadonnées invalides, paire
  `-wal`/`-shm` incomplète, fichier annexe sans base ; ou store modifié pendant l'ouverture). Ce dernier refus
  s'applique **aussi au profil sémantique**.
- Création interrompue avant le marquage d'un store lexical : le fichier vide est sans marqueur, donc refusé par
  le profil lexical. Vérifier qu'il est vide, supprimer ce dossier, recréer.
- Installation : le cœur du paquet ne contient plus la fermeture ML. Profil sémantique :
  `pip install -c qualified_runtime_constraints_v1.txt "memory-os-ai[semantic,ops,brief]"`. Sans l'extra
  `[semantic]`, l'ouverture sémantique échoue avec `semantic_dependency_missing` ; il n'y a aucun repli
  automatique vers le profil lexical.
