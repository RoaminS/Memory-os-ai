"""4.4.0 (chantier 3, D10): ``secret_guard``, the deterministic refusal of credential-like content at write time.

ONE catalog of rules (``secret-guard-v2`` since 4.5.0, Lot 1), applied by ONE call in ``server._dispatch`` to the
validated arguments of every guarded write tool, after the cheap refusals of a cold server and before the engine,
every handler (the fact preview included), the relay's preflight and ``execute_request`` (arbitrage S2): a refusal
stores nothing, not even a pending receipt. A refusal names only WHERE (the declared field path, e.g.
``messages.0.content``; a free dictionary key is ``<key>``, never the key itself) and WHAT (the stable id of the rule, e.g. ``github_token``); never the value,
never an excerpt, neither in the response nor in a log (arbitrage S3). No switch: nothing here reads the environment
or a configuration (D10). Standard library only, no network; every pattern starts on a literal or on a zero-width
check of one or two characters (a negative lookbehind, a camelCase boundary), its variable parts are possessive or
bounded, and no lookahead can fail after a possessive run (such a check is made by the acceptance function): the
searches of the patterns are linear in the text. That is the scope of the proof by count (``regex_steps_450`` counts
the steps of the searches, nothing else): around them, :meth:`Guard.mask` sorts the spans it found (:func:`_to_source`,
:meth:`Guard._mask_once`), in O(k log k) for k findings, k at most proportional to the text; a refusal sorts at most
:data:`MAX_FINDINGS` of them and walks the text once per finding to name its line. A text that holds NUL characters is also scanned without them (a UTF-16 file read as UTF-8),
and a text that holds URL or JSON escapes (``%3D``, ``\\u003d``, ``\\n``) is also scanned with them decoded (see
:func:`_views`).

4.5.0, Lot 1 (``secret-guard-v2``): the same twelve rules, never weaker than v1 (``RULES_V1`` stays here as the
floor, with its digest). Three root causes are corrected. (1) A label whose value was rejected (a path, a placeholder,
a call) made the scan skip that value, so that ``secret=/cb?token=<value>`` passed where ``token=<value>`` alone is
refused: a second scan resumes at the first character of every value (:func:`_assignments`, :func:`_bearers`), at any
depth. (2) ``mask``
looked at the raw text only: it now covers every view the refusal looks at, so that a text ``mask`` leaves unchanged
is exactly a text the guard accepts. (3) A private key whose first 40 characters only were ``x`` was a placeholder.
The generic rule also reads Markdown emphasis (``**Password**: v``), string prefixes (``b"v"``), triple and
typographic quotes, and the operators ``?=``, ``||=``, ``??=``, ``+=``, ``<-``. Every rule still applies its v1 pattern:
what v1 refuses is refused by construction (:meth:`Rule.spans`).
One refusal is lifted: a URL whose password (after the first colon outside the marks) is wholly one mark or a
placeholder, or whose user information is exactly one mark (``https://[secret:github_token]@host``; see :func:`url_ok`).
As in v1 for a URL without a mark, the user name before that colon is not judged.

Placeholders, the closed list of the contract (arbitrage S1), compared with ``fullmatch`` on the matched VALUE only
(never on the whole text): ``<NAME>`` (``<[A-Z][A-Z0-9_]{0,31}>``); ``sk-...`` / ``sk-…`` (``[A-Za-z0-9_-]{0,12}``
then ``...`` or ``…``); ``xxxx`` / ``XXXX`` (``x{4,}`` or ``X{4,}``). Nothing else: no ``${VAR}``, ``%VAR%`` or
``{{ }}`` exemption, no URL template (``https://user:password@host`` is refused), no documentation key of a provider.
The guard's own mask (``[secret:<rule id>]``, see :meth:`Guard.mask`) is never a finding, so masking is idempotent.

The generic rule (``credential_assignment``, arbitrage S7): a label (password, passwd, passphrase, secret, token,
api/access/secret/private key, apikey, mot de passe, jeton (d'accès), clé API), alone or as the last word of a
camelCase / PascalCase name (``accessToken``, ``clientSecret``, ``DBPassword``), IMMEDIATELY followed by an operator
(``=``, ``:``, ``:=``, ``=>``, full-width U+FF1A/U+FF1D; spaces and no-break spaces around it), then a value of at
least 8 characters with a letter and a digit or one of ``!@#$%^&*+=~?``; an unquoted value may hold dots (a JWT,
``ya29.…``). A value that begins like a path (``/``, ``\\``, ``~/``, ``./``, ``../``, ``C:\\``) is not a secret,
nor an unquoted value followed by ``(`` or ``[`` (a call, an index). ``MEMORY_V4_TOKEN_FILE=…``, ``max_tokens=3000``,
``maxTokens: 4096``, ``tokenizer: cl100k_base``, ``secrets: inherit`` and ``password_hash: …`` never match: the
label is not followed by the operator; ``settings.DB_PASSWORD`` or ``self.token`` has no digit nor symbol.

Known blind spots (deterministic by design, pinned by tests so that any change is visible): a value with no operator
after its label (``the password is Hunter2024``, ``--password Hunter2024``); a label glued to a lowercase word
(``userpassword=…``); more than 8 spaces before or after the operator; a generic value made of letters only (a
passphrase), with spaces, with a non-ASCII letter when unquoted, or quoted with a backslash or a quote inside; an
AWS secret access key without its label; a value that begins like a path; a URL password holding ``/`` or ``#``, or
longer than 256 characters; a token glued to a preceding ``_`` or split by an invisible character (U+200B); a
private key whose lines end with a lone CR, or quoted line by line (Markdown ``> ``); a secret split over several
fields or encoded (base64, HTML entities); a value on the line after its label, in another cell or in another JSON
member (``"name": "password", "value": …``), in a list or after a YAML tag; a value cut by ``:``, ``,`` or ``;`` before
8 characters (a Telegram token, ``token=admin:v``); an unclosed quote, an ``f"…"`` string, a type annotation
(``password: str = "v"``), emphasis around code; ANSI colours; more than three levels of URL encoding; a URL password
with a raw ``+`` or a value with a raw ``&`` inside an encoded URL; a file in a legacy 8-bit encoding
(its accented letters are dropped by the UTF-8 read, ``clé API`` becomes ``cl API``); a PDF without extractable
text; the tools left outside (:data:`UNGUARDED_MUTATIONS`). Known false positives (a refusal; the fix is a
placeholder; pinned by the sealed fixture): a code identifier with a digit after a label (``"password": password1``,
``token = token_v2``, ``$env:X_PASSWORD = $advPassword``), a labelled hex digest, a dotted name with a digit
(``secret: vault2.internal``), an ARN or an image tag after a label, ``token=checksum1&masks[0]`` (C, PHP), and the
same texts once URL-encoded. Not in v2: Slack ``xox*``, Stripe ``sk_live_``, a JWT without a label, HTTP Basic
credentials.

Extension: :class:`Guard` takes its rules; :data:`DEFAULT` is a FLOOR, a stricter guard may only ADD rules
(:meth:`Guard.extended`, under a new catalog id), never remove one (D10). Rule ids are stable and never reused; any
change of a rule makes a new catalog id with a new sealed fixture (``CATALOG_SHA256`` is checked by a test).

Homonym: ``v4/tests/secret_guard_430.py`` is a pytest plugin that cleans the REPORTS of the native Windows tests; it
has nothing to do with this module, which guards what is WRITTEN to memory.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Iterator

logger = logging.getLogger("memory_os_v4.secret_guard")

CATALOG_V1_ID = "secret-guard-v1"                  # 4.4.0 to 4.4.1: the floor, no longer applied as such
CATALOG_ID = "secret-guard-v2"
# sha256 of the canonical definition of a catalog (ids, patterns, flags, acceptance, mask mode, placeholders; v2: the
# scans and the views too): see catalog_digest(). Pinned by the sealed fixtures v4/tests/fixtures/secret_guard/.
CATALOG_V1_SHA256 = "0c9a69dd54de3d67c69ed7202c2484a609c2ecb2aca953dbcfc310076c32c854"
CATALOG_SHA256 = "8e19652bfbc794c28154dc1e6a0954023556fa572b813c416b33422f49c43a10"

# The write tools whose arguments are scanned; memory_migrate_v3 included (arbitrage S5): a refusal stops the whole
# migration before any write. The texts a tool READS before storing them (ingested files, the v3 log) are scanned as
# ``documents`` (``files.<i>``), by the caller that reads them.
GUARDED_OPERATIONS = frozenset({
    "memory_chat_save", "memory_add_facts", "memory_block_set", "memory_block_compare_and_set",
    "memory_task_create", "memory_task_update", "memory_ingest", "memory_migrate_v3",
})
# The other mutations, left outside on purpose (arbitrage S5): memory_forget stores no caller text with the item (its
# ``reason`` is redacted in the change journal by ``compensation.secret_like``); memory_consolidate / memory_compact
# only rework what is already stored and take no caller text.
UNGUARDED_MUTATIONS = frozenset({"memory_forget", "memory_consolidate", "memory_compact"})

MAX_DEPTH = 64       # containers deeper than this: ``secret_scan_failed`` (unreachable after validation; defensive)
MAX_FINDINGS = 32    # beyond: ``findings_truncated`` and the scan stops
MASK_PASSES = 8      # Guard.mask: passes until a fixed point (a text with a finding takes two)

# ------------------------------------------------------------------------------------------------- placeholders
_PLACEHOLDERS = (r"<[A-Z][A-Z0-9_]{0,31}>", r"[A-Za-z0-9_-]{0,12}(?:\.\.\.|\u2026)", r"x{4,}", r"X{4,}")
_PLACEHOLDER = re.compile("|".join(f"(?:{p})" for p in _PLACEHOLDERS))


def is_placeholder(value: str) -> bool:
    """True if the WHOLE ``value`` is one of the placeholders of the contract (arbitrage S1)."""
    return _PLACEHOLDER.fullmatch(value) is not None


# ------------------------------------------------------------------------------------------------------- rules
@dataclass(frozen=True)
class Rule:
    """One rule of a catalog: ``id`` (stable, never reused), ``regex`` (group ``v``, or ``qv`` for a quoted value,
    holds the value), ``accept(match) -> bool``, ``mask`` in {'value', 'match', 'pem'} and the compile ``flags``.
    ``scan(text)`` (4.5.0) ADDS findings to those of ``regex`` and ``accept``, which are always applied: a rule that
    keeps the ``regex`` and the ``accept`` of v1 refuses and masks all that v1 did, whatever its ``scan`` does. It
    yields ``(start of the label, start of the masked part, end of the masked part)``."""
    id: str
    regex: re.Pattern
    accept: Callable[[re.Match], bool]
    mask: str
    flags: int = 0
    scan: Callable[[str], Iterator[tuple[int, int, int]]] | None = None

    def spans(self, text: str) -> Iterator[tuple[int, int, int]]:
        """``(start, start of the masked part, end of the masked part)`` of every finding of this rule in ``text``:
        those of the floor, then those of ``scan`` (a finding may come twice; the spans are merged by the mask)."""
        for match in self.regex.finditer(text):
            if self.accept(match):
                yield (match.start(), *_mask_span(self, match, text))
        if self.scan is not None:
            yield from self.scan(text)

    def first(self, text: str) -> int | None:
        """The start of the first finding of this rule in ``text``, or None."""
        added = next(self.scan(text), None) if self.scan is not None else None
        floor = next((match.start() for match in self.regex.finditer(text) if self.accept(match)), None)
        return min((start for start in (floor, added and added[0]) if start is not None), default=None)

    @classmethod
    def compile(cls, rule_id: str, pattern: str, accept: Callable[[re.Match], bool], mask: str, flags: int = 0,
                scan: Callable[[str], Iterator[tuple[int, int, int]]] | None = None):
        if not re.fullmatch(r"[a-z_]{1,40}", rule_id):
            raise ValueError("a rule id is 1-40 lowercase letters or underscores")
        if mask not in {"value", "match", "pem"}:
            raise ValueError("mask is value, match or pem")
        return cls(rule_id, re.compile(pattern, flags), accept, mask, flags, scan)


_DIGITS = frozenset("0123456789")
_SYMBOLS = frozenset("!@#$%^&*+=~?")
_PATHLIKE = re.compile(r"/|\\|~[/\\]|\.\.?[/\\]|[A-Za-z]:[/\\]")
_MASK_TOKEN = re.compile(r"\[secret:[a-z_]{1,40}\]")  # Guard.mask's own output (a rule id is [a-z_]{1,40})


def _value(match: re.Match) -> str:
    groups = match.re.groupindex
    if "qv" in groups and match.group("qv") is not None:
        return match.group("qv")
    return match.group("v")


def _value_ok(value: str) -> bool:
    """Neither a placeholder of the contract nor the guard's own mask ``[secret:<rule id>]`` (idempotent mask)."""
    return not is_placeholder(value) and _MASK_TOKEN.fullmatch(value) is None


