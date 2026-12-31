"""4.5.0, Lot 1: ``secret-guard-v2``, the two bypasses of 4.4.1 and their variants, its floor, its cost, its fuzz.

Reproduced on the published 4.4.1: ``secret=/cb?token=<value>`` was accepted while ``token=<value>`` alone was refused
(the scan skipped the value of a rejected label), and ``mask`` let a value interleaved with NULs through. The sealed
controls of v1 stay (``catalog_v1.json``, never rewritten) and v2 gives them unchanged; ``catalog_v2.json`` adds its own.

The linear cost of the searches is proved by a COUNT of their steps (``regex_steps_450``), never by a clock; the count
does not cover the two sorts of the spans made by ``mask`` (O(k log k) for k findings), outside its scope. The fuzz is
bounded and reproducible (fixed seeds). Pure Python, no engine. Every credential-shaped value is built at run time.
"""
import hashlib
import itertools
import json
import random
import re
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, quote_plus

import pytest

from memory_os_v4 import models, secret_guard
from memory_os_v4.secret_guard import (CATALOG_ID, CATALOG_SHA256, CATALOG_V1_ID, CATALOG_V1_SHA256, DEFAULT, RULES_V1,
                                       RULES_V2, Guard, SecretRefused, catalog_digest, mask)
from regex_steps_450 import Counting, Steps

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "secret_guard"
VALUE = "Synth3tic" + "Value0nly"
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"
MARK = "[secret:credential_assignment]"
FLOOR = Guard(RULES_V1, catalog=CATALOG_V1_ID)


def fixture(version):
    return json.loads((FIXTURES / f"catalog_v{version}.json").read_text(encoding="utf-8"))


def text_of(case):
    return "".join(case["parts"]) if "parts" in case else case["text"]


def ids(text, guard=DEFAULT):
    return [finding.pattern for finding in guard.findings([text])[0]]


def nul(text):
    return "".join(char + "\x00" for char in text)


# ------------------------------------------------------------------------------------------- sealed catalogs
def test_both_fixtures_are_sealed_and_pin_the_definition_of_their_catalog():
    for version, name, digest in ((1, CATALOG_V1_ID, CATALOG_V1_SHA256), (2, CATALOG_ID, CATALOG_SHA256)):
        path = FIXTURES / f"catalog_v{version}.json"
        seal = path.with_suffix(".sha256").read_text(encoding="ascii").split()
        assert seal == [hashlib.sha256(path.read_bytes()).hexdigest(), path.name]
        data = fixture(version)
        assert (data["id"], data["catalog_sha256"]) == (name, digest) and data["synthetic_only"] is True
    assert CATALOG_ID == "secret-guard-v2" and catalog_digest() == CATALOG_SHA256
    assert catalog_digest(RULES_V1, CATALOG_V1_ID) == CATALOG_V1_SHA256
    assert CATALOG_V1_SHA256 == "0c9a69dd54de3d67c69ed7202c2484a609c2ecb2aca953dbcfc310076c32c854"     # published
    assert fixture(2)["extends"] == {"fixture": "catalog_v1.json", "catalog_sha256": CATALOG_V1_SHA256,
                                     "sha256": hashlib.sha256((FIXTURES / "catalog_v1.json").read_bytes()).hexdigest()}
    assert DEFAULT.rules == RULES_V2 and [r.id for r in RULES_V2] == [r.id for r in RULES_V1]


def test_every_sealed_case_of_v1_keeps_its_rule_ids_under_v2():
    """0 regression on the positives, the negatives, the placeholders and the blind spots of 4.4.x."""
    cases = fixture(1)["cases"]
    assert len(cases) == 172
    assert [(c["id"], ids(text_of(c))) for c in cases if ids(text_of(c)) != c["expect"]] == []
    assert [c["id"] for c in cases if mask(text_of(c)) != FLOOR.mask(text_of(c))] == []


