"""4.4.0, Lot 6 (D20; arbitrages G2-G5 of Lot 6): the Antigravity plugin bundle ``integrations/antigravity-plugin/``.

- Filiation: the bundle is the six files of the plugin validated in 4.3.1 (``SOURCE_SHA256``; their ``shasum -a 256``
  list hashes to ``SOURCE_SUMS_SHA256``, the fingerprint recorded before the copy). ``VERBATIM`` files are the source
  bytes (none since 4.4.1: manifest, launch command and logo follow the marketplace review of 4.4.0); ``REWRITTEN``
  files are pinned by ``BUNDLE_SHA256``. Both pins are taken with the package version written as
  ``SOURCE_VERSION``, so the freeze of a release changes only the four version lines (G2) and nothing else passes.
- G2 (critique B1): ``plugin.json`` version, the ``==X`` pin of ``mcp_config.json``, and the pin and status of the
  README are ``memory_os_v4.__version__``; no other text of the bundle names a version.
- G4 (D20): ``plugin.json`` holds only fields of the loader schema (``agy plugin validate --strict`` refuses any other
  top-level field): the UI entrypoints are the server's ``_meta`` of ``memory_open_dashboard`` (Lot 3), not here.
- G3: the rules carry the ``agents-md v1`` block (Lot 4) byte for byte between its markers; the texts state the local
  dashboard (``memory_open_dashboard``) and the write guard (``secret_guard``, ``secret_detected``); clean bytes, no
  personal path, no finding of the guard; every tool they name exists.
- G3, exclusion: the bundle enters neither the wheel nor the sdist. In an unpacked sdist (recognized by its seed
  ``_memory_os_build_source.json``, as ``ui_sources()`` of ``test_ui_build_440``) every check of the bundle proves that
  exclusion instead; anywhere else a missing bundle is a failure. Same nodes in both modes.
``agy plugin validate --strict`` itself runs outside pytest, on the maintainer's Mac (G5).
Lexical, collected on every cell: no engine, no network, no marker, no skip; static reads, nothing is written.
"""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

from memory_os_v4 import __version__ as V
from memory_os_v4 import mcp_app, secret_guard, server
from memory_os_v4.ops.agents_md import AGENTS_MD

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "integrations" / "antigravity-plugin"
SEED = ROOT / "_memory_os_build_source.json"            # memory_os_build.SEED: present in an unpacked sdist only

# The source: plugin/ of the 4.3.1 bundle validated by agy (6 files, read-only, never its docs/), fingerprinted before
# the copy of Lot 6. Append nothing here: a new source would be a new filiation.
SOURCE_VERSION = "4.3.1"
SOURCE_SHA256 = {
    "README.md": "958085ff8db3bade1828b4c8dee743ca3adcf9554f2b2a9361afba5e858f6a67",
    "assets/logo.svg": "0f6899fb59b062e742d53295b82ad870567b72021dd931276c90fd72d7acfccb",
    "mcp_config.json": "17dd74211e5bfac4ecbcb7942cea33c9791730fadd72b6b1d79c5cf003bc381b",
    "plugin.json": "3e425c3a67d6922596d4c1775028793803f60b82bfeeb05c816dd72dd96b4d28",
    "rules/AGENTS.md": "c4588adf61f6a5d9c9d45ae01d8feb3549dc6c80a3094e31911101f6c773c224",
    "skills/memory-os-workflow/SKILL.md": "15a3c6515f18a64d60ddcbd2bc1842776ea383b1ec37d951eb8eafffeb79d3b2",
}
SOURCE_SUMS_SHA256 = "f6880136c29001d8c9e475c63f95028a3f6aec403c58be2ebe541d2c2ff8cbb0"
FILES = tuple(sorted(SOURCE_SHA256))
VERBATIM = ()                                                              # the source bytes (version lines aside)
REWRITTEN = FILES
TEXTS = ("README.md", "rules/AGENTS.md", "skills/memory-os-workflow/SKILL.md")
# Each file, with the package version written as SOURCE_VERSION. A change of a text is reviewed, then pinned here.
BUNDLE_SHA256 = {
    **{name: SOURCE_SHA256[name] for name in VERBATIM},
    "README.md": "144accc4771191e5c2159ca0adea14b02d95d2f46af6cda06d801f8459e433ac",
    "assets/logo.svg": "5d75d6930999bf3cc5b4129b6531d9a4ac021afe2715d7623136ce782e701d07",
    "mcp_config.json": "68748070b566b0259d540c44668a2b6ff7431e75c189e4da7cb31e33bca774ac",
    "plugin.json": "c42447a13316307f8b3d264ab3c99da3b788ef80fc719ee3a1466ba7a2c1edbc",
    "rules/AGENTS.md": "26a6e0fc379585c00ea80ecf4e293e90c1291b1388e44040f71b14717a88f897",
    "skills/memory-os-workflow/SKILL.md": "50d0621b39dba2ca32219aaa02c58b84374bbf55e027e7aca9f784365b67034e",
}
# G2: the only places that name a version, and how many times.
VERSION_LINES = {"plugin.json": 1, "mcp_config.json": 1, "README.md": 2}
TRIPLE = re.compile(r"(?<![\d.])\d+\.\d+\.\d+(?!\d|\.\d)")       # 4.3.1, v4.3.1, 4.3.1.dev0; not an address
# The fields this bundle may use, of the published schema (antigravity.google/schemas/v1/plugin.json, read on
# 2026-12-15: no additional property).
LOADER_FIELDS = {"name", "displayName", "version", "description", "logo", "suggestedPrompts", "author", "homepage",
                 "repository", "license", "keywords", "disabled"}
