"""4.5.0, Lot 8: reads a compiled ``.olean`` of the pinned Lean, without ``import Lean`` (standard library only).

An ``.olean`` is Lean's own record of a compiled module: every constant the kernel accepted, private, internal and
``unsafe`` ones included, and what each attribute stored. Nothing written in a source can hide a declaration from it.

The reader fails closed. The file is walked object by object from the first byte to the last: another version, an unknown
header or size, a pointer that is not the start of an earlier object or a byte left over raises ``Unreadable``. The records
of declarations and of modules are decoded field by field; the other objects are only walked: neither their meaning nor
their unused bytes are judged, and whether a proof holds is the verdict of Lean, not of this reader. The layout is the one of Lean's ``lean.h`` (64 bits, little endian) and of
``Lean/Environment.lean``, ``Lean/Declaration.lean`` and ``Lean/Setup.lean`` for the pinned version.
"""
from __future__ import annotations

import struct
from pathlib import Path
from types import SimpleNamespace

BASE, ROOT, DATA = 0x50, 0x58, 0x60           # offsets of the base address, of the root pointer, of the first object
MAX_CONSTRUCTOR, ARRAY, SCALARS, STRING, MPZ = 243, 246, 248, 249, 250
WORD = struct.Struct("<Q")
HEAD = struct.Struct("<iHBB")                 # reference count (0 on disk), size of a small object, other, tag
# ``ConstantInfo``, in the order of its constructors: kind, objects, scalar bytes, place of the unsafe flag (None: none).
CONSTANTS = (("axiom", 1, 1, 0), ("def", 4, 1, 0), ("thm", 3, 0, None), ("opaque", 3, 1, 0), ("quot", 1, 1, None),
             ("inductive", 6, 3, 1), ("constructor", 5, 1, 0), ("recursor", 7, 2, 1))
SAFE = 1                                      # ``DefinitionSafety``: unsafe, safe, partial


class Unreadable(RuntimeError):
    """This file is not an ``.olean`` that this reader knows completely."""


def need(condition, why: str):
    if not condition:
        raise Unreadable(why)


class Region:
    """The objects of one file: ``offset -> (tag, objects, first scalar byte, end)``."""

    def __init__(self, data: bytes, version: str):
        need(len(data) > DATA and len(data) % 8 == 0, "truncated, or not a whole number of words")
        need(data[:5] == b"olean" and data[5] == 2, "not an .olean of format 2")
        need(data[6] == 1, "unknown flags")         # 1: large numbers as GMP writes them
        need(data[7:40].rstrip(b"\0") == version.encode(), f"not written by Lean {version}")
        need(not data[40:80].strip(b"0123456789abcdef"), "unreadable commit of Lean")
        self.data, self.base = data, WORD.unpack_from(data, BASE)[0]
        need(self.base % 8 == 0, "unaligned base address")
        self.objects: dict[int, tuple[int, tuple[int, ...], int, int]] = {}
        position = DATA
        while position < len(data):
            position = self.object(position)
        self.root = WORD.unpack_from(data, ROOT)[0]
        need(not self.root & 1 and self.root - self.base in self.objects, "the root is not an object")
        need(self.objects[self.root - self.base][3] == len(data), "the root is not the last object")

    def object(self, at: int) -> int:
        """Records the object that starts at ``at``; the offset of the next one."""
        data, size = self.data, len(self.data)
        count, small, other, tag = HEAD.unpack_from(data, at)
        need(count == 0, f"object {at:#x}: a reference count on disk")
        if tag <= MAX_CONSTRUCTOR:
            first = at + 8
            scalars = first + 8 * other
            end = at + small
            need(small % 8 == 0 and scalars <= end <= size and end > at + 7, f"object {at:#x}: wrong constructor size")
            self.objects[at] = (tag, self.pointers(at, first, other), scalars, end)
            return end
        need(small == 1 and at + 24 <= size, f"object {at:#x}: unknown header")
        length, capacity = struct.unpack_from("<QQ", data, at + 8)
        if tag == ARRAY:
            end = at + 24 + 8 * length
            need(other == 0 and capacity == length and end <= size, f"object {at:#x}: wrong array")
            self.objects[at] = (tag, self.pointers(at, at + 24, length), end, end)
            return end
        if tag == SCALARS:
            last = at + 24 + length * other
            need(other in (1, 2, 4, 8) and capacity == length, f"object {at:#x}: wrong scalar array")
        elif tag == STRING:
            last = at + 32 + length
            need(other == 0 and capacity == length > 0 and last <= size and data[last - 1] == 0, f"object {at:#x}: wrong string")
            try:
                text = data[at + 32:last - 1].decode("utf-8")
            except UnicodeDecodeError:
                raise Unreadable(f"object {at:#x}: a string that is not UTF-8") from None
            need(len(text) == WORD.unpack_from(data, at + 24)[0], f"object {at:#x}: wrong string length")
        else:
            raise Unreadable(f"object {at:#x}: unknown kind {tag}")
        end = (last + 7) & ~7
        need(end <= size and not any(data[last:end]), f"object {at:#x}: padding that is not zero")
        self.objects[at] = (tag, (), at + 24, last)
        return end

    def pointers(self, at: int, first: int, count: int) -> tuple[int, ...]:
        found = struct.unpack_from(f"<{count}Q", self.data, first)
        for value in found:                   # a small number, or an object already read: no cycle is possible
            need(value & 1 or value - self.base in self.objects, f"object {at:#x}: a pointer to no earlier object")
        return found

    # -- values
    def constructor(self, pointer: int, tag: int, objects: int, scalars: int, what: str) -> tuple[tuple[int, ...], bytes]:
        """The fields of a constructor object of exactly this shape; its scalar bytes, the padding left out."""
        need(not pointer & 1, f"{what}: not an object")
        found, fields, first, end = self.objects[pointer - self.base]
        need(found == tag and len(fields) == objects and end - first == (scalars + 7) & ~7, f"{what}: unknown shape")
        need(not any(self.data[first + scalars:end]), f"{what}: padding that is not zero")
        return fields, self.data[first:first + scalars]

    def array(self, pointer: int, what: str) -> tuple[int, ...]:
        need(not pointer & 1, f"{what}: not an array")
        tag, fields, _, _ = self.objects[pointer - self.base]
        need(tag == ARRAY, f"{what}: not an array")
        return fields

    def text(self, pointer: int) -> str:
        need(not pointer & 1, "a name part that is not a string")
        tag, _, first, last = self.objects[pointer - self.base]
        need(tag == STRING, "a name part that is not a string")
        return self.data[first + 8:last - 1].decode("utf-8")

    def name(self, pointer: int) -> tuple[str | int, ...]:
        """A name as its parts, strings and numbers told apart: ``a.0`` is ``("a", 0)``, never ``("a", "0")``."""
        parts = []
        while pointer != 1:                   # 1 is the anonymous name
            need(not pointer & 1 and self.objects[pointer - self.base][0] in (1, 2), "a name of unknown shape")
            tag = self.objects[pointer - self.base][0]
            (pointer, last), _ = self.constructor(pointer, tag, 2, 8, "a name")     # 8: its hash
            need(tag == 1 or last & 1, "a name with a huge number")
            parts.append(self.text(last) if tag == 1 else last >> 1)
        return tuple(reversed(parts))