def not_placeholder(match: re.Match) -> bool:
    return _value_ok(_value(match))


def url_ok(match: re.Match) -> bool:
    """4.5.0: ``https://<token>@host`` is masked as ``https://[secret:github_token]@host``, where v1 read the colon of
    the guard's own mark as the end of a user, and refused the text. A mark is one piece: the user ends at the first
    colon outside the marks. Only these texts are lifted (the user name itself is not judged, as in v1): no colon and the user information is
    exactly one mark, or the whole password is a placeholder or exactly one mark. A password that holds a mark and
    anything else (``x[secret:github_token]xxx``, two marks, a mark and ``xxxx``) stays refused, as in v1: the marks
    are never removed to look at what remains, which would make a placeholder of a composite value."""
    userinfo = match.string[match.string.index("://", match.start()) + 3:match.end("v")]
    if _MASK_TOKEN.search(userinfo) is None:
        return _value_ok(_value(match))
    at = 0
    for mark in _MASK_TOKEN.finditer(userinfo):
        if (colon := userinfo.find(":", at, mark.start())) >= 0:
            break
        at = mark.end()
    else:
        colon = userinfo.find(":", at)
    if colon < 0:
        return _MASK_TOKEN.fullmatch(userinfo) is None
    return _value_ok(userinfo[colon + 1:])