DESCRIPTION_MAX = 160
PYTHON = "3.11"                                  # the minor version common to every platform cell
ENV = {
    "MEMORY_V4_DIR": "${PLUGIN_DATA}/store",
    "MEMORY_V4_RETRIEVAL_PROFILE": "lexical",
    "MEMORY_V4_STORE_BACKEND": "sqlite_s1",
    "MEMORY_V4_WORK_STATE": "true",
    "MEMORY_V4_MAINTENANCE_MODE": "disabled",
    "MEMORY_V4_PROJECT": "*",
    "MEMORY_V4_BM25_PROFILE": "scoped_literal",
    "MEMORY_V4_LEXICAL_GUARD_K": "3",
}
PERSONAL = ("/Users/", "/home/", "\\Users\\", "~/", ".gemini", "memory-os-local", "dev440", "scratch")
BEGIN = "<!-- memory-os-ai agents-md v1 begin: printed by `memory-os-admin snippet agents-md` -->\n"
END = "<!-- memory-os-ai agents-md v1 end -->\n"


def bundle():
    """``integrations/antigravity-plugin`` of a checkout; None in an unpacked sdist (which must then exclude it, G3);
    a failure anywhere else."""
    if PLUGIN.is_dir():
        return PLUGIN
    assert SEED.is_file(), "integrations/antigravity-plugin is missing outside an unpacked sdist"
    assert not (ROOT / "integrations").exists()
    sealed = json.loads(SEED.read_text(encoding="utf-8"))["source_files"]
    assert sealed and not [name for name in sealed if name.startswith("integrations")]
    return None


def raw(name: str) -> bytes:
    return (PLUGIN / name).read_bytes()


def text(name: str) -> str:
    return raw(name).decode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def as_source(data: bytes) -> bytes:
    """The bytes with the package version written as the source's (the identity while V == SOURCE_VERSION)."""
    return data.replace(V.encode("ascii"), SOURCE_VERSION.encode("ascii"))


# --------------------------------------------------------------------------------------------- filiation (G3)
def test_the_source_fingerprints_are_the_recorded_ones():
    sums = "".join(f"{SOURCE_SHA256[name]}  {name}\n" for name in sorted(SOURCE_SHA256))   # shasum -a 256 format
    assert sha256(sums.encode("ascii")) == SOURCE_SUMS_SHA256
    assert set(VERBATIM) | set(REWRITTEN) == set(FILES) and not set(VERBATIM) & set(REWRITTEN)
    assert set(BUNDLE_SHA256) == set(FILES)
    # Exactly the rewritten texts differ from the source; the verbatim files are the source.
    assert {name for name in FILES if BUNDLE_SHA256[name] != SOURCE_SHA256[name]} == set(REWRITTEN)
    assert re.fullmatch(r"\d+\.\d+\.\d+", V) and re.fullmatch(r"\d+\.\d+\.\d+", SOURCE_VERSION)


def test_the_bundle_is_exactly_the_source_files():
    root = bundle()
    if root is None:
        return
    found = sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                   if not p.is_dir() and p.name != ".DS_Store")
    assert found == list(FILES)
    assert not [p for p in root.rglob("*") if p.is_symlink()]
    assert all((root / name).is_file() and (root / name).stat().st_size > 0 for name in FILES)
    assert sorted(p.name for p in (ROOT / "integrations").iterdir() if p.name != ".DS_Store") == [
        "antigravity-plugin", "claude-plugin", "codex-plugin", "frameworks"]   # frameworks: 4.5.0, Lot 9


