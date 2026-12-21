# Formal models of Memory OS ai

**What this is.** Small executable models, written and proved in Lean 4, of three mechanisms of Memory OS ai, and a bench
that plays the same random traces in the models and in the real Python code.

> **Models proved in Lean; Python code compared with the models.**

The theorems are about the models. They do not prove the Python code: the link between the two is a comparison on many
traces, which can find a difference and cannot exclude one. Nothing here ships in the wheel or in the sdist.

| File | Models | Python code it is compared with |
|---|---|---|
| `MemoryOS/Requests.lean` | one durable receipt per (scope, request id), retention of implicit receipts | `memory.py` (`_sql_mutation`), `sqlite_engine.py` |
| `MemoryOS/WorkState.lean` | tasks, blocks, ETags, compare-and-set, `memory_request_status` | `work_state.py`, `sqlite_engine.py`, `server.py` |
| `MemoryOS/Temporal.lean` | validity windows, `replaces`, single-valued identities, the view at a date | `fact_updates.py`, `memory.py`, `temporal.py`, `retrieval.py` |
| `MemoryOS/Guard.lean` | the walk of the arguments, the scan loop and the refusal of the secret guard, with **simplified patterns** | `secret_guard.py` (structure only) |
| `Replay.lean` | reads a trace, calls the models, prints the answers (no proof) | `conformance/bench.py` |

`model.json` lists the public theorems, the witness of each one, and the SHA-256 of every modelled Python function.

## The theorems

Each one has a *witness*, checked by Lean: a concrete case of the model in which the theorem applies. Five are true **by
construction** (marked so below): they follow from the very definitions of the model, and what they are worth comes from
the bench, which compares those definitions with the code.

### Requests and receipts

- `replay_while_receipt_exists`: as long as the explicit receipt is in the store, the same request with the same id gives
  back the recorded answer, changes nothing and does not run again.
- `explicit_receipt_persists`: the retention of implicit receipts (256 in the product) never removes an explicit one.
- `exact_replay`: hence, after an acknowledged request and anything else, sending it again gives the same answer.
- `request_conflict_on_divergence`: same id, content with another fingerprint: refused, whatever happened in between.
- `not_done_changes_nothing` (by construction): a conflict, an exception or a fault before COMMIT leaves the whole state
  unchanged. That SQLite really rolls back is an assumption.
- `receipt_sequence_increases`: receipt numbers strictly increase and are never reused, evictions included.
- `implicit_receipts_bounded`: there are never more implicit receipts than the limit.
- `loading_answers_from_receipts_only` (by construction): while the engine is still loading, a mutation is answered from
  its receipt only; without one it is refused, and nothing changes either way.
- `never_applied_twice`: after an acknowledged request, whatever happens next, physical purges included, the same request
  never runs again: it gets its first answer back, or `request_purged` once that answer was purged. A purge never removes
  a receipt: that is how the purge is modelled (it blanks them), and the bench compares it with `purge_rows`.
- `divergence_never_applied`: the same id with another content is never applied either: `request_conflict` or
  `request_purged`.

### Tasks and blocks

- `refusal_changes_nothing`: a refused operation leaves every task and block as it was.
- `submitted_refusal_keeps_domain`: same through the request layer; the refusal itself is recorded in a receipt.
- `no_lost_task_update`: an accepted update adds one version on top of the version whose tag the caller held, and touches
  nothing else.
- `no_lost_block_update`: same for a block written by compare-and-set.
- `stale_task_tag_refused`: a tag older than the current version is refused, now and in every later state; of two writers
  holding the same tag, only the first wins.
- `legacy_set_never_overwrites`: with compare-and-set enabled, `memory_block_set` never replaces an existing block.
- `reachable_is_wf`: in every reachable store, revisions strictly increase, a task never changes project, a blocked task has
  a reason and a next action, a done task has a resolution and evidence.
