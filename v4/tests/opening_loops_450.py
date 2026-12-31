"""4.5.0, Lot 2 (v10): every loop of the modules that an opening runs, read from the source. A helper of ``test_opening_450``,
never collected.

THIS IS A HELP, NOT A PROOF. It points at a loop that somebody forgot; it cannot see every way Python has to go through a store,
and a green result does not say that there is none. The proof that an opening stops is dynamic: the sweep of
``test_opening_450``, which stops real openings at their lines, one after the other.

The sweep only sees the loops that its stores exercise. This reads the others. It does not guess what an opening calls: EVERY
function, class body and top level of the modules given is judged, except the functions named as serving a call (which no
opening runs: the sweep checks it). What each judged place does is listed, for the test to compare with what is declared:

- a LOOP (``for``, a comprehension, ``while``, ``yield from``), unless it looks at the stop. Two forms do, read from the tree:
  what it goes through IS ``each(one)`` (or ``enumerate`` of it), or the FIRST statement of its body IS ``checkpoint()``, so
  that no ``continue`` comes before. ``each`` and ``checkpoint`` are those of ``memory_os_v4.opening``, never another thing of
  that name. A tuple or a list written there is not listed;
- what makes a native call run Python for each element: ``map``, ``filter``, ``iter`` of a function, a ``key=`` and the options
  of ``json`` (``OPTIONS``: on any call, whatever its name), and options that are not written there (``**``);
- a NAME FROM ELSEWHERE (a library, or a module of the package that is not judged), under whatever name and through whatever
  judged module it comes, unless it is in ``NATIVE``: it may go through all it is given;
- the name of what SERVES a call: the opening would run it. A function is known by its module, a method by its name alone,
  whatever the object (but ``COMMON``, the names every ``dict`` and ``set`` has), a class with a special method that serves by its
  own;
- a method of a class that ``NATIVE`` takes from a module of the package, unless ``NATIVE`` names it too (``.encode``);
- a name that is computed (``getattr`` of a variable, ``globals()``...).

Not seen, and said: a native call is waited for (a copy, a sort, ``json``: ``memory_os_v4.opening`` declares them); a function
that calls itself without any loop; a method of an object of a library (``con.create_function``, ``Counter + Counter``); a
serving method with a ``COMMON`` name."""
from __future__ import annotations

import ast
from pathlib import Path

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
COMPUTED = ("getattr", "globals", "locals", "vars", "eval", "exec", "__import__")
COMMON = ("get", "add")
OPTIONS = {"key", "indent", "default", "cls", "object_hook", "object_pairs_hook", "parse_float", "parse_int", "parse_constant"}
TOP = "<top>"


def calls(node, name, arguments) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name and not node.keywords
            and len(node.args) in arguments and not any(isinstance(one, ast.Starred) for one in node.args))


