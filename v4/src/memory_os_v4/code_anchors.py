"""4.4.0 (contract, chantier 5; decisions D11, D17; arbitrages K1-K8): ``code_anchors``, light pointers from a stored
statement (a fact, or a decision: a fact tagged ``decision``) to the code it is about.

Idea and name credited to dosaygo (the exact form of the credit in CHANGELOG, release notes and README is to be
confirmed before the 4.4.0 release; the tool descriptions an LLM reads carry no credit, K7).

An anchor is ``{path, symbol?, line?, commit?}``: a path relative to the repository root in POSIX notation, an optional
symbol, an optional 1-based line, an optional commit (7-64 lowercase hex: SHA-1 or SHA-256). It is pure metadata:
nothing here (nor anywhere in the server) opens, resolves or checks a path; the result is the same on every system.

- **Input (K1)**: the optional field ``code_anchors`` of ``models.FactIn`` (``memory_add_facts``,
  ``memory_chat_save``): at most :data:`MAX_ANCHORS`, no duplicate, ``[]`` is the same as absent. One invalid anchor
  refuses the whole call at validation (fail-closed, before the store and before ``secret_guard``); the validators'
  messages are fixed, but pydantic's error text, returned to the caller only, quotes the input (pre-existing for every
  field, never logged: ``logsafe``). ``secret_guard`` scans the anchors like any declared field
  (``facts.<i>.code_anchors.<j>.path`` / ``.symbol`` / ``.commit``); a path or a symbol holding a default-ignorable
  code point (:data:`IGNORABLE_RANGES`: zero-width, variation selectors, fillers... that would hide a token from the
  guard and from a reader) is refused. :func:`normalize` is the same rule for a direct caller of the engine
  (``MemoryV4.add_facts``). A statement already stored is deduplicated as before: the anchors of the new call are NOT
  recorded (no notice, K4); to anchor a stored fact, add a fact with ``replaces=[<id>]``.
- **Storage (K2, D11)**: the field ``MemoryItem.code_anchors`` (canonical form, in the given order), OMITTED from the
  record when empty, so that every record, revision, preview digest and request fingerprint of an item or a call
  without anchors stays byte-identical to 4.3.1 (schema 8 unchanged; the SQLite record and the JSONL line alike).
  Anchors are immutable: no API changes them (a correction is a new fact, with its own anchors); every rewrite of an
  item (forget, supersession, access flush, consolidation, recovery, migration, backup) keeps them.
- **Never indexed nor ranked (D17)**: not in ``index_text``, BM25, entities, facets, deduplication, scores or signals;
  not in the brief (``MemoryItem.to_dict(with_anchors=False)``), nor in ``memory_get_context`` or the timeline.
- **Reading (K3)**: ONE function, :func:`render`, used by ``memory_list_items``, ``memory_search`` (an optional key of
  a hit, present only when non-empty, K4) and ``export-md``. Tolerant: it keeps the known keys, validates again, then
  masks with ``secret_guard.mask``; an anchor it cannot show is left out and counted (``Rendered.hidden``).
- **Limits (K6)**: 4.3.1 refuses the field as input (``extra="forbid"``). Reopened by 4.3.1, a SQLite store keeps
  the anchors of the EXISTING items through every rewrite (``append_many`` merges the previous record) without showing
  them, but a statement that 4.3.1 creates has none, the restoration of an anchored fact by a compensation included;
  on JSONL the revision of an anchored item differs between the two versions (a compare-and-set read under the other
  one is refused) and 4.3.1 LOSES the anchors at the first rewrite of the item (forget, supersession, even the access
  flush after a search): going back from 4.4.0 to 4.3.1 on JSONL is not advised.
- **Compensation**: the restored fact gets the anchors of the restored version by :func:`restorable` (the reading
  rule of :func:`render`, without masking and without leaving anything out); the anchors given by the call win; a
  stored value that does not validate refuses the compensation (``source_not_restorable``).
- **Request fingerprint**: an anchor enters the canonical payload in its canonical form (no None key,
  ``server._dispatch``), so that an optional anchor key added later keeps the fingerprint of a 4.4.0 request.
- **4.5.0**: additive anchor keys are tolerated when reading (dropped by :func:`render`), filter by path, rendering in
  ``memory_get_context`` and the timeline.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationError, field_validator

from . import secret_guard

FIELD = "code_anchors"
KEYS = ("path", "symbol", "line", "commit")      # the canonical order of an anchor
MAX_ANCHORS = 8
MAX_PATH = 256
MAX_SYMBOL = 200
MAX_LINE = 10_000_000
COMMIT_PATTERN = r"^[0-9a-f]{7,64}$"
COMMIT_RE = re.compile(r"[0-9a-f]{7,64}")
_PATH_FORBIDDEN = frozenset("\\:`")              # Windows separator, drive / stream / URL scheme, Markdown code
# The default-ignorable code points of Unicode 15.1 (property Default_Ignorable_Code_Point, DerivedCoreProperties.txt),
# EXPLICIT (never ``unicodedata``, whose tables change with the Python version). ``str.isprintable`` already refuses the
# format (Cf) and unassigned ones, not the combining grapheme joiner, the variation selectors (U+FE00-FE0F,
# U+E0100-E01EF), the Hangul fillers nor the Khmer and Mongolian ones: invisible, they cut a token for the secret guard
# and hide text from a reader. Refused in an anchor; removed by export-md (``ops/export_md.INVISIBLE_RANGES``).
IGNORABLE_RANGES = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)
_IGNORABLE = re.compile("[" + "".join(f"\\U{first:08x}-\\U{last:08x}" for first, last in IGNORABLE_RANGES) + "]")

# Fixed messages: never the value.
PATH_RULE = ("code anchor path must be a printable POSIX path relative to the repository root: 1-256 characters, "
             "no surrounding space, no leading / or ~, no backslash, colon or backtick, no empty, . or .. segment, "
             "no invisible character")
SYMBOL_RULE = ("code anchor symbol must be 1-200 printable characters, no surrounding space, no backtick, no invisible "
               "character")
COMMIT_RULE = "code anchor commit must be 7-64 lowercase hexadecimal characters"
DUPLICATE_RULE = "code anchors must not repeat an anchor"
COUNT_RULE = "at most 8 code anchors per statement"
INVALID = "invalid code_anchors"


def check_path(value: str) -> str:
    """The path rules (K1), on the string only (no file system call): ``ValueError(PATH_RULE)`` otherwise."""
    if (not isinstance(value, str) or not 1 <= len(value) <= MAX_PATH or not value.isprintable()
            or value != value.strip() or value[0] in "/~" or not _PATH_FORBIDDEN.isdisjoint(value)
            or _IGNORABLE.search(value) is not None
            or any(segment in ("", ".", "..") for segment in value.split("/"))):
        raise ValueError(PATH_RULE)
    return value


def check_symbol(value: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= MAX_SYMBOL or not value.isprintable()
            or value != value.strip() or "`" in value or _IGNORABLE.search(value) is not None):
        raise ValueError(SYMBOL_RULE)
    return value


def check_commit(value: str) -> str:
    if not isinstance(value, str) or COMMIT_RE.fullmatch(value) is None:
        raise ValueError(COMMIT_RULE)
    return value


class CodeAnchorIn(BaseModel):
    """Pointer to code; metadata, never opened."""

    model_config = ConfigDict(extra="forbid")

    # Short schema on purpose (duplicated in the catalog by memory_add_facts and memory_chat_save; measured, P10-c):
    # the field's description in models.py says the rest.
    path: StrictStr = Field(..., min_length=1, max_length=MAX_PATH, description="e.g. src/app.py")
    symbol: StrictStr | None = Field(None, min_length=1, max_length=MAX_SYMBOL)
    line: StrictInt | None = Field(None, ge=1, le=MAX_LINE)
    commit: StrictStr | None = Field(None, pattern=COMMIT_PATTERN)

    @field_validator("path")
    @classmethod
    def relative_posix_path(cls, value):
        return check_path(value)

    @field_validator("symbol")
    @classmethod
    def printable_symbol(cls, value):
        return value if value is None else check_symbol(value)

    @field_validator("commit")
    @classmethod
    def hex_commit(cls, value):
        return value if value is None else check_commit(value)

    def canonical(self) -> dict:
        """``{path, symbol?, line?, commit?}``, without None (the stored and rendered form)."""
        return self.model_dump(exclude_none=True)


def _identity(anchor: dict) -> tuple:
    return tuple(anchor.get(key) for key in KEYS)


def check_list(value):
    """The list rules of ``FactIn.code_anchors`` (validated anchors): ``[]`` is absent (None); more than
    :data:`MAX_ANCHORS` or a repeated anchor: ``ValueError``."""
    if not value:
        return None
    if len(value) > MAX_ANCHORS:
        raise ValueError(COUNT_RULE)
    identities = [_identity(anchor.canonical()) for anchor in value]
    if len(set(identities)) != len(identities):
        raise ValueError(DUPLICATE_RULE)
    return value


def normalize(value) -> list[dict]:
    """The stored form of an input, STRICT (the write path of the engine, ``MemoryV4.add_facts``): None or ``[]``
    give ``[]``; otherwise every anchor is validated by :class:`CodeAnchorIn` and the list by :func:`check_list`;
    anything invalid raises ``ValueError(INVALID)`` (the whole call, before any write)."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(INVALID)
    try:
        anchors = [entry if isinstance(entry, CodeAnchorIn) else CodeAnchorIn.model_validate(entry)
                   for entry in value]
        anchors = check_list(anchors) or []
    except (ValidationError, ValueError, TypeError):
        raise ValueError(INVALID) from None
    return [anchor.canonical() for anchor in anchors]