def openai_ok(match: re.Match) -> bool:
    """A digit in the value, or the ``T3BlbkFJ`` marker: ``sk-learn-compatible-…`` is not a key."""
    value = _value(match)
    return _value_ok(value) and (not _DIGITS.isdisjoint(value) or "T3BlbkFJ" in value)


def bearer_ok(match: re.Match) -> bool:
    """A digit and a letter in the value: ``Bearer token-based-authentication`` is prose."""
    value = _value(match)
    return _value_ok(value) and not _DIGITS.isdisjoint(value) and any(c.isalpha() for c in value)


def _credential(value: str) -> bool:
    return (_value_ok(value) and not _PATHLIKE.match(value) and any(c.isalpha() for c in value)
            and not (_DIGITS.isdisjoint(value) and _SYMBOLS.isdisjoint(value)))


def generic_ok(match: re.Match) -> bool:
    """Arbitrage S7: at least 8 characters (the pattern), a letter, and a digit or one of ``!@#$%^&*+=~?``; never a
    placeholder; never a value that begins like a path; never an unquoted value followed by ``(`` or ``[`` (a call or
    an index: ``api_key = vault.get(...)``). That last check is made here, after the match, and not by a
    lookahead of the pattern: a lookahead that fails after a possessive run makes the scan quadratic
    (``password=password=...(``)."""
    quoted = "qv" in match.re.groupindex and match.group("qv") is not None
    if not quoted and match.string[match.end("v"):match.end("v") + 1] in {"(", "["}:
        return False
    return _credential(_value(match))


# Separators inside a PEM block: spaces, real CR/LF and the literal ``\n`` / ``\r`` of a JSON string.
_SEP = r"(?:[ \t]|\r?\n|\\[rn])*+"
_PEM_BEGIN = r"-----BEGIN[ A-Z0-9]{0,40}PRIVATE KEY(?: BLOCK)?-----"
# The body for the mask: key characters, and line ends each followed by the indentation of the next line (YAML
# ``tls.key: |``, Kubernetes, an indented Markdown block): an indented key is masked whole, up to its END marker.
_PEM_BODY = re.compile(r"(?:[A-Za-z0-9+/=]|(?:\r?\n|\\[rn])[ \t]*+)*+")
_PEM_END = re.compile(_SEP + r"-----END[ A-Z0-9]{0,40}PRIVATE KEY(?: BLOCK)?-----")



_PEM_KEY = (_PEM_BEGIN + _SEP + r"(?:[A-Za-z][A-Za-z0-9-]{0,40}:[^\r\n\\]{0,200}(?:\r?\n|\\n)" + _SEP
            + r"){0,4}(?P<v>(?:[A-Za-z0-9+/=]|(?:\r?\n|\\[rn])[ \t]*+){40})")
_PEM_HEAD = re.compile(_PEM_KEY)


def _pem_span(match: re.Match, text: str) -> tuple[int, int]:
    body_end = _PEM_BODY.match(text, match.end()).end()
    end = _PEM_END.match(text, body_end)
    return match.start(), end.end() if end else body_end


