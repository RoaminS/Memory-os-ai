"""4.5.0, Lot 9: what the framework examples of this folder share (standard library only, nothing to install).

``memory-os-admin snippet stdio > memory-os.json`` prints the entry of THIS machine: the Python of the installation, the
relay (``-m memory_os_v4.ops.relay``) and the PATH of the token file. The relay reads the token itself: an example never
sees it, and neither does the framework.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

SERVER = "memory-os-ai"


def arguments(framework: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"List the Memory OS ai tools and call two of them with {framework}.")
    parser.add_argument("entry", type=Path, help="the output of: memory-os-admin snippet stdio")
    parser.add_argument("--query", default="latest project decision", help="text given to memory_search")
    parser.add_argument("--project", default="framework-demo", help="project label given to memory_search")
    return parser.parse_args()


def load_entry(path: Path) -> dict:
    """The stdio entry: ``command``, ``args`` and ``env`` (a path to the token file, never the token)."""
    entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"][SERVER]
    return {"command": entry["command"], "args": list(entry["args"]), "env": dict(entry["env"])}


def need_success(tool: str, failed: bool, detail: object) -> None:
    """Stop with a clear message when a tool call failed: some frameworks return the error as a normal answer."""
    if failed:
        raise SystemExit(f"{tool} failed: {detail}\nStart the Memory OS ai server first (memory-os-admin doctor).")


def show(framework: str, tools, status: str, search: str) -> None:
    """One JSON line: the tools the framework listed and the two answers it got, as text."""
    print(json.dumps({"framework": framework, "tools": sorted(tools), "memory_status": status,
                      "memory_search": search}))
