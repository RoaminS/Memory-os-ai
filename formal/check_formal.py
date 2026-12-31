"""4.5.0, Lot 8: checks of ``formal/`` (standard library only).

1. The sources, read as plain text: no word, anywhere in a file (comments and strings included), that adds an axiom, stops
   a proof, changes an option, runs code while compiling, defines new syntax or attaches an attribute. Nothing is parsed,
   so no literal, interpolation nor nested comment can hide a word. Any other ``.lean`` file under ``formal/`` is refused.
2. The modelled Python code has not changed: ``model.json`` holds one SHA-256 per modelled function. A change fails with
   "model to review" until the model has been read again and ``--accept-sources`` run.
3. Every public theorem of ``model.json`` exists, has its witness, and is listed in ``README.md``.
4. With ``lean``: every file, ``Replay`` included, is compiled here without a warning, then its ``.olean`` is read
   (``olean.py``) and must still be, at the end, the one that came from this source. The ``.olean`` holds EVERY declaration,
   private, internal and ``unsafe`` ones included. None may be an axiom, an ``opaque`` (what ``partial`` makes) or unsafe
   (but the compiler's own copy of a recursive function), or hold ``implemented_by`` or ``extern``; anything else a
   module stores must be of a known kind. ``leanexport`` follows all of them down to their axioms, ``#print axioms``
   answers for every one it can name: only ``propext``, ``Classical.choice`` and ``Quot.sound``. ``leanchecker`` has the
   kernel accept every declaration again. A canary, compiled each time, holds one of each forbidden thing, private ones
   included: if one of them is not reported, the check fails.
5. With a full Lean (``import Lean`` available, as in CI), Lean itself reads ``implemented_by`` and ``extern`` again.

Exit code: 0, everything above was checked; 1, a problem; 3, no ``lean`` (parts 1 to 3 only); 4, parts 1 to 4 hold but part
5 could not run (the light local copy of Lean has no ``import Lean``); ``MEMORY_OS_FORMAL_FULL=1`` makes that a problem.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leantool  # noqa: E402
import olean  # noqa: E402

FORMAL = leantool.FORMAL
ROOT = FORMAL.parent
MODEL = FORMAL / "model.json"
ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
# Pieces of text refused everywhere in a .lean file, whatever surrounds them: in Lean, ``0b1axiom`` is a number and a word.
FORBIDDEN = ("sorry", "admit", "axiom", "native", "bv_decide", "ofReduce", "reduceBool", "reduceNat", "trustCompiler",
             "unsafe", "opaque", "extern", "implemented_by", "csimp", "set_option", "macro", "syntax", "elab", "notation",
             "infix", "prefix", "postfix", "simproc", "unif_hint", "run_", "initialize", "builtin_", "partial", "private",
             "export", "attribute", "import", "prelude", "@[")
COMMAND = re.compile(r"#[A-Za-z]|^\s*module\b")   # #eval and the like run, or print; the header moves declarations away
IMPORTS = {"Replay": {"MemoryOS"}, "MemoryOS": {"MemoryOS.Requests", "MemoryOS.WorkState", "MemoryOS.Temporal",
           "MemoryOS.Guard"}, "MemoryOS/WorkState": {"MemoryOS.Requests"}}


def source_files(formal: Path = FORMAL) -> tuple[list[Path], list[str]]:
    """The sources, those ``leantool.py`` compiles; and any other ``.lean`` file or link under ``formal/``, hidden folders
    included, as a problem."""
    wanted, found, problems = {f"{module}.lean" for module in leantool.MODULES}, set(), []
    for folder, folders, files in os.walk(formal):
        for path in (Path(folder, name) for name in [*folders, *files]):
            name = path.relative_to(formal).as_posix()
            if path.is_symlink():
                problems.append(f"{name}: a link")
            elif name.lower().endswith(".lean"):
                found.add(name)
    problems += [f"{name}: not compiled by leantool.py" for name in sorted(found - wanted)]
    problems += [f"{name}: missing" for name in sorted(wanted - found)]
    return [formal / name for name in sorted(found & wanted)], problems


def forbidden_words(name: str, text: str) -> list[str]:
    """Part 1 on one file, without reading it as Lean: a comment that needs one of these words must be written otherwise."""
    problems = []
    for number, line in enumerate(text.split("\n"), 1):
        if (m := re.fullmatch(r"import (\S+)\r?", line)) and m[1] in IMPORTS.get(name.removesuffix(".lean"), set()):
            continue            # the imports between the files of formal/, and nothing else
        problems += [f"{name}:{number}: `{word}` is not allowed, even in a comment or a string"
                     for word in FORBIDDEN if word in line]
        problems += [f"{name}:{number}: `{m[0].strip()}` (the start of a command or a header) is not allowed"
                     for m in COMMAND.finditer(line)]
    return problems


IDENT_CHAR = re.compile(r"[A-Za-z0-9_'!?.\u00c0-\U0010ffff]")
CHAR_LITERAL = re.compile(r"'(?:\\(?:u\{[0-9A-Fa-f]+\}|x[0-9A-Fa-f]{2}|.)|[^'\\\n])'")
RAW_STRING = re.compile(r'r(#*)"')


def code_only(text: str) -> str:
    """The text without its comments (nested ``/- -/`` included), strings and character literals (``'"'`` among them), line
    breaks kept: only to list the names of the theorems, which Lean confirms. A ``'`` inside or after a name (``h'``) is
    part of the name. The code inside ``s!"{...}"`` is code; a brace in any other string is refused, for whether it opens
    an interpolation depends on who reads the string."""
    out: list[str] = []
    if _code(text, 0, out, False) != len(text):
        raise ValueError("unbalanced brace in an interpolation")
    return "".join(out)


def _code(text: str, i: int, out: list[str], inside: bool) -> int:
    """Reads code from ``i`` to the end of the text, or to the brace that closes the interpolation it is ``inside``."""
    depth = braces = 0
    while i < len(text):
        two = text[i:i + 2]
        glued = i > 0 and IDENT_CHAR.match(text[i - 1]) is not None
        if two == "/-":
            depth, i = depth + 1, i + 2
        elif depth and two == "-/":
            depth, i = depth - 1, i + 2
        elif depth:
            out.append("\n" if text[i] == "\n" else "")
            i += 1
        elif two == "--":
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif not glued and (raw := RAW_STRING.match(text, i)):
            close = '"' + raw[1]
            end = text.find(close, raw.end())
            if end < 0:
                raise ValueError("unterminated string")
            out.append('""' + "\n" * text[i:end].count("\n"))
            i = end + len(close)
        elif text[i] == '"':
            i = _string(text, i, out)
        elif text[i] == "'" and not glued and (char := CHAR_LITERAL.match(text, i)):
            out.append("'_'")
            i = char.end()
        elif inside and text[i] == "}" and not braces:
            return i
        else:
            braces += {"{": 1, "}": -1}.get(text[i], 0) if inside else 0
            out.append(text[i])
            i += 1
    if depth or inside:
        raise ValueError("unterminated comment or interpolation")
    return i


def _string(text: str, i: int, out: list[str]) -> int:
    """Reads one string literal; the index after its closing quote."""
    interpolated = text[max(i - 2, 0):i] == "s!" and not (i > 2 and IDENT_CHAR.match(text[i - 3]))
    out.append('""')
    i += 1
    while i < len(text) and text[i] != '"':
        if text[i] == "{":
            if not interpolated:
                raise ValueError("a brace in a string that is not s!\"...\"")
            i = _code(text, i + 1, out, True)
        elif text[i] == "\n":
            out.append("\n")
        i += 2 if text[i] == "\\" else 1
    if i >= len(text):
        raise ValueError("unterminated string")
    return i + 1


def theorems(text: str) -> list[str]:
    """The full names of the theorems of one file, from its ``namespace`` / ``end`` lines."""
    spaces, names = [], []
    for line in code_only(text).split("\n"):
        if m := re.match(r"namespace\s+(\S+)", line):
            spaces.append(m[1])
        elif (m := re.match(r"end\s+(\S+)", line)) and spaces and spaces[-1] == m[1]:
            spaces.pop()
        elif re.match(r"\s*(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|local|scoped|noncomputable)\s+)*(?:theorem|lemma|example|instance)\b", line):
            m = re.match(r"theorem\s+([^\s:({\[]+)", line)
            if not m:
                raise ValueError(f"declare a plain, named `theorem` at the start of a line: {line.strip()[:80]}")
            names.append(".".join([*spaces, m[1]]))
    if spaces:
        raise ValueError(f"namespace left open: {spaces}")
    return names


# --------------------------------------------------------------------------------------------------- python sources
def fingerprint(source: str, qualname: str) -> str:
    """SHA-256 of the text of one function, class or constant, its decorators included (line ends normalized); ``*``
    is the whole module (for a constant that later statements change, such as ``READ_OPERATIONS``)."""
    if qualname == "*":
        return hashlib.sha256(source.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    body, node = ast.parse(source).body, None
    for part in qualname.split("."):
        found = [n for n in body if getattr(n, "name", None) == part
                 or isinstance(n, ast.Assign) and any(getattr(t, "id", None) == part for t in n.targets)]
        if len(found) != 1:
            raise KeyError(qualname)
        node = found[0]
        body = getattr(node, "body", [])
    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
    lines = source.replace("\r\n", "\n").split("\n")[first - 1:node.end_lineno]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def source_problems(model: dict, root: Path = ROOT, *, accept: bool = False) -> list[str]:
    problems = []
    for name, symbols in model["sources"].items():
        path = root / name
        if not path.is_file():
            problems.append(f"model to review: {name} no longer exists")
            continue
        source = path.read_text(encoding="utf-8")
        for symbol, expected in symbols.items():
            try:
                found = fingerprint(source, symbol)
            except KeyError:
                problems.append(f"model to review: {name}: `{symbol}` no longer exists")
                continue
            if accept:
                symbols[symbol] = found
            elif found != expected:
                problems.append(f"model to review: {name}: `{symbol}` changed since the model was last compared with it")
    return problems


# ------------------------------------------------------------------------------------------------------------- lean
RECURSIVE = (("Lean", "Elab", "Structural", "eqnInfoExt"), ("Lean", "Elab", "WF", "eqnInfoExt"))
RANGES, PROJECTIONS = ("Lean", "declRangeExt"), ("Lean", "projectionFnInfoExt")
REFUSED_ATTRIBUTES = {("Lean", "Compiler", "implementedByAttr"): "implemented_by", ("Lean", "externAttr"): "extern"}
# What the modules of formal/ store beside their constants: documentation, positions, instances, equations, compiled code.
# Anything else (csimp, export, init, a parser, a simproc...) is refused until someone has looked at what it does.
KNOWN_ENTRIES = frozenset("""
    recExt reducibilityCore Lean.auxRecExt Lean.backwardDefeqAttr Lean.declRangeExt Lean.defeqAttr Lean.deprecatedModuleExt
    Lean.docStringExt Lean.noConfusionExt Lean.projectionFnInfoExt Lean.protectedExt Lean.IR.declMapExt
    Lean.Compiler.inlineAttrs Lean.Compiler.LCNF.UnreachableBranches.functionSummariesExt Lean.Compiler.LCNF.baseExt
    Lean.Compiler.LCNF.impureSigExt Lean.Compiler.LCNF.monoExt Lean.Compiler.LCNF.monoTypeExt
    Lean.Compiler.LCNF.specExtension Lean.Elab.Structural.eqnInfoExt Lean.Elab.Term.elabAsElim Lean.Elab.WF.eqnInfoExt
    Lean.Meta.Grind.grindExt Lean.Meta.Match.Extension.extension Lean.Meta.completionBlackListExt Lean.Meta.congrKindsExt
    Lean.Meta.instanceExtension Lean.Meta.simpExtension
    _private.Lean.AuxRecursor.0.Lean.sparseCasesOnExt _private.Lean.Compiler.ModPkgExt.0.Lean.modPkgExt
    _private.Lean.Compiler.LCNF.MonoTypes.0.Lean.Compiler.LCNF.trivialStructureInfoExt
    _private.Lean.Compiler.LCNF.Specialize.0.Lean.Compiler.LCNF.Specialize.specCacheExt
    _private.Lean.Compiler.LCNF.ToImpureType.0.Lean.Compiler.LCNF.ctorLayoutExt
    _private.Lean.Compiler.LCNF.ToImpureType.0.Lean.Compiler.LCNF.impureTrivialStructureInfoExt
    _private.Lean.Compiler.LCNF.ToImpureType.0.Lean.Compiler.LCNF.impureTypeExt
    _private.Lean.DocString.Extension.0.Lean.moduleDocExt _private.Lean.ExtraModUses.0.Lean.extraModUses
    _private.Lean.Meta.Constructions.SparseCasesOn.0.Lean.Meta.sparseCasesOnInfoExt
    _private.Lean.Namespace.0.Lean.namespacesExt _private.Lean.Structure.0.Lean.structureExt
    _private.Lean.Util.CollectAxioms.0.Lean.exportedAxiomsExt""".split())


def shown(name: tuple) -> str:
    return ".".join(map(str, name))


def lean_name(name: tuple) -> str:
    """A name as Lean reads it: numbers as they are, every other part that is not a plain identifier between guillemets."""
    keywords = {"end", "open", "fun", "match", "if", "then", "else", "do", "let", "have", "in", "at", "by", "from",
                "with", "where", "for", "show", "mut", "return", "try", "catch", "deriving", "instance", "structure"}
    if any(isinstance(part, str) and "»" in part for part in name):
        raise RuntimeError(f"{shown(name)}: a name that cannot be written")
    return ".".join(str(part) if isinstance(part, int) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", part) and part not in keywords
                    else f"«{part}»" for part in name)


def module_problems(module, imports: set[str] | None = None) -> list[str]:
    """What one ``.olean`` shows, on every declaration of the module."""
    problems = []
    if module.is_module:
        problems.append("a `module` header: part of the declarations would be in other files")
    if imports is not None and {shown(name) for name in module.imports} != imports | {"Init"}:
        problems.append(f"imports {sorted({shown(name) for name in module.imports})}, not {sorted(imports | {'Init'})}")
    recursive = {name for extension in RECURSIVE for name in olean.attributed(module, extension)}
    written = set(olean.attributed(module, RANGES))
    definitions = {name for name, kind, unsafe in module.constants if kind == "def" and not unsafe}
    for name, kind, unsafe in module.constants:
        if kind in ("axiom", "opaque", "quot"):
            problems.append(f"{shown(name)}: " + {"axiom": "an axiom", "quot": "a quotient constant",
                                                  "opaque": "an opaque constant (partial or opaque)"}[kind])
        # The compiler keeps one unsafe copy of a recursive function, for itself; nobody wrote it, so it has no position.
        compiler_made = name[-1] == "_unsafe_rec" and name[:-1] in recursive & definitions and name not in written
        if unsafe and not compiler_made:
            problems.append(f"{shown(name)}: unsafe or partial")
    for extension in module.entries:
        if extension in REFUSED_ATTRIBUTES:
            problems += [f"{shown(name)}: {REFUSED_ATTRIBUTES[extension]}" for name in olean.attributed(module, extension)]
        elif shown(extension) not in KNOWN_ENTRIES:
            problems.append(f"stores entries of an unknown kind: {shown(extension)}")
    return problems


def exported(lean: Path, build: Path, module: str, names: list[tuple], formal: Path = FORMAL) -> dict[tuple, tuple]:
    """``name -> (kind, unsafe)`` for these declarations and everything they depend on, down to the axioms, by
    ``leanexport``. Each one is named: left alone, the tool skips private, internal and unsafe declarations."""
    done = leantool.run(lean, build, "--export-unsafe", module, "--", *map(lean_name, names), formal=formal, tool="leanexport")
    if done.returncode or done.stderr.strip():
        raise RuntimeError(f"leanexport {module} failed: {done.stderr.strip()[:1000]}")
    parts, found = {0: ()}, {}
    for raw in done.stdout.splitlines():
        if raw.startswith('{"in"'):
            entry = json.loads(raw)
            part = entry.get("str") or entry.get("num")
            parts[entry["in"]] = (*parts[part["pre"]], part["str"] if "str" in part else part["i"])
        elif raw.startswith(('{"def"', '{"thm"', '{"opaque"', '{"axiom"', '{"inductive"', '{"quot"')):
            (kind, body), = json.loads(raw).items()
            items = [(kind, body)] if kind != "inductive" else [
                (sort, item) for key, sort in (("types", "inductive"), ("ctors", "constructor"), ("recs", "recursor"))
                for item in body[key]]
            for sort, item in items:
                found[parts[item["name"]]] = (sort, bool(item.get("isUnsafe", False) or item.get("safety", "safe") != "safe"))
    return found


def closure_problems(constants: list[tuple], found: dict[tuple, tuple]) -> list[str]:
    """Every declaration of the ``.olean`` files was followed by Lean, and only the three axioms were met."""
    return [f"{shown(name)}: Lean does not give this declaration as the .olean does" for name, kind, unsafe in constants
            if found.get(name) != (kind, unsafe)] + [
        f"{shown(name)}: an axiom that a declaration depends on" for name, (kind, _) in found.items()
        if kind == "axiom" and shown(name) not in ALLOWED_AXIOMS]


def axiom_problems(names: list[str], output: str) -> list[str]:
    """Reads the answers of ``#print axioms``; a declaration without an answer is a problem."""
    used: dict[str, set[str]] = {}
    for name, axioms in re.findall(r"'(\S+)' depends on axioms: \[([^\]]*)\]", output):
        used[name] = {a.strip() for a in axioms.split(",")}
    for name in re.findall(r"'(\S+)' does not depend on any axioms", output):
        used[name] = set()
    problems = [f"{name}: #print axioms gave no answer" for name in names if name not in used]
    return problems + [f"{name}: axioms not allowed: {sorted(used[name] - ALLOWED_AXIOMS)}"
                       for name in names if used.get(name, set()) - ALLOWED_AXIOMS]


