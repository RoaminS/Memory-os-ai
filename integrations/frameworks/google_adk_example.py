"""Google ADK: list the Memory OS ai tools and call two of them from an agent, over MCP stdio. No model, no API key.

    pip install "google-adk[mcp]==2.17.0"
    memory-os-admin snippet stdio > memory-os.json
    python google_adk_example.py memory-os.json

The agent below is an ADK custom agent: its steps are written by hand, so the runner needs no model. With a model, give
the same toolset to ``LlmAgent(model=..., tools=[toolset])``.
"""
import asyncio
import os

# ADK records OpenTelemetry spans whose attributes hold tool arguments and results, so the content of your memory; they
# leave the machine only if you configure an exporter. Both are turned off here, BEFORE the imports.
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] = "false"

from google.adk.agents import BaseAgent                                                                 # noqa: E402
from google.adk.events import Event                                                                     # noqa: E402
from google.adk.runners import InMemoryRunner                                                           # noqa: E402
from google.adk.tools.mcp_tool import McpToolset                                                        # noqa: E402
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams                         # noqa: E402
from google.adk.tools.tool_context import ToolContext                                                   # noqa: E402
from google.genai import types                                                                          # noqa: E402
from mcp import StdioServerParameters                                                                   # noqa: E402

from memory_os_entry import arguments, load_entry, need_success, show                                   # noqa: E402


class Archivist(BaseAgent):
    toolset: McpToolset
    query: str
    project: str

    async def _run_async_impl(self, ctx):
        tools = {tool.name: tool for tool in await self.toolset.get_tools()}
        context = ToolContext(ctx, function_call_id="memory")
        status = await tools["memory_status"].run_async(args={}, tool_context=context)
        search = await tools["memory_search"].run_async(args={"query": self.query, "project": self.project},
                                                        tool_context=context)
        for name, answer in (("memory_status", status), ("memory_search", search)):
            need_success(name, "error" in answer or bool(answer.get("isError")), answer)
        show("Google ADK", tools, *(answer["content"][0]["text"] for answer in (status, search)))
        yield Event(author=self.name, invocation_id=ctx.invocation_id,
                    content=types.Content(role="model", parts=[types.Part(text="done")]))


async def main() -> None:
    args = arguments("Google ADK")
    toolset = McpToolset(connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(**load_entry(args.entry)), timeout=30))
    agent = Archivist(name="archivist", toolset=toolset, query=args.query, project=args.project)
    runner = InMemoryRunner(agent=agent)
    try:
        await runner.run_debug("recall", quiet=True)
    finally:
        await toolset.close()
        await runner.close()


asyncio.run(main())