def _elided_keys(text: str) -> Iterator[tuple[int, int, int]]:
    """4.5.0: a body that only STARTS like a placeholder (a first line of ``x``, then 40 real characters) is a key."""
    for match in _PEM_HEAD.finditer(text):
        if not not_placeholder(match):
            body = re.sub(r"\\[rn]|\s", "", _PEM_BODY.match(text, match.start("v")).group())
            if len(body.lstrip("xX")) >= 40:
                yield (match.start(), *_pem_span(match, text))


# The generic rule (credential_assignment). A label starts after a character that is not a letter or a digit, or at
# a camelCase / PascalCase boundary (``accessToken``, ``clientSecret``, ``DBPassword``): these lookarounds are case-
# SENSITIVE, outside the case-insensitive label group. Around the operator: spaces, tabs and the no-break spaces of
# French typography (U+00A0, U+202F); the operators include the full-width colon and equals sign (U+FF1A, U+FF1D).
# An unquoted value may hold dots between its characters (a JWT, ``ya29.…``, ``Tr0ub4dor.3xyz``); a final dot ends a
# sentence and is not part of it.
_LABEL_START = r"(?:(?<![A-Za-z0-9])|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z]))"
_LABEL_SPACE = r"[ \t\u00a0\u202f]{0,8}"
_OPERATOR = r"(?:=>|:=|(?<![=!<>])=(?!=)|:(?!:)|[\uff1a\uff1d])"
_VALUE_CHAR = r"[A-Za-z0-9!@#$%^&*+=~?_/-]"
_VALUE_MIN = 8
_LABEL_WORDS = (r"""(?i:password|passwd|passphrase|secret|token|(?:secret|api|access|private)[ _-]?key"""
                r"""|apikey|mot[ _-]de[ _-]passe|jeton(?:[ _-](?:d['\u2019])?acc(?:e\u0300?|\u00e8)s)?"""
                r"""|cl(?:e\u0301?|\u00e9)[ _-]api)""")
_LABEL = _LABEL_START + _LABEL_WORDS + r"""(?:\\?["'])?""" + _LABEL_SPACE
_QUOTED_VALUE = r"""\\?(?P<q>["'`])(?P<qv>[^"'`\s\\]{8,}+)\\?(?P=q)"""
_UNQUOTED_CHAR = "(?:" + _VALUE_CHAR + r"|\.(?=" + _VALUE_CHAR + r"))"

# 4.5.0 (v2): the same label and the same value, matched one after the other by _assignments(). The label may also be
# emphasised (Markdown: ``**Password**:``, `` `password`: ``), the operator be ``?=``, ``||=``, ``??=``, ``+=``, ``<-``.
_HEAD = re.compile(_LABEL_START + _LABEL_WORDS + r"""(?:\\?["']|`|\*{1,3}|__)?""" + _LABEL_SPACE    # bounded width:
                   + r"(?P<op>" + _OPERATOR + r"|(?:\?\??|\|\||\+)=(?!=)|<-(?!-))" + _LABEL_SPACE)      # no rescan
_QUOTED = re.compile(_QUOTED_VALUE)
_FRENCH_QUOTED = re.compile("[\u00ab\u201c\u201e][ \u00a0\u202f]?(?P<qv>[^\\s\"\u00ab\u00bb\u201c-\u201e]{8,}+)"
                            "[ \u00a0\u202f]?[\u00bb\u201d\u201c]")
# What may stand between the operator and a value, and can be no value itself (fewer than 8 characters, or no letter):
# the end of an emphasis (``**Password:** v``), the prefix of a string (``b"v"``), two of three quotes.
_EMPHASIS = re.compile(r"(?:\*{1,3}|__)[ \t\u00a0\u202f]{1,8}")
_OPENING = re.compile(r"""(?:[bBrRuU]{1,2}|@)(?=["'])|""(?=")|''(?=')""")
_RUN = re.compile(_UNQUOTED_CHAR + "++")
_LETTER = re.compile(r"[A-Za-z]")
_DIGIT_OR_SYMBOL = re.compile(r"[0-9!@#$%^&*+=~?]")
_AMPERSAND = re.compile("&")


def _unquoted_credential(text: str, start: int, end: int) -> bool:
    """:func:`_credential` on the unquoted value ``text[start:end]``, without a copy: each search stops at its first
    find, hence at or before the next label and its operator."""
    return (end - start >= _VALUE_MIN and _PLACEHOLDER.fullmatch(text, start, end) is None
            and _PATHLIKE.match(text, start, end) is None and _LETTER.search(text, start, end) is not None
            and _DIGIT_OR_SYMBOL.search(text, start, end) is not None)


def _assignments(text: str) -> Iterator[tuple[int, int, int]]:
    """4.5.0: what ``credential_assignment`` finds besides its v1 pattern, the scan RESUMING at the start of every
    value, accepted or not. Only the label and its operator are consumed, so a label inside a rejected value is seen,
    at any depth:
    ``secret=/cb?token=<value>``, ``secret="/a?token=/b?password=<value>"``, ``token=password: <value>``.

    An unquoted value followed by ``(`` or ``[`` is a call or an index, not a secret; but ``&`` separates the parameters
    of a query, so in ``token=<value>&ids[]=1`` only the last parameter is such an index: the first one is judged.

    Linear: an unquoted value ends where its run of characters ends, the same place for every label inside that run, so
    each run (and each search of ``&``) is walked once, and the searches of :func:`_unquoted_credential` never go
    past the next label; a quoted value ends at the next quote. Counted step by step by a test."""
    run_end = ampersand = 0
    for head in _HEAD.finditer(text):
        at = head.end()
        quoted = _QUOTED.match(text, at) or _FRENCH_QUOTED.match(text, at)
        start = at
        if quoted is None:
            opening = _OPENING.match(text, at) or _EMPHASIS.match(text, at)
            if opening is not None:
                start = opening.end()
                quoted = _QUOTED.match(text, start)
        if quoted is not None:
            if _credential(quoted["qv"]):
                yield head.start(), *quoted.span("qv")
            continue
        if start >= run_end:
            run = _RUN.match(text, start)
            run_end, ampersand = (run.end() if run else start), 0
        end = run_end
        if text[end:end + 1] in {"(", "["}:
            if ampersand <= start:
                found = _AMPERSAND.search(text, start, run_end)
                ampersand = found.start() if found else run_end
            end = ampersand if ampersand < run_end else start
        if _unquoted_credential(text, start, end):
            yield head.start(), start, end