def test_every_sealed_case_of_v2_gives_its_rule_ids_and_its_mask():
    cases = fixture(2)["cases"]
    wrong = [(c["id"], ids(text_of(c)), mask(text_of(c))) for c in cases
             if ids(text_of(c)) != c["expect"] or mask(text_of(c)) != c["mask"]]
    assert wrong == []
    kinds = [c["kind"] for c in cases]
    assert kinds.count("positive") >= 80 and kinds.count("negative") >= 60
    assert kinds.count("blind_spot") == 23 and kinds.count("known_false_positive") == 10       # pinned: a change is seen
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        if "parts" in case:            # committed as parts that never hold a whole secret; most were bypasses of v1
            assert not any(DEFAULT.matches(part) for part in case["parts"]), case["id"]
            assert case["v1"] == any(True for rule in RULES_V1 for _ in rule.spans(text_of(case))), case["id"]
        else:
            assert case["mask"] == case["text"]
    assert sum(1 for case in cases if case.get("v1") is False) >= 30


# ---------------------------------------------------------------------------------------- the floor of 4.4.x
GUARD_MARK = re.compile(r"\[secret:[a-z_]{1,40}\]")


def wholly_masked(match):
    """The one refusal of v1 that v2 lifts, written here from its definition and not through ``url_ok``: a URL whose
    user information holds a mark of the guard, each mark read as one character that is not a colon (a space, which
    the user information never holds), and that is wholly masked: no colon and exactly one mark, or, after the first
    colon, exactly one mark or a placeholder."""
    userinfo = match.string[match.string.index("://", match.start()) + 3:match.end("v")]
    if GUARD_MARK.search(userinfo) is None:
        return False
    atoms = GUARD_MARK.sub(" ", userinfo)
    if ":" not in atoms:
        return atoms == " "
    password = atoms.partition(":")[2]
    return password == " " or secret_guard.is_placeholder(password)


def lifted(rule, match):
    return rule.id == "url_credentials" and wholly_masked(match)


def v1_masked(text):
    """The characters 4.4.1 hid in ``text``, written from its definition (its patterns and acceptances, frozen by the
    digest) and not through ``Rule.spans``; with them, the characters hidden in the NUL-free view 4.4.1 refused on.
    Less only the one refusal lifted (:func:`wholly_masked`): every other text that holds a mark keeps the floor."""
    found = []
    for kept in ([i for i, _ in enumerate(text)], [i for i, char in enumerate(text) if char != "\x00"]):
        view = "".join(text[i] for i in kept)
        hidden = set()
        for rule in RULES_V1:
            for match in rule.regex.finditer(view):
                if rule.accept(match) and not lifted(rule, match):
                    hidden.update(kept[i] for i in range(*secret_guard._mask_span(rule, match, view)))
        found.append(hidden)
    return found[0] | found[1]


def v2_masked(text):
    hidden = set()
    for view, steps in secret_guard._views(text):
        for rule in RULES_V2:
            for _label, start, end in rule.spans(view):
                hidden.update(range(*secret_guard._to_source(steps, [(start, end)])[0]))
    return hidden


def test_the_floor_holds_by_construction():
    """Every rule of v2 IS the rule of v1 (the same pattern, the same acceptance) plus a scan that can only add. One
    acceptance differs, and only for a URL whose user information is wholly masked by the guard's own marks."""
    for old, new in zip(RULES_V1, RULES_V2, strict=True):
        assert (new.id, new.regex, new.mask, new.flags) == (old.id, old.regex, old.mask, old.flags) and old.scan is None
        assert new.accept is (secret_guard.url_ok if new.id == "url_credentials" else old.accept)
    # Whatever a scan answers, the findings of the pattern stay.
    for new in RULES_V2:
        for scan in (None, lambda text: iter(()), lambda text: iter([(0, 0, 1)])):
            blind = replace(new, scan=scan)
            for case in fixture(1)["cases"]:
                if new.id in case["expect"]:
                    assert blind.first(text_of(case)) is not None and list(blind.spans(text_of(case))), case["id"]


