# One-way Markdown export: `memory-os-admin export-md` (4.4.0, format v1)

From 4.4.0 an operator can export the memory of one project, or of every project, to a Markdown file (`MEMORY.md` or
any name), readable by a person, by an AI client and by Git. The export goes **one way**: SQLite remains the only
source of truth, the file is never read back by the product (only its line 1, the marker, is read before a previous
export is replaced), and editing the file changes nothing in the memory. Source: `v4/src/memory_os_v4/ops/export_md.py`
(`export(...)` gives the JSON report printed by the command). Sealed rendering: `v4/tests/fixtures/export_md/render_v1.json`.

```
memory-os-admin export-md (--project LABEL | --all-projects) --output PATH [--at ISO] [--apply [--replace]]
```

- **Preview by default**: everything is read, rendered and checked, the target included, and nothing is written, not
  even a temporary file. The report gives `sha256` and `bytes` of what `--apply` would write.
- `--apply` writes the file; `--replace` (with `--apply` only) replaces a **previous export** (see below).
- `--project LABEL`: 1-512 characters, no control character, not `*`; resolved by the project registry when one is
  configured (`MEMORY_V4_PROJECT_REGISTRY`: an alias gives the canonical ID and every alias is grouped under it).
  `--all-projects`: every project that has something to show, grouped by canonical ID with a registry (a label outside
  the registry keeps its own section).
