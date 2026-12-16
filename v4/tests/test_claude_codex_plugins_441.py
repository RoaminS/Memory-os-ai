"""4.4.1: the Claude and Codex plugin bundles (``integrations/claude-plugin``, ``integrations/codex-plugin``) and the two
catalogs at the root of the repository (``.claude-plugin/marketplace.json``, ``.agents/plugins/marketplace.json``).

- Every version is ``memory_os_v4.__version__``; both launch commands are the exact pin under Python 3.11.
- The store is in the data directory of the plugin, through the variable of each host. Codex replaces ``${PLUGIN_DATA}``
  only for the portable ``plugin.json`` + ``mcp.json`` (measured on codex 0.153.4 and 0.178.0-alpha.5): the compatibility
  manifest ``.codex-plugin/plugin.json`` therefore declares NO server, and there is no ``.mcp.json`` beside it.
- None of these files enters the wheel or the sdist. In an unpacked sdist every check proves that exclusion instead.
``claude plugin validate --strict`` and ``codex plugin marketplace add`` run outside pytest, on the maintainer's Mac.
Static reads only: no network, no marker, no skip; nothing is written.
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from memory_os_v4 import __version__ as V
from memory_os_v4 import secret_guard, server

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "_memory_os_build_source.json"
CLAUDE, CODEX = ROOT / "integrations" / "claude-plugin", ROOT / "integrations" / "codex-plugin"
CATALOGS = (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json")
SKILL = "skills/memory-os-workflow/SKILL.md"
ASSETS = ("assets/icon-512.png", "assets/logo.svg")
FILES = {CLAUDE: {".claude-plugin/plugin.json", ".mcp.json", "README.md", SKILL, *ASSETS},
         CODEX: {"plugin.json", "mcp.json", ".codex-plugin/plugin.json", "README.md", SKILL, *ASSETS}}
ARGS = ["--python", "3.11", "--from", f"memory-os-ai[ops,brief]=={V}", "memory-os-ai", "--transport", "stdio"]
PERSONAL = ("/Users/", "/home/", "\\Users\\", ".gemini", "memory-os-local", "dev44", "scratch")


def present() -> bool:
    if CLAUDE.is_dir() and CODEX.is_dir():
        return True
    assert SEED.is_file(), "the plugin bundles are missing outside an unpacked sdist"
    assert not (ROOT / "integrations").exists() and not any((ROOT / name).exists() for name in CATALOGS)
    return False


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def names() -> list:
    return [*CATALOGS, *(f"{folder.relative_to(ROOT).as_posix()}/{name}" for folder in FILES for name in sorted(FILES[folder]))]


def test_the_bundles_are_exactly_their_files():
    if not present():
        return
    for folder, expected in FILES.items():
        found = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir() and p.name != ".DS_Store"}
        assert found == expected
        assert not [p for p in folder.rglob("*") if p.is_symlink()]


def test_git_keeps_the_server_file_of_the_claude_bundle():
    # .gitignore drops every .mcp.json (a local client file): without this exception the bundle is published without
    # its server, and nothing else says so.
    if not present():
        return
    rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert rules.index("!/integrations/claude-plugin/.mcp.json") > rules.index(".mcp.json")


def test_nothing_enters_the_wheel_or_the_sdist(monkeypatch):
    if not present():
        return
    monkeypatch.syspath_prepend(str(ROOT))
    import memory_os_build
    assert [name for name in names() if memory_os_build.selected(name, ROOT)] == []
    assert not any(name.startswith(("integrations", ".claude-plugin", ".agents"))
                   for name in memory_os_build.source_inventory(ROOT))


def test_one_identity_and_one_version_everywhere():
    if not present():
        return
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    manifests = [load(CLAUDE / ".claude-plugin/plugin.json"), load(CODEX / "plugin.json"),
                 load(CODEX / ".codex-plugin/plugin.json"), load(ROOT / "integrations/antigravity-plugin/plugin.json")]
    for m in manifests:
        assert (m["name"], m["version"], m["license"]) == ("memory-os-ai", V, project["license"])
        assert m["repository"] == "https://github.com/RoaminS/Memory-os-ai" and 0 < len(m["description"]) <= 160
        assert m["description"] == manifests[0]["description"] and m["keywords"] == manifests[0]["keywords"]
    for name in names():
        if not name.endswith(".png"):
            found = re.findall(r"(?<![\d.])4\.\d+\.\d+(?!\d|\.\d)", (ROOT / name).read_text(encoding="utf-8"))
            assert set(found) <= {V}, (name, found)


def test_each_host_starts_the_pinned_server_with_its_own_private_store():
    if not present():
        return
    reference = load(ROOT / "integrations/antigravity-plugin/mcp_config.json")["mcpServers"]["memory-os-v4"]["env"]
    claude, codex = load(CLAUDE / ".mcp.json"), load(CODEX / "mcp.json")
    for config, key, variable, kind in ((claude, "memory", "CLAUDE_PLUGIN_DATA", {}),
                                        (codex, "memory-os-v4", "PLUGIN_DATA", {"type": "stdio"})):
        assert list(config["mcpServers"]) == [key]
        assert config["mcpServers"][key] == {**kind, "command": "uvx", "args": ARGS,
                                             "env": {**reference, "MEMORY_V4_DIR": f"${{{variable}}}/store"}}
    # A tool of a Claude plugin is named mcp__plugin_<plugin>_<server>__<tool>: 64 characters at most.
    assert max(len(f"mcp__plugin_memory-os-ai_memory__{tool}") for tool in server.TOOL_MODELS) <= 64


def test_the_codex_compatibility_manifest_never_starts_a_server():
    if not present():
        return
    portable, overlay = load(CODEX / "plugin.json"), load(CODEX / ".codex-plugin/plugin.json")
    assert "mcpServers" not in overlay and not (CODEX / ".mcp.json").exists()
    assert overlay["interface"] == portable["extensions"]["com.openai"]["interface"]
    assert portable["$schema"].startswith("https://agent-plugins.org/schemas/") and "$schema" not in overlay
    assert not {"apps", "hooks"} & set(portable["extensions"]["com.openai"])          # refused in a public archive


def test_the_openai_listing_respects_the_published_limits():
    if not present():
        return
    openai = load(CODEX / "plugin.json")["extensions"]["com.openai"]
    ui = openai["interface"]
    assert len(ui["displayName"]) <= 30 and len(ui["shortDescription"]) <= 30 and len(ui["longDescription"]) <= 4000
    assert 1 <= len(ui["defaultPrompt"]) <= 3 and all(len(p) <= 128 for p in ui["defaultPrompt"])
    assert ui["defaultPrompt"] == load(ROOT / "integrations/antigravity-plugin/plugin.json")["suggestedPrompts"]
    assert all(ui[k].startswith("https://") for k in ("websiteURL", "supportURL", "privacyPolicyURL"))
    cases = openai["review"]["test_cases"]
    assert len(cases["positive"]) == 5 and len(cases["negative"]) == 3
    for case in cases["positive"]:
        assert case["expected_behavior"] and set(case["tools_triggered"].split(", ")) <= set(server.TOOL_MODELS)


def test_the_catalogs_point_at_the_bundles():
    if not present():
        return
    claude, codex = (load(ROOT / name) for name in CATALOGS)
    assert claude["name"] == codex["name"] == "memory-os-ai"                  # memory-os-ai@memory-os-ai in both
    assert [(p["name"], p["source"]) for p in claude["plugins"]] == [("memory-os-ai", "./integrations/claude-plugin")]
    assert [(p["name"], p["source"]) for p in codex["plugins"]] == [
        ("memory-os-ai", {"source": "local", "path": "./integrations/codex-plugin"})]
    assert set(codex["plugins"][0]["policy"]) == {"installation", "authentication"} and codex["plugins"][0]["category"]
    assert "version" not in claude["plugins"][0]                              # plugin.json alone gives it


def test_the_icons_are_the_validated_cube():
    if not present():
        return
    for folder in FILES:
        assert (folder / "assets/icon-512.png").read_bytes() == (ROOT / "docs/assets/memory-os-ai-logo-512.png").read_bytes()
        assert (folder / "assets/logo.svg").read_bytes() == (
            ROOT / "integrations/antigravity-plugin/assets/logo.svg").read_bytes()


@pytest.mark.parametrize("folder", ["claude-plugin", "codex-plugin"])
def test_the_texts_name_real_tools_and_state_what_is_kept(folder):
    if not present():
        return
    root = ROOT / "integrations" / folder
    for name in ("README.md", SKILL):
        content = (root / name).read_text(encoding="utf-8")
        quoted = {word for word in re.findall(r"`(memory_[a-z_0-9]+)`", content)}
        assert quoted and quoted <= set(server.TOOL_MODELS), sorted(quoted - set(server.TOOL_MODELS))
        assert "`secret_guard`" in content
    if folder == "claude-plugin":                                  # uninstalling deletes ${CLAUDE_PLUGIN_DATA}
        readme = (root / "README.md").read_text(encoding="utf-8")
        assert "Uninstalling the plugin deletes its data directory" in readme and "--keep-data" in readme


@pytest.mark.parametrize("name", [n for n in names() if not n.endswith(".png")])
def test_clean_bytes_no_personal_path_and_no_guard_finding(name):
    if not present():
        return
    data = (ROOT / name).read_bytes()
    content = data.decode("utf-8")
    assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data and b"\0" not in data and b"\t" not in data
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")
    assert all(line == line.rstrip() for line in content.split("\n"))
    assert [word for word in PERSONAL if word in content] == []
    assert secret_guard.DEFAULT.scan_text(content) == []