def kernel_problems(lean: Path, build: Path, formal: Path = FORMAL) -> list[str]:
    """``leanchecker``: the kernel reads every declaration of the compiled modules again, whatever the options were."""
    modules = [module.replace("/", ".") for module in leantool.MODULES]
    done = leantool.run(lean, build, "-v", *modules, formal=formal, tool="leanchecker")
    replayed = set(re.findall(r"^replaying (\S+)\s*$", done.stdout, re.M))
    if done.returncode or done.stderr.strip():
        return [f"leanchecker: {(done.stdout + done.stderr).strip()[:2000]}"]
    return [f"leanchecker did not read {module}" for module in modules if module not in replayed]


ATTRIBUTE_PROBE = """import Lean
import Replay
open Lean Elab Command in
#eval show CommandElabM Unit from do
  let env ← getEnv
  let mut count : Nat := 0
  for (name, _) in env.constants.map₁.toList do
    if let some index := env.getModuleIdxFor? name then
      let module := env.header.moduleNames[index.toNat]!
      if module == `Replay || module.getRoot == `MemoryOS then
        count := count + 1
        if (Compiler.implementedByAttr.getParam? env name).isSome then
          logInfo m!"compiler attribute: implemented_by on {name}"
        if isExtern env name then
          logInfo m!"compiler attribute: extern on {name}"
  logInfo m!"compiler attributes read on {count} declarations"
"""