_BEARER = r"(?<![A-Za-z0-9_])(?i:bearer)"
_BEARER_SPACE = r"[ \t\u00a0\u202f]++"
_BEARER_VALUE = r"(?P<v>[A-Za-z0-9._~+/-]{16,}+=*+)"
_BEARER_HEAD = re.compile(_BEARER + "(?:" + _BEARER_SPACE + r"|(?P<form>\+))")
_BEARER_TOKEN = re.compile(_BEARER_VALUE)
_BEARER_TOKEN_OF_FORM = re.compile(_BEARER_VALUE.replace("+/", "/", 1))


def _bearers(text: str) -> Iterator[tuple[int, int, int]]:
    """4.5.0: what ``bearer_token`` finds besides its v1 pattern, the scan resuming at the start of every value:
    ``Bearer authorization-header/Bearer <value>``. The space may be the ``+`` of a form (``?h=Bearer+<value>``); the
    value then holds no raw ``+``, which is a space too.

    Linear: no value holds the character that ends its own kind of head (a space, or ``+`` after ``bearer+``), so two
    values of the same kind never overlap: a character is read at most twice."""
    for head in _BEARER_HEAD.finditer(text):
        match = (_BEARER_TOKEN if head["form"] is None else _BEARER_TOKEN_OF_FORM).match(text, head.end())
        if match is not None and bearer_ok(match):
            yield head.start(), *match.span("v")


PATTERNS_V1 = (
    # A private key header WITH a body of at least 40 characters (a header alone is not a key), CRLF, literal \n of a
    # service-account JSON, Proc-Type/DEK-Info headers and the indentation of each line (YAML) included.
    ("pem_private_key",
     _PEM_KEY, not_placeholder, "pem"),
    ("anthropic_api_key", r"(?<![A-Za-z0-9_-])sk-ant-(?P<v>[A-Za-z0-9_-]{32,}+)", not_placeholder, "match"),
    ("openai_api_key", r"(?<![A-Za-z0-9_-])sk-(?!ant-)(?:proj-|svcacct-|admin-)?(?P<v>[A-Za-z0-9_-]{20,}+)",
     openai_ok, "match"),
    ("github_token", r"(?<![A-Za-z0-9_])gh[pousr]_(?P<v>[A-Za-z0-9]{30,}+)", not_placeholder, "match"),
    ("github_pat", r"(?<![A-Za-z0-9_])github_pat_(?P<v>[A-Za-z0-9_]{40,}+)", not_placeholder, "match"),
    # The macaroon prefix AgE: ``pypi-publish-workflow`` is not a token.
    ("pypi_token", r"(?<![A-Za-z0-9_-])pypi-(?P<v>AgE[A-Za-z0-9_-]{50,}+)", not_placeholder, "match"),
    ("aws_access_key_id", r"(?<![A-Za-z0-9])(?:AKIA|ASIA)(?P<v>[A-Z0-9]{16})(?![A-Za-z0-9])", not_placeholder,
     "match"),
    # The 40-character value is ALWAYS tied to its label (STS ``SecretAccessKey`` included): a bare SHA-1 never is.
    ("aws_secret_access_key",
     r"""(?i:(?<![A-Za-z0-9])(?:aws[_-]?secret[_-]?(?:access[_-]?)?key|secret[_-]?access[_-]?key))\\?["']?"""
     r"""[ \t]{0,8}(?:=>|:=|=|:)[ \t]{0,8}\\?["']?(?<![A-Za-z0-9/+])(?P<v>[A-Za-z0-9/+]{40})(?![A-Za-z0-9/+=])""",
     not_placeholder, "value"),
    ("google_api_key", r"(?<![A-Za-z0-9_-])AIza(?P<v>[0-9A-Za-z_-]{35})(?![A-Za-z0-9_-])", not_placeholder, "match"),
    ("bearer_token", _BEARER + _BEARER_SPACE + _BEARER_VALUE, bearer_ok,
     "value"),
    # A password is required: ``user@host``, ``ssh://git@host`` and the loopback MCP URL never match.
    ("url_credentials",
     r"""(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{1,31}+://[^\s:/?#@"'<>]{0,256}+:(?P<v>[^\s/?#@"'<>]{1,256}+)@"""
     r"""(?=[^\s/?#@"'<>])""", not_placeholder, "value"),
    ("credential_assignment", _LABEL + _OPERATOR + _LABEL_SPACE + "(?:" + _QUOTED_VALUE + "|(?P<v>" + _UNQUOTED_CHAR
     + "{8,}+))", generic_ok, "value"),
)

RULES_V1 = tuple(Rule.compile(rule_id, pattern, accept, mask) for rule_id, pattern, accept, mask in PATTERNS_V1)
# 4.5.0, the floor BY CONSTRUCTION: the same ids, in the same order, each with the pattern and the acceptance of v1; a
# ``scan`` can only add. One acceptance differs: ``url_ok`` leaves out the guard's own marks, the one refusal lifted.
_CHANGED_V2 = {"pem_private_key": {"scan": _elided_keys}, "url_credentials": {"accept": url_ok},
               "bearer_token": {"scan": _bearers}, "credential_assignment": {"scan": _assignments}}
RULES_V2 = tuple(replace(rule, **_CHANGED_V2.get(rule.id, {})) for rule in RULES_V1)