@pytest.mark.parametrize("text,hidden", [
    ("token=abcdefgh" + '1="placeholder"', "abcdefgh1"), ("password=Hunter" + '2024xyz="<PASSWORD>"', "Hunter2024xyz"),
    ("token: Hunter" + '2024xyz = "obligatoire"', "Hunter2024xyz"), ("password=Hunter" + '2024xyz="abcd12345"', "Hunter2024xyz"),
])
def test_a_secret_is_never_taken_for_a_type_annotation(text, hidden):
    """B3 of the second internal review: the value was read as the type of the string that follows."""
    assert ids(text) == ["credential_assignment"] and hidden not in mask(text)


@pytest.mark.parametrize("seed", range(3))
def test_fuzz_v2_hides_every_character_that_4_4_1_hid(seed):
    rng = random.Random(45300 + seed)
    floor = 0
    for _ in range(5000):
        text = "".join(rng.choice(ATOMS) for _ in range(rng.randint(2, 12)))
        hidden = v1_masked(text)                        # texts with a mark included: only a wholly masked URL is lifted
        assert hidden <= v2_masked(text), repr(text)
        floor += bool(hidden)
    assert floor > 400


# ------------------------------------------------------------------------------------------- the two bypasses
def test_the_two_bypasses_of_4_4_1_are_closed():
    nested = "secret=/cb?token=" + VALUE
    assert [list(rule.spans(nested)) for rule in RULES_V1 if rule.id == "credential_assignment"] == [[]]     # 4.4.1
    assert ids("token=" + VALUE) == ids(nested) == ["credential_assignment"]
    assert mask(nested) == "secret=/cb?token=" + MARK
    hidden = nul("token=" + VALUE)
    assert DEFAULT.matches(hidden) and mask(hidden) == nul("token=") + MARK + "\x00"
    with pytest.raises(SecretRefused) as caught:
        DEFAULT.check("memory_chat_save", models.ChatSaveIn(messages=[{"role": "user", "content": nested}]))
    assert caught.value.response()["catalog"] == "secret-guard-v2"
    assert VALUE not in json.dumps(caught.value.response())


@pytest.mark.parametrize("depth", [1, 2, 3, 10, 200])
def test_a_value_is_seen_at_any_depth_of_rejected_labels(depth):
    labels = ["secret", "token", "api_key", "accessToken", "password"]
    text = "".join(f"{labels[i % 5]}=/p{i}?" for i in range(depth)) + "token=" + VALUE
    assert mask(text) == text[:-len(VALUE)] + MARK
    assert mask(text.replace("/p", "'/p").replace("?", "?'")).endswith(MARK)
    benign = text[:-len(VALUE)] + "<TOKEN>"
    assert mask(benign) == benign and ids(benign) == []


def test_mask_covers_a_whole_utf16_file_read_as_utf8():
    text = ("﻿deploy\nGITHUB_TOKEN=" + GH + "\nnext line\n").encode("utf-16-le").decode("utf-8", errors="ignore")
    masked = mask(text)
    assert GH not in masked.replace("\x00", "") and "next line" in masked.replace("\x00", "")
    assert "GITHUB_TOKEN=[secret:github_token]" in masked.replace("\x00", "")


def test_a_finding_behind_an_escape_is_reported_at_its_line_of_the_file():
    """``%0A`` and ``\\n`` make lines in the decoded view, not in the file."""
    text = "a%0Ab\nfirst\\nsecond\nnext=%0A%0Atoken%3D" + VALUE + "\n" + nul("x%0A") + "\n" + nul("key " + GH)
    found, _ = DEFAULT.findings(models.IngestIn(path="docs"), [("a.txt", text)])
    assert [f.wire() for f in found] == [
        {"field": "files.0", "pattern": "github_token", "file": "a.txt", "line": 5},
        {"field": "files.0", "pattern": "credential_assignment", "file": "a.txt", "line": 3}]