def restorable(value) -> list[dict]:
    """The anchors of a STORED version, for the fact that a compensation restores (``corrections.prepare``): the
    reading rule of :func:`render` (known keys only: a key added by 4.5.0 is dropped; a None value is absent), but
    neither masked nor partial: every entry must validate again and the list must pass :func:`check_list`, otherwise
    ``ValueError(INVALID)`` (the compensation is then refused, ``source_not_restorable``). None or ``[]`` give ``[]``."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise ValueError(INVALID)
    return normalize([{key: entry[key] for key in KEYS if entry.get(key) is not None} for entry in value])


class Rendered(NamedTuple):
    """What :func:`render` shows: ``anchors`` (canonical, masked, at most :data:`MAX_ANCHORS`, in the stored order)
    and ``hidden``, the number of stored anchors left out (invalid, repeated, beyond the limit, or a stored value that
    is not a list: 1)."""
    anchors: list
    hidden: int


def render(value) -> Rendered:
    """THE reading of stored anchors (K3), for display and export. Tolerant, never raises: each entry keeps its known
    keys only (a key added by 4.5.0 is dropped; a None value is absent), is validated again by :class:`CodeAnchorIn`,
    and only THEN masked by ``secret_guard.mask`` (its ``[secret:<rule id>]`` holds ``:`` and ``[``, that the path
    rule refuses). An entry that does not validate, repeats a shown anchor or comes after :data:`MAX_ANCHORS` shown
    ones is left out and counted. Stored data are never rewritten."""
    if value is None or (isinstance(value, list) and not value):
        return Rendered([], 0)
    if not isinstance(value, list):
        return Rendered([], 1)
    shown, seen, hidden = [], set(), 0
    for entry in value:
        try:
            if not isinstance(entry, dict):
                raise ValueError(INVALID)
            anchor = CodeAnchorIn.model_validate({key: entry[key] for key in KEYS if entry.get(key) is not None})
        except (ValidationError, ValueError, TypeError):
            hidden += 1
            continue
        canonical = anchor.canonical()
        identity = _identity(canonical)
        if identity in seen or len(shown) >= MAX_ANCHORS:
            hidden += 1
            continue
        seen.add(identity)
        shown.append({key: secret_guard.mask(item) if isinstance(item, str) else item
                      for key, item in canonical.items()})
    return Rendered(shown, hidden)
