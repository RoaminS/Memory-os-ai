"""4.4.0 (chantier 3, D10): ``secret_guard``, the deterministic refusal of credential-like content at write time.

ONE catalog of rules (``secret-guard-v1``), applied by ONE call in ``server._dispatch`` to the validated arguments of
every guarded write tool, after the cheap refusals of a cold server and before the engine, every handler (the fact
preview included), the relay's preflight and ``execute_request`` (arbitrage S2): a refusal stores nothing, not even a
pending receipt. A refusal names only WHERE (the declared field path, e.g. ``messages.0.content``; a free dictionary
key is ``<key>``, never the key itself) and WHAT (the stable id of the rule, e.g. ``github_token``); never the value,
never an excerpt, neither in the response nor in a log (arbitrage S3). No switch: nothing here reads the environment
or a configuration (D10). Standard library only, no network; every pattern starts on a literal or on a zero-width
check of one or two characters (a negative lookbehind, a camelCase boundary), its variable parts are possessive or
bounded, and no lookahead can fail after a possessive run (such a check is made by the acceptance function): the scan
is linear in the text. A text that holds NUL characters is also scanned without them (a UTF-16 file read as UTF-8).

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
private key whose lines end with a lone CR or a doubly escaped ``\\\\n``, or quoted line by line (Markdown ``> ``);
a secret split over several fields or encoded (base64, URL encoding); a file in a legacy 8-bit encoding (its accented
letters are dropped by the UTF-8 read, ``clé API`` becomes ``cl API``); a PDF without extractable text; the tools
left outside (:data:`UNGUARDED_MUTATIONS`). Known false positives (a refusal; the fix is a placeholder): a code
identifier with a digit after a label (``"password": password1``, ``token = token_v2``, ``$env:X_PASSWORD =
$advPassword``), a labelled hex digest, a dotted name with a digit (``secret: vault2.internal``). Not in v1, noted
for 4.5.0: Slack ``xox*``, Stripe ``sk_live_``, a JWT without a label, HTTP Basic credentials.

Extension (4.5.0): :class:`Guard` takes its rules; :data:`DEFAULT` is a FLOOR, a stricter guard may only ADD rules
(:meth:`Guard.extended`, under a new catalog id), never remove one (D10). Rule ids are stable and never reused; any
change of a rule makes ``secret-guard-v2`` with a new sealed fixture (``CATALOG_SHA256`` is checked by a test).

Homonym: ``v4/tests/secret_guard_430.py`` is a pytest plugin that cleans the REPORTS of the native Windows tests; it
has nothing to do with this module, which guards what is WRITTEN to memory.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator

logger = logging.getLogger("memory_os_v4.secret_guard")

CATALOG_ID = "secret-guard-v1"
# sha256 of the canonical definition of the v1 rules (ids, patterns, flags, acceptance, mask mode) and placeholders:
# see catalog_digest(). Pinned by the sealed fixture v4/tests/fixtures/secret_guard/catalog_v1.json.
CATALOG_SHA256 = "0c9a69dd54de3d67c69ed7202c2484a609c2ecb2aca953dbcfc310076c32c854"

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
    holds the value), ``accept(match) -> bool``, ``mask`` in {'value', 'match', 'pem'} and the compile ``flags``."""
    id: str
    regex: re.Pattern
    accept: Callable[[re.Match], bool]
    mask: str
    flags: int = 0

    @classmethod
    def compile(cls, rule_id: str, pattern: str, accept: Callable[[re.Match], bool], mask: str, flags: int = 0):
        if not re.fullmatch(r"[a-z_]{1,40}", rule_id):
            raise ValueError("a rule id is 1-40 lowercase letters or underscores")
        if mask not in {"value", "match", "pem"}:
            raise ValueError("mask is value, match or pem")
        return cls(rule_id, re.compile(pattern, flags), accept, mask, flags)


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


def openai_ok(match: re.Match) -> bool:
    """A digit in the value, or the ``T3BlbkFJ`` marker: ``sk-learn-compatible-…`` is not a key."""
    value = _value(match)
    return _value_ok(value) and (not _DIGITS.isdisjoint(value) or "T3BlbkFJ" in value)


def bearer_ok(match: re.Match) -> bool:
    """A digit and a letter in the value: ``Bearer token-based-authentication`` is prose."""
    value = _value(match)
    return _value_ok(value) and not _DIGITS.isdisjoint(value) and any(c.isalpha() for c in value)