def attribute_problems(lean: Path, build: Path, formal: Path = FORMAL, expected: int | None = None) -> tuple[list[str], str | None]:
    """Part 5, on modules already compiled, ``Replay`` included. ``(problems, None)``, or ``([], why)`` when this Lean cannot
    ``import Lean``. ``expected``: how many declarations it must have read."""
    probe = build / "Attributes.lean"
    probe.write_text(ATTRIBUTE_PROBE, encoding="utf-8")
    done = leantool.run(lean, build, str(probe), formal=formal)
    output = done.stdout + done.stderr
    if done.returncode and re.search(r"object file '[^']*[/\\]Lean[/\\][^']*' of module Lean\.[^ ]* does not exist", output):
        return [], "this Lean cannot import Lean (light copy): Lean itself did not read implemented_by and extern again"
    read = re.search(r"compiler attributes read on ([1-9][0-9]*) declarations", output)
    if done.returncode or not read or expected not in (None, int(read[1])):
        return [f"Lean could not read the compiler attributes of all {expected or ''} declarations: {output.strip()[:1000]}"], None
    return [line.strip() for line in output.splitlines() if "compiler attribute:" in line], None


# One of each forbidden thing, private wherever nothing else would show it, and what must be said of it.
CANARY = """private axiom hidden : False
private theorem unproved : 1 = 2 := sorry
private theorem computed : 10 = 10 := by native_decide
unsafe def raw : Nat := 1
unsafe def copied._unsafe_rec (n : Nat) : Nat := n + 1
def copied (n : Nat) : Nat := n
partial def spin (n : Nat) : Nat := spin n
private opaque closed : Nat
private def fast (n : Nat) : Nat := n
@[implemented_by fast] private def slow (n : Nat) : Nat := n + 0
@[extern "canary"] private def foreign (n : Nat) : Nat := n
@[csimp] private theorem swapped : @slow = @fast := rfl
"""
CANARY_ANSWERS = ("_private.Canary.0.hidden: an axiom", "sorryAx: an axiom that", "native_decide", "raw: unsafe",
                  "copied._unsafe_rec: unsafe", "spin: an opaque", "spin._unsafe_rec: unsafe", "_private.Canary.0.closed: an opaque",
                  "_private.Canary.0.slow: implemented_by", "_private.Canary.0.foreign: extern", "unknown kind: Lean.Compiler.CSimp.ext")


