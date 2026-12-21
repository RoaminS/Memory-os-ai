"""4.5.0: what the lists of P1 (``tools/qualify413/p1_deselection_<cell>.json``) set aside for 4.5.0 holds: the same common entries in
the three lists, counts that are those of the entries, the native tests of Windows in its own list only, every skip written for
Windows declared, and no name that sets another test aside. What a list may set aside is decided by the bare lexical pass."""
import ast
import collections
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ("ubuntu2404-arm64-py311", "ubuntu2404-x86_64-py311", "windows-x86_64-py311")
WINDOWS = CELLS[2]
LISTS = {cell: json.loads((ROOT / f"tools/qualify413/p1_deselection_{cell}.json").read_text(encoding="utf-8")) for cell in CELLS}


def functions(path: Path) -> list:
    """The tests of a module, named as their cases are (``Class::test_a``), those of ``from test_x import *`` too."""
    found = []

    def read(body, owner):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.extend(["::".join([*owner, node.name])] if node.name.startswith("test") else [])
            elif isinstance(node, ast.ClassDef):
                read(node.body, [*owner, node.name])
            elif isinstance(node, ast.ImportFrom) and [alias.name for alias in node.names] == ["*"] and node.module.startswith("test_"):
                found.extend(functions(path.with_name(f"{node.module}.py")))
            else:
                for field in ("body", "orelse", "finalbody"):
                    read(getattr(node, field, []), owner)
    read(ast.parse(path.read_text(encoding="utf-8")).body, [])
    return found


def skips_on_windows(path: Path) -> set:
    """The reasons of the ``skipif(os.name == "nt", reason="...")`` and ``skipif(sys.platform == "win32", ...)`` of a file."""
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "skipif" and node.args \
                and ast.unparse(node.args[0]) in ("os.name == 'nt'", "sys.platform == 'win32'"):
            out |= {k.value.value for k in node.keywords if k.arg == "reason" and isinstance(k.value, ast.Constant)}
    return out


def counted(listed: dict, cell: str) -> dict:
    common, own = listed["lexicale"], listed["par_cellule"][cell]
    counts = {"ignore": len(common["ignore"]) + (len(own.get("ignore", [])) if cell == WINDOWS else 0),
              "deselect_commun": len(common["deselect"]), "deselect_cellule": len(own["deselect"]),
              "sauts_prevus": len(listed["sauts_prevus"])}
    if "cas_commun" in listed["comptes"]:
        counts["cas_commun"] = sum(entry.get("cas_junit", 0) for entry in common["deselect"])
    if cell == WINDOWS:
        counts["deselect_cellule_par_categorie"] = dict(collections.Counter(entry["categorie"] for entry in own["deselect"]))
    return counts


def test_the_entries_of_4_5_0_are_the_same_in_the_three_lists_and_the_natives_are_in_the_list_of_windows_alone():
    def mine(entries):
        return [{k: v for k, v in e.items() if k != "windows"} for e in entries if e["origine"].startswith("4.5.0 (Lot")]
    reference = LISTS[CELLS[0]]
    for kind in ("ignore", "deselect"):
        for cell in CELLS:
            assert mine(LISTS[cell]["lexicale"][kind]) == mine(reference["lexicale"][kind]), (cell, kind)
            assert mine(LISTS[cell]["par_cellule"][cell].get(kind, [])) == [] or cell == WINDOWS, (cell, kind)
    by_file: dict = {}
    for entry in mine(LISTS[WINDOWS]["par_cellule"][WINDOWS]["deselect"]):
        assert entry["categorie"] == "t", entry["noeud"]            # never ``w``: B-6 looks for those in windows-dev.yml
        path, _, node = entry["noeud"].partition("::")
        by_file.setdefault(path, []).append(node)
        workflow = entry["motif"].split("cas natif de ")[1].split(" ")[0]
        assert f"v4/{path}" in (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
    assert by_file
    for path, nodes in by_file.items():                             # all of them, so that none is played half-way
        assert nodes == [name for name in functions(ROOT / "v4" / path) if name.startswith("test_windows_")]


def test_the_counts_of_the_lists_are_those_of_their_entries():
    for cell, listed in LISTS.items():
        counts = counted(listed, cell)
        assert {name: listed["comptes"][name] for name in counts} == counts, cell


def test_a_skip_written_for_windows_is_declared_in_its_list():
    declared = {(entry["fichier"], entry["raison"]) for entry in LISTS[WINDOWS]["sauts_prevus"]}
    for path in sorted((ROOT / "v4/tests").rglob("test_*_450.py")):
        for reason in skips_on_windows(path):
            assert (path.relative_to(ROOT / "v4/tests").as_posix(), reason) in declared, path.name


def test_no_listed_name_sets_another_test_aside():
    """``--deselect`` works by prefix: a function listed by its bare name begins no other test of its file."""
    for cell, listed in LISTS.items():
        for section in (listed["lexicale"], listed["par_cellule"][cell]):
            names = {entry["noeud"] for entry in section["deselect"]}
            for path, _, node in (name.partition("::") for name in names):
                known = functions(ROOT / "v4" / path)
                assert node.split("[")[0] in known, (cell, path, node)                    # it still names a test
                if "[" not in node:
                    others = [t for t in known if t != node and t.startswith(node) and f"{path}::{t}" not in names]
                    assert not others, (cell, path, node, others)


def test_every_entry_of_4_5_0_says_what_was_seen_without_ml():
    for entry in LISTS[CELLS[0]]["lexicale"]["deselect"]:
        if entry["origine"].startswith("4.5.0 (Lot"):
            assert re.search(r"ProfileError|No module named 'faiss'", entry["preuve"]) and "audit du 2026-12-21" in entry["constat_450"], entry["noeud"]
