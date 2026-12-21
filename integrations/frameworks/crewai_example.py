"""CrewAI: list the Memory OS ai tools and call two of them from an agent, over MCP stdio. No model, no API key.

    pip install "crewai==1.15.52" "mcp==1.30.0"
    memory-os-admin snippet stdio > memory-os.json
    python crewai_example.py memory-os.json

The agent is built but never asked to think: its MCP tools are resolved and run directly. In a crew, give the agent
``mcps=[...]`` and KEEP the three environment lines below. CrewAI names each tool after the command of the server, and
starts one relay per call.
"""
import json
import os

# CrewAI sends usage telemetry by default (versions, agent roles, tool names, model names). Its traces are a separate
# mechanism: offered at the first interactive run, they upload prompts, inputs and outputs, so the content of your
# memory. Both are turned off here, BEFORE the import. Keep these three lines in your own crew.
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["CREWAI_TRACING_ENABLED"] = "false"

from crewai import Agent                                                                                # noqa: E402
from crewai.mcp import MCPServerStdio                                                                   # noqa: E402

from memory_os_entry import arguments, load_entry, need_success, show                                                 # noqa: E402


def answer(tools: dict, name: str, **values) -> str:
    """CrewAI gives a failed call back as a text: an answer of Memory OS ai is JSON, without ``"ok": false``."""
    text = str(tools[name].run(**values))
    try:
        body = json.loads(text)
    except ValueError:
        body = {"ok": False}
    need_success(name, isinstance(body, dict) and body.get("ok") is False, text)
    return text


def main() -> None:
    args = arguments("CrewAI")
    server = MCPServerStdio(**load_entry(args.entry))
    agent = Agent(role="Archivist", goal="Recall project decisions", backstory="Reads the shared memory.",
                  mcps=[server])
    tools = {tool.original_tool_name: tool for tool in agent.get_mcp_tools(agent.mcps)}
    show("CrewAI", tools, answer(tools, "memory_status"),
         answer(tools, "memory_search", query=args.query, project=args.project))


if __name__ == "__main__":
    main()