def canary_problems(lean: Path) -> list[str]:
    """The check, checked: what this Lean makes of forbidden declarations is still what ``module_problems`` and
    ``closure_problems`` look for."""
    with tempfile.TemporaryDirectory(prefix="memory-os-formal-canary-") as name:
        build = Path(name)
        (build / "Canary.lean").write_text(CANARY, encoding="utf-8")
        leantool.compile_module(lean, build, "Canary", build)
        module = olean.read(build / "Canary.olean", leantool.pinned_version())
        text = "\n".join(module_problems(module) + closure_problems(
            module.constants, exported(lean, build, "Canary", [name for name, _, _ in module.constants], build)))
    return [f"the check no longer sees a forbidden declaration of its canary ({answer!r}): nothing it says can be trusted"
            for answer in CANARY_ANSWERS if answer not in text]


def compiled(build: Path) -> dict:
    """The ``.olean`` of every module, read completely."""
    return {module: olean.read(build / f"{module}.olean", leantool.pinned_version()) for module in leantool.MODULES}


def lean_problems(names: list[str], build: Path, formal: Path = FORMAL) -> tuple[list[str], list[str]]:
    """Parts 4 and 5; also what was left unchecked."""
    lean = leantool.find_lean()
    problems = canary_problems(lean)
    warnings, digests = leantool.compile_all(lean, build, formal)
    problems += [f"warning: {w}" for w in warnings]
    modules = compiled(build)
    constants = [constant for module in modules.values() for constant in module.constants]
    for name, module in modules.items():
        problems += [f"{name}: {problem}" for problem in module_problems(module, IMPORTS.get(name, set()))]
    # The theorems of the sources are those of Lean, both ways (a field that is a proof is a theorem that nobody declared).
    proved = {shown(name) for name, kind, _ in constants if kind == "thm"}
    problems += [f"{name}: a theorem of the sources that Lean does not have" for name in names if name not in proved]
    declared = {shown(name) for module in modules.values() for name in set(olean.attributed(module, RANGES))
                - set(olean.attributed(module, PROJECTIONS))} & proved
    if names:
        problems += [f"{name}: a theorem that was not seen in the sources" for name in sorted(declared - set(names))]
    problems += closure_problems(constants, exported(lean, build, "Replay", [name for name, _, _ in constants], formal))
    # What a source can name; the closure above also covers the rest, whose names hold a number (private ones among them).
    printable = sorted(name for name, kind, _ in constants if kind in ("def", "thm", "opaque", "axiom")
                       and not any(isinstance(part, int) for part in name))
    probe = build / "Axioms.lean"
    probe.write_text("import Replay\n" + "".join(f"#print axioms {lean_name(name)}\n" for name in printable),
                     encoding="utf-8")
    done = leantool.run(lean, build, str(probe), formal=formal)
    if done.returncode:
        problems.append("#print axioms failed: " + (done.stdout + done.stderr).strip()[:2000])
    problems += axiom_problems([shown(name) for name in printable], done.stdout)
    problems += kernel_problems(lean, build, formal)
    attributes, skipped = attribute_problems(lean, build, formal, len(constants))
    problems += attributes
    left = []
    if skipped:
        (problems if os.environ.get("MEMORY_OS_FORMAL_FULL") == "1" else left).append(skipped)
    problems += leantool.altered(build, formal, digests)
    lean_problems.counts = (len(constants), len(proved), len(printable))
    return problems, left