@pytest.mark.parametrize("name", FILES)
def test_each_file_descends_from_the_source(name):
    if bundle() is None:
        return
    data = raw(name)
    assert sha256(as_source(data)) == BUNDLE_SHA256[name], f"{name}: unreviewed change (or a version elsewhere)"
    if name in VERBATIM:
        assert data.count(V.encode("ascii")) == VERSION_LINES.get(name, 0)
        assert sha256(as_source(data)) == SOURCE_SHA256[name]


# ------------------------------------------------------------------------------------ exclusion (G3, D6 rule)
def test_the_bundle_never_enters_the_wheel_or_the_sdist(monkeypatch):
    lines = [line.split() for line in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    for words in lines:
        assert words[0] not in {"graft", "global-include", "prune"}, words
        assert not (words[0] == "include" and any(word.startswith("*") for word in words[1:])), words
        assert not any("integrations" in word or "antigravity" in word for word in words[1:]), words
    setuptools = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    assert setuptools["packages"]["find"] == {"where": ["v4/src"], "include": ["memory_os_v4*"]}
    patterns = [p for values in setuptools["data-files"].values() for p in values]
    assert patterns and not [p for p in patterns if "integrations" in p or p.startswith(("*", "**"))]
    root = bundle()
    if root is None:
        return
    monkeypatch.syspath_prepend(str(ROOT))
    import memory_os_build
    files = [p.relative_to(ROOT).as_posix() for p in root.rglob("*") if p.is_file()]
    assert len(files) >= len(FILES)
    assert [name for name in files if memory_os_build.selected(name, ROOT)] == []
    assert not any(name.startswith("integrations") for name in memory_os_build.source_inventory(ROOT))


# ------------------------------------------------------------------------------------- the loader files (G4)
def test_plugin_json_is_the_loader_schema_at_the_package_version():
    if bundle() is None:
        return
    manifest = json.loads(text("plugin.json"))
    assert set(manifest) <= LOADER_FIELDS
    assert not {"publisher", "entrypoints", "$schema"} & set(manifest)
    assert manifest["name"] == "memory-os-ai" and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", manifest["name"])
    assert manifest["version"] == V
    assert manifest["logo"] == "assets/logo.svg" and (PLUGIN / manifest["logo"]).is_file()
    prompts = manifest["suggestedPrompts"]
    assert len(prompts) == 3 and all(isinstance(p, str) and p.strip() for p in prompts)
    readme = text("README.md")
    assert all(f'*"{prompt}"*' in readme for prompt in prompts)            # the README offers exactly these
    assert manifest["homepage"].startswith("https://")
    # 4.4.1: the schema wants a URL string (agy 1.5.20 also accepted the npm object of 4.4.0).
    assert manifest["repository"] == "https://github.com/RoaminS/Memory-os-ai"
    assert 0 < len(manifest["description"]) <= DESCRIPTION_MAX
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert manifest["license"] == project["license"]
    keywords = manifest["keywords"]
    assert keywords and len(set(keywords)) == len(keywords) and all(re.fullmatch(r"[a-z0-9-]+", k) for k in keywords)
    # The UI entrypoints live on the server (Lot 3): the tool that carries them is the one the texts name.
    entrypoints = mcp_app.TOOL_META[mcp_app.OPEN_DASHBOARD][mcp_app.ANTIGRAVITY_UI]["entrypoints"]
    assert {entry["type"] for entry in entrypoints} == {"aux_pane", "global"}
    assert mcp_app.TOOL_META[mcp_app.OPEN_DASHBOARD]["ui"]["resourceUri"] == mcp_app.DASHBOARD_URI


def test_mcp_config_starts_this_version_of_the_server_in_stdio_with_a_private_store():
    if bundle() is None:
        return
    config = json.loads(text("mcp_config.json"))
    assert list(config) == ["mcpServers"] and list(config["mcpServers"]) == ["memory-os-v4"]
    entry = config["mcpServers"]["memory-os-v4"]
    assert set(entry) == {"command", "args", "env"} and entry["command"] == "uvx"
    pin = f"memory-os-ai[ops,brief]=={V}"
    # 4.4.1: without --python, uvx takes the newest Python it finds (3.14 on the maintainer's Mac: no cell has it).
    assert entry["args"] == ["--python", PYTHON, "--from", pin, "memory-os-ai", "--transport", "stdio"]
    cells = re.findall(r"^\| (?:macOS|Ubuntu|Windows)[^|]*Python ([^|]+?) \|",
                       (ROOT / "README.md").read_text(encoding="utf-8"), flags=re.M)
    assert len(cells) == 5 and sum(PYTHON in cell for cell in cells) == 4
    assert f"- Python {PYTHON}: the plugin asks `uvx` for this version" in text("README.md")
    assert entry["env"] == ENV                                     # no MEMORY_V4_URL, no token: a private store
    package = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))["packages"][0]
    assert pin in [argument.get("value") for argument in package["runtimeArguments"]]
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["memory-os-ai"] == "memory_os_v4.server:run"


