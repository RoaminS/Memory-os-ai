"""4.5.0, Lot 9: a scripted stand-in for the Messages API, on loopback (standard library only).

The Claude Agent SDK calls a tool only when a model asks for it. To prove the MCP layer without a model and without an
API key, this server answers the first request with the tool calls it was given, then ends the turn. It generates
nothing and forwards nothing.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading


def _events(calls: list[dict], model: str):
    content = [{"type": "tool_use", "id": f"toolu_scripted_{i}", "name": call["name"], "input": {}}
               for i, call in enumerate(calls)] or [{"type": "text", "text": ""}]
    yield {"type": "message_start", "message": {
        "id": "msg_scripted", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}
    for i, block in enumerate(content):
        delta = ({"type": "input_json_delta", "partial_json": json.dumps(calls[i]["input"])} if calls else
                 {"type": "text_delta", "text": "done"})
        yield {"type": "content_block_start", "index": i, "content_block": block}
        yield {"type": "content_block_delta", "index": i, "delta": delta}
        yield {"type": "content_block_stop", "index": i}
    yield {"type": "message_delta",
           "delta": {"stop_reason": "tool_use" if calls else "end_turn", "stop_sequence": None},
           "usage": {"output_tokens": 1}}
    yield {"type": "message_stop"}


class ScriptedMessagesAPI:
    """``with ScriptedMessagesAPI(calls) as url``: each call is ``{"name": ..., "input": {...}}``."""

    def __init__(self, calls: list[dict]):
        names = {call["name"] for call in calls}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                offered = {tool.get("name") for tool in body.get("tools") or ()}
                answered = "tool_result" in json.dumps(body.get("messages", []))
                if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                    return self._send(b'{"input_tokens": 1}', "application/json")
                events = _events(calls if names <= offered and not answered else [], body.get("model", "scripted"))
                data = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
                self._send(data.encode(), "text/event-stream")

            def do_GET(self):
                self._send(b"{}", "application/json")

            do_HEAD = do_GET

            def _send(self, data: bytes, kind: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self) -> str:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