# What a view removes or decodes (see _views): one level of URL encoding (a character of UTF-8 is one token,
# ``%C3%A9``; a lone byte above ``%7F`` stays, like ``%DB_PASSWORD%``), every level of JSON nesting
# (``\\n``, ``\\\\\\"``) at once.
_NULS = re.compile("\x00+")
_NEXT = "%[89ABab][0-9A-Fa-f]"
_ESCAPES = re.compile(rf"(?P<utf8>%(?:(?:[Cc][2-9A-Fa-f]|[Dd][0-9A-Fa-f]){_NEXT}|[Ee][0-9A-Fa-f](?:{_NEXT}){{2}}"
                      rf"|[Ff][0-4](?:{_NEXT}){{3}}))|%(?P<byte>[0-7][0-9A-Fa-f])"
                      r"""|\\{1,8}(?:(?:u00|x)(?P<code>[0-9A-Fa-f]{2})|(?P<char>[nrt"'/]))""")
# A run without space nor quote that holds a URL escape is a piece of URL or of form: there, a raw ``&`` ends a
# parameter and a raw ``+`` is a space (a real one is written ``%2B``).
_PIECE = re.compile(r"""[^\s"'`<>]++""")
_URL_ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
_PLUS_AFTER_OPERATOR = re.compile(r"(?:(?<=[:=])|(?<=%3[AaDd]))\++")
_CONTROLS = {"n": "\n", "r": "\r", "t": "\t"}
MAX_DECODES = 3      # levels of URL encoding (``%25253D``), JSON inside URL encoding...: each pass scans a shorter text