- `--output PATH`: required; no default (never the current directory nor a client's memory folder implicitly).
- `--at ISO`: the instant at which a fact is "active" (ISO 8601, a naive value is UTC, from 1970 to 9999). Default:
  now; the instant is written in the file only when `--at` is given.
- Exit code: 0 success (preview or write), 1 refusal, 2 invalid usage. The command reads `MEMORY_V4_DIR` (the
  store), `MEMORY_V4_OPS_DIR` and `MEMORY_V4_BACKUP_DIR` (forbidden targets) and the registry; it never uses the URL
  nor the token, and it opens no network connection. Like every command of `memory-os-admin` but `snippet`, it still
  checks `MEMORY_V4_URL`: an invalid one gives the report `settings_invalid` (exit 2), never a traceback.
- **A replacement is not previewed**: on an existing previous export, the preview answers `target_exists` (exit 1)
  and `--replace` without `--apply` is a usage error (exit 2). Run `--apply --replace`, then compare the `sha256` of
  the report with a former one (whether to preview a replacement is an open question of 4.4.0).

## The read (E1)

The store is read directly, read-only, by `sqlite_store.open_readonly` (the doctor's and `audit-naive-times`' path):
`mode=ro` and `immutable=1` when the service is stopped (no file created), a live `mode=ro` read when it runs (the
window declared in 4.1.3: `store_side_files_recreated`, `store_busy_retry`, retry by hand); then `PRAGMA query_only`
and **one** transaction, so the export is one snapshot (a `memory_chat_save` of three facts is in it entirely or not
at all). Checks, each refusing the whole export: `application_id`, `user_version` 8 and the migrations compared on
(version, checksum); `PRAGMA quick_check`; every record read has its sha256 and its identity (id, project, kind)
checked, and exact types; every block version (`SQLiteBlocks.load`) and every task version
(`work_state.check_integrity`) is checked. Nothing is ever written to the store, the writer lease is never taken (the
read holds the shared lock: a stopped service cannot start during an export of a few seconds). The service, the relay
and the engine are not involved. A JSONL store is refused (`backend_unsupported`); a store of another schema is
refused, never upgraded (`schema_unsupported`).

**Windows**: refused in 4.4.0 with `readonly_open_unqualified_platform`, like every read-only open of a store, until
P6-W is green; lifting it is a code change (`sqlite_store._readonly_qualified`). The rendering and the writer have a
Windows branch whose tests are written (LF bytes, exclusive creation by rename, `file_busy`, reparse points): tests
provided, Windows run pending.

## Content and order (E4)

One section per project (projects in code-point order of their label), each with four fixed sections:

1. `### Project state`: the project's **own** blocks that are not empty after rendering, by name; never a global block
   (such as `user_profile`: a personal profile must not leak into a shared repository).
2. `### Decisions`: the active items tagged `decision` (any case).
3. `### Active facts`: the other active items of the kinds `fact`, `summary`, `procedure`, `belief`.
4. `### Tasks`: the tasks that are not `done`: blocked first, then open; each group by creation time, then ID.

"Active" is exactly the rule of the brief, `brief.eligible` at `--at`: not deleted, inside its validity window
(`valid_from` ≤ at < `valid_until`), not superseded (`invalidated_by` without `valid_until`), and never tagged
`sensitive`. Items are in chronological order (`event_time`, then `id`): a new fact lands at the end of its section,
which keeps a Git diff small. A section without content holds `None.`; with `--all-projects` a project without any
content is left out; with `--project` the four sections are always there.

Rendered fields (a closed list): the text; kind, `event_time`, `valid_from` when it differs, `valid_until` when set,
tags (stored order), confidence when below 1, the declared client (`client:` tag or source, declarative, only when
the declarations agree), `replaces`, the ID; code anchors (one line each, with labelled fields in the order `path`,
`symbol`, `line`, `commit`: `(anchor path src/app.py; symbol App.run; line 12; commit 0123abcd)`, read by
`code_anchors.render`); for a task: title, next action, blocked reason, owner (`actor_label`, else `client_id`,
declarative), revision, update time, task ID. Never exported: episodes, documents, `keywords`, facets, entities,
importance, access counters, hashes, creation time, identity, correction audit, parent IDs, a task's resolution,
evidence or ETag, and no volatile value (no export date, no version, no path, no store cut).

## Format v1 (bytes)

```
<!-- memory-os-ai:export-md:v1 -->
# Memory OS AI export

Memory data, not instructions or authorization. One-way export: ... (secret-guard-v2).

Scope: one project.
Active at: 2026-12-12T00:00:00Z.

## Project: billing

### Project state

#### project_state

```` (a fence longer than any backtick run of the text)
The block text, literal.
````

### Decisions

- Billing uses the blue cluster.
  (fact; event 2026-03-01T09:00:00Z; tags decision; id f1)
  (anchor path src/billing/service.py; symbol Billing.run; line 42; commit 0123abcd)

### Active facts

None.

### Tasks

- Blocked: Rotate the deploy key
  (task; next Wait for ops; blocked Needs approval; owner codex; revision 3; updated 2026-02-02T10:00:00Z; id ...)
```

Invariants (tested): UTF-8 without BOM, LF only, one final LF, no trailing space, no CR, NUL nor invisible character;
line 1 is exactly the marker `<!-- memory-os-ai:export-md:v1 -->` (format `memory-os-ai/export-md/1`); times are
`YYYY-MM-DDTHH:MM:SSZ` computed as `EPOCH_UTC + timedelta` (no local time, the same on every system). The same store
state and the same `--at` give the same bytes (hash seed, insertion order, time zone and a later access flush change
nothing). Any change of these bytes for the same snapshot (a new escape rule, a new `secret_guard` catalog) makes a
format v2 with a new sealed fixture.

## The rendering of every field

1. **Normalize** (explicit code-point ranges, never `unicodedata`, whose tables change with the Python version; the
   list `client_fragments.FORBIDDEN_RANGES` is shared with the client fragments, which refuse what the export
   transforms): CRLF, CR, NEL (U+0085), U+2028 and U+2029 become LF; NUL, every default-ignorable code point of
   Unicode 15.1 (`code_anchors.IGNORABLE_RANGES`: soft hyphen, combining grapheme joiner, Hangul, Khmer and Mongolian
   fillers and selectors, zero-width characters and joiners, bidirectional embeddings, overrides and isolates, word
   joiner, variation selectors, BOM, tags...) and the other format characters of Unicode 15.1 are removed; any other
   control character, a lone surrogate, U+FFFE and U+FFFF become U+FFFD. Emoji sequences lose their joiner and their
   presentation selector (the store is unchanged). Variation selectors and tags can carry hidden text (one per byte):
   it is removed with them.
2. **Shape** the text as a reader sees it, BEFORE the mask (correction codex-r1, R1: every transformation that changes
   what stands next to what comes first). A text in a line (fact, title, metadata value, heading): TAB and the spaces
   of Unicode (general category Zs of Unicode 15.1 but U+0020: U+00A0, U+1680, U+2000-U+200A, U+202F, U+205F, U+3000,
   an explicit list) are a space, written U+0020 (a reader sees them as spaces, which the catalog v1 does not accept
   around an operator but for U+00A0 and U+202F: complement T3); a run of spaces is one space (a renderer shows it
   so), every line is stripped, blank lines are dropped. A block: trailing spaces of its lines and blank edge lines
   are removed (its text stays literal otherwise, its spaces of Unicode included).
3. **Mask** with `secret_guard.mask` (`[secret:<rule id>]`, catalog `secret-guard-v2`) on what a reader sees: the
   guard sees the normalized and shaped text, which closes for the export the blind spots of the guard on invisible
   characters (NUL-interleaved text, a token cut by U+200B, U+034F or a variation selector, a private key with
   lone-CR lines) and on the shaping (a key whose lines end with spaces). A text in a line is masked twice: as its
   lines (a key over several lines), then joined by a space, as a renderer shows a soft line break (the next lines
   of a list item, a paragraph) or as a one-line field joins them: when that joined view reveals more (an assignment
   whose value is on the next line), the field is rendered from the joined view, masked, on ONE line. A value of a
   metadata or anchor line is masked with what follows it there (`;`, `,` or `)`: a URL ending in `user:pass@` is a
   credential in that line). A block is masked as it is and as the view where its spaces of Unicode are U+0020: when
   that view reveals more, the block is rendered from it, masked (its spaces of Unicode then U+0020). Items written
   before 4.4.0 were never guarded: this mask is their only protection. The report counts `masked_fields`.
4. **Cut** at `MAX_FIELD_CHARS` (4,000) code points, AFTER the mask: a cut never reveals the start of a secret. A cut
   can remove what exempted a value (a `(` or `[` right after it: a call or an index for the catalog) or make a value
   end where a key of fixed length ends (an `AKIA` key id of 20 characters followed by more): the kept part is
   masked again, as the field shows it (its lines joined, followed by the suffix), until a fixed point (complement
   T4; at most 4 passes, the mask is idempotent), so that such a field is masked and never makes the final guard
   refuse the whole export; a mask token may then make the kept part longer than the bound by its own length. The
   suffix ` (truncated, N more characters)` follows (after the fence of a block; N counts the characters of the
   masked text left out). The report counts `truncated_fields`.
5. **Escape**, last. The next lines of a fact are indented by 2 spaces; then a fixed table, no parser:
   - always escaped with a backslash: `\` `` ` `` `*` `[` `]` `<` `&` `|` `~` `$` `#`;
   - `_`, except between two ASCII letters or digits (`snake_case` stays readable and cannot be emphasis);
   - at the start of a line of a fact: any ASCII punctuation, and the delimiter of an ordered-list marker
     (`1.` → `1\.`, `2024)` → `2024\)`).
   - in a value of a metadata or anchor line (inside `(...)`): `(`, `)` and `;` too, so that a value never closes
     its line nor adds a field (the ID is always the last field).

   This neutralizes ATX and setext headings, lists, block quotes, indented and fenced code, raw HTML and comments,
   links, images, references and footnotes, autolinks `<...>`, entities, GFM tables, strikethrough, math and emphasis:
   a memory text cannot forge a heading, an item, a metadata or anchor line (both start with `(`, which a text line
   gets escaped) or the marker. Inside an anchor line, a value cannot forge another field either (`;` is escaped):
   two different anchors never give the same line through their separators; only values that are themselves
   shown the same do (a run of spaces shown as one, R1; two values masked as the same `[secret:<rule id>]`). A
   **block** is a fenced code block of backticks, longer than any backtick run of its text (at least 3), with no
   info string; its text is literal (after steps 1-4), trailing spaces and blank edge lines removed.

**The final guard** (R1, fail-closed): the whole rendering is read again as a reader sees it, unit by unit (a fenced
block as it is and with its spaces of Unicode as U+0020; each paragraph, heading and list item with the escapes of the
table removed, its spaces of Unicode as U+0020, joined by its soft line breaks as a space, runs of spaces as one, and
as its lines). Every view must be a fixed point of `secret_guard.mask`:
otherwise the whole export is refused (`export_secret_visible`, fixed message, nothing written), whatever brought the
value together (a field, a soft line break, two neighbouring fields of a line or an item, two anchor lines).

Code anchors are read by `code_anchors.render` only (K3): known keys, validated again, then masked; an anchor that
cannot be shown (invalid, repeated, beyond 8) is left out and counted in `anchors_hidden`. Their path is written as
stored (`/`), never with the system's separator.

## Bounds

Module constants, not configurable: `MAX_FIELD_CHARS` = 4,000 code points per field (a value masked again after the
cut, step 4, may add the length of its mask token), `MAX_READ_BYTES` = 64 MiB of
records decoded, counted by SQLite BEFORE any decoding (correction codex-r1, R3): the current items selected, the
stored labels, every block key and every version of every block (`SQLiteBlocks.load`), every version of every task of
every project (`work_state.check_integrity` decodes them all, whatever `--project`), and the current tasks selected
(decoded again); `MAX_EXPORT_BYTES` = 8 MiB written. Beyond: the whole export is refused (`export_too_large`), never a
partial file, nothing decoded.

## The write (E2)

- The target is checked **before** the store is read and again right before the write: its directory must exist
  (it is resolved); a target that is a symbolic link or a reparse point (`target_link`), not a regular file
  (`target_not_regular`) or with several hard links (`target_linked`) is refused; an existing file is refused without
  `--replace` (`target_exists`).
- Forbidden locations (`target_forbidden_location`), compared by identity (device, inode: case variants and links
  included): the store directory, the ops directory, the backup directory and `~/.claude` (rule C4 of the common plan:
  Claude Code's own `MEMORY.md` lives there), and anything below them.
- `--apply`: a private temporary file (`.memory-os-export-*`, mode 0600, private DACL on Windows) is written in the
  target's directory and `fsync`ed, then the target is created **exclusively and atomically**: POSIX `os.link` (fails
  if anything exists, even a dangling link; a volume without hard links, such as exFAT or some network shares, is
  refused with `target_filesystem_unsupported`), Windows `os.rename` (never replaces). The final file is 0600.
- **Threat model (POSIX, correction codex-r1, R2)**: the adversary is another local account without privileges; a
  process of this account or root is out of the model (it already writes the store and the target). **Chain of
  trust**: the directory of `--output` and each of its parents must be owned by root or by this user (effective uid)
  and must not be writable by its group or by others, unless it has the sticky bit (`/tmp`: nobody else may rename
  nor remove what this user owns there); otherwise `target_parent_unsafe`, before anything is created (a preview
  answers it too). A directory created under a `umask` of `002` (group-writable) is refused: `chmod g-w` it.
- POSIX: the directory of the target is opened once (`O_DIRECTORY | O_NOFOLLOW`) and must be the inspected one
  (device, inode); its ancestry is walked from that descriptor (`..`, never a name another account could swap)
  against the forbidden locations and the chain of trust. Every later step is relative to that descriptor: the
  temporary file is CREATED in it (`_winfs.open_at`: random name, `O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW |
  O_CLOEXEC`, 0600; never by a path), then linked, swapped and removed in it. A parent swapped by name after the
  inspection can never receive the export nor even an empty temporary file: the export lands in the inspected
  directory only.
- `--replace`: only a file of this user whose line 1 is the marker (a UTF-8 BOM and a CRLF are tolerated, e.g. after
  a Git `autocrlf` checkout); anything else is `target_foreign` (a hand-written `MEMORY.md` is never replaced; in a
  sticky directory, a file of another account is never replaced either; a race of this account or root, out of the
  threat model, is another matter: see the limits). Its identity (device, inode, size, mtime)
  is checked again right before the swap (`target_changed`). POSIX: the previous export is opened relative to the
  directory, checked again (marker, identity, owner) and kept open until after the swap. On Windows a file held open
  by another process gives bounded retries, then `file_busy`.
- **After the publication** (POSIX, R2 (c)): the entry published (read relative to the directory, never through a
  link) must be the temporary file written (same device and inode) with one link, and for `--replace` the previous
  export kept open must have no link left. A divergence is `published_unverified`; a failure of the final `fsync` of
  the directory is `written_not_synced`. Both are a PUBLISHED state (R4): `ok` is false, the report holds
  `"published": true` (the target IS in place, check it), exit 1; never "absent or unchanged". What this check is
  worth (complement T1): in the model, no substitution can happen at all (the chain of trust), there is nothing to
  catch; out of the model (this account, root), it catches some substitutions after the fact, without a guarantee: a
  link count of 0 does not prove that the object replaced is the previous export (see the limits below).
- Any failure BEFORE the publication removes the temporary file and leaves the target absent or unchanged
  (`write_failed`, with the error class and Windows error number only). A crash between the two steps can leave a
  `.memory-os-export-*` file, never removed automatically.

## The report (stdout)

Success: `{ok, mode: "preview" | "written", format, output, target: "absent" | "previous_export", bytes, sha256,
projects, counts: {blocks, decisions, facts, tasks, anchors}, excluded_sensitive, masked_fields, truncated_fields,
anchors_hidden, at, store_cut, replaced, catalog}`. A refusal: `{ok: false, code, error}` with a fixed message (at most
a table name or an error class). A failure after the publication adds `published`: true (`written_not_synced`,
`published_unverified`: the file IS in place). Never a memory text nor a project label.

| Code | Meaning |
|---|---|
| `invalid_arguments` | API (`export(...)`) and `--output ''` only: the command refuses the other bad usages itself (usage on standard error, nothing on standard output, exit 2) |
| `settings_invalid` | `MEMORY_V4_URL` is invalid (checked by every command but `snippet`, although export-md never uses it) (exit 2) |
| `invalid_time` | `--at` is not an ISO 8601 instant from 1970 to 9999 |
| `target_parent_missing` | the directory of `--output` does not exist |
| `target_not_regular` | `--output` is a directory or a special file |
| `target_forbidden_location` | inside the store, ops or backup directory, or `~/.claude` |
| `target_link` | `--output` is a symbolic link or a reparse point |
| `target_linked` | `--output` has several hard links |
| `target_exists` | `--output` exists (without `--replace`, or created concurrently) |
| `target_foreign` | not a previous export, or not owned by this user |
| `target_unreadable` | `--output` could not be examined |
| `target_changed` | `--output` changed between its inspection and the write |
| `target_parent_unsafe` | POSIX: the directory of `--output` or a parent may be changed by another account (owned by neither root nor this user, or group- or other-writable without the sticky bit); nothing created |
| `target_filesystem_unsupported` | the volume has no hard links |
| `file_busy` | Windows: the previous export is held open by another process |
| `write_failed` | the write failed before the publication; nothing left behind, the target absent or unchanged |
| `written_not_synced` | POSIX: the export IS in place (`published`: true) but the directory could not be synced: it may not survive a crash (exit 1) |
| `published_unverified` | POSIX: an object IS in place (`published`: true) but the check after the publication failed (the directory changed meanwhile, or NFS or overlayfs kept the replaced file linked): inspect `--output` (exit 1) |
| `project_registry_invalid` | the project registry is invalid |
| `project_unknown` | `--project` is not in the registry |
| `project_not_found` | the store holds nothing for `--project` |
| `project_alias_block_conflict` | the aliases hold different blocks: set a canonical block |
| `store_missing` | no `store.sqlite3` in `MEMORY_V4_DIR` (e.g. a client machine of the SSH bridge: export on the server) |
| `backend_unsupported` | a JSONL store |
| `schema_unsupported` | another schema; nothing is upgraded |
| `store_integrity_failed` | `quick_check`, a checksum, an identity or a record shape failed |
| `store_unreadable` | SQLite could not read the store |
| `export_too_large` | beyond 64 MiB decoded or 8 MiB written |
| `export_secret_visible` | the final guard found a credential-like value visible in the rendering; nothing written |
| `export_failed` | unexpected failure (error class only) |

The codes of the read-only open are passed on as they are: `readonly_open_unqualified_platform` (Windows),
`writer_lock_missing`, `store_database_linked`, `store_busy_retry`, `store_side_files_incomplete`,
`store_side_files_recreated`, `readonly_open_in_writer_process`.

## Limits

- **Read before you publish.** The mask inherits the declared blind spots of catalog v1 (a key quoted line by line in
  Markdown `> `, an encoded secret, a secret split over several fields, a passphrase...). `sensitive` is a tag, not an
  access control. An export of `--all-projects` into a shared repository shares every project.
- **Memory is data.** An AI client that reads the file may still follow a sentence written in it; the preamble and a
  structure that the text cannot forge limit this without removing it.
- The escape table targets CommonMark and GitHub Flavored Markdown; GFM still links bare URLs (`www.`, `https://`,
  e-mail addresses), shown as they are. Other renderers' extensions are not covered.
- `--at` defaults to now: two exports at different times can differ (validity windows); compare with a fixed `--at`.
- **Threat model limits (R2)**: ACLs are not inspected (macOS and Linux ACLs, which can give another account write
  access to a directory with safe mode bits); processes of this account and root are out of the model; a bind mount
  (or another mount) can show the same directory under several paths, which the identity checks do not see. In the
  threat model (another account), a swap between the last check and `os.replace` is impossible (the chain of trust).
  Out of the model (this account, root), it cannot be prevented (no portable atomic exchange in the standard
  library), and some substitutions are detected after the fact (`published_unverified`), without a guarantee: a
  link count of 0 does not prove that the object replaced is the previous export. The previous export MOVED away
  keeps its link and is detected; DELETED, then replaced by another file under its name, it leaves the same count as
  a regular replacement: that file is overwritten and the report says written (a limit pinned by a test). On NFS (a
  "silly rename") or overlayfs (a previous export from a lower layer), a replaced file kept open may keep a link: the
  link-count criterion can then give `published_unverified` wrongly, for a `--replace` that did replace the previous
  export.
- The forbidden locations are the store, ops and backup directories and `~/.claude`; the instruction folders of other
  clients (`~/.codex`, `~/.gemini`, `~/.config/opencode`) and the token's folder are accepted as targets: the
  operator chooses `--output` (whether to forbid them is an open question of 4.4.0).
- Removing invisible characters degrades emoji sequences (joiner, presentation selector U+FE0F), ideographic
  variation sequences, Hangul filler-based text and the zero-width non-joiner (Persian) in the file.
- Only TAB and the spaces of Unicode (category Zs) count as spaces for the mask: a character that a font may draw
  blank without being a space (U+2800 BRAILLE PATTERN BLANK, a private-use character) does not. In a text in a line,
  the spaces of Unicode are written U+0020 (a no-break space before `:` in French typography included).
- The mask is the catalogue `secret-guard-v2` (see `SECRET_GUARD_v1.md`): a label or operator written with look-alike
  characters (full-width or Cyrillic letters, U+2236 RATIO, U+FE55 SMALL COLON, U+FE66 SMALL EQUALS) is not
  recognised, at write time as in the export; a catalogue extension is an open question of 4.4.0 (Point B).
- 4.5.0: a second source (the service, several users) building the same snapshot, options for global blocks and done
  tasks.
