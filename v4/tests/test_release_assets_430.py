"""4.3.0, W6 (contract 4.3.0 D19): ``scripts/release_assets_430.py``, the asset set of a 4.3.0 Release.

The tool of 4.1.3 (``release_assets_413.py``, its tests unchanged) with ``install.ps1`` added: six files covered by
``SHA256SUMS`` (seven assets with it), ``install.ps1`` pinned to the release (its single ``$ReleaseTag`` line), wrapped
in its truncation guard and ASCII; the seven (cell, profile) pairs of P9 proven. Temporary directories only: nothing
is published, no real asset is touched.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

import pytest

from test_bootstrap_411 import bs
from test_release_assets_413 import PAIRS, X86, make_wheel, p9_manifest, put_pin, release_pin, V

ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = ROOT / "scripts" / "install.sh"
INSTALL_PS1 = ROOT / "scripts" / "install.ps1"
PS1_TAG = "    $ReleaseTag = 'v4.3.1'\n"


def _load():
    spec = importlib.util.spec_from_file_location("release_assets_430", ROOT / "scripts" / "release_assets_430.py")
    module = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


ra = _load()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def assemble(directory: Path, *, version: str = V, ps1: str | None = None) -> dict:
    """The six files of ``version`` (SHA256SUMS not yet written): the real bootstrap with a filled release pin, a P9
    manifest proving every pair, install.sh and install.ps1 pinned to ``v<version>`` (or ``ps1`` as given)."""
    directory.mkdir()
    wheel = make_wheel(directory, version)
    (directory / f"memory_os_ai-{version}.tar.gz").write_bytes(b"sdist of " + version.encode())
    pin = release_pin(wheel, version)
    (directory / "memory_os_bootstrap.py").write_text(bs.fill_pin((ROOT / "scripts" / "memory_os_bootstrap.py").read_text(), pin))
    (directory / f"memory-os-ai-{version}.p9-manifest.json").write_text(json.dumps(p9_manifest(pin)))
    sh = re.sub(r'^  RELEASE_TAG="[^"]*"$', f'  RELEASE_TAG="v{version}"', INSTALL_SH.read_text(), count=1, flags=re.M)
    (directory / "install.sh").write_text(sh)
    text = INSTALL_PS1.read_text(encoding="ascii")
    assert text.count(PS1_TAG) == 1
    (directory / "install.ps1").write_bytes((text.replace(PS1_TAG, f"    $ReleaseTag = 'v{version}'\n")
                                             if ps1 is None else ps1).encode("utf-8"))
    return pin


def test_the_shipped_install_ps1_is_pinned_and_guarded():
    text = INSTALL_PS1.read_text(encoding="ascii")
    assert ra.release_tag_ps1(text) == "v4.3.1" and text.count(PS1_TAG) == 1
    assert text.splitlines()[0] == ra.INSTALL_PS1_FIRST_LINE and text.splitlines()[-1] == ra.INSTALL_PS1_LAST_LINE


def test_the_six_files_and_their_sha256sums(tmp_path):
    assets = tmp_path / "assets"
    assemble(assets)
    names = sorted(p.name for p in assets.iterdir())
    assert names == sorted(["install.sh", "install.ps1", "memory_os_bootstrap.py", f"memory-os-ai-{V}.p9-manifest.json",
                            f"memory_os_ai-{V}-py3-none-any.whl", f"memory_os_ai-{V}.tar.gz"])
    result = ra.write(assets)
    written = (assets / "SHA256SUMS").read_text()
    assert written == "".join(f"{sha((assets / name).read_bytes())}  {name}\n" for name in names) == result["sums"]
    assert written.count(" install.ps1\n") == 1 and written.count(" memory_os_bootstrap.py\n") == 1
    assert "SHA256SUMS" not in written and len(result["assets"]) == 6
    assert [(p["cell_id"], p["profile"]) for p in result["proofs"]] == PAIRS and len(PAIRS) == 7
    with pytest.raises(ra.AssetError, match="already present"):
        ra.write(assets)


@pytest.mark.parametrize("label,change,words", [
    ("other tag", lambda t: t.replace("$ReleaseTag = 'v", "$ReleaseTag = 'v9.", 1), r"\$ReleaseTag is 'v9\."),
    ("two tags", lambda t: t.replace("    $ReleaseTag = ", "    $ReleaseTag = 'v0.0.1'\n    $ReleaseTag = ", 1),
     "exactly one"),
    ("no guard at the end", lambda t: t.rstrip("\n").rsplit("\n", 1)[0] + "\n", "truncation guard"),
    ("last line cut", lambda t: t[:-12] + "\n", "truncation guard"),
    ("no guard at the top", lambda t: t.split("\n", 1)[1], "truncation guard"),
    ("not ascii", lambda t: t.replace("# Memory OS AI", "# Mémoire OS AI", 1), "not ASCII"),
])
def test_an_install_ps1_that_is_not_the_pinned_guarded_script_is_refused(tmp_path, label, change, words):
    assets = tmp_path / "assets"
    text = INSTALL_PS1.read_text(encoding="ascii").replace(PS1_TAG, f"    $ReleaseTag = 'v{V}'\n")
    assemble(assets, ps1=change(text))
    with pytest.raises(ra.AssetError, match=words):
        ra.check(assets)
    assert ra.main([str(assets)]) == 1 and not (assets / "SHA256SUMS").exists()


@pytest.mark.parametrize("missing", ["install.ps1", "install.sh"])
def test_a_missing_one_command_script_is_refused(tmp_path, missing):
    assets = tmp_path / "assets"
    assemble(assets)
    (assets / missing).unlink()
    with pytest.raises(ra.AssetError, match=re.escape(f"missing ['{missing}']")):
        ra.check(assets)


def test_the_413_rules_still_hold(tmp_path):
    """A pin omitting a retained pair is refused, as by the 4.1.3 tool (same template readers)."""
    assets = tmp_path / "assets"
    pin = assemble(assets)
    pin["cells"].pop(X86)
    put_pin(assets, pin)
    (assets / f"memory-os-ai-{V}.p9-manifest.json").write_text(json.dumps(p9_manifest(pin)))
    with pytest.raises(ra.AssetError, match=re.escape(f"missing ['{X86}/lexical'], extra []")):
        ra.check(assets)


def test_the_install_ps1_checksum_step_reads_the_produced_line(tmp_path):
    """The parse of install.ps1 (r3: SHA256SUMS held in memory; EVERY line ASCII ``<64 lowercase hex>  <name>``, the
    name exactly memory_os_bootstrap.py or with a leading star) accepts every line the tool writes, and only those."""
    text = INSTALL_PS1.read_text(encoding="ascii")
    pattern = "^[0-9a-f]{64}  \\*?[!-~]+$"
    assert f"-cnotmatch '{pattern}'" in text
    # r4 (Codex W6): the name is compared EXACTLY, the binary marker '*' once at most; never trimmed.
    assert "TrimStart(" not in text and "$Name = \"$Line\".Substring(66)" in text
    assert "if ($Name -ceq $Bootstrap -or $Name -ceq \"*$Bootstrap\") { $Expected += \"$Line\".Substring(0, 64) }" in text

    def selects(line):            # the same rule as install.ps1
        return line[66:] in ("memory_os_bootstrap.py", "*memory_os_bootstrap.py")
    assets = tmp_path / "assets"
    assemble(assets)
    sums = ra.check(assets)["sums"]
    for line in sums.splitlines():
        assert re.fullmatch(pattern, line), line
    assert len([line for line in sums.splitlines() if selects(line)]) == 1
    digest = "a" * 64
    for name in ("memory_os_bootstrap.py", "*memory_os_bootstrap.py"):
        assert re.fullmatch(pattern, f"{digest}  {name}") and selects(f"{digest}  {name}"), name
    for name in ("**memory_os_bootstrap.py", "***memory_os_bootstrap.py", "xmemory_os_bootstrap.py",
                 "memory_os_bootstrap.py.sig", "*memory_os_bootstrap.pyc", "Memory_os_bootstrap.py"):
        assert re.fullmatch(pattern, f"{digest}  {name}") and not selects(f"{digest}  {name}"), name
    for bad in (f"{'A' * 64}  memory_os_bootstrap.py", f"{'a' * 64} memory_os_bootstrap.py", f"{'a' * 63}  x",
                f"{'a' * 64}  m\u00e9moire.py", f"{'a' * 64}  name with space"):
        assert not re.fullmatch(pattern, bad), bad
