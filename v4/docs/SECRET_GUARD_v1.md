# The write guard `secret_guard` (from 4.4.0; catalog `secret-guard-v2` from 4.5.0)

From 4.4.0 the server refuses credential-like content **before any write**: private keys, provider tokens,
`password=…`-style assignments, URLs that carry a password. The refusal is deterministic (regular expressions, no
network, no model), with searches linear in the size of the text (the masking adds a sort of the spans found), and has no switch: nothing in the environment or the
configuration turns it off (D10). Source: `v4/src/memory_os_v4/secret_guard.py`; sealed controls:
`v4/tests/fixtures/secret_guard/catalog_v1.json` (4.4.x, unchanged) and `catalog_v2.json`.

## Where it runs

- **One call**, in `server._dispatch`, after the cheap refusals of a cold server (write policy, maintenance window,
  unsupported backend) and before the engine is opened, before every handler (the fact preview included), before the
  relay's preflight answer and before `execute_request`. A refused call opens no store and writes nothing.
- **Guarded tools**: `memory_chat_save`, `memory_add_facts`, `memory_block_set`, `memory_block_compare_and_set`,
  `memory_task_create`, `memory_task_update`, `memory_ingest`, `memory_migrate_v3`. Every string of their validated
  arguments is scanned: declared fields, list items, and the keys and values of a free dictionary
  (`expected_revisions`).
- **Texts read by a tool**: the files `memory_ingest` reads and the v3 log `memory_migrate_v3` reads are scanned by
  the same call, before anything is stored (see below).
- **Outside the guard**: `memory_forget` (it stores no caller text with the item; its `reason` is redacted in the
  change journal), `memory_consolidate` and `memory_compact` (they rework what is stored and take no caller text).
  Their `client_provenance` (the declared client id and actor label) is recorded as is, unscanned, in the change
  journal (`changed_by`): never put a credential there. Reads (`memory_search`, `memory_get_context`,
  ...) are never scanned.

## The catalog `secret-guard-v2`

The twelve rules of `secret-guard-v1` (4.4.0 to 4.4.1), with the same ids, and three corrections (4.5.0). Each
rule still applies its pattern of v1, then may ADD findings: what v1 refused is refused by construction.

- **The scan resumes at the start of every value.** In v1 a label whose value was not a secret (a path, a placeholder,
  a call) made the scan skip that value: `secret=/cb?token=…` was accepted where `token=…` alone was refused. A label
  is now seen inside any other value, at any depth, after a repeated label (`token=password: …`) and before an
  index further in a query (`token=…&ids[]=1`).
- **`mask` covers every text the scan looks at**, the text without its NULs included: `mask(text)` leaves a text
  unchanged exactly when the guard accepts it.
- **Escapes are read.** URL escapes (`%3D`, `%253D`, up to three levels) and JSON escapes (`\u003d`, `\x3d`, `\n`, `\"`, `\/`) hide the start
  of a label or of a token, or an operator: the text is also scanned with them decoded. In a URL-encoded piece, a raw
  `+` is a space and a raw `&` ends a parameter: the search URL `?q=invalid+token%3A+expired` holds no secret.

The generic rule also reads a label in Markdown emphasis or code (`**Password**: …`, `` `password`: … ``), the prefix of
a string (`b"…"`, `r"…"`, `@"…"`), triple and typographic quotes, and the operators `?=`, `||=`, `??=`, `+=` and `<-`. `mask` replaces the WHOLE text by one mark when a text made for it
would keep a value in clear after eight passes.

Nothing v1 refused is accepted, with one exception: the guard's own mark in a URL
(`https://[secret:github_token]@host`), which v1 took for a user and a password. The exception covers two forms
only: the user information is exactly one mark, or the whole password (after the first colon outside the marks) is one
mark or a placeholder. As in v1 for a URL without a mark, the user name before that colon is not judged, so
`https://alice-[secret:github_token]:xxxx@host` (the guard's own output for a token in a user name) is accepted. A password that holds a mark next to anything else (`x[secret:github_token]xxx`, two
marks, a mark and `xxxx`) is refused, as in v1. A private key whose first line only is replaced by `x` is a key.

