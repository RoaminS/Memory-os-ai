"""4.3.0, W7-P1b r5: proofs of the report guard of the native Windows guarantee tests (``secret_guard_430``,
registered by ``v4/tests/conftest.py``; Codex W7-P1b r1 point 4 and r2 point 1, Romain's rule 4: a guarantee by
construction instead of assertion-by-assertion fixes).

Portable (every system, the P1 gate included). Each proof runs a SEPARATE pytest on a probe module named like a
native one (``test_probe_windows_430.py``), whose conftest loads the real ``v4/tests/conftest.py``, and whose values
are registered through the existing single API (``windows_guarantees_430.plant``): a rewritten assertion, a print,
the error stream, a log record, a JUnit property, a piece of a value, the four forms of a key, the token of an
installation found in ``tmp_path`` (never planted), an xfail, a skip reason, a setup error, a direct write on the
descriptor 1, the product's writes held by ``Install.process_streams``. Expected: every one of them FAILS, with the
guard's text, and no registered value (nor any window of 16 of its characters) appears in anything the probe run
gives out (its console, its JUnit XML with all captured output); a test that shows nothing secret still passes. Then
the same with ``-s`` (the W4/W5/W6 steps): what is printed comes out cleaned, after the phase, and the test fails.

The values are random test values made here; the facts asserted are booleans and test names only.
"""
from __future__ import annotations

import base64
import os
from pathlib import Path
import secrets
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GRAM = 16

PROBE = r'''
import base64, logging, os, sys
import pytest
from windows_guarantees_430 import Install, plant

SECRET = os.environ["W7_GUARD_SECRET"]
PARTIAL = os.environ["W7_GUARD_PARTIAL"]
KEY = bytes.fromhex(os.environ["W7_GUARD_KEY"])
TOKEN = os.environ["W7_GUARD_TOKEN"]            # NEVER planted: the guard finds it in the installation
plant(SECRET, PARTIAL)
plant(KEY)
FORMS = {"hex": KEY.hex(), "HEX": KEY.hex().upper(), "base64": base64.b64encode(KEY).decode("ascii"),
         "base64url": base64.urlsafe_b64encode(KEY).decode("ascii")}


def test_windows_a_rewritten_assertion():
    assert SECRET == "another value"


def test_windows_a_print_of_a_passing_test():
    print("measure", SECRET)


def test_windows_the_error_stream_of_a_passing_test():
    sys.stderr.write("said " + SECRET + "\n")


def test_windows_a_log_record():
    logging.getLogger("w7-probe").warning("value %s", SECRET)


def test_windows_a_junit_property(record_property):
    record_property("value", SECRET)


def test_windows_a_piece_of_a_value():
    print("piece", PARTIAL[3:23])


@pytest.mark.parametrize("form", sorted(FORMS))
def test_windows_a_form_of_a_key(form):
    print("key", FORMS[form])


def test_windows_the_token_of_an_installation(tmp_path):
    token = tmp_path / "Jo Doe" / ".config" / "memory-os" / "http.token"
    token.parent.mkdir(parents=True)
    token.write_text(TOKEN + "\n", encoding="ascii")
    print("token", TOKEN)


@pytest.mark.xfail(reason="expected to fail")
def test_windows_an_xfail_never_hides_a_leak():
    assert SECRET == 1


def test_windows_a_skip_reason():
    pytest.skip("because " + SECRET)


@pytest.fixture
def broken():
    raise RuntimeError("setup " + SECRET)


def test_windows_a_setup_error(broken):
    pass


def test_windows_a_descriptor_write():
    os.write(1, ("fd " + SECRET + "\n").encode("ascii"))


def test_windows_the_product_streams_of_an_install(tmp_path, monkeypatch):
    install = Install(tmp_path, monkeypatch)
    with install.process_streams():
        print("product", SECRET)
        os.write(2, ("product " + SECRET + "\n").encode("ascii"))


def test_windows_nothing_secret():
    print("nothing secret here")
'''

