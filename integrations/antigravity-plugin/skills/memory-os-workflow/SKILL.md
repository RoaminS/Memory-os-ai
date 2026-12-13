---
name: memory-os-workflow
description: >-
  Use this skill when managing project memory, recording or superseding dated
  architecture decisions, running bi-temporal (at_time) queries, coordinating
  compare-and-set (CAS) work tasks, explaining the local dashboard, or guiding
  the user to share the same local Memory OS AI store across Antigravity,
  Claude Code, Codex, Cursor, and VS Code.
---

# Memory OS AI Workflow Guide

Use this runbook for structured multi-session recall, explicit decision supersession, CAS task handoffs, the local dashboard, and moving from this plugin's private store to a local store shared with other assistants.

## 1. Start a Session Cleanly

1. Determine the active project identifier (usually the repository or workspace directory name).
2. Call `memory_session_brief`:
   - `project`: explicit project name
   - `focus_query`: 3–10 words describing the current task
3. If the user asks about a past milestone or how a decision evolved:
   - Call `memory_timeline` for chronological history with supersession links;
   - Or call `memory_search` with `at_time` (ISO date such as `2026-10-02`) to reconstruct what was true at that point in time, plus optional `queries` / `hypotheses` for multi-hop recall.

## 2. Record & Supersede Decisions

When a technical choice, constraint, or verified result is settled:

1. Call `memory_chat_save` (or `memory_add_facts`) with:
   - `project_label` (or `project`): explicit repository/project name;
   - `summary`: concise one-line headline;
   - `facts`: atomic ADD-only statements, each with an explicit subject, absolute date (`event_time`), concrete rationale/metrics/paths, and 3–8 lowercase `keywords`.
2. When replacing an earlier decision:
   - First retrieve the superseded item's exact `id` via `memory_search` or `memory_timeline`;
   - Pass `replaces: ["<old_item_id>"]` on the new fact with a later `valid_from` / `event_time`.
   - Never assume text similarity replaces an old fact automatically.
3. Never store API keys, tokens, passwords, private keys, or raw credentials. The write guard (`secret_guard`) refuses credential-like content before any write with `secret_detected`, naming the field and the rule, never the value: the refused call stored nothing. Replace the value with a placeholder such as `<TOKEN>` and save again; never encode or split a secret. A secret stored earlier must be rotated at its source: `memory_forget` only hides it.

## 3. Coordinate Shared Tasks with Compare-and-Set (CAS)

For work items that span sessions or assistants:

1. Inspect current tasks with `memory_task_list` or `memory_task_get`.
2. Create a new tracked task with `memory_task_create` (explicit `project`, clear title/state, optional idempotency `request_id`).
3. Before updating an existing task, read its current revision and pass it to `memory_task_update` (or preview impact first with `memory_task_preview`). If another session updated the task concurrently, CAS rejects the stale write instead of silently overwriting it.
4. For core project blocks (`project_state`, `working_rules`, `user_profile`), prefer `memory_block_get` followed by `memory_block_compare_and_set` for safe concurrent updates.

## 4. Verify Engine Health

Call `memory_status` to inspect item counts by kind, the active retrieval profile (`lexical` or `semantic`), the store backend (`sqlite_s1`), and the data directory. In its `capabilities`, `write_guards` names the write guard in force and `mcp_app` describes the dashboard resource.

## 5. The Local Dashboard (MCP App)

When the Antigravity app announces MCP Apps support to the server, the server also lists `memory_open_dashboard`:

1. The user opens the dashboard from the side pane "+" menu or the left sidebar of the app. Call `memory_open_dashboard` only when the user asks to open or see it.
2. Its views are Facts (with a Decisions filter and an "As of" date), Tasks, and Timeline. With this plugin's project `*`, Tasks and Timeline ask for a project.
3. It changes memory only by compare-and-set: a task through `memory_task_update`, a fact forgotten (soft-deleted) through `memory_forget` with `expected_revision`; a stale revision changes nothing. Credential-like text in facts is masked on display; task texts, and the reasons in a task's history, are shown as stored.
4. Without that support the tool is not listed: answer with `memory_search`, `memory_task_list`, and `memory_timeline` instead.

## 6. Sharing Memory Across Multiple Local Assistants (Optional Upgrade)

By default, this Antigravity plugin launches a self-contained local `stdio` server whose SQLite store in `${PLUGIN_DATA}/store` belongs to Antigravity alone (lexical BM25 profile, no model download, no daemon required).

When the user wants **Antigravity, Claude Code, Codex, Cursor, and VS Code Copilot** to read and write the **same** local store:

1. Direct the user to the one-command installer of the [latest Memory OS AI release](https://github.com/RoaminS/Memory-os-ai/releases/latest) (`install.sh` on macOS Apple Silicon / Ubuntu 24.04, or `install.ps1` on Windows x86_64); both show the complete plan before a single `[y/N]` question.
2. Once the shared loopback service and its private token file exist, Antigravity connects through the `memory-os-relay` stdio entry described in the main README, with `MEMORY_V4_URL` and `MEMORY_V4_TOKEN_FILE` (never paste the bearer token into JSON). On Windows, the Antigravity entry is a fragment to paste. The relay passes the dashboard through as well.
3. Keep one memory server active: disable either this plugin's server or the global entry.