| Rule id | What it recognises |
|---|---|
| `pem_private_key` | a `-----BEGIN … PRIVATE KEY-----` header followed by a body of at least 40 characters (CRLF, the literal `\n` of a JSON string and `Proc-Type`/`DEK-Info` headers included); a header alone is not a key |
| `anthropic_api_key` | `sk-ant-` then at least 32 key characters |
| `openai_api_key` | `sk-` (optionally `proj-`, `svcacct-`, `admin-`) then at least 20 key characters with a digit; prose such as `sk-learn-…` is not a key |
| `github_token` | `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` then at least 30 letters or digits |
| `github_pat` | `github_pat_` then at least 40 characters |
| `pypi_token` | `pypi-` then a macaroon (`AgE…`, at least 53 characters) |
| `aws_access_key_id` | `AKIA` or `ASIA` then exactly 16 capitals or digits |
| `aws_secret_access_key` | a 40-character value tied to its label (`aws_secret_access_key`, `SecretAccessKey`...); a bare 40-character string never matches |
| `google_api_key` | `AIza` then exactly 35 key characters |
| `bearer_token` | `Bearer` then a value of at least 16 characters with a letter and a digit |
| `url_credentials` | a URL whose user information carries a password (`scheme://user:<PASSWORD>@host`): a password is required (`user@host`, `ssh://git@host` do not match) |
| `credential_assignment` | a label (`password`, `passwd`, `passphrase`, `secret`, `token`, `api key`, `access key`, `secret key`, `private key`, `apikey`, `mot de passe`, `jeton d'accès`, `clé API`), alone or as the last word of a camelCase or PascalCase name (`accessToken`, `clientSecret`, `DBPassword`), **immediately** followed by `=`, `:`, `:=`, `=>` or a full-width colon or equals sign (spaces, tabs and the no-break spaces U+00A0 and U+202F of French typography around it), then a value of at least 8 characters with a letter and a digit or one of `!@#$%^&*+=~?`; an unquoted value may hold dots (a JWT, an OAuth access token), a final dot ends the sentence; a value that begins like a path is not a secret, nor an unquoted value immediately followed by `(` or `[` (a call, an index) |

`MEMORY_V4_TOKEN_FILE=…`, `max_tokens=3000`, `maxTokens: 4096`, `tokenizer: cl100k_base`, `secrets: inherit` and
`password_hash: …` never match (the label is not immediately followed by the operator), nor do hashes, UUIDs and the
work-state ETags; a code reference such as `settings.DB_PASSWORD` or `self.token` has neither a digit nor a symbol.

A text that holds NUL characters is also scanned without them: a UTF-16 or UTF-32 file (PowerShell 5.1 `>` and
`Out-File`, Notepad "Unicode") read as UTF-8 interleaves every ASCII character with NULs, which hides a token from the
rules but not from a reader. From 4.5.0, that view is scanned again with its URL and JSON escapes decoded (UTF-8
for URL escapes, up to U+00FF for JSON; at most three passes). A view only adds findings; what is stored is never changed.

### Placeholders: the closed list (arbitrage S1)

A matched value is not a finding only if the WHOLE value (never the whole text) is one of:

- `<[A-Z][A-Z0-9_]{0,31}>`: a template such as `<TOKEN>`;
- `[A-Za-z0-9_-]{0,12}(?:\.\.\.|\u2026)`: an elided value such as `sk-...` or `sk-…`;
- `x{4,}` and `X{4,}`: `xxxx`, `XXXX`.

Nothing else: `${VAR}`, `%VAR%` and `{{ var }}` are not placeholders (a `password=` followed by one of them is
refused), a URL template with a literal `user:password@` is refused, and the example keys of provider documentation
are refused. Write `<PASSWORD>`, `<TOKEN>` or `xxxx` instead.

### Known blind spots (deterministic by design, pinned by tests)

- a value with no operator after its label (`the password is …`, `--password …`), or on the line after it;
- a label glued to a lowercase word (`userpassword`, `dbtoken`): only a camelCase or PascalCase boundary, or a
  character that is not a letter or a digit, starts a label;
- more than 8 spaces between the label, the operator and the value;
- a generic value made of letters only (a passphrase), holding spaces, holding a non-ASCII letter when unquoted, or
  quoted with a backslash or a quote inside; a value immediately followed by `(` or `[`;