def test_the_marks_of_the_guard_are_never_findings_even_in_a_url():
    """``git clone https://<token>@host``: v1 masked the token, then refused its own mark as ``user:password``."""
    masked = mask("git clone https://" + GH + "@h.invalid/x.git")
    assert masked == "git clone https://[secret:github_token]@h.invalid/x.git" and not DEFAULT.matches(masked)
    assert FLOOR.matches(masked)
    for text in ("https://[secret:github_token]:" + VALUE + "@h.invalid", "https://u:ab[secret:github_token]@h.invalid",
                 "https://[secret:github_token]x:" + "pw@h.invalid"):
        assert ids(text) == ["url_credentials"], text


GHM, URLM = "[secret:github_token]", "[secret:url_credentials]"


@pytest.mark.parametrize("userinfo", [
    "user:x" + GHM + "xxx", "user:" + GHM + "xxxx", "user:xxxx" + GHM, "user:x" + GHM, "user:" + GHM + "x",
    "user:" + GHM + URLM, "user:" + GHM + GHM, "user:sk-..." + GHM, "user:" + GHM + "sk-...", "user:xx" + GHM + "xx",
    GHM + ":x" + GHM + "xxx", GHM + ":" + GHM + "xxxx", GHM + ":" + GHM + GHM, GHM + ":", GHM + GHM, GHM + "x",
    "x" + GHM, GHM + "xxxx", URLM + GHM])
def test_a_mark_next_to_anything_else_in_a_url_stays_refused_as_in_v1(userinfo):
    """Round 1 of Codex: the marks were removed before the password was read, so that ``x[secret:github_token]xxx``
    became the placeholder ``xxxx`` and v2 accepted what v1 refused. Only a wholly masked form is lifted."""
    text = "https://" + userinfo + "@h.invalid/x"
    assert FLOOR.matches(text) and ids(text) == ["url_credentials"], text
    masked = mask(text)
    assert masked != text and mask(masked) == masked and not DEFAULT.matches(masked), text
    assert v1_masked(text) <= v2_masked(text), text


@pytest.mark.parametrize("userinfo,v1", [
    (GHM, True), ("user:" + URLM, False), (GHM + ":" + URLM, True), (GHM + ":xxxx", True), (GHM + ":sk-...", True),
    ("user:xxxx", False), ("user:" + GHM, False), (GHM + "user:" + URLM, True)])
def test_a_wholly_masked_url_is_accepted(userinfo, v1):
    text = "https://" + userinfo + "@h.invalid/x"
    assert FLOOR.matches(text) is v1 and ids(text) == [] and mask(text) == text, text


URL_PIECES = [GHM, URLM, ":", "x", "xxx", "xxxx", "sk-...", "user", "Hunter" + "2024!", "ab"]


def test_the_lifted_refusal_is_exactly_the_wholly_masked_urls():
    """Every user information of one to four pieces (11 110 URLs), marks, placeholders, colons and values mixed:
    v2 hides all that v1 hid but in a wholly masked URL, and accepts a text v1 refused only for such a URL."""
    rule = next(rule for rule in RULES_V1 if rule.id == "url_credentials")
    count = {"refused": 0, "lifted": 0}
    for size in range(1, 5):
        for pieces in itertools.product(URL_PIECES, repeat=size):
            text = "https://" + "".join(pieces) + "@h.invalid/x"
            assert v1_masked(text) <= v2_masked(text), text
            old, new = FLOOR.matches(text), DEFAULT.matches(text)
            if old and not new:
                count["lifted"] += 1
                assert any(rule.accept(match) and wholly_masked(match) for match in rule.regex.finditer(text)), text
            count["refused"] += new
            masked = mask(text)
            assert (masked == text) is (not new) and mask(masked) == masked and not DEFAULT.matches(masked), text
    assert count["refused"] > 5000 and count["lifted"] > 30, count


def test_mask_fails_closed_on_a_text_made_to_need_more_passes_than_it_makes():
    """Internal review: each pass freed one link of the chain, and whole keys stayed in clear after the last one."""
    key = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL"
    link = key + "%00bearer abcdefghij123456789%3d"
    for count in (1, 2, 5, 12, 30):
        masked = mask(link * count)
        assert key not in masked and not DEFAULT.matches(masked) and mask(masked) == masked, count
    assert mask(link * 30) == "[secret:aws_access_key_id]"                # the whole text, one mark
    assert mask("a " + link + " b").startswith("a [secret:")              # an ordinary text keeps its words


