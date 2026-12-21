# Memory OS ai for Codex

**Local project memory for Codex and the ChatGPT desktop app: dated decisions, what was true on a given date (`at_time`), and tracked tasks.**

The plugin starts a local MCP server on your computer and adds one skill, `memory-os-workflow`. There is no account and no cloud service of ours.

## Install

```
codex plugin marketplace add RoaminS/Memory-os-ai
codex plugin add memory-os-ai@memory-os-ai
```

In Codex, `/plugins` then shows the plugin. In the ChatGPT desktop app, restart the app and choose the "Memory OS ai" source in the Plugins Directory.

Prerequisite: [`uv`](https://docs.astral.sh/uv/) on your `PATH`. `uvx` uses Python 3.11 and downloads it if it is missing.

## Try it

1. "Brief me on what we decided and what tasks are currently open in this project."
2. "Save our architecture decision with today's date and create a tracked task for the next milestone."
3. "Show the timeline of decisions for this project and what was true before our latest change."

## What it runs, stores and sends

- **Runs:** `uvx --python 3.11 --from memory-os-ai[ops,brief]==4.5.0 memory-os-ai --transport stdio`, one local process per session, over standard input and output. It opens no network port.
- **Fetches:** the first start downloads the pinned `memory-os-ai` package and its dependencies from PyPI, and Python 3.11 if it is missing. No model is downloaded.
- **Stores:** only what the assistant saves by calling a tool of this plugin (decisions, summaries, tasks, and the messages passed with them), in a SQLite store in the plugin's data directory. Nothing reads your conversation history or your files on its own.
- **Sends:** nothing. The server has no telemetry, makes no network call of its own and never calls an LLM. The assistant does the extraction, so tool calls use your normal tokens.
- **Refuses:** `secret_guard` refuses credential-like content (private keys, provider tokens, `password=...` assignments, URLs with a password) before any write, and never repeats the value.
- **Never does on its own:** maintenance (`memory_consolidate`, `memory_compact`) is disabled in this configuration.

To remove one fact, ask to forget it: `memory_forget` hides it from every search (soft delete).

## Where it works

The server needs your computer: Codex CLI, and local threads in the ChatGPT desktop app. It does not run in ChatGPT on the web or on mobile. The dashboard (facts, tasks, timeline) appears only in a host that supports MCP Apps; elsewhere the same information is given as text.

## Links

- Status: alpha, `memory-os-ai 4.5.0` on [PyPI](https://pypi.org/project/memory-os-ai/)
- Documentation: [memory-os-ai.dev/integrations/codex](https://memory-os-ai.dev/integrations/codex/)
- Source and issues: [github.com/RoaminS/Memory-os-ai](https://github.com/RoaminS/Memory-os-ai)
- Support: support@memory-os-ai.dev
- Privacy: [memory-os-ai.dev/privacy](https://memory-os-ai.dev/privacy/)
- License: LGPL-3.0-or-later AND MIT

Memory OS ai is an independent open-source project. It is not made or endorsed by OpenAI.