- `history_is_append_only`: no committed version is rewritten or removed, between two physical purges.
- `purged_stores_are_wf`: a project purge keeps every rule of `reachable_is_wf`.
- `old_epoch_tags_refused`: a tag issued before a purge is never accepted after it, even for a task created again under the
  same id or a block given a freed sequence number: the epoch of the purge is part of every tag.
- `block_tag_identifies_version`: two block versions never share a tag, even between the global scope and a project named
  `global`, whose tags spell the same scope.
- `reopened_task_keeps_its_resolution`: current behaviour, modelled as it is: a reopened task still shows the resolution and
  the evidence of its closing, unless the call changes them.
- `done_needs_explicit_reopen`: a done task changes status only with `reopen: true`, and only to `open`.
- `completed_status_means_replay`: when `memory_request_status` says `completed`, sending the call again would replay that
  very answer.

### Validity windows

- `ends_never_reopen`: whatever the modelled writes do later (add, forget, sweep), the end of a fact never moves later and
  never disappears, and a forgotten fact stays forgotten. The model of facts has no purge: a physical purge (Lot 5) erases
  facts, so this holds between two purges.
- `no_replacement_cycle`: following "replaced by" or "closed by" links never comes back to the same fact.
- `single_states_are_disjoint`: two live facts of one single-valued identity with **different starts** are never valid at the
  same instant.
- `view_shows_one_state`: at any date, the facts shown for one single-valued identity all begin at the same instant.
- `view_ignores_storage_order` (by construction): the SET of facts shown at a date depends on the stored records, not on
  their order; the order in which they are listed does.
- `past_views_are_stable`: adding a fact that begins at `s` changes no view at a date before `s`.
- `forget_only_removes`: forgetting a fact removes it from the views and does nothing else.
- `consolidation_sweep_is_idle`: the supersession sweep of a consolidation finds nothing to do on facts the engine wrote.
- `windows_are_not_empty`: every fact written by the modelled writes, from an empty memory, is valid at least at its own
  start (a call that would store an empty window is refused, `empty_validity_window`). A store written by 4.4.1 may still
  hold empty windows: nothing rewrites them.

### Secret guard (structure, with simplified patterns)

- `attempts_are_linear`: the scan of a text tries a rule at most once per position, plus one.
- `total_cost_is_linear`: the cost is linear **if** one attempt has a bounded cost; `nested_rejected_labels_cost` shows what
  happens otherwise.
- `hit_is_accepted`: a finding is a real match of the rule.
- `after_label_misses_only_inside_labels`: when the scan resumes after a rejected label, it can miss only a candidate that
  begins inside that label (witness: the rule `Overlap`, whose labels overlap).
- `accepted_text_has_no_secret`: with labels that do not overlap, a text let through holds no match at all.
- `clean_means_no_rule_fires`: a call let through was read completely, and the scan finds nothing in any of its strings or
  views.
- `scan_error_is_a_refusal`: a scan that cannot complete never lets the call through.
- `refused_write_changes_nothing` (by construction): a refused call writes nothing.
- `refusal_does_not_reveal_the_value` (by construction: the answer has no field that can hold a text): the answer depends
  only on where and which rule; two different secrets at the same place give exactly the same refusal.
- `more_rules_refuse_more`: adding rules to a catalog never lets more through.
- `v2_keeps_the_v1_floor`: IN THE MODEL, a rule that keeps its v1 `look` (what it recognizes and accepts) and only adds a
  second scan never refuses less. The product's catalog v2 is not entirely such a rule: `url_credentials` changed its
  acceptance on purpose, and no longer refuses the guard's own marks in a URL (`https://[secret:github_token]@host`), which
  v1 refused. That declared exception is outside this theorem.
- `v2_rule_misses_only_inside_labels`: with its second scan, which resumes after each label, a v2 rule lets through only a
  candidate that begins inside the label of a rejected one; with labels that never overlap, nothing it accepts. The rule
  `Overlap` (`BA=c12`) shows that such a miss really happens.

