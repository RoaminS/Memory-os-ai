"""4.3.0, B-5 (Point B of the 4.3.0 contract): one version everywhere it is declared or checked, and the README table
of the assistants on Windows equal to the product's table.

- the version of both ``pyproject.toml`` files, ``memory_os_v4.__version__``, ``server.json`` (both versions and the
  ``--from`` requirement), ``install.sh`` (``RELEASE_TAG``), ``install.ps1`` (``$ReleaseTag``), every one-command URL
  of the README (``install.sh`` and ``install.ps1``), the draft release notes ``docs/releases/v<version>.md`` and the
  first entry of ``CHANGELOG.md``;
- the README section "Assistants on Windows": the clients it says are configured automatically are exactly
  ``clients.WINDOWS_PATHS``, those it gives a fragment for are exactly ``clients.WINDOWS_UNSUPPORTED_REASONS``.
Static reads only (UTF-8, any OS); nothing is written.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib

import memory_os_v4
from memory_os_v4.ops import clients

ROOT = Path(__file__).resolve().parents[2]
V = memory_os_v4.__version__
DOWNLOAD = r"https://github\.com/RoaminS/Memory-os-ai/releases/download/([^/\s\"']+)/"


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_one_version_everywhere_it_is_declared():
    assert re.fullmatch(r"\d+\.\d+\.\d+", V) and V == "4.3.1"
    for name in ("pyproject.toml", "v4/pyproject.toml"):
        assert tomllib.loads(read(name))["project"]["version"] == V, name
    registry = json.loads(read("server.json"))
    package = registry["packages"][0]
    assert registry["version"] == package["version"] == V
    assert f"memory-os-ai[ops,brief]=={V}" in [a.get("value") for a in package["runtimeArguments"]]
    assert re.findall(r'^  RELEASE_TAG="([^"]*)"$', read("scripts/install.sh"), flags=re.M) == [f"v{V}"]
    assert re.findall(r"^    \$ReleaseTag = '([^']*)'$", read("scripts/install.ps1"), flags=re.M) == [f"v{V}"]
    readme = read("README.md")
    for script in ("install.sh", "install.ps1"):
        tags = re.findall(DOWNLOAD + re.escape(script), readme)
        assert tags and set(tags) == {f"v{V}"}, script
    assert (ROOT / "docs" / "releases" / f"v{V}.md").is_file()
    assert re.findall(r"^## (\S+) ", read("CHANGELOG.md"), flags=re.M)[0] == V


def windows_table() -> dict:
    readme = read("README.md")
    start = readme.index("### Assistants on Windows: configured automatically, or a fragment to paste")
    section = readme[start:readme.index("\n## ", start)]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            for key in re.findall(r"`([a-z-]+)`", cells[0]):
                assert key not in rows, key
                rows[key] = cells[1]
    return rows


def test_the_readme_windows_table_is_the_product_table():
    rows = windows_table()
    automatic = {key for key, kind in rows.items() if kind == "configured automatically"}
    fragment = {key for key, kind in rows.items() if kind == "fragment to paste"}
    assert automatic == set(clients.WINDOWS_PATHS)
    assert fragment == set(clients.WINDOWS_UNSUPPORTED_REASONS)
    assert set(rows) == automatic | fragment == {client.key for client in clients.CLIENTS}