def flag(value: int, what: str) -> bool:
    need(value in (0, 1), f"{what}: a Boolean that is neither true nor false")
    return bool(value)


def read(path: Path, version: str) -> SimpleNamespace:
    """``is_module``, ``imports`` (names), ``constants`` (``(name, kind, unsafe)``, all of them) and
    ``entries`` (extension name -> its non-empty array of raw entries, with ``region`` to read them)."""
    try:
        region = Region(path.read_bytes(), version)
        (imports, names, constants, _, entries), scalars = region.constructor(region.root, 0, 5, 1, "the module")
        imported = [region.constructor(i, 0, 1, 3, "an import")[0][0] for i in region.array(imports, "the imports")]
        found = []
        for pointer in region.array(constants, "the constants"):
            need(not pointer & 1, "a constant of unknown shape")
            tag = region.objects[pointer - region.base][0]
            need(tag < len(CONSTANTS), "a constant of unknown kind")
            kind, objects, size, place = CONSTANTS[tag]
            (value,), _ = region.constructor(pointer, tag, 1, 0, "a constant")
            fields, bits = region.constructor(value, 0, objects, size, f"a constant of kind {kind}")
            (name, _, _), _ = region.constructor(fields[0], 0, 3, 0, "the name and the type of a constant")
            if kind == "def":
                need(bits[0] < 3, "a definition of unknown safety")
                unsafe = bits[0] != SAFE
            else:
                unsafe = place is not None and flag(bits[place], "unsafe")
            found.append((region.name(name), kind, unsafe))
        need([name for name, _, _ in found] == [region.name(n) for n in region.array(names, "the names")],
             "the list of names is not the names of the constants")
        need(len({name for name, _, _ in found}) == len(found), "two constants have the same name")
        extensions = {}
        for pointer in region.array(entries, "the extensions"):
            (name, stored), _ = region.constructor(pointer, 0, 2, 0, "an extension")
            name, stored = region.name(name), region.array(stored, "the entries of an extension")
            need(name not in extensions, "an extension listed twice")
            extensions[name] = stored
        return SimpleNamespace(is_module=flag(scalars[0], "isModule"), region=region,
                               imports=[region.name(name) for name in imported], constants=found,
                               entries={name: stored for name, stored in extensions.items() if stored})
    except Unreadable as exc:
        raise Unreadable(f"{path.name}: {exc}") from None


def attributed(module: SimpleNamespace, extension: tuple) -> list[tuple]:
    """The declarations that hold a parametric attribute (``implemented_by``, ``extern``): entries ``(name, value)``."""
    region = module.region
    return [region.name(region.constructor(entry, 0, 2, 0, "an attribute")[0][0]) for entry in module.entries.get(extension, ())]
