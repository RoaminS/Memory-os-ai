"""PydanticAI: list the Memory OS ai tools and call two of them through a toolset, over MCP stdio. No model, no API key.

    pip install "pydantic-ai-slim[mcp]==2.82.0"
    memory-os-admin snippet stdio > memory-os.json
    python pydantic_ai_example.py memory-os.json

With a model, give the same toolset to an agent: ``Agent("<provider>:<model>", toolsets=[toolset])``.
"""
import asyncio
import json
import os

# PydanticAI exports nothing unless you instrument it (Logfire or OpenTelemetry); once you do, tool arguments and
# results are included, so the content of your memory. The exporters are turned off here, BEFORE the imports, and so is the
# first-run banner, documented with a daily version check.
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["LOGFIRE_SEND_TO_LOGFIRE"] = "false"
os.environ["PYDANTIC_AI_NO_BANNER"] = "1"

from fastmcp.client.transports import StdioTransport                                                    # noqa: E402
from pydantic_ai.mcp import MCPToolset                                                                  # noqa: E402

from memory_os_entry import arguments, load_entry, show                                                 # noqa: E402


async def main() -> None:
    args = arguments("PydanticAI")
    async with MCPToolset(StdioTransport(**load_entry(args.entry))) as toolset:
        tools = await toolset.list_tools()
        # The toolset decodes a JSON answer: it is written back as text for the report only.
        status = await toolset.direct_call_tool("memory_status", {})
        search = await toolset.direct_call_tool("memory_search", {"query": args.query, "project": args.project})
    show("PydanticAI", [tool.name for tool in tools], *(answer if isinstance(answer, str) else json.dumps(answer)
                                                       for answer in (status, search)))


asyncio.run(main())