- an AWS secret access key without its label;
- a value that begins like a path (`/`, `\`, `~/`, `./`, `../`, `C:\`), a base64 value that begins with `/` included
  (a label further in that value is seen);
- an unquoted value glued to a placeholder (`password=<TOKEN>…`);
- a URL password holding `/` or `#`, or longer than 256 characters;
- a token glued to a preceding `_`, or split by an invisible character (U+200B);
- a private key whose lines end with a lone CR, or quoted line by line (Markdown `> `);
- a secret split over several fields or several calls, or encoded in base64 or with HTML entities (`&#61;`); a label
  with an accent written in Latin-1 URL encoding (`cl%E9`); NULs written `\u0000` among other JSON escapes; more than three
  levels of URL encoding; inside an encoded URL, a value with a raw `&`, a URL password or a `Bearer` value with a raw
  `+` (a correct encoder writes `%26` and `%2B`, which are read);
- a value cut by `:`, `,` or `;` before 8 characters (a Telegram token, `token=admin:…`); an unclosed quote; an `f"…"`
  string; a type annotation (`password: str = "…"`); emphasis around code (``**`password`**: …``); ANSI colours around the value; a list (`"password": ["…"]`),
  a YAML tag (`!!str …`), an HTML label (`<b>Password</b>: …`), a table cell, a pair `"name": "password", "value": "…"`;
- a file in a legacy 8-bit encoding (cp1252, Latin-1): its accented letters are dropped by the UTF-8 read, so the label
  `clé API` is read as `cl API`; the line of a finding in a UTF-16 file with CRLF line ends counts each CRLF twice;
- a PDF without extractable text;
- the tools outside the guard (above);
- `memory_block_set` in `append` mode (below).

### Known false positives (a refusal; the way out is a placeholder)

- a code identifier holding a digit assigned to a label (an argument `password1`, `token_v2` or a PowerShell
  variable after a password label), a dotted name with a digit (a host such as `vault2.internal` after `secret:`),
  a labelled hex digest, an ARN or an image tag after a label, a variable followed by `&masks[0]` after `token=` in C or PHP,
  a log text that ends with `token:` and a word holding `=`; the same texts once URL-encoded, a search for `token:` and
  a word with an accent in Latin-1, for `token=` and words with a version number, or for `secret:` and words with no
  space after it and a digit; in Markdown, a code label followed by a word with a digit. One finding refuses a whole `memory_ingest` call: a folder of code or of CI definitions can
  be refused for one such line. Replace the value with `<TOKEN>`, or leave that file out (`extensions`).

Not in v2: Slack `xox*`, Stripe `sk_live_`, generic JWT, HTTP Basic credentials.

## The refusal

```json
{"ok": false, "code": "secret_detected", "outcome": "not_started", "retryable": false,
 "catalog": "secret-guard-v2",
 "findings": [{"field": "messages.0.content", "pattern": "github_token"},
              {"field": "files.2", "pattern": "aws_access_key_id", "file": "conf/app.json", "line": 12}],
 "findings_truncated": false,
 "error": "secret_detected: credential-like content refused before any write; ..."}
```

- `field` is the declared path of the argument (`facts.1.facets.0.object`; a free key is `<key>`, never the key);
  `files.<i>` is the i-th text the tool read, with its relative `file` and 1-based `line`; `files.<i>.name` is a
  file NAME that looks like a secret (that name is then never echoed). `pattern` is the rule id.
- 4.4.0 (Lot 4): the code anchors of a fact are scanned like any declared field, at
  `facts.<i>.code_anchors.<j>.path`, `facts.<i>.code_anchors.<j>.symbol` and `facts.<i>.code_anchors.<j>.commit`
  (`memory_add_facts`, `memory_chat_save` and their preflight); when displayed or exported, an anchor is validated
  again, then masked (`code_anchors.render`).
- At most 32 findings, deduplicated by (field, pattern); beyond, `findings_truncated` is true and the scan stops.
- `secret_scan_failed`: the scan could not complete (an internal failure, a nesting deeper than 64); same form, no
  finding: the call is refused (fail-closed).
- Never the value, never an excerpt, in the answer or in a log. The server log keeps one WARNING line with the tool,
  the field paths and the rule ids; never a file name, a line number, a value or a free key.

**A refusal is definitive.** Nothing was stored: no item, block, task, receipt (pending or complete) or change event.
The `request_id` stays free: send a corrected call (each listed value replaced by a placeholder) with the same or a
new `request_id`. Through the relay, the preflight gets the same verdict as the call: the relay returns the server's
refusal with `attempt_outcome: "not_sent"`, `mutation_sent: false`, `automatic_retry: false`; the mutation is never
sent, the relay journal gets no line and nothing becomes uncertain.

A request completed before 4.4.0 whose arguments hold a secret is now refused, not replayed, if it is sent again;
its receipt stays readable with `memory_request_status`. The same holds for a request completed by 4.4.0 or 4.4.1 that
`secret-guard-v2` refuses; any other request of 4.4.x replays as before.

## `memory_ingest`: two passes

1. **Scan pass** (in `_dispatch`, before any write): every eligible file is read once, with the reads of 4.3.1 (POSIX
   by path; Windows below the confined root, by confined reads that never follow a reparse point; PDF text through
   `pymupdf`; UTF-8 with errors ignored), and every text is scanned, with its NUL-free view (a UTF-16 file). The other
   texts the call stores are scanned too: the whole path of a file (its `doc_ref`, a link resolved under HOME
   included) when it holds what the relative name does not, and each note of `skipped` (a file not read, named by its
   path), as `files.<i>.name` after the files read; such a name is never echoed. One finding in any file refuses the
   whole call: not even the clean files are stored.
2. **Write pass** (the handler): it stores exactly the texts the scan pass read, and reads no file again: what is
   stored is what was scanned, whatever changes on disk in between. The answer is unchanged
   (`documents`, `chunks`, `skipped`).

Costs and effects: the texts read are kept in memory until the write pass (the peak memory of an ingest is about
twice the size of the folder's text; 4.3.1 read one file at a time); the relay's preflight reads the files too
(twice in all through the relay); a replay of a
completed ingest reads and scans the files again, so a file changed since can turn the replay into a refusal; on a
warm server in a read-only window, the files are read before the `maintenance_window` refusal. The scan of
`secret-guard-v2` costs 1.5 times that of v1 on a text without escapes and 5 to 10 times with one URL or JSON escape
(the whole text is scanned again in its decoded views): under 3 ms for a message, 9 to 17 s and up to 370 MB more
memory for a document of 8 MiB (measured on one Mac, indicative). Through the relay the files are scanned twice,
each within the call timeout of the relay (`MEMORY_V4_RELAY_CALL_TIMEOUT_S`, 300 s by default). Errors on the path
(`path not found`, outside HOME/`MEMORY_WORKSPACE`, a Windows root outside the perimeter) are those of 4.3.1.

## `memory_migrate_v3`

The v3 log is read once by the scan pass; every string of every record that parses (keys and values, decoded: a
`\u00e9` escape is scanned as `é`, a `\n` as a newline) is scanned and reported at its line of the log. One finding
refuses the whole migration. A line that does not parse is skipped by the migration, stores nothing, and is not
scanned. The write pass migrates the log only if its bytes are exactly the scanned ones; otherwise it answers
`secret_scan_stale` and migrates nothing: run the migration again.

## After sending: a refusal confirmed by the receipt (arbitrage S4, revised in 4.5.0)

A refusal can come only AFTER the relay sent the call in one case: a file read by `memory_ingest` (or the v3 log)
changed between the relay's preflight and the call itself (or the server was upgraded in between). The server stored
nothing and says `outcome: "not_started"`. The relay gives that answer back as it is, then asks the server one question
more, a read: is there a receipt of this `request_id`, in the same store?

- **No receipt, same store: the attempt is closed.** It is journaled `blocked`, the state of 4.4.0, with the mark
  "not executed" (`outcome: "not_started"` in `recent_completed`); for a relay of 4.5.0 it is not counted as
  unresolved, the compact brief has no `unresolved_requests` notice for it, and its `request_id` can be used again. A
  relay or a `doctor` of 4.4.x that reads the same journals ignores the mark: for it the entry stays `blocked`, as
  before, and never resolves an attempt of another relay.
- **Confirmation missing:** this entry stays **`blocked`**, as every one did until 4.4.1. The answer could not be read or has
  no `outcome`, the receipt could not be read, another store answered, or a receipt exists that is not a completed one.
  The notice stays and the relay refuses the same `request_id` (`unresolved_request`).
- A COMPLETED receipt wins over the refusal: an earlier attempt with this `request_id` was executed, and its recorded
  result is given back.

The mutation is sent once in every case: what follows it is a read. Operator procedure:

1. Read the answer of the call: `code: "secret_detected"`, with the `file` and `line` of each finding.
2. Replace each listed value in the file by a placeholder (`<TOKEN>`).
3. Send the call again, with the same `request_id` or a **new** `request_id` (or none: the relay draws one).
4. Only if the entry is `blocked`: check by ID through the relay (`memory_request_status` with that `request_id`). An
   answer `not_found` (`absence_is_not_nonexecution`) means that the server has no receipt, which proves nothing by
   itself; `memory_list_documents` shows whether documents of that call exist. Then use a **new** `request_id`. The
   `blocked` entry and its notice stay. Do not edit or delete a relay journal by hand (`OPERATIONS.md`); retention keeps
   unresolved entries.

A relay older than 4.5.0 leaves every such entry `blocked`, whatever the server.

## Limit: `memory_block_set` in `append` mode (arbitrage S8)

In `append` mode only the appended text is scanned, never the text already in the block. A secret split between the
stored block and the appended text (for example a key header stored before 4.4.0 and its body appended now) is not
seen. To rewrite a block that may hold such a fragment, use `mode: "replace"` (the whole new text is scanned) or
`memory_block_compare_and_set`.

## Mixed versions

| Relay | Server | Effect |
|---|---|---|
| 4.4.0 | 4.4.0 | definitive refusal at the preflight (`not_sent`), as above |
| 4.3.x | 4.4.0 | the relay does not know `secret_detected`: it reports `preflight_unavailable` (`retryable: true`); nothing is sent, but the message misleads |
| 4.4.0 | 4.3.x | no guard: the content is stored as before; a 4.4.0 server declares `write_guards: {"secret_guard": "secret-guard-v1"}` (from 4.5.0 `write_guards: {"secret_guard": "secret-guard-v2"}`) in its capabilities, a 4.3.x one does not |
| 4.4.0 | 4.3.x, then 4.4.0 | a `request_id` sent before the upgrade (stored, its answer lost: `sending`, or `completed`) and sent again after it: the preflight refuses the content, and the relay adds `logical_status_required: true` and a `message`: the refusal concerns this attempt only, the earlier one may have stored the content; read the status of that `request_id` with `memory_request_status` before anything else (same rule when the relay journals are uncertain) |

## The Claude Code stop-nudge hook (arbitrage S9)

A save whose result is a refusal (`"ok": false`, `secret_detected` included) is not counted as a save: the hook may
ask again for a save, which the assistant then sends with placeholders.

## Display and export

`secret_guard.mask(text)` replaces each recognised value by `[secret:<rule id>]` (labels kept, a private key up to
its END marker, an indented one included: YAML, Kubernetes, an indented Markdown block); it is idempotent, and its own
marks are never findings. Stored data are never rewritten. From 4.5.0 it masks what the guard refuses in any view of
the text: a value interleaved with NULs (a UTF-16 file ingested before 4.4.0) or escaped is replaced from its first to
its last character. A key quoted line by line is not recognised, hence not masked.

## Versioning

Rule ids are stable and never reused. Any change of a rule makes a new catalog id, with a new sealed fixture (before
4.4.0 was published, the review of Lot 2 re-sealed `secret-guard-v1` itself: no other `secret-guard-v1` exists);
`CATALOG_SHA256` pins the definition of `secret-guard-v2`, `CATALOG_V1_SHA256` that of v1, kept in the source as the
floor. A stricter guard may only ADD rules, under its own catalog id, never remove one.

Homonym: `v4/tests/secret_guard_430.py` is a pytest plugin that cleans the reports of the native Windows tests; it
has nothing to do with this guard.