# ------------------------------------------------------------------------------------------------ the views
def test_a_form_is_read_with_and_without_its_pluses():
    read = secret_guard._form_reading
    for text in ("a+b token=x+y&z", "a%20b"):                              # no URL escape near the plus: not a form
        assert read(text, True) == read(text, False) == text
    assert read("q=a+b%3A++c&d 1+1", False) == "q=a b%3A  c\nd 1+1"
    assert read("q=a+b%3A++c&d 1+1", True) == "q=a/b%3A\n\nc\nd 1+1"
    for value in ("Ab1+cd2efgh", "Synth3tic+Value", "a1+b2+c3+d4"):       # a careless encoder keeps the raw ``+``
        assert mask("next=%2Fcb%3Ftoken%3D" + value) == "next=%2Fcb%3Ftoken%3D" + MARK, value


def test_the_spans_of_a_view_lead_back_to_the_source():
    rng = random.Random(4501)
    atoms = ["a", "bc", "\x00", "\x00\x00", "%41", "%2541", "%25", "%", "%zz", "%00", "\\u0041", "\\\\u0042", "\\u0000",
             "\\n", "\\\\\"", "\\", "é", "\n"]
    for _ in range(3000):
        text = "".join(rng.choice(atoms) for _ in range(rng.randint(1, 12)))
        for view, steps in secret_guard._views(text):
            # Reference: the source span of every character of the view, carried through the same steps one by one.
            origin = [(i, i + 1) for i in range(len(text))]
            for parent, pattern in reversed(steps):
                kept, at = [], 0
                for token in pattern.finditer(parent):
                    kept += origin[at:token.start()]
                    if pattern is not secret_guard._NULS and secret_guard._unescape(token):
                        kept.append((origin[token.start()][0], origin[token.end() - 1][1]))
                    at = token.end()
                origin = kept + origin[at:]
            assert len(origin) == len(view), text
            if view:
                start = rng.randrange(len(view))
                end = rng.randint(start + 1, len(view))
                assert secret_guard._to_source(steps, [(start, end), (0, 1)]) == [
                    (origin[start][0], origin[end - 1][1]), origin[0]], text


def test_the_number_of_views_is_bounded():
    text = "a+token%3D" + VALUE
    for _ in range(20):
        text = json.dumps(text).replace("%", "%25")
    assert len(list(secret_guard._views(nul(text)))) <= 2 + 2 * secret_guard.MAX_DECODES == 8


# --------------------------------------------------------------------------------------------------- fuzz
ATOMS = ["secret", "token", "password", "api_key", "apiKey", "accessToken", "secret key", "mot de passe", "Token", "key",
         "=", "=", "=", ":", ":=", "=>", "==", "::", " ", "  ", "\t", '"', "'", "`", '\\"', "\\", "/", "./", "~/", "?", "&",
         "&", "(", "[", "]", ".", "...", "xxxx", "XXXX", "<TOKEN>", "[secret:github_token]", "abc", "Abcd" + "1234",
         "Hunter" + "2024!", "12345678", "a", "1", "-", "_", "!", "{", "}", ",", ";", "\n", "\r\n", "%3D", "%26", "%25", "%",
         "\x00", "é", "\\u003d", "\\n", "C:", "https://", "user", "@host", "bearer ", "sk-", "gh" + "p_" + "a1" * 18,
         '="placeholder"', ' = "obligatoire"', '="<PASSWORD>"', 'nom="', "str", "bearer+", "Bearer ", "b\"", "**", "||=", "%2B",
         "AK" + "IA" + "A1" * 8, "-----BEGIN PRIV" + "ATE KEY-----", "x" * 40, "Ab1/" * 12]