CONFTEST = r'''
import importlib.util
spec = importlib.util.spec_from_file_location("w7_real_v4_conftest", {real!r})
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
pytest_configure = real.pytest_configure
'''

KEY_FORMS = ("hex", "HEX", "base64", "base64url")
LEAKING = ["test_windows_a_rewritten_assertion", "test_windows_a_print_of_a_passing_test",
           "test_windows_the_error_stream_of_a_passing_test", "test_windows_a_log_record",
           "test_windows_a_junit_property", "test_windows_a_piece_of_a_value",
           *[f"test_windows_a_form_of_a_key[{form}]" for form in KEY_FORMS],
           "test_windows_the_token_of_an_installation", "test_windows_an_xfail_never_hides_a_leak",
           "test_windows_a_skip_reason", "test_windows_a_setup_error", "test_windows_a_descriptor_write",
           "test_windows_the_product_streams_of_an_install"]
HELD = ["test_windows_a_print_of_a_passing_test", "test_windows_the_error_stream_of_a_passing_test",
        "test_windows_a_log_record", "test_windows_the_token_of_an_installation",
        "test_windows_the_product_streams_of_an_install", "test_windows_nothing_secret"]


def _values() -> dict:
    key = secrets.token_bytes(32)
    return {"W7_GUARD_SECRET": "w7-guard-" + secrets.token_hex(20), "W7_GUARD_PARTIAL": "w7-part-" + secrets.token_hex(20),
            "W7_GUARD_KEY": key.hex(), "W7_GUARD_TOKEN": secrets.token_urlsafe(32)}


def _windows(values: dict) -> set:
    """Every window of GRAM characters of every form of every value (what must never come out)."""
    key = bytes.fromhex(values["W7_GUARD_KEY"])
    forms = [values["W7_GUARD_SECRET"], values["W7_GUARD_PARTIAL"][3:23], values["W7_GUARD_TOKEN"], key.hex(),
             key.hex().upper(), base64.b64encode(key).decode("ascii"), base64.urlsafe_b64encode(key).decode("ascii")]
    return {form[start:start + GRAM] for form in forms for start in range(len(form) - GRAM + 1)}


def _shows_a_value(text: str, windows: set) -> bool:
    return any(text[start:start + GRAM] in windows for start in range(len(text) - GRAM + 1))


