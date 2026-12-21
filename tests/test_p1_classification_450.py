"""4.5.0, Lot 0: every test file of ``v4/tests`` is written down before it enters the suite, whatever it contains.

The cells (P1: Linux, Windows) play ``v4/tests`` in a venv WITHOUT faiss nor torch. 4.4.0: four new modules were in no list, and the
CI of J0 failed on them. So every file that P1 collects, and every ``conftest.py`` it loads, is written in EXACTLY one place:

* ``tools/qualify413/p1_lexical_registry.json``: it is played without ML, with a reason;
* the ``ignore`` of the common section of the THREE lists ``tools/qualify413/p1_deselection_*.json``: it needs ML, with a reason.

A file written nowhere fails here. So do an entry without a file, a file written twice, or in both, or in one or two lists only, and an
empty reason. A cell may ignore, in its own section, a file of the registry (the others play it).

This guard reads no code and proves nothing about a file: it only makes somebody decide. What shows a wrong decision is P1 itself,
the bare lexical suite, which plays the registry: it reveals the incompatibilities that its cases exercise, not every new need. The
``besoins`` of the registry (an engine, a port, a process, code that is loaded) are information for the reader, checked by nobody.
NOT seen here: a file already written down whose needs change, itself or through a helper it imports (P1 sees it if a case exercises
it), and a file of the registry of which P1 plays no case (all deselected, or slow: its reason says so).
"""
from fnmatch import fnmatchcase
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "tools/qualify413"
CELLS = ("ubuntu2404-arm64-py311", "ubuntu2404-x86_64-py311", "windows-x86_64-py311")
FORMAT = "memory-os-p1-lexical-registry-v1"
# What pytest collects or loads by default (``python_files``, its text doctests, ``conftest.py``), and the folders it never enters
# (``norecursedirs``): ``test_the_files_are_those_that_p1_collects`` compares with pytest itself, run as P1 runs it.
COLLECTED = ("test_*.py", "*_test.py", "test*.txt", "conftest.py")
NEVER_ENTERED = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}", "__pycache__")


def collected(tests: Path) -> list:
    """The files of ``tests`` that P1 collects or loads, whatever the case of their names. That is what pytest does on Windows; on
    POSIX, where it reads the case, this is a wider set, on the safe side: ``Test_New.PY`` must be written down too, and the
    comparison with pytest below then fails even once it is (rename it)."""
    paths = [path.relative_to(tests) for path in tests.rglob("*") if path.is_file()]
    return sorted(path.as_posix() for path in paths if any(fnmatchcase(path.name.lower(), pattern) for pattern in COLLECTED)
                  and not any(fnmatchcase(part, pattern) for part in path.parts[:-1] for pattern in NEVER_ENTERED))


def read(path: Path) -> dict:
    def once(pairs):                                         # ``json`` keeps the last of two equal keys, in silence
        assert len(dict(pairs)) == len(pairs), f"{path.name} : une clé écrite deux fois"
        return dict(pairs)
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=once)


def current(root: Path = ROOT) -> tuple:
    lists = {cell: read(root / f"tools/qualify413/p1_deselection_{cell}.json") for cell in CELLS}
    return lists, read(root / "tools/qualify413/p1_lexical_registry.json")


def problems(tests: Path, lists: dict, registry: dict) -> list:
    """Why the files of ``tests`` are not all written down once ([]: they are)."""
    if registry.get("format") != FORMAT or set(lists) != set(CELLS):
        return [f"registre {FORMAT} et listes de {', '.join(CELLS)} attendus"]
    files, played = set(collected(tests)), registry["fichiers"]
    common = {cell: [entry["fichier"] for entry in listed["lexicale"]["ignore"]] for cell, listed in lists.items()}
    own = {cell: [entry["fichier"] for entry in listed["par_cellule"][cell].get("ignore", [])] for cell, listed in lists.items()}
    ignored = set().union(*common.values())
    found = [f"{name} : inscrit nulle part. Le jouer sans ML, puis l'inscrire, avec un motif, dans {FOLDER.name}/p1_lexical_registry.json "
             "(il y passe) ou dans l'« ignore » commun des TROIS listes p1_deselection_*.json (il lui faut du ML)"
             for name in sorted(files - set(played) - ignored)]
    found += [f"{name} : inscrit, mais P1 ne collecte aucun fichier de ce nom"
              for name in sorted((set(played) | ignored).union(*own.values()) - files)]
    found += [f"{name} : inscrit au registre ET ignoré par les listes" for name in sorted(set(played) & ignored)]
    for cell in CELLS:
        found += [f"{name} : ignoré par d'autres listes, pas par {cell}" for name in sorted(ignored - set(common[cell]))]
        both = common[cell] + own[cell]
        found += [f"{name} : ignoré deux fois par {cell}" for name in sorted(set(both)) if both.count(name) > 1]
        found += [f"{name} : ignoré par la seule cellule {cell}, absent du registre"
                  for name in sorted(set(own[cell]) - set(played) - ignored)]
    reasons = [*played.items(), *((entry["fichier"], entry) for cell, listed in lists.items()
                                  for section in (listed["lexicale"], listed["par_cellule"][cell]) for entry in section.get("ignore", []))]
    return found + [f"{name} : motif vide" for name, entry in reasons if not str(entry.get("motif") or "").strip()]


def test_every_file_that_p1_collects_is_written_down_once():
    found = problems(ROOT / "v4/tests", *current())
    assert found == [], "\n" + "\n".join(found)


