"""OpenAI Agents SDK: list the Memory OS ai tools and call two of them, over MCP stdio. No model, no API key.

    pip install "openai-agents==0.27.0"
    memory-os-admin snippet stdio > memory-os.json
    python openai_agents_example.py memory-os.json

With a model, give the same server to an agent, ``Agent(name=..., mcp_servers=[server])``, and KEEP the two tracing
lines below: without them the content of your memory goes to OpenAI in the traces, even when the model runs elsewhere.
The session timeout of the SDK is 5 seconds by default, too short for a first connection through the relay: it is
raised here.
"""
import asyncio
import os

# The SDK traces every agent run by default and exports the traces to OpenAI. They hold the arguments and the RESULTS of
# the tools, so the content of your memory. Turned off here, BEFORE the import.
os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
os.environ["OPENAI_AGENTS_TRACE_INCLUDE_SENSITIVE_DATA"] = "0"

from agents.mcp import MCPServerStdio                                                                   # noqa: E402

from memory_os_entry import arguments, load_entry, need_success, show                                   # noqa: E402


async def main() -> None:
    args = arguments("OpenAI Agents SDK")
    async with MCPServerStdio(name="memory-os-ai", params=load_entry(args.entry),
                              client_session_timeout_seconds=60) as server:
        tools = await server.list_tools()
        status = await server.call_tool("memory_status", {})
        search = await server.call_tool("memory_search", {"query": args.query, "project": args.project})
    for name, answer in (("memory_status", status), ("memory_search", search)):
        need_success(name, answer.model_dump(by_alias=True).get("isError", False), answer.content[0].text)
    show("OpenAI Agents SDK", [tool.name for tool in tools], status.content[0].text, search.content[0].text)


asyncio.run(main())
