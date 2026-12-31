"""LangGraph: list the Memory OS ai tools and call two of them from a graph, over MCP stdio. No model, no API key.

    pip install "langchain[mcp]==1.7.0" "langgraph==1.3.4"
    memory-os-admin snippet stdio > memory-os.json
    python langgraph_example.py memory-os.json

The graph has one ``ToolNode``; the tool calls a model would write are written by hand. With a model, give ``tools`` to
``langchain.agents.create_agent`` instead. ``langchain.mcp`` is marked beta by LangChain.
"""
import asyncio
import os

# LangSmith tracing would send every tool result, so the content of your memory, to LangChain's service. It is off
# unless one of these is set: turned off here whatever the environment says, BEFORE the imports.
os.environ["LANGSMITH_TRACING"] = os.environ["LANGSMITH_TRACING_V2"] = "false"
os.environ["LANGCHAIN_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"

from fastmcp.client.transports import StdioTransport                                                    # noqa: E402
from langchain.mcp import MCPAdapter                                                                    # noqa: E402
from langchain_core.messages import AIMessage                                                           # noqa: E402
from langgraph.graph import END, START, MessagesState, StateGraph                                       # noqa: E402
from langgraph.prebuilt import ToolNode                                                                 # noqa: E402

from memory_os_entry import arguments, load_entry, need_success, show                                   # noqa: E402


async def main() -> None:
    args = arguments("LangGraph")
    async with MCPAdapter(StdioTransport(**load_entry(args.entry))) as adapter:
        tools = await adapter.list_tools()
        graph = StateGraph(MessagesState)
        graph.add_node("memory", ToolNode(tools))
        graph.add_edge(START, "memory")
        graph.add_edge("memory", END)
        calls = [{"name": "memory_status", "args": {}, "id": "status"},
                 {"name": "memory_search", "args": {"query": args.query, "project": args.project}, "id": "search"}]
        state = await graph.compile().ainvoke({"messages": [AIMessage(content="", tool_calls=calls)]})
    answers = {message.tool_call_id: message for message in state["messages"][1:]}
    for key, message in answers.items():
        need_success(f"memory_{key}", message.status != "success", message.text)
    show("LangGraph", [tool.name for tool in tools], answers["status"].text, answers["search"].text)


asyncio.run(main())
