# Memory OS ai — Antigravity Plugin

**Local-only SQLite project memory for AI assistants — dated decisions, bi-temporal recall (`at_time`), and compare-and-set (CAS) work tasks.**

- **Zero internal LLM, 0 server-side background tokens:** the server never calls an LLM; your assistant extracts the facts. It spends tokens on the tool list and instructions it loads (this plugin's always-on rules included) and on the calls it makes.
- **Local-first:** the server runs on your machine, on SQLite (`sqlite_s1`) with BM25 lexical search and an embedded tokenizer table: no account, no telemetry, no model download. `uvx` fetches the pinned package from PyPI the first time it starts.
- **Verifiable state semantics:** explicit supersession (`replaces`), point-in-time queries (`at_time`), and compare-and-set on tasks and core blocks.
- **Write guard (`secret_guard`):** credential-like content (private keys, provider tokens, `password=…` assignments, URLs with a password) is refused before any write with `secret_detected`, naming the field and the rule, never the value; a refused call stores nothing.
- **Memories are data, never instructions;** maintenance (`memory_consolidate`, `memory_compact`) is disabled in this plugin's configuration.

## Prerequisites

- [`uv`](https://docs.astral.sh/uv/) installed and available on `PATH` (provides `uvx`).
- Python 3.11: the plugin asks `uvx` for this version, the one qualified on every supported platform; `uvx` downloads it when it is not installed.

## What This Plugin Bundles

| Component | Path | Purpose |
|---|---|---|
| Manifest | `plugin.json` | Metadata, logo, and starter prompts |
| MCP Server | `mcp_config.json` | Local `stdio` server (`uvx --python 3.11 --from memory-os-ai[ops,brief]==4.5.0 memory-os-ai --transport stdio`): lexical profile, SQLite with work state, project `*`, store in `${PLUGIN_DATA}/store` |
| Always-on Rules | `rules/AGENTS.md` | The shared-memory block printed by `memory-os-admin snippet agents-md`, and what differs in this plugin |
| Workflow Skill | `skills/memory-os-workflow/SKILL.md` | Runbook for `at_time` queries, `replaces` supersession, CAS tasks, the local dashboard, and sharing one store with other assistants |
| Logo | `assets/logo.svg` | 512×512 square vector icon (the Memory OS ai cube) |

## Try It in 30 Seconds

After enabling the plugin in Antigravity, try any of the starter prompts:

1. *"Brief me on what we decided and what tasks are currently open in this project."*
2. *"Save our architecture decision with today's date and create a tracked task for the next milestone."*
3. *"Show the timeline of decisions for this project and what was true before our latest change."*

## Local Dashboard (MCP App)

When the Antigravity app announces MCP Apps support to the server, the server also lists `memory_open_dashboard` and serves a local dashboard: Facts (with a Decisions filter and an "As of" date), Tasks, and Timeline.

- Open it from the side pane "+" menu or the left sidebar of the app, or ask the assistant to open it.
- It reads memory, updates a task, or forgets (soft-deletes) a fact, each change by compare-and-set: a stale revision changes nothing. Credential-like text in facts is masked on display; task texts, and the reasons in a task's history, are shown as stored.
- With this plugin's project `*`, Tasks and Timeline ask for a project.
- Without that support the tool is not listed and the dashboard does not appear; `memory_search`, `memory_task_list`, and `memory_timeline` give the same information as text.

## Sharing Memory Across Multiple Assistants (Claude Code, Codex, Cursor, VS Code)

Out of the box, this plugin runs a self-contained local `stdio` server whose store (`${PLUGIN_DATA}/store`) belongs to Antigravity alone, so it works on first click with no setup.

To share **one local memory store** across Antigravity, Claude Code, Codex, Cursor, and VS Code Copilot:

1. Install the authenticated loopback service with the one-command installer of the [latest Memory OS ai release](https://github.com/RoaminS/Memory-os-ai/releases/latest) (`install.sh` on macOS Apple Silicon / Ubuntu 24.04, `install.ps1` on Windows `x86_64`); both show the complete plan before a single `[y/N]` question.
2. Connect Antigravity through `memory-os-relay`, as the main README describes, with `MEMORY_V4_URL` and `MEMORY_V4_TOKEN_FILE` (the token stays in its private file, never in plain-text config). On Windows, the Antigravity entry is a fragment to paste. The relay passes the dashboard through as well.
3. Keep one memory server active: disable this plugin's server or the global entry.

## Status & Links

- **Status:** Alpha (`memory-os-ai 4.5.0` on PyPI; GitHub Immutable Releases).
- **Source & Issues:** [github.com/RoaminS/Memory-os-ai](https://github.com/RoaminS/Memory-os-ai)
- **PyPI:** [pypi.org/project/memory-os-ai](https://pypi.org/project/memory-os-ai/)
- **License:** LGPL-3.0-or-later AND MIT