@pytest.mark.parametrize("seed", range(4))
def test_fuzz_mask_changes_exactly_the_refused_texts_and_v2_is_never_below_v1(seed):
    rng = random.Random(4500 + seed)
    accepted = refused = stricter = 0
    for _ in range(6000):
        text = "".join(rng.choice(ATOMS) for _ in range(rng.randint(2, 14)))
        masked = mask(text)
        assert (masked == text) is (not DEFAULT.matches(text)), repr(text)       # accepted: mask is the identity
        assert mask(masked) == masked and not DEFAULT.matches(masked), repr(text)
        for old, new in zip(RULES_V1, RULES_V2):              # the one refusal lifted: a wholly masked URL
            floor = {(match.start(), *secret_guard._mask_span(old, match, text)) for match in old.regex.finditer(text)
                     if old.accept(match) and not lifted(old, match)}
            assert floor <= set(new.spans(text)), (old.id, text)
        refused, accepted = refused + (masked != text), accepted + (masked == text)
        stricter += masked != text and not any(True for rule in RULES_V1 for _ in rule.spans(text))
    assert accepted > 1000 and refused > 500 and stricter > 10


# How a secret travels: each wrapper is a text a client could save. None ends a value by ``(`` or ``[`` (a call).
def _url(text):
    return "https://h.invalid/?next=" + quote(text, safe="")


WRAPPERS = {
    "rejected-label": lambda x: "secret=/cb?" + x, "rejected-two-labels": lambda x: "token=/a?api_key=/b;" + x,
    "rejected-quoted": lambda x: "secret=\"/cb?\" " + x, "query": lambda x: "https://h.invalid/cb?a=1&" + x + "&b=2",
    "placeholder-first": lambda x: "token=<TOKEN>&" + x, "x-first": lambda x: "password=xxxxxxxx " + x,
    "quoted-placeholder-first": lambda x: 'password="<PASSWORD>" ' + x, "elided-first": lambda x: 'key="sk-..."; ' + x,
    "same-label-first": lambda x: "token=token: " + x, "lines": lambda x: "first line\r\n" + x + "\nlast line",
    "semicolon": lambda x: "a=1;" + x + ";b=2", "braces": lambda x: "{" + x + "}", "after-a-call": lambda x: "f(a1), " + x,
    "json": lambda x: json.dumps({"a": x}), "json-line": lambda x: json.dumps({"log": "start\n" + x + "\nend"}),
    "form": lambda x: "h=1&q=" + quote_plus(x, safe="") + "&p=2", "json-ampersand": lambda x: '"a=1\\u0026' + json.dumps(x)[1:], "url": _url, "nul": nul,
}


def secrets():
    for case in fixture(1)["cases"] + fixture(2)["cases"]:
        if case["expect"] and "parts" in case:
            yield case["id"], text_of(case)


def carries(name, text):
    """JSON writes a non-ASCII character ``\\uXXXX``, decoded below U+0100. A NUL written ``\\u0000`` right after another escape of the
    same text is the other limit: NULs are expected raw (a UTF-16 file), not inside JSON."""
    return not name.startswith("json") or all(0 < ord(c) < 256 for c in text)


def test_every_secret_of_the_catalog_is_refused_in_every_wrapper():
    missed = [(case, name) for case, text in secrets() for name, wrap in WRAPPERS.items()
              if carries(name, text) and not DEFAULT.matches(wrap(text))]
    assert missed == []


def test_fuzz_every_secret_of_the_catalog_is_refused_in_generated_wrappers():
    """Two to four wrappers, one inside the other, at most :data:`secret_guard.MAX_DECODES` of them encoding."""
    rng = random.Random(45000)
    known = list(secrets())
    encoding = {"json", "json-line", "json-ampersand", "url", "form"}
    tried = 0
    while tried < 6000:
        names = [rng.choice(sorted(WRAPPERS)) for _ in range(rng.randint(2, 4))]
        if sum(name in encoding for name in names) > secret_guard.MAX_DECODES - 1:
            continue
        case, text = rng.choice(known)
        if "%" in text and sum(name in encoding for name in names) > 1:
            continue                                   # already encoded: one more level at most
        wrapped = text
        for name in names:
            if not carries(name, wrapped):
                break
            wrapped = WRAPPERS[name](wrapped)
        tried += 1
        assert DEFAULT.matches(wrapped), (case, names, wrapped)
        masked = mask(wrapped)
        assert masked != wrapped and mask(masked) == masked, (case, names)