The bench compares the product's composition of the two scans (`Rule.first`, `Guard.findings`, the NUL-free view) on the
simplified rules of `Guard.Toy`; the second scan of these toy rules is written in the bench. The product's own second scans
(`_assignments`, `_bearers`, `_elided_keys`) and its decoded views (URL and JSON escapes) are not compared with the model.
**Nothing in Lean proves that the guard runs in linear time.** `attempts_are_linear` counts attempts, not their cost, and
`nested_rejected_labels_cost` shows a naive resumption after each label whose cost grows faster than the text (13 then 34,
and 25 then 116, for 4 then 8 repetitions). The linearity
claimed for catalog v2 (Lot 1) rests on its own tests.

## Limits that the models make visible

Statements about the current behaviour, each one proved on an example:

- `evicted_implicit_receipt_runs_again`: idempotence holds while the receipt exists. An evicted implicit id is unknown again.
  No tool returns such an id.
- `null_and_absent_share_a_fingerprint`: in a task patch, `resolution: null` and no `resolution` (also `owner` and
  `blocked_reason`) mean different things but have the same fingerprint: with a reused id the second call replays the first
  answer instead of being a `request_conflict`.
- `recorded_refusal_is_replayed`: a refusal completes its receipt, so the same id replays the refusal later.
- `status_is_stricter_than_replay`: the same call with its defaults written out replays, but its status is `conflict`.
- `legacy_truncates_where_cas_refuses`: `memory_block_set` cuts a long text, compare-and-set refuses it.
- `equal_starts_coexist`: two states of one identity with the same start are both valid.
- `empty_window_refused` (4.5.0): what 4.4.1 accepted, a fact without identity nor `replaces` ending before it begins, is
  now refused, before its id is even looked at.
- `forgetting_the_successor_leaves_a_hole`: forgetting the fact that closed another one does not reopen it.
- `rejected_label_hides_a_secret`: a scan that resumes after the whole rejected match (the v1 floor) misses a secret inside
  it; the second scan of v2 finds it (`witness_floor`).
- `nested_rejected_labels_cost`: a scan that resumes after each rejected label can read the same tail many times.
- Tags: a string that begins with `w1:` is judged by its second field alone (`identity_changed` for `w1:` or `w1:zzz`); the
  model's `alien` tags say so, and the bench sends them.

## What is not modelled

- Python itself, `json`, SQLite (that COMMIT is atomic and durable, and a rollback complete, is assumed), file system, locks,
  several processes, several threads. A COMMIT whose outcome is unknown is out of the model.
- SHA-256: two different contents are assumed to have different digests.
- The JSONL store, which is not atomic, and the relay: its local journal and its `not_started` closing (Lot 2).
- The start of the server itself (`startup`): the bench only puts it in its "loading" state, then the product's
  `_receipt_first` and `_ReplayOnly` answer.
- The purge command around its rows: the registry, its files, backups, the gate at the next opening, `--resume`. A purge
  is modelled for one whole project; purges of named items are not.
- Who calls (`authorization`), receipts read from another project, access counts, telemetry.
- The order of items with equal scores in a ranking (contract § 3.5): only its basis is checked, creation dates that
  strictly increase in the order of the writes.
- A date guessed from the text of a fact: every trace gives the date.
- Clocks, timestamps, `stale`, duplicate-title warnings, cursors, project aliases, the change journal.
- Floating-point times, NaN, date parsing, time zones. Times are integers in the model and whole days in the traces.
- Calls that add several facts at once, previews and controlled corrections, deduplication by `memory_consolidate`.
- The `entities` of a fact: `duplicate_compatible` requires the same set of entities, the model ignores them and the bench
  gives every fact the same one.
- A clock ahead: `_created` follows a creation date at most `FUTURE_CREATION_S` (60 s) ahead of the clock; beyond, the next
  call starts again from the clock. That choice is made once per call (`_one_creation_clock`), so the dates of one call
  strictly increase in any case; "creation dates strictly increase in the order of the writes", across calls, holds only
  without such a date, which the bench never makes.