def static_problems(formal: Path = FORMAL) -> tuple[list[str], list[str]]:
    """Parts 1 and 3; also the names of the theorems written in the sources."""
    files, problems = source_files(formal)
    names = []
    for path in files:
        text, name = path.read_text(encoding="utf-8"), path.relative_to(formal).as_posix()
        problems += forbidden_words(name, text)
        try:
            names += theorems(text)
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
    if len(set(names)) != len(names):
        problems.append("two theorems have the same name")
    model = json.loads((formal / "model.json").read_text(encoding="utf-8"))
    readme = (formal / "README.md").read_text(encoding="utf-8")
    for name, witness in model["public_theorems"].items():
        for wanted, role in ((name, "public theorem"), (witness, f"witness of {name}")):
            if wanted not in names:
                problems.append(f"{role} `{wanted}` does not exist")
        if f"`{name.rsplit('.', 1)[-1]}`" not in readme:
            problems.append(f"README.md does not describe `{name}`")
    return problems, names


def check(formal: Path = FORMAL, *, accept: bool = False) -> tuple[int, list[str], list[str]]:
    """``(exit code, problems, report lines)``. Nothing is compiled while the sources or the fingerprints are refused."""
    model = json.loads((formal / "model.json").read_text(encoding="utf-8"))
    read = {path: leantool.digest(path) for path in source_files(formal)[0]}
    problems, names = static_problems(formal)
    problems += source_problems(model, formal.parent, accept=accept)
    if accept and not problems:
        (formal / "model.json").write_text(json.dumps(model, indent=1) + "\n", encoding="utf-8", newline="\n")
    if problems:                                    # compiling runs code (``#eval``, a macro): never a source refused here
        return 1, problems, []
    skipped, left = None, []
    with tempfile.TemporaryDirectory(prefix="memory-os-formal-build-") as build:
        try:
            found, left = lean_problems(names, Path(build), formal)
            problems += found
        except leantool.LeanUnavailable as exc:
            skipped = str(exc)
        except (RuntimeError, OSError) as exc:      # olean.Unreadable, a tool that is missing or fails: nothing was proved
            problems.append(str(exc))
    problems += [f"{path.name} changed during the check" for path, digest in read.items() if leantool.digest(path) != digest]
    if problems:
        return 1, problems, []
    count = sum(len(symbols) for symbols in model["sources"].values())
    report = [f"{len(names)} theorems written, {len(model['public_theorems'])} of them public; {count} Python fingerprints match"]
    if skipped:
        return 3, [], report + [f"NOT CHECKED (proofs and axioms): {skipped}"]
    declared, proved, printed = lean_problems.counts
    report.append(f"compiled with lean {leantool.pinned_version()}; {declared} declarations in the .olean files, private and "
                  f"internal ones included ({proved} theorems): no axiom, opaque, implemented_by nor extern, nothing unsafe but "
                  f"the compiler's copies of recursive functions; axioms of all of them within {sorted(ALLOWED_AXIOMS)} "
                  f"(#print axioms: {printed}); accepted again by the kernel")
    return (4 if left else 0), [], report + [f"INCOMPLETE: {why}" for why in left]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--accept-sources", action="store_true",
                        help="record the current Python code as the one the model describes (after reviewing the model)")
    args = parser.parse_args(argv)
    code, problems, report = check(accept=args.accept_sources)
    for problem in problems:
        print(f"FAILED: {problem}", file=sys.stderr)
    for line in report:
        print(line, file=sys.stderr if line.startswith(("NOT CHECKED", "INCOMPLETE")) else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
