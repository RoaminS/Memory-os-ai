"""4.5.0: the validated logo in ``serverInfo.icons`` and on every tool, from the server and through the relay."""
from __future__ import annotations

import base64
import hashlib
import re
import struct
from pathlib import Path

import mcp.types as types

import ui_client_440 as ui
from memory_os_v4 import branding, server
from memory_os_v4.ops import relay

ROOT = Path(__file__).resolve().parents[2]
# The validated logo the two embedded images come from. A new logo: regenerate both images, then update the three pins.
SOURCE_SHA256 = "64dc9ececd42"
IMAGES_SHA256 = {"64x64": "ea0d87805406d4ec", "128x128": "9f36d3e9e55226e9"}
# What the Claude desktop app accepts for the icon of a local server's tool (read in the app, 2026-12-17).
CLAUDE_DATA_URI = re.compile(r"^data:image/(?:png|jpeg|svg\+xml)[;,]")
CLAUDE_MAX_SRC, CLAUDE_MAX_ICONS, CLAUDE_MAX_TOTAL = 131072, 4, 2097152


def wire(icons) -> list:
    return [icon.model_dump(mode="json", by_alias=True, exclude_none=True) for icon in icons]


def test_the_embedded_images_are_the_pinned_renderings_of_the_validated_logo():
    logo = (ROOT / "docs/assets/memory-os-ai-logo-512.png").read_bytes()
    assert hashlib.sha256(logo).hexdigest().startswith(SOURCE_SHA256)
    assert [icon.sizes for icon in branding.server_icons()] == [["128x128"], ["64x64"]]
    for icon in branding.server_icons():
        data = base64.b64decode(icon.src.removeprefix("data:image/png;base64,"), validate=True)
        assert data.startswith(b"\x89PNG\r\n\x1a\n") and icon.mimeType == "image/png"
        assert "{}x{}".format(*struct.unpack(">II", data[16:24])) == icon.sizes[0]
        assert hashlib.sha256(data).hexdigest().startswith(IMAGES_SHA256[icon.sizes[0]])


def test_the_tool_icons_stay_within_the_limits_of_the_claude_desktop_app_and_small():
    tools = [server._tool(name, cls) for name, cls in server.TOOL_MODELS.items()]
    assert all(tool.icons and len(tool.icons) <= CLAUDE_MAX_ICONS for tool in tools)
    sources = [icon.src for tool in tools for icon in tool.icons]
    assert all(CLAUDE_DATA_URI.match(src) and len(src) <= CLAUDE_MAX_SRC for src in sources)
    assert sum(map(len, sources)) < 64 * 1024 < CLAUDE_MAX_TOTAL


def test_a_real_stdio_server_sends_the_logo(tmp_path):
    initialized, answers, _ = ui.stdio_session(ui.child_env(tmp_path), False, [ui.request(0, "tools/list")])
    info = initialized["serverInfo"]
    assert info["icons"] == wire(branding.server_icons()) and info["websiteUrl"] == branding.WEBSITE_URL
    assert all(tool["icons"] == wire(branding.tool_icons()) for tool in answers[0]["result"]["tools"])


def test_the_relay_shows_the_logo_itself_and_relays_the_upstream_descriptors_unchanged():
    """The relay declares its own icons (``serverInfo``, its local status tool); an upstream tool passes verbatim, with
    the icons its server declared or without any."""
    own = types.Icon(src="data:image/png;base64,AA==", mimeType="image/png")
    catalog = relay.SessionToolCatalog()
    catalog._tools = [types.Tool(name="memory_search", inputSchema={"type": "object"}),
                      types.Tool(name="memory_status", inputSchema={"type": "object"}, icons=[own])]
    search, status, local = catalog.tools()
    assert search.icons is None and status.icons == [own] and local.icons == branding.tool_icons()
