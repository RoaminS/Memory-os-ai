"""4.5.0, Lot 4: a throwaway memory server with synthetic data and `memory-os-admin ui` in front of it, for the browser
checks of ui/browser/. Prints ONE line of JSON, {"url": the one-time link}, then waits: the end of its standard input stops
everything. Ephemeral ports, a throwaway HOME, store and token (the helpers of v4/tests); lexical profile."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "v4/src"), str(ROOT / "v4/tests")]

import test_admin_ui_http_440 as admin440  # noqa: E402
import test_relay_resources_http_440 as relay440  # noqa: E402
import ui_client_440 as ui  # noqa: E402

PROJECT = "browser-checks"


def seed(env, token) -> None:
    def call(name, arguments):
        status, answer = ui.http_rpc(env["MEMORY_V4_URL"], token, ui.call(1, name, arguments))
        result = json.loads(answer["result"]["content"][0]["text"])
        assert status == 200 and result.get("ok") is not False, result
        return result
    facts = [{"text": f"Synthetic fact number {n}: the harbour opens at dawn and the lighthouse is repainted every spring.",
              "tags": ["decision"] if n % 9 == 0 else ["note"], "entities": ["Harbour"],
              "event_time": f"2026-11-{n % 28 + 1:02d}"} for n in range(60)]
    call("memory_add_facts", {"project": PROJECT, "facts": facts})
    # On its own, and last: the newest rows come first, and the first page must hold it.
    [old] = call("memory_add_facts", {"project": PROJECT, "facts": [{"text": "The lighthouse keeper leaves at noon."}]})["added"]
    call("memory_add_facts", {"project": PROJECT, "facts": [
        {"text": "The lighthouse keeper leaves at sunset.", "replaces": [old if isinstance(old, str) else old["id"]],
         "code_anchors": [{"path": "src/lighthouse/paint_schedule.py", "symbol": "repaint"}]}]})
    for n in range(3):
        call("memory_task_create", {"project": PROJECT, "request_id": f"task-{n}", "title": f"Synthetic task {n} " + "long " * n,
                                    "next_action": "Read the tide tables."})


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="mos-ui-browser-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        (base / "server").mkdir()
        (base / "admin").mkdir()
        real = ui.child_env
        ui.child_env = lambda folder, **extra: real(folder, MEMORY_V4_WORK_STATE="1", MEMORY_V4_PROJECT="*", **extra)
        with relay440.served(base / "server") as (env, token, _):
            from types import SimpleNamespace
            seed(env, token)
            admin = admin440.Admin(admin440.admin_env(SimpleNamespace(env=env), base / "admin"), "--no-open", "--project", PROJECT)
            try:
                port, nonce = admin.link()
                print(json.dumps({"url": f"http://127.0.0.1:{port}/s/{nonce}"}), flush=True)
                sys.stdin.read()
            finally:
                admin.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