class Package:
    """``modules`` of the package at ``root``. ``places``: ``(module, name)`` -> its nodes; a nested function is part of its
    function; what is defined twice (one for each system, a property and its setter) has a second name, ``name#2``."""

    def __init__(self, root: Path, modules) -> None:
        self.root, self.places = root, {}
        self.trees = {module: ast.parse((root / module).read_text(encoding="utf-8")) for module in modules if (root / module).is_file()}
        for module, tree in self.trees.items():
            self._read(module, tree, (), self.places.setdefault((module, TOP), []))
        self.bound = {module: self._bindings(module, tree) for module, tree in self.trees.items()}
        self.ours = {module: self._ours(module, tree) for module, tree in self.trees.items()}

    def _place(self, module, names) -> tuple:
        name, count = ".".join(names), 1
        while (module, name if count == 1 else f"{name}#{count}") in self.places:
            count += 1
        return module, name if count == 1 else f"{name}#{count}"

    def _read(self, module, node, names, nodes) -> None:
        for one in ast.iter_child_nodes(node):
            if isinstance(one, FUNCTIONS):
                self.places[self._place(module, (*names, one.name))] = list(ast.walk(one))
            elif isinstance(one, ast.ClassDef):
                inside = self.places[self._place(module, (*names, one.name))] = []
                self._read(module, one, (*names, one.name), inside)
            else:
                nodes.append(one)
                self._read(module, one, names, nodes)

    # Names -----------------------------------------------------------------------------------------------------------------
    def _file(self, module, level, name) -> str:
        """Where a ``from`` reads: a module of the package as a path, a library as its name."""
        if not level:
            return name
        parts = list(Path(module).parent.parts)
        parts = parts[:len(parts) - (level - 1)] + (name.split(".") if name else [])
        paths = ("/".join(parts) + ".py", "/".join([*parts, "__init__.py"]))
        return next((path for path in paths if (self.root / path).is_file()), paths[0])

    def _bindings(self, module, tree) -> dict:
        """name -> every ``(module, name or None)`` that an import of this file gives it, wherever that import is."""
        found = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    first = alias.name.split(".")[0]
                    found.setdefault(alias.asname or first, set()).add((alias.name if alias.asname else first, None))
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    target = (self._file(module, node.level, node.module), alias.name)
                    inner = self._file(module, node.level, f"{node.module}.{alias.name}" if node.module else alias.name)
                    if node.level and (self.root / inner).is_file():
                        target = (inner, None)
                    found.setdefault(alias.asname or alias.name, set()).add(target)
        return found

    def _elsewhere(self, target, seen=frozenset()) -> set:
        """What ``target`` stands for outside the judged modules, through those that only pass it on; empty: judged where it is."""
        source, name = target
        if source not in self.trees:
            return {target}
        if name is None or target in seen:
            return set()
        passed = self.bound[source].get(name, set()) | self.bound[source].get("*", set())
        return {one for other in passed for one in self._elsewhere(other, seen | {target})}

    def _ours(self, module, tree) -> set[str]:
        """``each``, ``checkpoint`` and ``enumerate``, as far as they are the true ones and nothing else in this file."""
        bound = self.bound[module]
        named = {one.id for one in ast.walk(tree) if isinstance(one, ast.Name) and not isinstance(one.ctx, ast.Load)}
        named |= {getattr(one, field, None) for one in ast.walk(tree) for field in ("name", "arg", "rest")
                  if not isinstance(one, (ast.alias, ast.keyword)) and not (module == "opening.py" and one in tree.body)}
        true = {name for name in ("each", "checkpoint") if module == "opening.py" or bound.get(name) == {("opening.py", name)}}
        return {name for name in (true | ({"enumerate"} - set(bound))) if name not in named and "*" not in bound}

    def names(self, serving, native) -> tuple[set, set, set]:
        """What serves: the methods, by name; the classes, by name; the functions, by module and name. A method of a class that
        is not judged but allowed counts too."""
        methods, classes, functions = set(), set(), set()
        named = {name for allowed in native.values() for name in allowed.split()}
        for module, place in serving:
            *owner, name = place.split("#")[0].split(".")
            if owner and name.startswith("__"):
                classes.add(owner[-1])
            elif owner:
                methods |= {name} - set(COMMON)
            else:
                functions.add((module, name))
        for module, allowed in native.items():
            if (self.root / module).is_file():
                for one in ast.parse((self.root / module).read_text(encoding="utf-8")).body:
                    if isinstance(one, ast.ClassDef) and one.name in allowed.split():
                        methods |= {part.name for part in one.body if isinstance(part, FUNCTIONS) and not part.name.startswith("__")
                                    and f".{part.name}" not in named}
        return methods, classes, functions

    # What a place does --------------------------------------------------------------------------------------------------------
    def listed(self, place, native, names) -> list[str]:
        """What ``place`` does that needs a reason, as source text, once for each time. ``names``: :meth:`names`."""
        methods, classes, functions = names
        module, nodes, found = place[0], self.places[place], []
        ours, bound = self.ours[module], self.bound[module]
        own = {one.id for one in nodes if isinstance(one, ast.Name) and not isinstance(one.ctx, ast.Load)} | {
            one.arg for one in nodes if isinstance(one, ast.arg)}
        part = {id(one.value): one.attr for one in nodes if isinstance(one, ast.Attribute)}
        part |= {id(one.args[0]): one.args[1].value for one in nodes
                 if calls(one, "getattr", (2, 3)) and isinstance(one.args[1], ast.Constant)}

        def looks(body):
            return "checkpoint" in ours and isinstance(body[0], ast.Expr) and calls(body[0].value, "checkpoint", (0,))

        def through(node):
            inner = node.args[0] if "enumerate" in ours and calls(node, "enumerate", (1, 2)) else node
            written = isinstance(node, (ast.Tuple, ast.List)) and not any(isinstance(one, ast.Starred) for one in node.elts)
            return written or "each" in ours and calls(inner, "each", (1,))

        def serves(node):
            """A name, or the attribute of a judged module, that is a function that serves."""
            targets = [(module, node.id)] if node.id not in own else []
            targets += [(source, name or part.get(id(node))) for source, name in bound.get(node.id, ())]
            for target in targets:                                      # through the judged modules that pass it on
                targets += [one for one in self.bound.get(target[0], {}).get(target[1], ()) if one not in targets]
            return any(target in functions for target in targets)

        def elsewhere(node):
            for target in sorted(bound.get(node.id, set()) | bound.get("*", set()), key=str):
                if target[1] is None and target[0] in self.trees:       # a judged module: what it holds, or itself
                    targets = self._elsewhere((target[0], part[id(node)])) if id(node) in part else {target}
                else:
                    targets = self._elsewhere(target)
                for source, name in sorted(targets, key=str):
                    name = name or part.get(id(node), "")
                    if name not in native.get(source, "").split():
                        yield f"elsewhere: {source}|{name}"
        for node in nodes:
            if isinstance(node, (ast.For, ast.AsyncFor)):
                found += [] if through(node.iter) or looks(node.body) else [ast.unparse(node.iter)]
            elif isinstance(node, COMPREHENSIONS):
                found += [ast.unparse(one.iter) for one in node.generators if not through(one.iter)]
            elif isinstance(node, ast.While):
                found += [] if looks(node.body) else ["while " + ast.unparse(node.test)]
            elif isinstance(node, ast.YieldFrom):
                found.append("yield from " + ast.unparse(node.value))
            elif isinstance(node, ast.Call):
                name = getattr(node.func, "id", None)
                plain = calls(node, "getattr", (2, 3)) and isinstance(node.args[1], ast.Constant)
                if plain and node.args[1].value in methods | classes:
                    found.append("serves: " + ast.unparse(node))
                if (any(one.arg in OPTIONS or one.arg is None for one in node.keywords)
                        or name == "iter" and not calls(node, name, (1,))
                        or name in COMPUTED and not plain):
                    found.append(ast.unparse(node))
            elif isinstance(node, ast.Attribute) and node.attr in methods | classes:
                found.append("serves: " + ast.unparse(node))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                found += elsewhere(node)
                if serves(node) or node.id in classes:
                    found.append(f"serves: {node.id}" + (f".{part[id(node)]}" if bound.get(node.id) and id(node) in part else ""))
                elif node.id in ("map", "filter"):
                    found.append(node.id)
        return found

    def protected(self, place) -> set[int]:
        """The lines of ``place`` where a loop looks at the stop."""
        return {node.lineno for node in self.places[place]
                if isinstance(node, ast.Call) and ast.unparse(node.func) in ("each", "checkpoint")}

    def lines(self, place) -> set[tuple]:
        """The lines of the body of a function; none for a class body or the top of a module."""
        node = self.places[place][0] if self.places[place] else None
        if not isinstance(node, FUNCTIONS):
            return set()
        return {(place[0], number) for number in range(node.body[0].lineno, node.end_lineno + 1)}