def generic_ok(match: re.Match) -> bool:
    """Arbitrage S7: at least 8 characters (the pattern), a letter, and a digit or one of ``!@#$%^&*+=~?``; never a
    placeholder; never a value that begins like a path; never an unquoted value followed by ``(`` or ``[`` (a call or
    an index: ``api_key = vault.get(...)``). That last check is made here, after the match, and not by a
    lookahead of the pattern: a lookahead that fails after a possessive run makes the scan quadratic
    (``password=password=...(``)."""
    value = _value(match)
    if not _value_ok(value) or _PATHLIKE.match(value):
        return False
    quoted = "qv" in match.re.groupindex and match.group("qv") is not None
    if not quoted and match.string[match.end("v"):match.end("v") + 1] in {"(", "["}:
        return False
    return any(c.isalpha() for c in value) and not (_DIGITS.isdisjoint(value) and _SYMBOLS.isdisjoint(value))


# Separators inside a PEM block: spaces, real CR/LF and the literal ``\n`` / ``\r`` of a JSON string.
_SEP = r"(?:[ \t]|\r?\n|\\[rn])*+"
_PEM_BEGIN = r"-----BEGIN[ A-Z0-9]{0,40}PRIVATE KEY(?: BLOCK)?-----"
# The body for the mask: key characters, and line ends each followed by the indentation of the next line (YAML
# ``tls.key: |``, Kubernetes, an indented Markdown block): an indented key is masked whole, up to its END marker.
_PEM_BODY = re.compile(r"(?:[A-Za-z0-9+/=]|(?:\r?\n|\\[rn])[ \t]*+)*+")
_PEM_END = re.compile(_SEP + r"-----END[ A-Z0-9]{0,40}PRIVATE KEY(?: BLOCK)?-----")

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

PATTERNS_V1 = (
    # A private key header WITH a body of at least 40 characters (a header alone is not a key), CRLF, literal \n of a
    # service-account JSON, Proc-Type/DEK-Info headers and the indentation of each line (YAML) included.
    ("pem_private_key",
     _PEM_BEGIN + _SEP + r"(?:[A-Za-z][A-Za-z0-9-]{0,40}:[^\r\n\\]{0,200}(?:\r?\n|\\n)" + _SEP
     + r"){0,4}(?P<v>(?:[A-Za-z0-9+/=]|(?:\r?\n|\\[rn])[ \t]*+){40})", not_placeholder, "pem"),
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
    ("bearer_token", r"(?<![A-Za-z0-9_])(?i:bearer)[ \t\u00a0\u202f]++(?P<v>[A-Za-z0-9._~+/-]{16,}+=*+)", bearer_ok,
     "value"),
    # A password is required: ``user@host``, ``ssh://git@host`` and the loopback MCP URL never match.
    ("url_credentials",
     r"""(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{1,31}+://[^\s:/?#@"'<>]{0,256}+:(?P<v>[^\s/?#@"'<>]{1,256}+)@"""
     r"""(?=[^\s/?#@"'<>])""", not_placeholder, "value"),
    ("credential_assignment",
     _LABEL_START
     + r"""(?i:password|passwd|passphrase|secret|token|(?:secret|api|access|private)[ _-]?key"""
     r"""|apikey|mot[ _-]de[ _-]passe|jeton(?:[ _-](?:d['\u2019])?acc(?:e\u0300?|\u00e8)s)?"""
     r"""|cl(?:e\u0301?|\u00e9)[ _-]api)(?:\\?["'])?""" + _LABEL_SPACE + _OPERATOR + _LABEL_SPACE
     + r"""(?:\\?(?P<q>["'`])(?P<qv>[^"'`\s\\]{8,}+)\\?(?P=q)|(?P<v>(?:""" + _VALUE_CHAR + r"|\.(?="
     + _VALUE_CHAR + r")){8,}+))", generic_ok, "value"),
)

RULES_V1 = tuple(Rule.compile(rule_id, pattern, accept, mask) for rule_id, pattern, accept, mask in PATTERNS_V1)