def catalog_digest(rules: Iterable[Rule] = RULES_V2, catalog: str = CATALOG_ID) -> str:
    """The sha256 of the canonical definition of a catalog: its id, the placeholders and, for each rule in order,
    its id, pattern, flags, acceptance function and mask mode; after v1, the scans, their patterns and the views."""
    spec = {"catalog": catalog, "placeholders": list(_PLACEHOLDERS),
            "rules": [{"id": r.id, "pattern": r.regex.pattern, "flags": r.flags, "accept": r.accept.__name__,
                       "mask": r.mask, **({"scan": r.scan.__name__} if r.scan is not None else {})} for r in rules]}
    if catalog != CATALOG_V1_ID:
        spec["scan_patterns"] = [p.pattern for p in (_HEAD, _QUOTED, _FRENCH_QUOTED, _EMPHASIS, _OPENING, _RUN,
                                                     _BEARER_HEAD, _BEARER_TOKEN,
                                                     _BEARER_TOKEN_OF_FORM, _PEM_HEAD, _LETTER, _DIGIT_OR_SYMBOL, _AMPERSAND,
                                                     _PATHLIKE, _MASK_TOKEN, _PEM_BODY, _PEM_END)]
        spec["views"] = [_NULS.pattern, _ESCAPES.pattern, _PIECE.pattern, _URL_ESCAPE.pattern,
                         _PLUS_AFTER_OPERATOR.pattern, MAX_DECODES]
    text = json.dumps(spec, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# ---------------------------------------------------------------------------------------------- findings/refusal
@dataclass(frozen=True)
class Finding:
    """Where and what, never the value: ``field`` (declared names, list indices, ``<key>``; ``files.<i>`` and
    ``files.<i>.name`` for documents), ``pattern`` (rule id); for a document, ``file`` (its relative name, only when
    that name is itself clean) and ``line`` (1-based)."""
    field: str
    pattern: str
    file: str | None = None
    line: int | None = None

    def wire(self) -> dict:
        out = {"field": self.field, "pattern": self.pattern}
        if self.file is not None:
            out["file"] = self.file
        if self.line is not None:
            out["line"] = self.line
        return out


_MESSAGES = {
    "secret_detected": ("secret_detected: credential-like content refused before any write; this call stored "
                        "nothing and created no receipt. Replace each listed value with a placeholder such as "
                        "<TOKEN> and send a corrected call."),
    "secret_scan_failed": ("secret_scan_failed: the secret scan could not complete; the call was refused before "
                           "any write, it stored nothing and created no receipt."),
}


class SecretRefused(Exception):
    """A guarded call refused before any write. ``str()`` is a FIXED text; nothing here quotes the caller."""

    def __init__(self, code: str, operation: str, findings: Iterable[Finding] = (), truncated: bool = False,
                 catalog: str = CATALOG_ID):
        if code not in _MESSAGES:
            raise ValueError("unknown secret_guard code")
        super().__init__(code)
        self.code, self.operation, self.catalog = code, operation, catalog
        self.findings, self.truncated = tuple(findings), bool(truncated)

    def __str__(self) -> str:
        return _MESSAGES[self.code]

    def response(self) -> dict:
        """The tool result, in the error format of the server (``ok``, ``code``, ``outcome``, ``error``)."""
        return {"ok": False, "code": self.code, "outcome": "not_started", "retryable": False,
                "catalog": self.catalog, "findings": [f.wire() for f in self.findings],
                "findings_truncated": self.truncated, "error": _MESSAGES[self.code]}

    def log_fields(self) -> str:
        """For a log line: field paths and rule ids only, never a file name, a line, a value or a free key."""
        text = ", ".join(f"{f.field}:{f.pattern}" for f in self.findings) or "no finding"
        return f"{self.code} [{text}]" + (" (+truncated)" if self.truncated else "")


class ScanLimit(ValueError):
    """The input nests containers deeper than ``max_depth``."""


def _unescape(match: re.Match) -> str:
    if match["char"] is not None:
        return _CONTROLS.get(match["char"], match["char"])
    if match["utf8"] is not None:
        octets = bytes.fromhex("".join(part[-2:] for part in match["utf8"].split("%")[1:]))
        return octets.decode("utf-8", errors="replace")[0]
    code = int(match["byte"] or match["code"], 16)
    return chr(code) if code else ""


def _form_reading(text: str, glued: bool) -> str:
    """``text`` with the raw ``+`` and ``&`` of its URL-encoded pieces read as a form does, character for character
    (the positions do not move). ``&`` becomes a line end. ``+`` is a space: ``q=invalid+token%3A+expired`` says
    ``token: expired``. But a careless encoder leaves the ``+`` of a value: ``glued``, ``token%3Da1+<rest>`` is read as
    one value, with ``/``, which is no symbol of a password, so that ordinary words are not a secret for their ``+``."""
    def read(match):
        piece = match[0]
        if _URL_ESCAPE.search(piece) is None:
            return piece
        piece = piece.replace("&", "\n")
        if glued:
            return _PLUS_AFTER_OPERATOR.sub(lambda plus: "\n" * len(plus[0]), piece).replace("+", "/")
        return piece.replace("+", " ")
    return _PIECE.sub(read, text) if "%" in text and ("+" in text or "&" in text) else text


def _views(text: str) -> Iterator[tuple[str, tuple]]:
    """The texts scanned for ``text``, each with the steps back to it (:func:`_to_source`): itself; its NUL-free view
    when it holds NUL characters; that view with its URL and JSON escapes decoded when it holds some (4.5.0), again at
    most :data:`MAX_DECODES` times, in the one or two readings of :func:`_form_reading`.

    A UTF-16 or UTF-32 file read as UTF-8 with errors ignored (``memory_ingest``: PowerShell 5.1 ``>``/``Out-File``,
    Notepad "Unicode") interleaves every ASCII character with NULs (``G\\0I\\0T\\0…``): no rule sees the token, yet it
    is stored and found again by any reader that drops the NULs. Likewise an escape hides the start of a label or of a
    token, or an operator: ``next=%2Fcb%3Ftoken%3D<value>``, the JSON texts ``\\u0026token\\u003d<value>`` and
    ``\\npassword: <value>``. A view only ADDS findings; the stored text is never changed."""
    yield text, ()
    steps = ()
    if "\x00" in text:
        steps, text = ((text, _NULS),), _NULS.sub("", text)
        yield text, steps
    # The two readings differ only when a ``+`` is met: raw, or decoded by the pass before (a form inside a URL).
    for glued in (True, False):
        reading, back, plus = text, steps, False
        for _ in range(MAX_DECODES):
            if _ESCAPES.search(reading) is None:
                break
            plus = plus or "+" in reading
            reading = _form_reading(reading, glued)
            back, reading = ((reading, _ESCAPES), *back), _ESCAPES.sub(_unescape, reading)
            yield reading, back
        if not plus:
            return


def _to_source(steps: tuple, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The ``(start, end)`` spans of a view (not empty) as spans of the source text: one walk per step."""
    for parent, pattern in steps:
        wanted = sorted({index for start, end in spans for index in (start, end - 1)})
        origin: dict[int, tuple[int, int]] = {}
        place = size = at = 0                          # index in ``wanted``, length of the view, place in the parent
        for token in pattern.finditer(parent):
            kept = token.start() - at
            while place < len(wanted) and wanted[place] < size + kept:
                found = at + wanted[place] - size
                origin[wanted[place]], place = (found, found + 1), place + 1
            size, at = size + kept, token.end()
            if pattern is not _NULS and _unescape(token):
                if place < len(wanted) and wanted[place] == size:
                    origin[wanted[place]], place = token.span(), place + 1
                size += 1
            if place == len(wanted):
                break
        for index in wanted[place:]:
            origin[index] = (at + index - size, at + index - size + 1)
        spans = [(origin[start][0], origin[end - 1][1]) for start, end in spans]
    return spans


def _mask_span(rule: Rule, match: re.Match, text: str) -> tuple[int, int]:
    if rule.mask == "match":
        return match.span()
    if rule.mask == "value":
        return match.span("qv") if "qv" in match.re.groupindex and match.group("qv") is not None else match.span("v")
    return _pem_span(match, text)


# ------------------------------------------------------------------------------------------------------- guard
class Guard:
    """A catalog of rules and the walk of validated tool arguments. :data:`DEFAULT` is ``secret-guard-v2``."""

    def __init__(self, rules: Iterable[Rule] = RULES_V2, *, catalog: str = CATALOG_ID, max_depth: int = MAX_DEPTH,
                 max_findings: int = MAX_FINDINGS):
        self.rules = tuple(rules)
        ids = [rule.id for rule in self.rules]
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("a catalog has rules with distinct ids")
        self.catalog, self.max_depth, self.max_findings = catalog, max_depth, max_findings

    def extended(self, rules: Iterable[Rule], *, catalog: str) -> "Guard":
        """A STRICTER guard, this one's rules plus ``rules``, under another catalog id (never fewer rules: the
        catalog is a floor, D10)."""
        if catalog == self.catalog:
            raise ValueError("an extended catalog has its own id")
        return Guard(self.rules + tuple(rules), catalog=catalog, max_depth=self.max_depth,
                     max_findings=self.max_findings)

    # -- text
    def scan_text(self, text: str) -> list[tuple[str, int]]:
        """``(rule id, start of its first finding)`` for each rule that fires on ``text`` (as it is: one view), in
        catalog order."""
        hits = []
        for rule in self.rules:
            first = rule.first(text)
            if first is not None:
                hits.append((rule.id, first))
        return hits

    def matches(self, text: str) -> bool:
        """True if the guard refuses ``text``: a finding in any of its views."""
        return any(next(rule.spans(view), None) is not None for view, _steps in _views(text) for rule in self.rules)

    def mask(self, text: str) -> str:
        """``text`` with every accepted value replaced by ``[secret:<rule id>]`` (labels kept; the whole token for
        token rules; a private key up to its END marker, or to the end of its body), in every view the guard scans
        (4.5.0: a value interleaved with NULs or escaped is masked from its first to its last character). Overlaps are
        merged (the earliest span names the rule, then the catalog order); idempotent; stored data are never
        rewritten. ``mask(text) == text`` exactly when :meth:`matches` is False. A mark may end what hid a neighbour
        (two keys glued together): the result is masked again until nothing changes (a second pass confirms). A text
        made so that :data:`MASK_PASSES` are not enough is masked WHOLE: one mark, never a value left in clear."""
        for _ in range(MASK_PASSES):
            masked = self._mask_once(text)
            if masked == text:
                return text
            text = masked
        left = next((rule.id for view, _steps in _views(text) for rule in self.rules
                     if next(rule.spans(view), None) is not None), None)
        return text if left is None else f"[secret:{left}]"

    def _mask_once(self, text: str) -> str:
        spans = []
        for view, steps in _views(text):
            for order, rule in enumerate(self.rules):
                found = [(start, end) for _label, start, end in rule.spans(view)]
                spans.extend((start, end, order) for start, end in (_to_source(steps, found) if found else ()))
        if not spans:
            return text
        spans.sort(key=lambda span: (span[0], span[2]))
        merged: list[list[int]] = []
        for start, end, order in spans:
            if merged and start < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end, order])
        out, position = [], 0
        for start, end, order in merged:
            out.append(text[position:start])
            out.append(f"[secret:{self.rules[order].id}]")
            position = end
        out.append(text[position:])
        return "".join(out)

    # -- structures
    def _strings(self, value) -> Iterator[tuple[str, str]]:
        """``(field path, string)`` for every string below ``value`` (a validated pydantic instance, a dict, a list
        or a string), in declaration order: declared names only (``type(v).model_fields``), list indices, and
        ``<key>`` for a free dictionary key (the key itself is scanned, never named). Numbers, booleans and None are
        not scanned. Iterative; a container deeper than ``max_depth`` raises :class:`ScanLimit`."""
        stack = [((), value, 0)]
        while stack:
            path, node, depth = stack.pop()
            if isinstance(node, str):
                yield ".".join(path), node
                continue
            fields = getattr(type(node), "model_fields", None)
            if isinstance(fields, dict):
                children = [(path + (name,), getattr(node, name, None)) for name in fields]
            elif isinstance(node, dict):
                children = []
                for key, item in node.items():
                    children.append((path + ("<key>",), key))
                    children.append((path + ("<key>",), item))
            elif isinstance(node, (list, tuple)):
                children = [(path + (str(index),), item) for index, item in enumerate(node)]
            else:
                continue
            if depth >= self.max_depth:
                raise ScanLimit("container depth limit")
            for child_path, child in reversed(children):
                stack.append((child_path, child, depth + 1))

    def findings(self, model, documents: Iterable[tuple] = ()) -> tuple[list[Finding], bool]:
        """The findings of ``model`` then of ``documents``, deduplicated by (field, pattern), in walk order then
        catalog order. At most ``max_findings``: beyond, ``truncated`` is True and the scan stops.

        A document is a ``(relative name, content)`` pair: its name gives ``files.<i>.name``, its content
        ``files.<i>`` with ``file`` (the name, only when it is itself clean) and ``line``. The content is a text (the
        line is 1 + the newlines before the match), or, for a file whose stored texts are read in parts (the records
        of a v3 log), an iterable of ``(line, text)`` parts: each part is scanned on its own and its findings are
        reported at ``line``, the 1-based line of the file it comes from."""
        found: list[Finding] = []
        seen: set[tuple[str, str]] = set()

        def add(finding: Finding) -> bool:
            key = (finding.field, finding.pattern)
            if key in seen:
                return True
            if len(found) >= self.max_findings:
                return False
            seen.add(key)
            found.append(finding)
            return True

        for path, text in self._strings(model):
            for view, _steps in _views(text):
                for rule_id, _start in self.scan_text(view):
                    if not add(Finding(path, rule_id)):
                        return found, True
        for index, (name, content) in enumerate(documents):
            field = f"files.{index}"
            name_hits = [hit for view, _steps in _views(name) for hit in self.scan_text(view)]
            for rule_id, _start in name_hits:
                if not add(Finding(field + ".name", rule_id)):
                    return found, True
            file = None if name_hits else name
            parts = ((None, content),) if isinstance(content, str) else content
            try:
                for line, text in parts:
                    for view, steps in _views(text):
                        for rule_id, start in self.scan_text(view):
                            at = line if line is not None else (
                                text.count("\n", 0, _to_source(steps, [(start, start + 1)])[0][0]) + 1)
                            if not add(Finding(field, rule_id, file, at)):
                                return found, True
            finally:
                close = getattr(parts, "close", None)
                if callable(close):
                    close()
        return found, False

    def check(self, operation: str, model, *, documents: Iterable[tuple] = ()) -> None:
        """Raise :class:`SecretRefused` (``secret_detected``) if ``model`` or ``documents`` hold credential-like
        content. Fail-closed: a scan that cannot complete raises ``secret_scan_failed`` (the log keeps the exception
        types and frames only, never a message). ``documents``, if it has ``close()``, is closed in every case."""
        try:
            try:
                found, truncated = self.findings(model, documents)
            finally:
                close = getattr(documents, "close", None)
                if callable(close):
                    close()
        except ScanLimit:
            logger.warning("secret_guard: %s refused, container depth above %d", operation, self.max_depth)
            raise SecretRefused("secret_scan_failed", operation, catalog=self.catalog) from None
        except Exception as exc:  # noqa: BLE001 - fail-closed: any scan failure refuses the write
            from .logsafe import exception_summary
            logger.error("secret_guard: scan of %s failed: %s", operation, exception_summary(exc))
            raise SecretRefused("secret_scan_failed", operation, catalog=self.catalog) from None
        if found:
            raise SecretRefused("secret_detected", operation, found, truncated, catalog=self.catalog)


DEFAULT = Guard()


def check(operation: str, model, *, documents: Iterable[tuple] = ()) -> None:
    """:meth:`Guard.check` of :data:`DEFAULT`."""
    DEFAULT.check(operation, model, documents=documents)


def mask(text: str) -> str:
    """:meth:`Guard.mask` of :data:`DEFAULT` (for display and export, chantiers 1 and 5)."""
    return DEFAULT.mask(text)