# ------------------------------------------------------------------------------------------------ false positives
def test_the_documents_and_the_code_of_the_repository_gain_no_finding():
    """Real text next to the new rules: every line of the product's documents and sources that v1 accepted is accepted."""
    root = Path(__file__).resolve().parents[2]
    if not (root / "v4" / "src").is_dir():
        pytest.skip("needs the source tree")
    files = [path for folder, pattern in (("v4/src", "*.py"), ("v4/src", "*.html"), ("v4/docs", "*.md"), ("docs", "*.md"),
                                          ("scripts", "*"), ("integrations", "*")) for path in (root / folder).rglob(pattern)
             if path.is_file() and path.suffix in {".py", ".html", ".md", ".sh", ".ps1", ".json", ".toml", ".js"}]
    assert len(files) > 80
    gained = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").split("\n"), 1):
            if DEFAULT.matches(line) and not any(True for rule in RULES_V1 for _ in rule.spans(line)):
                gained.append((path.relative_to(root).as_posix(), number))
    assert gained == []


# ------------------------------------------------------------------------------------------ linear cost, by count
PEM = "-----BEGIN PRIV" + "ATE KEY-----"
UNITS = {
    "labels": "password=", "paths": "token=/", "ampersands": "token=/a&", "colons": "token=password: ", "quotes": 'token="/',
    "camel": "aToken=", "walrus": "password:=", "x": "token=xxxx", "letters": "a", "percent": "%25", "escaped-labels": "%3Dtoken",
    "backslashes": "\\", "escaped-lines": "\\n", "form": "token%3A+a&", "pluses": "%3D+a+", "bytes": "%C3%A9+", "emphasis": "token:** ",
    "annotations": "token: str = ", "french": "token:\u201c", "openings": 'token=b"', "nuls": "\x00a", "urls": "https://a:", "sk": "sk-", "gh": "gh" + "p_a",
    "pem": PEM, "pem-x": PEM + "x" * 40, "pem-headers": PEM + "\nA:", "bearer": "Bearer ", "bearer-form": "bearer+", "akia": "AKIA",
}