def catalog_digest(rules: Iterable[Rule] = RULES_V1, catalog: str = CATALOG_ID) -> str:
    """The sha256 of the canonical definition of a catalog: its id, the placeholders and, for each rule in order,
    its id, pattern, flags, acceptance function and mask mode."""
    spec = {"catalog": catalog, "placeholders": list(_PLACEHOLDERS),
            "rules": [{"id": r.id, "pattern": r.regex.pattern, "flags": r.flags, "accept": r.accept.__name__,
                       "mask": r.mask} for r in rules]}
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


def _views(text: str) -> tuple[str, ...]:
    """The texts scanned for ``text``: itself, plus its NUL-free view when it holds NUL characters. A UTF-16 or UTF-32
    file read as UTF-8 with errors ignored (``memory_ingest``: PowerShell 5.1 ``>``/``Out-File``, Notepad "Unicode")
    interleaves every ASCII character with NULs (``G\\0I\\0T\\0…``): no rule sees the token, yet it is stored and found
    again by any reader that drops the NULs. The view only ADDS findings; the stored text is never changed. A newline
    is never a NUL, so the line of a finding is counted on the view as on the text."""
    return (text, text.replace("\x00", "")) if "\x00" in text else (text,)


# ------------------------------------------------------------------------------------------------------- guard
class Guard:
    """A catalog of rules and the walk of validated tool arguments. :data:`DEFAULT` is the 4.4.0 floor."""

    def __init__(self, rules: Iterable[Rule] = RULES_V1, *, catalog: str = CATALOG_ID, max_depth: int = MAX_DEPTH,
                 max_findings: int = MAX_FINDINGS):
        self.rules = tuple(rules)
        ids = [rule.id for rule in self.rules]
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("a catalog has rules with distinct ids")
        self.catalog, self.max_depth, self.max_findings = catalog, max_depth, max_findings

    def extended(self, rules: Iterable[Rule], *, catalog: str) -> "Guard":
        """4.5.0 hook: a STRICTER guard, this one's rules plus ``rules``, under another catalog id (never fewer
        rules: the 4.4.0 catalog is a floor, D10)."""
        if catalog == self.catalog:
            raise ValueError("an extended catalog has its own id")
        return Guard(self.rules + tuple(rules), catalog=catalog, max_depth=self.max_depth,
                     max_findings=self.max_findings)

    # -- text
    def scan_text(self, text: str) -> list[tuple[str, int]]:
        """``(rule id, start of its first accepted match)`` for each rule that fires on ``text``, in catalog order."""
        hits = []
        for rule in self.rules:
            for match in rule.regex.finditer(text):
                if rule.accept(match):
                    hits.append((rule.id, match.start()))
                    break
        return hits

    def matches(self, text: str) -> bool:
        return any(rule.accept(match) for view in _views(text) for rule in self.rules
                   for match in rule.regex.finditer(view))

    def mask(self, text: str) -> str:
        """``text`` with every accepted value replaced by ``[secret:<rule id>]`` (labels kept; the whole token for
        token rules; a private key up to its END marker, or to the end of its body). Overlaps are merged (the
        earliest span names the rule, then the catalog order); idempotent; stored data are never rewritten."""
        spans = []
        for order, rule in enumerate(self.rules):
            for match in rule.regex.finditer(text):
                if rule.accept(match):
                    start, end = self._mask_span(rule, match, text)
                    spans.append((start, end, order))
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

    @staticmethod
    def _mask_span(rule: Rule, match: re.Match, text: str) -> tuple[int, int]:
        if rule.mask == "match":
            return match.span()
        if rule.mask == "value":
            return match.span("qv") if "qv" in match.re.groupindex and match.group("qv") is not None \
                else match.span("v")
        body_end = _PEM_BODY.match(text, match.end()).end()
        end = _PEM_END.match(text, body_end)
        return match.start(), end.end() if end else body_end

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
            for view in _views(text):
                for rule_id, _start in self.scan_text(view):
                    if not add(Finding(path, rule_id)):
                        return found, True
        for index, (name, content) in enumerate(documents):
            field = f"files.{index}"
            name_hits = [hit for view in _views(name) for hit in self.scan_text(view)]
            for rule_id, _start in name_hits:
                if not add(Finding(field + ".name", rule_id)):
                    return found, True
            file = None if name_hits else name
            parts = ((None, content),) if isinstance(content, str) else content
            try:
                for line, text in parts:
                    for view in _views(text):
                        for rule_id, start in self.scan_text(view):
                            at = view.count("\n", 0, start) + 1 if line is None else line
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
