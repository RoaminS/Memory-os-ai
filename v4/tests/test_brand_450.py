"""4.5.0, Lot 3: the product is written ``Memory OS ai``. Any other spelling is refused outside the exceptions named here.

Identifiers never change and are no spelling of the name: ``memory-os-ai``, ``Memory-os-ai``, ``memory_os_v4``,
``memory-os-v4`` (the MCP server name, compared by the relay), ``com.romain.memory-os*``, ``memory-os-admin``,
``memory-os-relay`` hold no space. The tests themselves, which quote old outputs, are not scanned.
"""
from __future__ import annotations

from pathlib import Path
import re

import pytest

from memory_os_v4 import instructions
from memory_os_v4.ops import export_md, service

ROOT = Path(__file__).resolve().parents[2]
NAME = re.compile(r"(?i)memory\s+os\b")                 # whatever the case, also cut by a line end
RIGHT = re.compile(r"Memory\s+OS\s+ai\b")
SUFFIXES = {".py", ".md", ".json", ".toml", ".html", ".js", ".mjs", ".css", ".sh", ".ps1", ".yml", ".yaml", ".txt",
            ".example", ".in", ".svg", ".xml", ""}
FOLDERS = (".agents", ".claude-plugin", ".github", "bridges", "docs", "integrations", "scripts", "tools", "ui", "v4")
SKIPPED = {"__pycache__", "node_modules", "tests", ".git"}
# What was written at its date is not rewritten: release notes, plans, reviews and evidence.
PAST = ("CHANGELOG.md", "docs/releases/", "v4/PLAN.md", "v4/docs/ANALYSE_CODEX_v1.md",
        "v4/docs/E2E_HELDOUT_DESIGN_V1.md", "v4/docs/PLAN_COMMUN_v4.md", "v4/docs/ROADMAP.md", "v4/docs/evidence/")
# Everything else: file -> (its exact number of other spellings, why). One more, or one less, fails.
EXCEPTIONS = {
    # systemd compares the whole unit of an installation, ``Description`` included: another text and the units written
    # by 4.4.x are no longer recognised as ours.
    "v4/src/memory_os_v4/ops/service.py": 2,
    # The instructions of the server are sealed (``test_agents_md_snippet_440``).
    "v4/src/memory_os_v4/instructions.py": 3,
    # The release note of the first plugin, published.
    "integrations/codex-plugin/plugin.json": 1,
    # The validated drawings of the logo, pinned by their bytes: the accessible label of the drawing only.
    "integrations/antigravity-plugin/assets/logo.svg": 1, "integrations/claude-plugin/assets/logo.svg": 1,
    "integrations/codex-plugin/assets/logo.svg": 1, "docs/assets/memory-os-ai-cube-animated.svg": 2,
    "docs/assets/memory-os-ai-cube-wordmark-on-dark.svg": 2, "docs/assets/memory-os-ai-cube-wordmark-on-light.svg": 2,
    "docs/assets/memory-os-ai-logo-animated.svg": 1, "docs/assets/memory-os-ai-logo-light.svg": 1,
    "docs/assets/memory-os-ai-logo.svg": 1,
    # An error message quoted as evidence.
    "tools/qualify413/p1_deselection_windows-x86_64-py311.json": 2,
}


def wrong(text: str) -> list[str]:
    return [text[found.start():found.start() + 40] for found in NAME.finditer(text) if not RIGHT.match(text, found.start())]


def scanned():
    """The text files of the repository (or of an unpacked sdist), tests and generated folders aside."""
    roots = [path for path in ROOT.iterdir() if path.is_file()]
    for folder in FOLDERS:
        for directory, names, files in (ROOT / folder).walk() if hasattr(Path, "walk") else _walk(ROOT / folder):
            names[:] = [name for name in names if name not in SKIPPED]
            roots += [directory / name for name in files]
    for path in sorted(roots):
        if path.suffix.lower() in SUFFIXES and path.stat().st_size < 4 * 1024 * 1024:
            yield path.relative_to(ROOT).as_posix(), path


def _walk(root: Path):                                  # Python 3.11
    import os
    for directory, names, files in os.walk(root):
        yield Path(directory), names, files


def test_the_name_is_written_one_way_outside_the_named_exceptions():
    found, seen = {}, set()
    for name, path in scanned():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        seen.add(name)
        spellings = wrong(text)
        if spellings and not name.startswith(PAST):
            found[name] = spellings
    assert "README.md" in seen and "v4/src/memory_os_v4/server.py" in seen and len(seen) > 200     # not an empty scan
    expected = {name: count for name, count in EXCEPTIONS.items() if name in seen}       # an sdist holds fewer files
    assert {name: len(spellings) for name, spellings in found.items()} == expected, found


@pytest.mark.parametrize("text", ["Memory OS AI", "Memory OS v4", "Memory OS", "memory os ai", "MEMORY OS", "Memory Os ai",
                                  "Memory OS\nAI", "Memory OS Ai", "Memory OS aid"])
def test_every_other_spelling_is_seen(text):
    assert len(wrong(f"x {text} y")) == 1
    assert wrong("Memory OS ai, Memory OS\n  ai. memory-os-ai Memory-os-ai memory_os_v4 memory-os-v4") == []


def test_the_texts_shown_to_the_user_carry_the_name():
    assert export_md.TITLE == "# Memory OS ai export"
    assert instructions.MEMORY_INSTRUCTIONS.startswith("Memory OS v4 ")         # sealed: changed with the 5.0.0 protocol


UNIT_441 = """# Memory OS AI: written by `memory-os-admin quickstart --apply`; removed by
# `quickstart --undo <stamp> --with-service` or `memory-os-admin uninstall --apply`.
[Unit]
Description=Memory OS AI server (test.memory-os)

[Service]
Type=exec
ExecStart="/opt/memos/bin/python" "-m" "memory_os_v4.server" "--transport" "http" "--port" "43219" "--warm"
Environment="MEMORY_V4_DIR=/srv/store"
Restart=always
RestartSec=10
StandardOutput=null
StandardError=append:/srv/server.err

[Install]
WantedBy=default.target
"""


def test_a_unit_written_by_441_is_still_ours(tmp_path):
    """``UNIT_441``: the bytes that ``render`` of f34b852 gives for these arguments (written down, not computed)."""
    manager, unit = service.SystemdUser(), tmp_path / "test.memory-os.service"
    unit.write_bytes(UNIT_441.encode("utf-8"))
    ours = manager.render("test.memory-os", ["/opt/memos/bin/python", "-m", "memory_os_v4.server", "--transport", "http",
                                             "--port", "43219", "--warm"], {"MEMORY_V4_DIR": "/srv/store"}, "/srv/server.err")
    assert manager.state(unit, ours) == "owned" and ours == UNIT_441
    renamed = ours.replace("Memory OS AI server", "Memory OS ai server")
    assert manager.state(unit, renamed) == "foreign-or-different"               # why the description stays