RECORDER = """
import json, pytest, sys
class Unread(pytest.Module):
    collect = lambda self: []
class Recorder:
    files = set()
    def pytest_pycollect_makemodule(self, module_path, parent):
        return Unread.from_parent(parent, path=module_path)          # found by pytest, never imported
    def pytest_collectstart(self, collector):
        if isinstance(collector, pytest.File):
            self.files.add(str(collector.path))
    def pytest_collection_finish(self, session):
        loaded = [str(getattr(plugin, "__file__", "")) for plugin in session.config.pluginmanager.get_plugins()]
        self.files |= {name for name in loaded if name.endswith("conftest.py")}
pytest.main(["--collect-only", *sys.argv[2:]], plugins=[Recorder()])
open(sys.argv[1], "w", encoding="utf-8").write(json.dumps(sorted(Recorder.files)))
"""


@pytest.mark.parametrize("tree", ["the repository", "every kind of name"])
def test_the_files_are_those_that_p1_collects(tree, tmp_path):
    root = ROOT if tree == "the repository" else tmp_path / "tree"
    if root != ROOT:
        for name in ("a_test.py", "conftest.py", "helper.py", "testing.py", "test_a.pyi", "test_notes.txt", "notes.txt",
                     "p/__init__.py", "s5/deep/conftest.py", "s5/deep/b_test.py", *(f"{folder}/test_a.py" for folder in (".", "s5", "build", ".hidden", "x.egg",
                     "node_modules", "venv", "dist", "__pycache__", "builds"))):
            (root / "v4/tests" / name).parent.mkdir(parents=True, exist_ok=True)
            (root / "v4/tests" / name).write_text("")
        shutil.copy(ROOT / "pyproject.toml", root)
    spec = importlib.util.spec_from_file_location("linux_cell_p1", FOLDER / "linux_cell.py")
    cell = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cell)
    argv = cell.p1_pytest_argv(Path(sys.executable), None, None, tmp_path / "base", tmp_path / "junit.xml", selection=[])
    assert argv[1:4] == ["-B", "-m", "pytest"]
    done = subprocess.run([sys.executable, "-B", "-c", RECORDER, str(tmp_path / "files.json"), *argv[4:]], cwd=root, timeout=300,
                          capture_output=True, text=True)
    seen = [Path(name) for name in json.loads((tmp_path / "files.json").read_text(encoding="utf-8"))]
    tests = (root / "v4/tests").resolve()
    seen = sorted(path.relative_to(tests).as_posix() for path in seen if path.is_relative_to(tests))
    assert collected(tests) == seen, done.stdout[-2000:] + done.stderr[-2000:]


@pytest.mark.parametrize("change, said", [
    (lambda t, c, r: None, []),
    (lambda t, c, r: (t / "test_new.py").write_text("def test_a():\n    pass\n"), ["test_new.py : inscrit nulle part"]),
    (lambda t, c, r: (t / "Test_New.PY").write_text(""), ["Test_New.PY : inscrit nulle part"]),
    (lambda t, c, r: (t / "conftest.py").write_text(""), ["conftest.py : inscrit nulle part"]),
    (lambda t, c, r: (t / "s5/test_ml.py").write_text(""), ["s5/test_ml.py : inscrit nulle part"]),
    (lambda t, c, r: (t / "s5/test_played.py").unlink(), ["s5/test_played.py : inscrit, mais"]),
    (lambda t, c, r: (t / "test_ml.py").unlink(), ["test_ml.py : inscrit, mais"]),
    (lambda t, c, r: r["fichiers"].update({"test_ml.py": {"motif": "x"}}), ["test_ml.py : inscrit au registre ET"]),
    (lambda t, c, r: c[CELLS[1]]["lexicale"]["ignore"].clear(), [f"test_ml.py : ignoré par d'autres listes, pas par {CELLS[1]}"]),
    (lambda t, c, r: c[CELLS[0]]["lexicale"]["ignore"].append({"fichier": "test_ml.py", "motif": "x"}), ["test_ml.py : ignoré deux"]),
    (lambda t, c, r: r["fichiers"].pop("test_no_windows.py"), ["test_no_windows.py : inscrit nulle", "test_no_windows.py : ignoré par la"]),
    (lambda t, c, r: r["fichiers"]["test_played.py"].update(motif=" "), ["test_played.py : motif vide"]),
    (lambda t, c, r: c[CELLS[2]]["lexicale"]["ignore"][0].pop("motif"), ["test_ml.py : motif vide"]),
    (lambda t, c, r: c[CELLS[2]]["par_cellule"][CELLS[2]]["ignore"][0].pop("motif"), ["test_no_windows.py : motif vide"]),
    (lambda t, c, r: c.pop(CELLS[2]), ["registre"]), (lambda t, c, r: r.update(format="autre"), ["registre"])])
def test_what_is_not_written_down_once_is_refused(change, said, tmp_path):
    """A small tree where all is right, then one change."""
    played = ("test_played.py", "s5/test_played.py", "test_no_windows.py")
    (tmp_path / "s5").mkdir()
    for name in ("test_ml.py", *played):
        (tmp_path / name).write_text("")
    lists = {cell: {"lexicale": {"ignore": [{"fichier": "test_ml.py", "motif": "faiss"}]}, "par_cellule": {cell: {}}} for cell in CELLS}
    lists[CELLS[2]]["par_cellule"][CELLS[2]]["ignore"] = [{"fichier": "test_no_windows.py", "motif": "POSIX"}]
    registry = {"format": FORMAT, "fichiers": {name: {"besoins": [], "motif": "joué sans ML"} for name in played}}
    change(tmp_path, lists, registry)
    found = problems(tmp_path, lists, registry)
    assert len(found) == len(said) and all(line.startswith(start) for line, start in zip(found, said)), found


def test_a_key_written_twice_is_refused(tmp_path):
    (tmp_path / "x.json").write_text('{"fichiers": {"a.py": {}, "a.py": {}}}')
    with pytest.raises(AssertionError, match="deux fois"):
        read(tmp_path / "x.json")
