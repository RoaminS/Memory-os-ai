"""Claude Agent SDK: list the Memory OS ai tools and call two of them, over MCP stdio. No model, no API key.

    pip install "claude-agent-sdk==0.2.198"
    memory-os-admin snippet stdio > memory-os.json
    python claude_agent_sdk_example.py memory-os.json

The SDK has no direct tool call: a model must ask. Here a scripted stand-in on loopback asks for the two tools
(``scripted_messages_api.py``), so the real path runs: SDK, bundled Claude Code, MCP, relay. With a model, remove
the stand-in and the two ``ANTHROPIC_`` values only: keep the rest of ``env``, which turns off the telemetry. The model
provider then receives what the tools return, so the content of your memory.
"""
import asyncio
import os

# Claude Code, which the SDK runs, sends usage metrics by default and error reports for some accounts. Turned off here,
# BEFORE the import and again in ``env``, which is what the bundled Claude Code receives.
QUIET = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
         "CLAUDE_CODE_ENABLE_TELEMETRY": "0", "OTEL_SDK_DISABLED": "true"}
os.environ.update(QUIET)

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ToolResultBlock, UserMessage          # noqa: E402

from memory_os_entry import SERVER, arguments, load_entry, need_success, show                           # noqa: E402
from scripted_messages_api import ScriptedMessagesAPI                                                   # noqa: E402


def text_of(block: ToolResultBlock) -> str:
    return block.content if isinstance(block.content, str) else block.content[0]["text"]


async def main() -> None:
    args = arguments("Claude Agent SDK")
    calls = [{"name": f"mcp__{SERVER}__memory_status", "input": {}},
             {"name": f"mcp__{SERVER}__memory_search", "input": {"query": args.query, "project": args.project}}]
    with ScriptedMessagesAPI(calls) as url:
        options = ClaudeAgentOptions(
            mcp_servers={SERVER: {"type": "stdio", **load_entry(args.entry)}}, strict_mcp_config=True,
            allowed_tools=[call["name"] for call in calls], tools=[], setting_sources=[], max_turns=3,
            env={"ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "scripted-stand-in",
                 "ENABLE_TOOL_SEARCH": "false", **QUIET})
        async with ClaudeSDKClient(options) as client:
            await client.query("recall")
            answers = [block async for message in client.receive_response() if isinstance(message, UserMessage)
                       for block in message.content if isinstance(block, ToolResultBlock)]
            server, = (await client.get_mcp_status())["mcpServers"]
    need_success("the connection", server["status"] != "connected", server["status"])
    for block in answers:
        need_success("a tool call", bool(block.is_error), block.content)
    by_id = {block.tool_use_id: text_of(block) for block in answers}
    show("Claude Agent SDK", [tool["name"] for tool in server["tools"]], *(by_id[key] for key in sorted(by_id)))


asyncio.run(main())
