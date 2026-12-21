"""4.5.0, Lot 4: whether a long job of ``ci.yml`` has something to prove for this push. Stdlib only.

    python tools/ci_changes.py formal|ui >> "$GITHUB_OUTPUT"

Prints ``formal=true`` or ``ui=false``... and the reason on standard error. The base is ``main`` as this branch left it (the
merge base with ``origin/main``), never the previous push: a proof broken by one push stays red at the next one, whatever
that one changes. On ``main`` itself, for the weekly run and when asked by hand: everything is played. ``formal``: a file of ``formal/`` or one of the
sources that ``formal/model.json`` says it models; ``ui``: the pages, what serves them, their checks. In doubt (no base, an
unknown base, an unreadable model), the answer is true. Without any ``formal/`` in the tree there is nothing to prove: false."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ALWAYS = (".github/workflows/ci.yml", "tools/ci_changes.py")
LEXICAL_LOCK = "v4/src/memory_os_v4/resources/qualified_runtime_constraints_lexical_ubuntu2404-x86_64-py311_v1.txt"
UI = ("ui/", "v4/src/memory_os_v4/resources/ui/", "v4/src/memory_os_v4/mcp_app.py", "v4/src/memory_os_v4/ops/admin_ui.py",
      "v4/tests/ui_client_440.py", "v4/tests/test_admin_ui_http_440.py", "v4/tests/test_relay_resources_http_440.py", LEXICAL_LOCK)


def watched(job: str, root: Path) -> tuple[str, ...] | None:
    """The files (or folders, with a final slash) whose change runs ``job``; None: nothing to prove in this tree."""
    if job == "ui":
        return (*UI, *ALWAYS)
    if not (root / "formal").is_dir():
        return None
    sources = json.loads((root / "formal/model.json").read_text(encoding="utf-8"))["sources"]
    if not sources or not all(isinstance(source, str) for source in sources):
        raise ValueError("formal/model.json names no source")
    return ("formal/", *sources, LEXICAL_LOCK, *ALWAYS)


def changed(base: str, root: Path) -> list[str] | None:
    """The files that differ from ``base``; None when it is not a commit of this clone."""
    if len(base) != 40 or set(base) == {"0"} or not all(c in "0123456789abcdef" for c in base):
        return None
    done = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"], cwd=root, capture_output=True)
    return None if done.returncode else [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]


def base_of(event: str, ref: str, root: Path = ROOT) -> str:
    """The commit to compare with; "" (everything is played) on ``main``, a scheduled or manual run, or without ``origin/main``."""
    if event in ("schedule", "workflow_dispatch") or ref == "refs/heads/main":
        return ""
    done = subprocess.run(["git", "merge-base", "origin/main", "HEAD"], cwd=root, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def decide(job: str, base: str, root: Path = ROOT) -> tuple[bool, str]:
    try:
        paths = watched(job, root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return True, f"formal/model.json cannot be read ({type(exc).__name__})"
    if paths is None:
        return False, "there is no formal/ in this tree: NOTHING was proved"
    files = changed(base, root)
    if files is None:
        return True, "no usable base commit"
    hit = [name for name in files if name in paths or any(name.startswith(path) for path in paths if path.endswith("/"))]
    return bool(hit), f"{len(files)} files changed, {len(hit)} watched{': ' + hit[0] if hit else ''}"


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in ("formal", "ui"):
        print("usage: ci_changes.py formal|ui", file=sys.stderr)
        return 2
    run, reason = decide(argv[0], base_of(os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("GITHUB_REF", "")))
    print(f"{argv[0]}: {'played' if run else 'not played'}: {reason}", file=sys.stderr)
    print(f"{argv[0]}={'true' if run else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
