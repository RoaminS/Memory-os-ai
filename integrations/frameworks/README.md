# Memory OS ai in agent frameworks

One small script per framework: it lists the Memory OS ai tools, then calls `memory_status` and `memory_search`, over
MCP stdio through `memory-os-relay`. The relay reads the token file itself: no script and no framework ever holds the
token.

```bash
memory-os-admin snippet stdio > memory-os.json      # on the machine where the script runs; no token in it
python langgraph_example.py memory-os.json --query "latest decision" --project my-project
```

Install the framework in its own environment, with the versions at the top of its script. Memory OS ai stays in its own
environment too: the entry names its Python, and the two may need different versions of the `mcp` package. Start the
Memory OS ai server first: a script stops with an error when it is not running.

| Framework | Script | Status | Version |
|---|---|---|---|
| LangGraph | `langgraph_example.py` | tested | 1.3.4 |
| CrewAI | `crewai_example.py` | documented | 1.15.52 |
| PydanticAI | `pydantic_ai_example.py` | tested | 2.82.0 |
| Google ADK | `google_adk_example.py` | tested | 2.17.0 |
| OpenAI Agents SDK | `openai_agents_example.py` | tested | 0.27.0 |
| Claude Agent SDK | `claude_agent_sdk_example.py` | documented | 0.2.198 |

**Telemetry and traces.** Several of these frameworks send data by default, and some traces hold the results of the
tools, so the content of your memory. Each script turns this off in its first lines, before the import: copy those lines
with the rest. What each one sends:
[docs/LOCAL_STACKS.md](../../docs/LOCAL_STACKS.md#what-these-tools-send-by-default).

**What "tested" means here.** The script was run on 2026-12-17 on macOS (Apple silicon, Python 3.11) against a throwaway
Memory OS ai server (temporary home, lexical profile, one synthetic fact), with no remote model and no API key, and with
TCP, UDP and name resolution cut. Only the MCP layer of the framework was exercised: tools listed, two calls, the fact
found, then an error code with the server stopped (these records do not hold the message). Nothing is claimed about the answers of an agent, the other tools,
Linux, Windows or other versions. The records carry the version of Memory OS ai written in them: 4.4.1, on the 4.5.0
development tree before its number changed.

CrewAI and Claude Agent SDK are documented only: their scripts changed after their last run. The Claude Agent SDK calls a
tool only when a model asks, so its script uses `scripted_messages_api.py`, a scripted stand-in on loopback, never a
model.

- `status.json`: the status of every host, framework and recipe, with the official pages read and their date.
- `evidence/`: one record per run (versions, SHA-256 of the script). Editing a script voids its record.
- `run_example.py`: makes a record. It is the only way to the status "tested". It refuses to run with an open network.
- `host_formats.py`: the format check of each configuration printed for a desktop or server host.

Hosts, n8n, Dify and inference engines: [docs/LOCAL_STACKS.md](../../docs/LOCAL_STACKS.md).
