"""4.2.0 (D7): what the server and the engine may write in their logs about caller input.

Never a value the caller sent: not a field value, not a free dictionary key, not an undeclared field name, not a
block name, not a path, not an exception message (an error may quote any of these). Only declared field names,
pydantic error types, lengths, exception TYPES and stack frames.
"""
from __future__ import annotations

import traceback


def validation_fields(exc, model_cls) -> list[dict]:
    """The location of each validation error with only DECLARED field names of ``model_cls`` at the top level;
    deeper string components (free keys of a dict field, nested names) become ``<key>``, list indices stay."""
    declared = set(getattr(model_cls, "model_fields", {}) or {})
    fields = []
    for error in exc.errors(include_url=False, include_context=False, include_input=False):
        loc = list(error.get("loc", ()))
        parts = []
        for index, part in enumerate(loc):
            if index == 0:
                parts.append(part if isinstance(part, str) and part in declared else "<undeclared field>")
            elif isinstance(part, int):
                parts.append(str(part))
            else:
                parts.append("<key>")
        fields.append({"loc": ".".join(parts), "type": error.get("type")})
    return fields


def exception_summary(exc: BaseException) -> str:
    """The exception TYPE chain (``__cause__``/``__context__``) and the stack frames of each, never a message."""
    lines, seen, current = [], set(), exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        lines.append(f"{type(current).__module__}.{type(current).__qualname__} (message withheld)")
        lines.extend(traceback.format_tb(current.__traceback__))
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def exception_types(exc: BaseException) -> str:
    """One line: the exception TYPE chain (``A <- B``), never a message (4.2.0, D7; Codex r2, point 5)."""
    names, seen, current = [], set(), exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        names.append(f"{type(current).__module__}.{type(current).__qualname__}")
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return " <- ".join(names) + " (message withheld)"