@pytest.fixture
def counted(monkeypatch):
    """The whole guard (its rules, its scan, its views, its mask) with every pattern replaced by its counting twin."""
    steps = Steps()
    for name, pattern in list(vars(secret_guard).items()):
        if isinstance(pattern, re.Pattern):
            monkeypatch.setattr(secret_guard, name, Counting(pattern, steps))
    guard = Guard([replace(rule, regex=Counting(rule.regex, steps)) for rule in RULES_V2])

    # One pass over every view: what a refusal costs at most. ``mask`` makes two of them, never more than MASK_PASSES
    # (the number depends on the end of the text, not on its size).
    def per_character(unit, size, call=guard._mask_once):
        text = (unit * (size // len(unit) + 1))[:size - 1] + "("          # a call at the end rejects the last value
        steps.count = 0
        call(text)
        return steps.count / len(text)
    return per_character


@pytest.mark.parametrize("name", sorted(UNITS))
def test_the_steps_per_character_do_not_grow_with_the_text(counted, name):
    small, large = (counted(UNITS[name], size) for size in (1 << 12, 1 << 15))
    assert large <= small * 1.02 + 0.1 and large < 150, (small, large)          # quadratic: 8 times more


@pytest.mark.parametrize("name", ["labels", "paths", "bearer-form"])
def test_the_steps_per_character_are_the_same_for_one_megabyte(counted, name):
    small, large = (counted(UNITS[name], size) for size in (1 << 12, 1 << 20))
    assert large <= small * 1.02 + 0.1, (small, large)


# Every way to begin a finding, by rule: what a hostile text repeats to make a scan start again and again.
HEADS = {
    "pem_private_key": [PEM, "-----BEGIN ", PEM + "x" * 40], "anthropic_api_key": ["sk-ant-"],
    "openai_api_key": ["sk-", "sk-proj-"], "github_token": ["gh" + "p_", "gh" + "s_"], "github_pat": ["github_pat_"],
    "pypi_token": ["pypi-", "pypi-AgE"], "aws_access_key_id": ["AKIA", "ASIA"],
    "aws_secret_access_key": ["aws_secret_access_key=", "SecretAccessKey: "], "google_api_key": ["AIza"],
    "bearer_token": ["bearer ", "bearer+", "Bearer", "bearer%20"], "url_credentials": ["https://", "https://a:", "a://b:c@"],
    "credential_assignment": ["token=", "token:", "token:=", "token=>", "token ", "token+=", "token<-", "token||=", "**token**:",
                              "token:** ", "`token`:", 'token="', 'token=b"', 'token="""', "token:\u201c", "token%3D", "token\\u003d"],
}
TAILS = ["", "+", "%", "%2B", "%3D", "%25", "\\", "\\n", '"', "=", "/", "&", "a1", " ", "(", "\x00"]


def test_every_rule_has_heads_that_begin_one_of_its_findings():
    assert list(HEADS) == [rule.id for rule in RULES_V2]


@pytest.mark.parametrize("rule_id", sorted(HEADS))
def test_no_repeated_head_of_any_rule_makes_the_guard_quadratic(counted, rule_id):
    """B4 of the second internal review: ``bearer+`` repeated was read again from every head. Every head of every rule
    with every tail, as it is and URL-encoded, through the whole guard (rules, views, mask): generated, not chosen."""
    grown = []
    for head in HEADS[rule_id]:
        for unit in [head + tail for tail in TAILS] + [quote(head, safe=""), quote(head, safe="") + "+"]:
            small, large = (counted(unit, size) for size in (1 << 10, 1 << 12))
            if large > small * 1.6:                        # quadratic: near 4 times more; a bounded window fills up
                grown.append((unit, small, large))
    assert grown == []


def test_the_generated_texts_see_the_quadratic_resumption_of_bearer(counted, monkeypatch):
    """The control of the two tests around: with the pattern of B4 (a value that may hold ``+``), they turn red."""
    monkeypatch.setattr(secret_guard, "_BEARER_TOKEN_OF_FORM", secret_guard._BEARER_TOKEN)
    assert counted("bearer+", 1 << 12) > 2 * counted("bearer+", 1 << 10)


def test_no_random_period_makes_the_guard_quadratic(counted):
    rng = random.Random(45400)
    pieces = [head for heads in HEADS.values() for head in heads] + TAILS
    for _ in range(100):
        unit = "".join(rng.choice(pieces) for _ in range(rng.randint(2, 4)))
        small, large = (counted(unit, size) for size in (1 << 10, 1 << 12))
        assert large <= small * 1.6, (unit, small, large)


def test_the_count_sees_a_quadratic_resumption():
    """The control of the proof: resuming with the v1 pattern itself rescans the rest of the run for every label."""
    steps = Steps()
    rule = next(rule for rule in RULES_V1 if rule.id == "credential_assignment")
    pattern = Counting(rule.regex, steps)

    def naive(text):
        at = 0
        while (match := pattern.search(text, at)) is not None:
            at = match.end() if rule.accept(match) else match.start("v")
    ratio = []
    for size in (1 << 10, 1 << 12):
        steps.count = 0
        naive(("token=/" * size)[:size])
        ratio.append(steps.count / size)
    assert ratio[1] > 3 * ratio[0]


def test_a_label_and_its_operator_have_a_bounded_width():
    """What makes the search of the labels linear whatever the text: no attempt ever looks further than 40 characters."""
    least, most = Counting(secret_guard._HEAD, Steps()).width
    assert (least, most) == (6, 36)
