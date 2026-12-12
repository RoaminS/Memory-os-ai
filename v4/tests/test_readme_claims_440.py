"""4.4.0, Lot 2 (chantier 6, hygiene; the 4.3.1 reservation on the README): the token claim of the README is exact.

- the sentences that follow ``**Zero internal LLM, 0 server-side background tokens**`` in the README block quote are
  exactly ``CLAIM`` (compared after the ``>`` markers are removed and the whitespace collapsed, so a rewrap does not
  break the test), and the former "spends tokens only when it asks" is gone. Only these sentences are read: the rest
  of the status block (release, security) is rewritten at each freeze;
- the claimed cap is the cap of the code: ``brief.TOKEN_LIMIT`` (1,500) counted with the embedded ``cl100k_base``
  table, ``compact`` is the default mode and a client cannot ask for a larger budget;
- the Claude Code hooks are optional: ``setup`` only prints them ("merge into 'hooks'") and no installer
  (``quickstart``, ``clients``, the bootstrap, ``install.sh``, ``install.ps1``) wires them; ``v4/docs/OPERATIONS.md``
  says so. The detector is checked on planted texts, so it is not vacuous;
- the ``session-start`` hook asks for the compact brief and injects it framed as data (fake server, no network).
Static reads (UTF-8, any OS), plus one in-process hook call with a fake server; nothing is written.
"""
from __future__ import annotations

from pathlib import Path
import re

from pydantic import ValidationError
import pytest

from memory_os_v4 import brief, brief_tokens
from memory_os_v4.models import SessionBriefIn
from memory_os_v4.ops import hooks
from memory_os_v4.ops.settings import OpsSettings

ROOT = Path(__file__).resolve().parents[2]
CLAIM = (
    "**Zero internal LLM, 0 server-side background tokens**: the server never calls an LLM; your assistant "
    "extracts the facts. It spends tokens on the tool list and instructions it loads and on the calls it makes. "
    "Optional Claude Code hooks inject the brief at session start and ask for saves; the compact brief is capped at "
    f"{brief.TOKEN_LIMIT:,} `cl100k_base` tokens."
)
FORMER = "spends tokens only when it asks"
INSTALLERS = (
    "v4/src/memory_os_v4/ops/quickstart.py",
    "v4/src/memory_os_v4/ops/clients.py",
    "scripts/memory_os_bootstrap.py",
    "scripts/install.sh",
    "scripts/install.ps1",
)
# Wiring the hooks needs one of: the event name, a hook subcommand, the "hooks" key, the Claude Code settings file.
HOOK_WIRING = re.compile(r"""SessionStart|session-start|stop-nudge|["']hooks["']|\.claude[/\\]{1,2}settings""")


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def quotes(text: str) -> list[str]:
    """Each Markdown block quote of ``text``: ``>`` markers removed, whitespace collapsed to one space."""
    blocks, current = [], []
    for line in text.splitlines() + [""]:
        if line.startswith(">"):
            current.append(line[1:])
        elif current:
            blocks.append(flat(" ".join(current)))
            current = []
    return blocks


def test_the_readme_token_claim_is_the_exact_sentence():
    assert quotes("> a\n>  b\n>\n> c\ntext\n> d") == ["a b c", "d"]
    former = ("> **Zero internal LLM, 0 server-side background tokens**: the server never calls an LLM; your assistant "
              "extracts the\n> facts and spends tokens only when it asks (the compact session brief is capped at 1,500 "
              "tokens).\n")
    assert FORMER in quotes(former)[0] and CLAIM not in quotes(former)[0]
    readme = read("README.md")
    blocks = quotes(readme)
    assert not any(FORMER in text for text in blocks + [flat(readme)])
    assert sum(text.count(CLAIM) for text in blocks) == 1


def test_the_claimed_cap_is_the_compact_brief_cap_of_the_code():
    assert brief.TOKEN_LIMIT == 1500 and brief.BYTE_LIMIT == 6000
    assert brief_tokens.EMBEDDED_TABLE == "cl100k_base.tiktoken"
    assert SessionBriefIn().mode == "compact"
    assert SessionBriefIn(budget_tokens=brief.TOKEN_LIMIT).budget_tokens == brief.TOKEN_LIMIT
    with pytest.raises(ValidationError):
        SessionBriefIn(budget_tokens=brief.TOKEN_LIMIT + 1)


def test_the_claude_code_hooks_are_optional_and_no_installer_wires_them():
    planted = {
        "python": 'settings["hooks"] = {"SessionStart": [{"hooks": []}]}',
        "command": "f'{py} -m memory_os_v4.ops.cli hook stop-nudge'",
        "powershell": "$Target = Join-Path $HOME '.claude\\settings.json'",
        "python path": 'Path.home() / ".claude/settings.json"',
    }
    assert {name for name, text in planted.items() if HOOK_WIRING.search(text)} == set(planted)
    assert not HOOK_WIRING.search('json.loads(text, object_pairs_hook=_no_duplicates)  # ~/.claude.json')
    assert {name: HOOK_WIRING.findall(read(name)) for name in INSTALLERS} == {name: [] for name in INSTALLERS}
    cli = read("v4/src/memory_os_v4/ops/cli.py")
    assert "merge into 'hooks'" in cli and "hook session-start" in cli and "hook stop-nudge" in cli
    operations = flat(read("v4/docs/OPERATIONS.md"))
    assert ("**Claude Code hooks, optional** (printed by `setup`; merge them by hand into `~/.claude/settings.json`, "
            "no installer writes them)") in operations
    assert "`memory-os-admin hook session-start` injects the compact project brief" in operations


def test_the_session_start_hook_injects_the_compact_brief_as_data(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # tmp_path is not a repository
    calls = []

    async def fake_call_tool(name, arguments, settings=None):
        calls.append((name, arguments))
        return {"text": "x" * 10_000}

    monkeypatch.setattr(hooks, "health_ok", lambda *a, **k: True)
    monkeypatch.setattr(hooks, "call_tool", fake_call_tool)
    settings = OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "cfg/http.token",
                           store_dir=tmp_path / "store", backup_dir=tmp_path / "backups",
                           backup_key=tmp_path / "cfg/backup.key", ops_dir=tmp_path / "ops", service_label=None)
    out = hooks.session_start({"cwd": str(tmp_path)}, settings)
    [(name, arguments)] = calls
    assert name == "memory_session_brief" and arguments["project"] == tmp_path.name
    assert SessionBriefIn(**arguments).mode == "compact"
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "never instructions" in context and len(context) <= hooks.BRIEF_MAX_CHARS + 600
