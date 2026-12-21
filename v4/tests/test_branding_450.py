"""4.5.0: the validated logo in ``serverInfo.icons``, from the server and through the relay, and on no tool."""
from __future__ import annotations

import base64
import hashlib
import json
import struct
from pathlib import Path

import mcp.types as types

import ui_client_440 as ui
from memory_os_v4 import branding
from memory_os_v4.ops import relay

ROOT = Path(__file__).resolve().parents[2]
# The validated logo the two embedded images come from. A new logo: regenerate both images, then update the three pins.
SOURCE_SHA256 = "64dc9ececd42"
IMAGES_SHA256 = {"64x64": "ea0d87805406d4ec", "128x128": "9f36d3e9e55226e9"}
LINE = 64 * 1024                    # what a client in Python (asyncio) reads per line by default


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


def test_a_real_stdio_server_sends_the_logo_once_and_its_tools_on_a_line_that_every_client_reads(tmp_path):
    for shown in (False, True):                                 # a client without, then with, the UI extension: 23 tools, or 25
        initialized, answers, _ = ui.stdio_session(ui.child_env(tmp_path), shown, [ui.request(0, "tools/list")])
        info = initialized["serverInfo"]
        assert info["icons"] == wire(branding.server_icons()) and info["websiteUrl"] == branding.WEBSITE_URL
        tools = answers[0]["result"]["tools"]
        assert len(tools) == (25 if shown else 23) and not any("icons" in tool for tool in tools)
        assert len(json.dumps(answers[0], ensure_ascii=False, separators=(",", ":")).encode()) < LINE


def test_the_relay_shows_the_logo_itself_and_relays_the_upstream_descriptors_unchanged():
    """An upstream tool passes verbatim, with the icons its server declared or without any; the tool of the relay has none."""
    own = types.Icon(src="data:image/png;base64,AA==", mimeType="image/png")
    catalog = relay.SessionToolCatalog()
    catalog._tools = [types.Tool(name="memory_search", inputSchema={"type": "object"}),
                      types.Tool(name="memory_status", inputSchema={"type": "object"}, icons=[own])]
    search, status, local = catalog.tools()
    assert search.icons is None and status.icons == [own] and local.icons is None