# ------------------------------------------------------------------------------------------ versions (G2, B1)
@pytest.mark.parametrize("name", FILES)
def test_only_the_four_version_lines_name_a_version(name):
    if bundle() is None:
        return
    content = text(name)
    found = TRIPLE.findall(content)
    assert found == [V] * VERSION_LINES.get(name, 0), (name, found)
    assert set(re.findall(r"\b4\.\d+\.\d+\b", content)) <= {V}
    assert "scheduled for" not in content.lower()
    if name == "plugin.json":
        assert f'\n  "version": "{V}",\n' in content
    if name == "mcp_config.json":
        assert f'\n        "memory-os-ai[ops,brief]=={V}",\n' in content
    if name == "README.md":
        assert f"(`uvx --python {PYTHON} --from memory-os-ai[ops,brief]=={V} memory-os-ai --transport stdio`)" in content
        assert f"- **Status:** Alpha (`memory-os-ai {V}` on PyPI; GitHub Immutable Releases).\n" in content


def test_the_version_pattern_is_not_vacuous():
    assert TRIPLE.findall("pin ==4.3.1, v4.4.0; 127.0.0.1 and 4.3.1.dev0") == ["4.3.1", "4.4.0", "4.3.1"]


# ----------------------------------------------------------------------------------------------- the texts (G3)
def test_the_rules_carry_the_agents_md_block_byte_for_byte():
    if bundle() is None:
        return
    rules = text("rules/AGENTS.md")
    assert AGENTS_MD.startswith(BEGIN) and AGENTS_MD.endswith(END)
    assert rules.count(AGENTS_MD) == 1 and rules.count(BEGIN) == 1 and rules.count(END) == 1
    before, after = rules.split(AGENTS_MD)
    assert before.startswith("# Memory OS ai (Antigravity plugin)\n") and after.strip()
    assert "memory-os-ai agents-md v" not in before + after and "<!--" not in before + after
    outside = " ".join((before + after).split())
    assert "store private to Antigravity" in outside and "`memory_open_dashboard` only when the user asks" in outside


def test_the_texts_state_the_dashboard_and_the_write_guard():
    if bundle() is None:
        return
    for name in ("README.md", "skills/memory-os-workflow/SKILL.md"):
        flat = " ".join(text(name).split())
        for phrase in ("`memory_open_dashboard`", "dashboard", "`secret_guard`", "`secret_detected`",
                       'side pane "+" menu or the left sidebar', "Without that support the tool is not listed",
                       "never the value", "project `*`", "Keep one memory server active"):
            assert phrase in flat, (name, phrase)
    skill = " ".join(text("skills/memory-os-workflow/SKILL.md").split())
    assert "Call `memory_open_dashboard` only when the user asks to open or see it." in skill
    assert "Call only when the user asks to open or see it" in server.TOOL_DESCRIPTIONS[mcp_app.OPEN_DASHBOARD]
    assert mcp_app.OPEN_DASHBOARD in mcp_app.UI_TOOLS                  # hidden without the UI capability, as stated
    assert "`write_guards`" in skill and "`mcp_app`" in skill
    front = text("skills/memory-os-workflow/SKILL.md").split("---\n")
    assert front[0] == "" and "\nname: memory-os-workflow\n" in "\n" + front[1] and "description: >-\n" in front[1]


def test_the_tool_and_command_names_of_the_texts_exist():
    if bundle() is None:
        return
    quoted = {word for name in TEXTS for word in re.findall(r"`([^`\n]+)`", text(name))}
    tools = {word for word in quoted if word.startswith("memory_")}
    assert mcp_app.OPEN_DASHBOARD in tools and tools <= set(server.TOOL_MODELS), sorted(tools - set(server.TOOL_MODELS))
    scripts = set(tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"])
    commands = {word.split()[0] for word in quoted if word.startswith("memory-os-")}
    assert commands <= scripts | {"memory-os-workflow"}, commands


@pytest.mark.parametrize("name", FILES)
def test_the_bundle_holds_clean_bytes_no_personal_path_and_no_guard_finding(name):
    if bundle() is None:
        return
    data = raw(name)
    content = data.decode("utf-8")                                           # strict UTF-8
    assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data and b"\0" not in data and b"\t" not in data
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")
    assert all(line == line.rstrip() for line in content.split("\n"))
    assert [word for word in PERSONAL if word in content] == []
    assert secret_guard.DEFAULT.scan_text(content) == []
