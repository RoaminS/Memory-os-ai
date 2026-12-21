"""4.5.0, Lot 9: one format check per host configured by hand (standard library only).

``read(target, text)`` checks the text printed by ``memory-os-admin snippet <target>`` against the format its host
documents (pages and dates in ``status.json``) and gives back the launch entry, or raises :class:`FormatError`. JSON is
parsed strictly (no duplicate key). YAML has no parser in the dependencies of Memory OS ai (rule D15): the LibreChat
entry is read line by line in the closed form the command prints, and anything else is refused.
"""
from __future__ import annotations

import json
import ntpath
import posixpath
import re

SERVER = "memory-os-ai"
RELAY = ["-m", "memory_os_v4.ops.relay"]
ENV = ["MEMORY_V4_CLIENT_ID", "MEMORY_V4_URL", "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_OPS_DIR"]


class FormatError(ValueError):
    """The text is not the format of this host; the message never quotes a value."""


def _need(condition, message: str) -> None:
    if not condition:
        raise FormatError(message)


def _unique(pairs):
    keys = [key for key, _ in pairs]
    _need(len(set(keys)) == len(keys), "a JSON object repeats a key")
    return dict(pairs)


def _decode(text: str):
    try:
        return json.loads(text, object_pairs_hook=_unique)
    except json.JSONDecodeError as exc:
        raise FormatError(f"not JSON (line {exc.lineno})") from None


def _json(text: str) -> dict:
    document = _decode(text)
    _need(isinstance(document, dict) and list(document) == ["mcpServers"], "the top level is not mcpServers alone")
    servers = document["mcpServers"]
    _need(isinstance(servers, dict) and list(servers) == [SERVER], "mcpServers does not hold memory-os-ai alone")
    _need(isinstance(servers[SERVER], dict), "the entry is not an object")
    return dict(servers[SERVER])


def _mcp_servers(text: str) -> dict:
    """AnythingLLM, LM Studio (Cursor notation), Cherry Studio (Import from JSON) and llama-server."""
    return _json(text)


def _jan(text: str) -> dict:
    entry = _json(text)
    _need(entry.pop("active", None) is True, "active is not true")
    return entry


_YAML_HEAD = ("mcpServers:", f"  {SERVER}:", "    type: stdio")


def _librechat(text: str) -> dict:
    lines = text.split("\n")
    _need(len(lines) == 11 and lines[-1] == "" and tuple(lines[:3]) == _YAML_HEAD and lines[5] == "    env:",
          "not the closed block form: type, command, args, then the four variables")
    command = re.fullmatch(r'    command: (".*")', lines[3])
    args = re.fullmatch(r"    args: (\[.*\])", lines[4])
    env = [re.fullmatch(r'      ([A-Z][A-Z0-9_]*): (".*")', line) for line in lines[6:10]]
    _need(command and args and all(env), "a value is not a quoted scalar at its indentation")
    _need("${" not in text and "{{" not in text, "a LibreChat placeholder opening is in a value")
    return {"command": _decode(command[1]), "args": _decode(args[1]),
            "env": _unique([(found[1], _decode(found[2])) for found in env])}


HOSTS = {"librechat": _librechat, "anythingllm": _mcp_servers, "lm-studio": _mcp_servers, "jan": _jan,
         "cherry-studio": _mcp_servers, "llama-cpp": _mcp_servers}


def read(target: str, text: str) -> dict:
    """``{"command", "args", "env"}`` of a fragment of ``target``, or :class:`FormatError`."""
    _need(text.isascii() and text.endswith("\n") and "\t" not in text and "\r" not in text, "not plain ASCII lines")
    entry = HOSTS[target](text)
    _need(list(entry) == ["command", "args", "env"], "the entry is not exactly command, args and env")
    command, env = entry["command"], entry["env"]
    _need(isinstance(command, str) and (posixpath.isabs(command) or ntpath.splitdrive(command)[0]),
          "command is not an absolute path")
    _need(entry["args"] == RELAY, "args do not start the relay")
    _need(isinstance(env, dict) and list(env) == ENV and all(isinstance(v, str) and v for v in env.values()),
          "env is not the four settings of the relay (never the token)")
    _need(env["MEMORY_V4_CLIENT_ID"] == target, "the client label is not the target")
    return entry
