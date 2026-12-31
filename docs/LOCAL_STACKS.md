# Memory OS ai with self-hosted assistants and agent frameworks

Added in 4.5.0. Memory OS ai is an MCP server on your machine. Any host that can launch an MCP server over stdio reaches
it through one command, `memory-os-relay`, which reads the token file itself: **the token is never in a configuration
nor on a command line.**

**Status words.** "Tested" means that we ran it and kept a record. "Documented" means that we wrote it from the
official page or the source of the application, read on 2026-12-17, and did not run the application. Pages, dates and
records: `integrations/frameworks/status.json` in the repository. Many of these programs send telemetry or traces:
read [what they send](#what-these-tools-send-by-default) before you connect your memory.

## Desktop and server hosts: one line

```bash
memory-os-admin snippet jan        # or librechat, anythingllm, lm-studio, cherry-studio, llama-cpp
```

The fragment goes to standard output; where to paste it goes to standard error. Nothing is written for you, `doctor`
does not check these files and `uninstall` does not edit them. Run it on the machine where the host runs.

| Host | `snippet` target | Where it goes | Format | Status |
|---|---|---|---|---|
| LibreChat | `librechat` | `librechat.yaml` of your server, then restart it | YAML, `mcpServers` | documented |
| AnythingLLM | `anythingllm` | `plugins/anythingllm_mcp_servers.json` in its storage folder | JSON, `mcpServers` | documented |
| LM Studio (0.3.17 or later) | `lm-studio` | Program tab, Install > Edit mcp.json | JSON, `mcpServers` (Cursor notation) | documented |
| Jan | `jan` | `mcp_config.json` in the Jan data folder | JSON, `mcpServers`, `active` | documented |
| Cherry Studio | `cherry-studio` | Settings > MCP > MCP Servers > Add > Import from JSON | JSON, `mcpServers` | documented |
| llama.cpp | `llama-cpp` | `llama-server --mcp-servers-config FILE` | JSON, `mcpServers` | documented |

The exact folders per system are in [CLIENTS.md](CLIENTS.md#clients-configured-by-hand-fragment-to-paste-440). Each
printed entry was also started as it is, with the MCP SDK as the client: it opens the relay and finds a saved fact
(`evidence/hosts.json`, made on 2026-12-21, which carries the SHA-256 of the code that prints the entries). That proves the entry, not the
application.

- **LibreChat** launches the command where its server runs. A LibreChat container has neither this Python nor the token
  file, so the fragment is for a LibreChat that runs directly on the machine. LibreChat replaces `${NAME}` and
  `{{NAME}}` in values: a path that holds one of these openings is refused (`fragment_value_refused`). One entry is one
  token, so one memory: **every user of that LibreChat reads and writes the same one**. Use it for a single user.
- **AnythingLLM**: the same two limits apply, to its Docker image and to its multi-user mode.
- **LM Studio** follows the notation of Cursor. We did not verify whether it replaces `${NAME}` in a value: avoid such a
  path.
- **Jan**: quit Jan before you edit the file; it also holds `mcpSettings` and your other servers. On Linux, the folder
  follows `XDG_DATA_HOME` when it is set.
- **llama.cpp**: MCP support is experimental and recent (build 9820 does not have the option). Its web interface then
  lists the tools as `memory-os-ai_<tool>`. Anyone who reaches `llama-server` can call them: keep it on loopback. A
  tool call is cut after 30 seconds by default.

## Agent frameworks

| Framework | Example in `integrations/frameworks/` | Status | Version |
|---|---|---|---|
| LangGraph | `langgraph_example.py` | tested | 1.3.4 |
| CrewAI | `crewai_example.py` | documented | 1.15.52 |
| PydanticAI | `pydantic_ai_example.py` | tested | 2.82.0 |
| Google ADK | `google_adk_example.py` | tested | 2.17.0 |
| OpenAI Agents SDK | `openai_agents_example.py` | tested | 0.27.0 |
| Claude Agent SDK | `claude_agent_sdk_example.py` | documented | 0.2.198 |

Runs made on 2026-12-17 on macOS with Python 3.11, network and name resolution cut, without a remote model and without
an API key: **only the MCP layer of each framework was exercised** (tools listed, `memory_status` and `memory_search`
called, then the same script with the server stopped, which ended with an error code). The records carry the version of Memory OS ai
written in them: 4.4.1, on the 4.5.0 development tree before its number changed.

CrewAI and Claude Agent SDK are documented only: their scripts changed after their last run, and an edited script loses
its record. The Claude Agent SDK example never uses a model: a scripted stand-in on loopback asks for the two tools.

Install each framework in its own environment, never in the one of Memory OS ai: they do not all accept the same version
of the `mcp` package. Start the Memory OS ai server first.

An example that you start by hand is not filtered: your terminal shows what the framework and the relay write, errors of
the server and tracebacks included. The script and the framework never read the token, only the path of its file, but
only `run_example.py` checks this output for the token before it shows it. Read a trace before you share it.

- **CrewAI** builds the name of each tool from the command of the server, so the name carries the path of your Python:
  a remote model sees it.
- **OpenAI Agents SDK** waits 5 seconds by default: raise `client_session_timeout_seconds`, as the example does.

## What these tools send by default

The Memory OS ai server has no telemetry. The program you connect to it may have some: check it first, because **whatever a memory tool returns
is then in the hands of that program**. If it uses a remote model, the model provider receives that content too; none of
the settings below changes this. Pages read on 2026-12-17. "Not verified" means that we found no official answer.

**The case that surprises: the OpenAI Agents SDK with a local engine.** Pointing it at Ollama or vLLM with
`set_default_openai_client()` gives the key of that client, even a made-up one, to the trace exporter, which posts to
OpenAI and not to your engine. Your memory then leaves the machine. Always set `OPENAI_AGENTS_DISABLE_TRACING=1`.

| Program | Sent by default | What, and to whom | How to turn it off | Source |
|---|---|---|---|---|
| OpenAI Agents SDK | **yes**, as soon as the SDK knows any key, **whatever the engine, a local one included**: `OPENAI_API_KEY`, `set_default_openai_key()`, `set_default_openai_client()` or a tracing key | traces of every agent run, to `api.openai.com`: arguments and **results of the tools, so the content of your memory** | always `OPENAI_AGENTS_DISABLE_TRACING=1`, before the import | [tracing](https://openai.github.io/openai-agents-python/tracing/); code 0.27.0: [`__init__.py`](https://github.com/openai/openai-agents-python/blob/v0.27.0/src/agents/__init__.py), [`processors.py`](https://github.com/openai/openai-agents-python/blob/v0.27.0/src/agents/tracing/processors.py) |
| CrewAI | **yes** | telemetry: versions, agent roles, tool and model names. Separate traces, offered at the first interactive run: prompts, inputs and outputs, so the content of your memory, to CrewAI AMP | `CREWAI_DISABLE_TELEMETRY=true` **and** `CREWAI_TRACING_ENABLED=false`; never write `tracing=True`, which wins over it | [telemetry](https://docs.crewai.com/en/telemetry), [tracing](https://docs.crewai.com/en/observability/tracing) |
| Claude Agent SDK | **yes** | Claude Code usage metrics, to Anthropic and a logging provider (no prompt, no code); error reports for some accounts | `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` | [data usage](https://code.claude.com/docs/en/data-usage) |
| LangGraph | no | with `LANGSMITH_TRACING=true`: inputs, outputs and tool calls, so the content of your memory, to LangSmith | `LANGSMITH_TRACING=false` and `LANGCHAIN_TRACING_V2=false` | [tracing](https://docs.langchain.com/langsmith/trace-with-langgraph), code of langsmith 0.18.0 |
| PydanticAI | no, except a daily version check with the first-run banner | if you instrument it: tool arguments and results, to Logfire or your OpenTelemetry backend | do not instrument it; `PYDANTIC_AI_NO_BANNER=1` | [Logfire](https://pydantic.dev/docs/ai/integrations/logfire/) |
| Google ADK | no | with an exporter you configure: spans that can hold prompts and tool results. The `adk` command has its own usage statistics, off until you accept | `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`; `adk telemetry disable` | [command line](https://adk.dev/runtime/command-line/), code 2.17.0 |
| n8n | **yes** | shape of the workflows, node types, counts, error messages, truncated IP address; not the data that flows through | `N8N_DIAGNOSTICS_ENABLED=false`, `N8N_VERSION_NOTIFICATIONS_ENABLED=false`, `N8N_TEMPLATES_ENABLED=false` | [privacy](https://docs.n8n.io/privacy-and-security/privacy/) |
| AnythingLLM | **yes** | usage events, model and vector database names, to PostHog; not the content | `DISABLE_TELEMETRY=true`, or Privacy in the application | [README](https://github.com/Mintplex-Labs/anything-llm/blob/master/README.md) |
| vLLM | **yes** | hardware and model configuration, to the vLLM project | `VLLM_NO_USAGE_STATS=1` or `DO_NOT_TRACK=1` | [usage statistics](https://docs.vllm.ai/en/latest/usage/usage_stats/) |
| LM Studio | update check | version, system and IP address; its policy says no telemetry | no setting described | [privacy policy](https://lmstudio.ai/app-privacy) |
| Open WebUI | version check; its FAQ says your data is not sent outside by default | not detailed | `ENABLE_VERSION_UPDATE_CHECK=False` | [configuration](https://docs.openwebui.com/reference/env-configuration), [FAQ](https://docs.openwebui.com/faq) |
| Dify | **yes**: version check, to `updates.dify.ai`, and the anonymous telemetry of Next.js; OpenTelemetry and Sentry are off | not detailed | `CHECK_UPDATE_URL` empty, `NEXT_TELEMETRY_DISABLED=1`, `MARKETPLACE_ENABLED=false` | [configuration](https://docs.dify.ai/en/self-host/configuration/environments) |
| Jan | no, asked at first launch | usage counts, to PostHog EU | Settings | [privacy policy](https://docs.jan.ai/desktop/privacy-policy) |
| LibreChat | no | OpenTelemetry, browser monitoring and Google Tag Manager are off until you configure them. Langfuse receives conversations once its keys are set | leave these variables empty; `LANGFUSE_TRACING_ENABLED=false` | [variables](https://www.librechat.ai/docs/configuration/dotenv) |
| Ollama | **yes**, according to its policy: limited metadata (version, request counts), never the prompts of a local model | to Ollama; cloud models receive your prompts | no setting described for the metadata; `OLLAMA_NO_CLOUD=1` for the cloud | [privacy policy](https://ollama.com/privacy), [FAQ](https://docs.ollama.com/faq) |
| Cherry Studio | **yes** | usage of the features, versions, error and crash reports, said to be anonymous; its policy says not the conversations. The destination is not named. Its built-in model services see your prompts | Settings > Data Settings > Privacy Settings | [PRIVACY.md](https://github.com/CherryHQ/cherry-studio/blob/v2.2.8/PRIVACY.md) of 2.2.8 |
| llama.cpp, SGLang, MLX-LM | not verified | their pages name no telemetry, and do not say that there is none | none described | [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [SGLang](https://docs.sglang.io/docs/references/environment_variables), [MLX-LM](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/SERVER.md) |

Every example in `integrations/frameworks/` sets these variables itself, before it imports its framework. **If you copy
only a part of an example, copy those lines too.** To be certain, cut the network of the program and look.

## n8n and Dify: HTTP recipes

Both are **documented** recipes: we did not run them. Both speak HTTP only, so the relay cannot help, and **you must
type the token into their credential store**: it then also lives there. Prefer a host that uses the relay when you can.

The server accepts only `127.0.0.1`, `localhost` and `[::1]`, on its own port, in the `Host` header. This protects it
against DNS rebinding and is not configurable. A request to `http://host.docker.internal:8765/mcp/` is refused with 421.

### n8n, installed directly on the same machine

1. Create a credential of type **Bearer Auth** and paste the token in it, in the n8n interface.
2. Add an **MCP Client Tool** node to your AI Agent: endpoint `http://127.0.0.1:8765/mcp/`, transport
   **HTTP Streamable**, authentication **Bearer Auth**.
3. Under "Tools to Include", choose **Selected** and keep `memory_search` and `memory_status`, which only read. Add a
   tool that writes only if the workflow needs it. Never give `memory_forget`, `memory_consolidate` or `memory_compact`
   to a workflow.

The same node, to paste into the editor (read tools only); attach the credential afterwards:

```json
{"nodes": [{"name": "Memory OS ai", "type": "@n8n/n8n-nodes-langchain.mcpClientTool", "typeVersion": 1.4,
            "position": [0, 0],
            "parameters": {"endpointUrl": "http://127.0.0.1:8765/mcp/", "serverTransport": "httpStreamable",
                           "authentication": "bearerAuth", "include": "selected",
                           "includeTools": ["memory_search", "memory_status"]}}],
 "connections": {}}
```

With n8n in a container, `127.0.0.1` is the container itself: see [containers](#containers).

### Dify

In Dify, add an MCP server (HTTP) with:

- Server URL: `http://127.0.0.1:8765/mcp/`
- Name: `Memory OS ai`; server identifier: `memory-os-ai` (do not change it later: applications refer to it)
- Dynamic client registration: off
- Custom header: `Authorization`, with the value `Bearer ` followed by the token

This URL works only if the Dify backend shares the network of the machine. A usual self-hosted Dify runs in containers,
so **this recipe does not work there as it is**. Dify also sends its MCP requests through a proxy that blocks private
addresses, so sharing the network may not be enough. In the application, enable only `memory_search` and `memory_status`.

### Containers

A container does not reach the loopback of its host. On Linux, host networking (`network_mode: host`) gives the
container the loopback of the machine, so the address `127.0.0.1` and the `Host` check both hold. We did not run this
set-up. We do not offer a switch that relaxes the `Host` check, and you should not put a proxy that rewrites `Host` in
front of the server: it would remove the protection.

## Open WebUI: HTTP only

Status: documented. Open WebUI connects natively to MCP servers over Streamable HTTP only, and only an administrator
can add one. It cannot launch the relay.

- **Open WebUI installed directly on the same machine**: add a connection of type MCP (Streamable HTTP), URL
  `http://127.0.0.1:8765/mcp/`, authentication **Bearer**. The token is then stored by Open WebUI, and one shared key
  serves every user: everyone allowed to use this connection reads and writes the same memory. In **Advanced**, fill
  **Function Name Filter List** with `memory_search, memory_status`, which only read (empty means every tool, writes and
  `memory_forget` included), and limit **Access** to the right people.
- **Open WebUI in a container**: its documentation suggests `http://host.docker.internal:<port>`. Memory OS ai refuses
  that `Host` (421), on purpose. See [containers](#containers).
- Its documentation also describes `mcpo`, a bridge from stdio to OpenAPI. It adds a network service with its own key in
  front of your memory; we neither ran nor recommend it.

## Ollama, vLLM, SGLang, MLX-LM: engines behind a host

These programs run the **model**. They are not the place where you connect your memory: an MCP host starts the tools,
sends their description to the engine, runs the calls the model asks for and returns the results.

```text
your question -> MCP host (Jan, LibreChat, an agent framework...) -> engine (Ollama, vLLM, SGLang, MLX-LM)
                        |
                        +-> memory-os-relay -> Memory OS ai
```

So: point a host above at your engine, then connect the host to Memory OS ai. The model must support tool calls.

| Engine | What its documentation says | What to do |
|---|---|---|
| Ollama | the calling application runs the tools; no MCP client described | use a host |
| vLLM | OpenAI-compatible server; `--tool-server` takes MCP servers over SSE, shown for gpt-oss | use a host: Memory OS ai does not offer SSE |
| SGLang | `--tool-server` takes MCP servers over SSE, shown for gpt-oss | use a host: Memory OS ai does not offer SSE |
| MLX-LM | no MCP in its server page | use a host |

Status of the four: documented. No engine was run with Memory OS ai.