- The Python code outside the fingerprints of `model.json`: a change there does not ask for a review. The sealed vectors
  of the test suite and the bench, played at every run of the CI, catch what changes the answers (`READ_OPERATIONS`, which
  later statements extend, is fingerprinted with its whole module).
- Ranking and search, beyond the filter that decides whether an item may be shown at a date.
- The regular expressions of the secret guard. They are covered by the tests of the guard only.

## Axioms

No axiom is added. `check_formal.py` compiles every file, `Replay` included, and reads the `.olean` files that come out: Lean's
own record of every declaration, whatever the source looks like. That covers the private, internal and `unsafe` ones, used or
not. The reader (`olean.py`) knows one version of one format, walks the file from its first byte to its last, and refuses a
size, a pointer, a header or a kind of declaration that it does not know. It does not judge the meaning of every object nor
every unused byte: whether the proofs hold is Lean's own verdict (`leanchecker`), not the reader's.

- No declaration is an axiom or an `opaque` (which is what `partial` makes). The only unsafe ones are the copies
  (`_unsafe_rec`) that the compiler keeps of recursive functions, for itself.
- None has `implemented_by` or `extern`, and a module that stores anything of an unknown kind (`csimp`, `export`, a
  parser...) is refused. So what `Replay` runs is what was proved, as far as the compiler of Lean and the replacements made by
  Lean's own library are trusted.
- `leanexport` follows each of them, by name, down to its axioms, and `#print axioms` answers for each one a source can name:
  only `propext`, `Classical.choice` and `Quot.sound`, the three axioms of Lean's own library. `leanchecker` then has the
  kernel accept every declaration again.
- At each run a canary, a small file with one of each forbidden thing, must be reported entirely; otherwise the check fails.
- The sources are also searched as plain text for the words that would do any of this, and for those that change an option,
  run code or define syntax while compiling. Comments and strings count: nothing is parsed, so nothing can hide a word. Any
  `.lean` file that is not compiled is refused. This comes first: while a source is refused, nothing is compiled, neither by
  `check_formal.py` nor by `conformance/run.py`.

With a full Lean, as in the CI job, Lean itself also reads `implemented_by` and `extern` again (`import Lean`). **That second
reading has not run yet**: the local copy used to write these proofs cannot import Lean, and the job has never run on GitHub.
The tests play it with a stand-in. No Mathlib.

## Running it

Lean is pinned in `lean-toolchain`. The scripts never download anything; they look for `lean` in `$LEAN`, in the untracked
one-line file `formal/.lean-path`, then in `PATH`.

```sh
python formal/check_formal.py                                      # proofs, axioms, fingerprints
python formal/conformance/run.py --traces 2000                     # a short comparison
python formal/conformance/run.py --traces 100000 --mutants         # the long run
```

`check_formal.py` ends with 0 only when all of it was checked; 1: a problem; 3: no `lean`, so neither proof nor axiom was
checked; 4: everything holds, but this Lean could not `import Lean` for the second reading above (`MEMORY_OS_FORMAL_FULL=1`
makes that a problem).

`conformance/run.py` needs the Python package importable (`PYTHONPATH=v4/src`) and opens real SQLite stores in temporary
directories, lexical profile, without a server. `--mutants` also installs deliberate faults of the Python code, in memory, one
at a time: every one must be detected. The models do not hold everything an answer says (dates, the epoch of an accepted
call's ETag): the bench keeps the first answer of every explicit receipt, whole, and any replay must give it back field by
field; one family of traces replays answers after the purge of another project. `vectors_v1.json` holds a few traces with the
answers of the models; the test suite replays them in Python without Lean.

## When `check_formal.py` says "model to review"

A modelled function has changed. Read the change, correct the model and the theorems if the behaviour changed, run the long
comparison, then record the new fingerprints with `python formal/check_formal.py --accept-sources`.