def _probe(tmp_path: Path, values: dict, *options) -> dict:
    """One pytest run of the probe module; returns its console text, its JUnit text and the outcome of each case."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="ascii")
    (tmp_path / "conftest.py").write_text(CONFTEST.format(real=str(HERE / "conftest.py")), encoding="utf-8")
    (tmp_path / "test_probe_windows_430.py").write_text(PROBE, encoding="utf-8")
    junit = tmp_path / "probe.xml"
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env.update(values, PYTHONPATH=os.pathsep.join([str(HERE), str(SRC), *filter(None, [env.get("PYTHONPATH")])]),
               PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-c", str(tmp_path / "pytest.ini"), "--rootdir",
                           str(tmp_path), "-p", "no:cacheprovider", "-q", "-rA", f"--junitxml={junit}", "-o",
                           "junit_logging=all", "-o", "junit_family=legacy", *options, str(tmp_path / "test_probe_windows_430.py")],
                          cwd=tmp_path, env=env, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    console = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
    xml = junit.read_text(encoding="utf-8") if junit.is_file() else ""
    outcomes, guarded = {}, set()
    if xml:
        for case in ET.fromstring(xml).iter("testcase"):
            tags = {child.tag for child in case} & {"failure", "error", "skipped"}
            outcomes[case.get("name")] = "failed" if tags & {"failure", "error"} else (
                "skipped" if tags else "passed")
            if any("SECRET GUARD (W7-P1b r5)" in (child.get("message", "") + (child.text or ""))
                   for child in case if child.tag in ("failure", "error")):
                guarded.add(case.get("name"))
    return {"rc": done.returncode, "console": console, "xml": xml, "outcomes": outcomes, "guarded": guarded}


def test_the_guard_fails_every_test_that_gives_a_registered_value_out_and_shows_none(tmp_path):
    """Default capture (the P1 gate): every leaking probe case FAILS with the guard's text, the clean one passes, and
    no registered value nor any window of 16 of its characters is in the console (``-rA``: every captured section
    shown) nor in the JUnit XML (``junit_logging=all``: every captured output written; ``junit_family=legacy``: the
    properties written per test case), whose property holds ``[secret]``."""
    values = _values()
    run = _probe(tmp_path / "probe", values)
    windows = _windows(values)
    facts = {"console_clean": not _shows_a_value(run["console"], windows),
             "junit_clean": not _shows_a_value(run["xml"], windows), "junit_written": bool(run["xml"]),
             "outcomes": run["outcomes"], "guarded": sorted(run["guarded"]),
             "cleaned_print_shown": "measure [secret]" in run["console"],
             "cleaned_property_written": 'name="value" value="[secret]"' in run["xml"]}
    expected = {"console_clean": True, "junit_clean": True, "junit_written": True, "cleaned_property_written": True,
                "outcomes": {**dict.fromkeys(LEAKING, "failed"), "test_windows_nothing_secret": "passed"},
                "guarded": sorted(LEAKING), "cleaned_print_shown": True}
    assert facts == expected, facts


def test_the_guard_holds_and_cleans_what_a_native_test_prints_with_capture_off(tmp_path):
    """``-s`` (the W4/W5/W6 steps of ``windows-dev.yml``): what a native test writes through ``sys.stdout`` and
    ``sys.stderr``, its log records and what ``Install.process_streams`` held come out CLEANED after the phase (the
    print is there, as ``[secret]``), the test fails with the guard's text; the clean test passes and prints."""
    values = _values()
    run = _probe(tmp_path / "probe", values, "-s", "-k", " or ".join(name.split("test_windows_")[1] for name in HELD))
    windows = _windows(values)
    facts = {"console_clean": not _shows_a_value(run["console"], windows),
             "junit_clean": not _shows_a_value(run["xml"], windows),
             "outcomes": run["outcomes"], "guarded": sorted(run["guarded"]),
             "cleaned_print_shown": "measure [secret]" in run["console"],
             "clean_print_shown": "nothing secret here" in run["console"]}
    expected = {"console_clean": True, "junit_clean": True,
                "outcomes": {**dict.fromkeys(HELD[:-1], "failed"), "test_windows_nothing_secret": "passed"},
                "guarded": sorted(HELD[:-1]), "cleaned_print_shown": True, "clean_print_shown": True}
    assert facts == expected, facts


def test_the_registry_finds_whole_values_their_pieces_and_every_form_of_a_key():
    """The matching itself: a registered text found whole and by a piece of 16 characters (never by 15), each run
    replaced once by ``[secret]``; bytes registered in their forms; a text shorter than 12 characters refused; a
    document cleaned in its keys and values."""
    import secret_guard_430 as guard
    text = "w7-unit-" + secrets.token_hex(20)
    key = secrets.token_bytes(32)
    guard.plant(text, key)
    with pytest.raises(ValueError):
        guard.plant("short")
    sample = f"a {text} b {text[5:21]} c {text[5:20]} d {key.hex()} e {base64.b64encode(key).decode()}"
    cleaned, count = guard.clean_text(sample)
    facts = {"count": count,
             "pieces_left": [name for name, part in (("whole", text), ("piece", text[5:21]), ("hex", key.hex()))
                             if part in cleaned],
             "short_piece_kept": text[5:20] in cleaned,
             "document": guard.clean_value({text: [key.hex(), ("x", 1, None, True)]}),
             "forms_registered": all(form in guard.PLANTED for form in (key.hex(), key.hex().upper(),
                                                                       base64.urlsafe_b64encode(key).decode()))}
    del text, key
    assert facts == {"count": 4, "pieces_left": [], "short_piece_kept": True,
                     "document": {"[secret]": ["[secret]", ["x", 1, None, True]]}, "forms_registered": True}, facts
