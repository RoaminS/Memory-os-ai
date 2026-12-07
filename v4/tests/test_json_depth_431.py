"""4.3.1 Lot 2 (contract 4.3.1, D6): explicit nesting bound of an auxiliary's JSON answer (``ops/quickstart.py``).

Before 4.3.1 the bound came from ``json.loads`` raising RecursionError, which CPython 3.11 does at 6 000 levels and
3.12/3.13 do not (they return the list, hence "not a JSON object"). The bound is now counted iteratively, outside JSON
strings, before ``json.loads``: the same label on every interpreter."""
import json

import pytest

from memory_os_v4.ops import quickstart
from memory_os_v4.ops.quickstart import AUX_JSON_MAX_DEPTH, _aux_answer, _json_nesting_exceeds


def nested(depth: int, inner: str = "0") -> str:
    """``depth`` levels alternating arrays and objects around ``inner``."""
    text = inner
    for level in range(depth):
        text = f"[{text}]" if level % 2 == 0 else f'{{"k": {text}}}'
    return text


def line(text: str) -> bytes:
    return text.encode("ascii") + b"\n"


def test_the_bound_is_64_levels():
    assert AUX_JSON_MAX_DEPTH == 64


@pytest.mark.parametrize("depth, exceeds", [(0, False), (1, False), (63, False), (64, False), (65, True), (6000, True)])
def test_boundary_counted_on_arrays_and_objects(depth, exceeds):
    assert _json_nesting_exceeds(nested(depth), 64) is exceeds
    json.loads(nested(min(depth, 64)))  # the text is valid JSON (raises otherwise)


def test_brackets_inside_strings_are_not_counted():
    text = json.dumps({"ok": False, "code": None, "error": "[" * 500 + "{" * 500})
    assert not _json_nesting_exceeds(text, 64)
    assert _aux_answer("relay", line(text)) == ({"ok": False, "code": None, "error": "[" * 500 + "{" * 500}, None)


def test_an_escaped_quote_does_not_end_the_string():
    # "a\"[[[...": the escaped quote keeps the scanner inside the string, so the brackets are text.
    text = '{"error": "a\\"' + "[" * 200 + '", "ok": false, "code": null}'
    assert json.loads(text)["error"].startswith('a"[')
    assert not _json_nesting_exceeds(text, 64)


def test_an_escaped_backslash_does_not_escape_the_closing_quote():
    # "\\" is a complete string (one backslash); the 65 brackets after it ARE nesting.
    text = '["\\\\", ' + nested(64) + "]"
    assert json.loads(text)[0] == "\\"
    assert _json_nesting_exceeds(text, 64)
    assert not _json_nesting_exceeds('["\\\\", ' + nested(63) + "]", 64)


@pytest.mark.parametrize("depth", [65, 1000, 6000])
def test_too_deep_answers_get_the_same_label_on_every_interpreter(depth):
    raw = line(nested(depth) if depth < 1000 else "[" * depth + "]" * depth)
    assert len(raw) < quickstart.AUX_OUTPUT_MAX
    assert _aux_answer("relay", raw) == (None, "JSON nested too deeply")


def test_at_the_bound_the_answer_reaches_the_schema_checks():
    # nested(64) ends on an object level ({"k": ...}): parsed, then refused by the schema, not by the bound.
    assert _aux_answer("relay", line(nested(64))) == (None, "unexpected answer schema")
    assert _aux_answer("relay", line(nested(63))) == (None, "not a JSON object")


def test_recursion_error_is_still_guarded(monkeypatch):
    def boom(_text):
        raise RecursionError
    monkeypatch.setattr(quickstart.json, "loads", boom)
    assert _aux_answer("relay", line('{"ok": true}')) == (None, "JSON nested too deeply")


def test_malformed_text_is_left_to_json_loads():
    assert not _json_nesting_exceeds("]]]]", 64)
    assert _aux_answer("relay", line("]]]]")) == (None, "not JSON")


@pytest.mark.parametrize("escape", ["\\u0022", "\\u005c", "\\u005b", "\\u007b"])
def test_unicode_escapes_stay_inside_the_string(escape):
    # \u0022 (quote), \u005c (backslash), \u005b ([) and \u007b ({) decode to delimiters, but in the text they are
    # six characters of a string: no state change, no nesting.
    text = '{"ok": false, "code": null, "error": "' + escape + "[" * 100 + '"}'
    assert json.loads(text)["error"][0] in '"\\[{'
    assert not _json_nesting_exceeds(text, 64)
    assert _aux_answer("relay", line(text))[1] is None


def test_invalid_text_beyond_the_bound_is_refused_with_the_depth_label():
    # Codex Lot 2 r1 (non-blocking): refused either way; the bound is checked before json.loads.
    assert _aux_answer("relay", line("x" + "[" * 65)) == (None, "JSON nested too deeply")
    assert _aux_answer("relay", line("x" + "[" * 64)) == (None, "not JSON")
