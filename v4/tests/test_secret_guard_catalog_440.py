"""4.4.0 (chantier 3, D10): the ``secret_guard`` catalog ``secret-guard-v1``, its walk, its limits and its mask.

Pure Python, no engine, no file system beyond the sealed fixture: portable (every cell, lexical included). Every
credential-shaped value is built by concatenation at run time (the sealed fixture stores positives as ``parts``), so
that no such string is ever committed.

4.5.0: the server applies ``secret-guard-v2`` (``test_secret_guard_catalog_450``); everything here holds for it too, on
the text as it is (``scan_text``: one view), and the definition of v1 stays pinned as the floor.
"""
import hashlib
import json
import logging
import random
import re
import sys
import time
import uuid
from pathlib import Path

import pytest

from memory_os_v4 import models, secret_guard
from memory_os_v4.secret_guard import (CATALOG_ID, CATALOG_V1_ID, CATALOG_V1_SHA256, DEFAULT, Finding, Guard, Rule, SecretRefused,
                                       catalog_digest, is_placeholder)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "secret_guard" / "catalog_v1.json"
RULE_IDS = ["pem_private_key", "anthropic_api_key", "openai_api_key", "github_token", "github_pat", "pypi_token",
            "aws_access_key_id", "aws_secret_access_key", "google_api_key", "bearer_token", "url_credentials",
            "credential_assignment"]
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"          # 36 characters, github_token
AWS_ID = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL"                        # aws_access_key_id


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def text_of(case):
    return "".join(case["parts"]) if "parts" in case else case["text"]


def ids(text, guard=DEFAULT):
    return [rule_id for rule_id, _start in guard.scan_text(text)]


def values(text):
    """The matched VALUES of ``text`` (group ``qv`` or ``v`` of every accepted match)."""
    found = []
    for rule in DEFAULT.rules:
        for match in rule.regex.finditer(text):
            if rule.accept(match):
                found.append(secret_guard._value(match))
    return found


def windows(value, size=8):
    return {value[i:i + size] for i in range(max(1, len(value) - size + 1))}


# ------------------------------------------------------------------------------------------- sealed catalog
def test_fixture_is_sealed_and_pins_the_catalog_definition():
    seal = FIXTURE.with_suffix(".sha256").read_text(encoding="ascii").split()
    assert seal == [hashlib.sha256(FIXTURE.read_bytes()).hexdigest(), FIXTURE.name]
    data = fixture()
    assert data["id"] == CATALOG_V1_ID == "secret-guard-v1" and data["synthetic_only"] is True
    # Any change of a pattern, a flag, an acceptance, a mask mode or a placeholder changes the digest: a new
    # catalog id and a new sealed fixture are then required (never a silent change of secret-guard-v1).
    assert data["catalog_sha256"] == CATALOG_V1_SHA256 == catalog_digest(secret_guard.RULES_V1, CATALOG_V1_ID)
    assert [rule.id for rule in secret_guard.RULES_V1] == RULE_IDS
    assert all(re.fullmatch(r"[a-z_]{1,40}", rule_id) for rule_id in RULE_IDS)


def test_every_sealed_case_gives_exactly_its_rule_ids():
    failures = [(case["id"], ids(text_of(case)), case["expect"]) for case in fixture()["cases"]
                if ids(text_of(case)) != case["expect"]]
    assert failures == []


def test_at_least_three_positives_and_three_negatives_per_rule():
    cases = fixture()["cases"]
    for rule_id in RULE_IDS:
        positives = [c for c in cases if c["rule"] == rule_id and rule_id in c["expect"]]
        negatives = [c for c in cases if c["rule"] == rule_id and rule_id not in c["expect"]]
        assert len(positives) >= 3 and len(negatives) >= 3, rule_id
    assert {c["kind"] for c in cases} == {"positive", "negative", "placeholder", "quasi_placeholder", "blind_spot"}


def test_positives_are_committed_as_parts_that_never_hold_a_whole_secret():
    for case in fixture()["cases"]:
        if case["kind"] in {"positive", "quasi_placeholder"}:
            assert "parts" in case and len(case["parts"]) >= 2, case["id"]
            assert all(ids(part) == [] for part in case["parts"]), case["id"]


# ------------------------------------------------------------------------------------------ false positives
def test_no_finding_on_random_hashes_and_uuids():
    rng = random.Random(440)
    texts = []
    for _ in range(1000):
        texts.append("%040x" % rng.getrandbits(160))
        texts.append("%064x" % rng.getrandbits(256))
        texts.append(str(uuid.UUID(int=rng.getrandbits(128), version=4)))
    assert [t for t in texts if DEFAULT.matches(t)] == []
    assert not DEFAULT.matches("\n".join(texts))


@pytest.mark.parametrize("text", [
    "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_TOKEN_FILE=/Users/x/.memory-os-v4/http.token",
    "MEMORY_V4_TOKEN_FILE=C:\\Users\\x\\.memory-os-v4\\http.token", "token_file: ~/.memory-os-v4/token",
    "max_tokens=3000", "budget_tokens: 1500", "tokenizer: cl100k_base", "Token budget is 1500.",
    "expected_etag: w1:store-1:" + "ab" * 32, "revision " + "0f" * 32, "audit_id=" + "9" * 64,
    "request_id: 286dfcb0-1111-2222-3333-abcdefabcdef", "commit 6d9d82c3f1e2a4b5c6d7e8f9a0b1c2d3e4f5a6b7",
    "password: /run/secrets/db1", "token: ./conf/a1.txt", "api_key: ~/keys/k1", "secret: C:/vault/s1",
])
def test_identifiers_paths_and_environment_names_are_not_secrets(text):
    assert ids(text) == []


# ------------------------------------------------------------------------------------------- placeholders S1
def test_placeholders_are_exactly_the_closed_list_of_the_contract():
    for value in ("<TOKEN>", "<API_TOKEN_2>", "sk-...", "sk-\u2026", "sk-proj-a1b2...", "xxxx", "XXXXXXXX"):
        assert is_placeholder(value), value
    # Arbitrage S1: nothing else is a placeholder (no ${VAR}, %VAR%, {{ }}, lowercase template, stars, mixed x/X).
    for value in ("${TOKEN}", "$TOKEN", "%TOKEN%", "{{ token }}", "<token>", "********", "xXxX", "xxx",
                  "R3al-S3cret!...", "abcdefghijklm...", "<" + "A" * 33 + ">"):
        assert not is_placeholder(value), value


def test_templates_without_a_value_shape_are_not_findings_but_quoted_references_are():
    for text in ("<TOKEN>", "sk-...", "xxxx", "********", "${TOKEN}", "$TOKEN", "%TOKEN%", "{{ token }}",
                 "Bearer <token>", "Bearer ${TOKEN}", "https://user:<password>@host.invalid", "password=${TOKEN}",
                 "api_key=<API_TOKEN>", "ghp_" + "x" * 36, "AKIA" + "X" * 16):
        assert ids(text) == [], text
    # S1 is strict: a quoted reference after a label is a value like any other.
    assert ids('password="${DB_' + 'PASSWORD_1}"') == ["credential_assignment"]
    assert ids("password=%DB_" + "PASSWORD%") == ["credential_assignment"]
    # Quasi-placeholders (one real letter or digit) are findings.
    assert ids("gh" + "p_" + "x" * 35 + "1") == ["github_token"]
    assert ids("https://user:xxxx" + "1@host.invalid") == ["url_credentials"]


def test_known_blind_spots_are_pinned():
    aws_secret = "Synth3tic/TestValue+" + "0nlyFakeFakeFake0123"
    for text in ("the password is Hunter2024", "--password Hunter2024", "passphrase: correcthorsebatterystaple",
                 "password = correct horse battery staple", aws_secret,
                 "cGFzc3dvcmQ9SHVudGVyMjAyNCE=", "password%3DHunter2024%21"):
        assert ids(text) == [], text
    # Review of Lot 2 (securite-garde, point 6): the classes kept on purpose, pinned so that a change is visible and
    # listed in v4/docs/SECRET_GUARD_v1.md.
    pem_begin, body = "-----BEGIN RSA PRIV" + "ATE KEY-----", "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj" * 2
    for text in ("userpassword=Hunter2024!",                                   # a label glued to a lowercase word
                 "password:" + " " * 9 + "Hunter2024!",                         # more than 8 spaces
                 'password="Abc\\\\def123!"', "password=\"Hunt3r'2024\"",       # a backslash, a quote inside
                 "password=Pässwört2024",                             # a non-ASCII letter, unquoted
                 "postgres://admin:" + "S3cr/et99@db.example.invalid/app",      # a URL password with / or #
                 "redis://:p4ss" + "#word@cache.invalid:6379",
                 "postgres://admin:" + "A1" * 130 + "@db.example.invalid/app",  # longer than 256
                 "x_" + GH, "gh" + "p_​" + GH[4:],                         # glued to _, split by U+200B
                 pem_begin + "\r" + body + "\r",                                 # lone CR
                 pem_begin + "\\\\n" + body + "\\\\n",                           # doubly escaped
                 "> " + pem_begin + "\n> " + body + "\n",                       # quoted line by line
                 ("clé API: " + "abcd1234efgh").encode("cp1252").decode("utf-8", errors="ignore")):
        assert ids(text) == [], repr(text)


def test_known_false_positives_are_pinned():
    """A code identifier with a digit after a label, a dotted name with a digit: refused (the fix is a placeholder).
    Kept on purpose (Point B of Lot 2: excluding pure identifiers would let ``Hunter2024`` through)."""
    for text in ('{"API_KEY": W7_NEIGHBOUR}', '"password": password1', '{"token": token_v2}',
                 "$env:X_PASSWORD = $advPassword", "secret: vault2.internal", "token: " + "1a" * 20):
        assert ids(text) == ["credential_assignment"], text


@pytest.mark.parametrize("label", ["accessToken", "refreshToken", "idToken", "authToken", "SessionToken",
                                   "clientSecret", "ClientSecret", "jwtSecret", "webhookSecret", "adminPassword",
                                   "rootPassword", "dbPassword", "githubToken", "DBPassword", "AWSSecretKey",
                                   "x-api-key", "client_secret"])
def test_camel_case_and_pascal_case_labels_are_labels(label):
    assert ids('{"' + label + '": "' + "Hunt3r2024xyz" + '"}') == ["credential_assignment"], label
    assert ids(label + "=" + "Synth3tic!") == ["credential_assignment"], label


def test_camel_case_names_that_are_not_assignments_stay_clean():
    for text in ("passwordHash: Synth3tic!", "maxTokens: 4096", "maxTokens=abc12345", "tokenizerName: cl100k_base",
                 "getToken(user1)", "hasPassword: true", "resetPasswordToken: <TOKEN>", "nextTokenizer = cl100k_v2"):
        assert ids(text) == [], text


def test_unquoted_values_may_hold_dots_and_code_references_stay_clean():
    jwt = "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxIn0" + ".Synth3ticSignature"
    for text in ("token=" + jwt, "export ACCESS_TOKEN=" + jwt, "https://api.example.invalid/v1?access_token=" + jwt
                 + "&x=1", "access_token=ya29" + ".Synth3ticValue0nly", "DB_PASSWORD=Tr0ub4dor" + ".3xyz"):
        assert ids(text) == ["credential_assignment"], text
    # A final dot ends the sentence: it is not part of the value (the mask keeps it).
    assert secret_guard.mask("The password: " + "Synth3tic2024.") == "The password: [secret:credential_assignment]."
    assert secret_guard.mask("token=" + jwt + ".") == "token=[secret:credential_assignment]."
    for text in ("password = settings.DB_PASSWORD", "token = self.token", 'api_key = os.environ.get("API_KEY2")',
                 'token = request.headers["X-Token-2"]', "password = getpass.getpass()",
                 "secret = vault.read_secret2(path)", "password=Hunt3r2024!(old)", "password=Hunt3r2024![0]"):
        assert ids(text) == [], text


def test_typographic_spaces_and_full_width_operators():
    for text in ("Mot de passe : " + "Synth3tic!", "mot de passe : " + "Synth3tic!",
                 "password = " + "Synth3tic!", "password：" + "Synth3tic!", "password＝" + "Synth3tic!",
                 "Clé API : " + "abc123def"):
        assert ids(text) == ["credential_assignment"], repr(text)
    assert ids("Authorization: Bearer " + "Synth3ticValue0nly1234") == ["bearer_token"]


def test_a_text_interleaved_with_nuls_is_also_scanned_without_them():
    """A UTF-16 (or UTF-32) text read as UTF-8 with errors ignored: every ASCII character followed by NULs. The
    NUL-free view is scanned too (it only adds findings); the line is that of the text."""
    utf16 = ("﻿Starting deploy\nGITHUB_TOKEN=" + GH + "\n").encode("utf-16-le").decode("utf-8", errors="ignore")
    utf32 = ("first\nkey " + AWS_ID + "\n").encode("utf-32").decode("utf-8", errors="ignore")
    assert "\x00" in utf16 and ids(utf16) == [] and ids(utf32) == []           # what the rules see as is
    assert DEFAULT.matches(utf16) and DEFAULT.matches(utf32)
    found, _ = DEFAULT.findings(models.ChatSaveIn(messages=[{"role": "user", "content": utf16}]))
    assert [f.wire() for f in found] == [{"field": "messages.0.content", "pattern": "github_token"},
                                         {"field": "messages.0.content", "pattern": "credential_assignment"}]
    found, _ = DEFAULT.findings(models.IngestIn(path="docs"), [("deploy.log", utf16), ("notes.txt", utf32),
                                                              (("b\x00" * 3) + GH + ".txt", "clean")])
    assert [f.wire() for f in found] == [
        {"field": "files.0", "pattern": "github_token", "file": "deploy.log", "line": 2},
        {"field": "files.0", "pattern": "credential_assignment", "file": "deploy.log", "line": 2},
        {"field": "files.1", "pattern": "aws_access_key_id", "file": "notes.txt", "line": 2},
        {"field": "files.2.name", "pattern": "github_token"},
    ]
    assert not DEFAULT.matches("clean\x00text\x00with NULs")


# ----------------------------------------------------------------------------------------------------- walk
def test_walk_reports_declared_field_paths_and_never_a_free_key():
    free_key = "key-" + GH
    chat = models.ChatSaveIn(
        messages=[{"role": "user", "content": "token: " + "Synth3tic!"}],
        facts=[{"text": "Clean fact."}, {"text": "Clean.", "facets": [{"subject": "s", "predicate": "other",
                                                                       "object": AWS_ID}]}],
        expected_revisions={free_key: "a" * 64}, confirmed_impacts=[GH], reason="Correction.",
        client_provenance={"client_id": GH})
    found, truncated = DEFAULT.findings(chat)
    assert not truncated
    assert [f.wire() for f in found] == [
        {"field": "client_provenance.client_id", "pattern": "github_token"},
        {"field": "expected_revisions.<key>", "pattern": "github_token"},
        {"field": "confirmed_impacts.0", "pattern": "github_token"},
        {"field": "messages.0.content", "pattern": "credential_assignment"},
        {"field": "facts.1.facets.0.object", "pattern": "aws_access_key_id"},
    ]
    assert free_key not in json.dumps([f.wire() for f in found])
    update = models.TaskUpdateIn(project="p", request_id="r", task_id="t", expected_etag="e", reason="Because.",
                                 patch={"title": GH, "resolution": "ok", "owner": {"actor_label": AWS_ID}},
                                 evidence=[{"type": "artifact", "ref": "https://u:" + "S3cr3t@h.invalid/x",
                                            "note": "clean"}])
    found, _ = DEFAULT.findings(update)
    assert [f.field for f in found] == ["patch.title", "patch.owner.actor_label", "evidence.0.ref"]


def test_walk_skips_numbers_booleans_and_none_and_dedupes_by_field_and_pattern():
    found, truncated = DEFAULT.findings({"a": [1, 2.5, True, None, GH + " " + GH], "b": GH})
    assert [f.wire() for f in found] == [{"field": "<key>.4", "pattern": "github_token"},
                                         {"field": "<key>", "pattern": "github_token"}]
    assert not truncated


def test_depth_beyond_the_limit_is_a_closed_refusal():
    nested = "clean"
    for _ in range(64):
        nested = [nested]
    assert DEFAULT.findings(nested) == ([], False)
    with pytest.raises(SecretRefused) as caught:
        DEFAULT.check("memory_chat_save", [nested])
    assert caught.value.code == "secret_scan_failed"
    assert caught.value.response()["findings"] == [] and caught.value.response()["retryable"] is False


def test_findings_stop_at_the_limit_and_say_so():
    found, truncated = DEFAULT.findings([GH] * 40)
    assert len(found) == 32 and truncated is True
    assert DEFAULT.findings([GH] * 32) == ([Finding(str(i), "github_token") for i in range(32)], False)


def test_documents_name_file_and_line_and_a_dirty_name_is_never_echoed():
    closed = []

    def docs():
        try:
            yield "notes/a.txt", "line one\r\nline two\r\napi_key = " + "Synth3tic!" + "\r\n"
            yield GH + ".txt", "first\n" + AWS_ID
        finally:
            closed.append(True)

    with pytest.raises(SecretRefused) as caught:
        DEFAULT.check("memory_ingest", models.IngestIn(path="docs"), documents=docs())
    assert [f.wire() for f in caught.value.findings] == [
        {"field": "files.0", "pattern": "credential_assignment", "file": "notes/a.txt", "line": 3},
        {"field": "files.1.name", "pattern": "github_token"},
        {"field": "files.1", "pattern": "aws_access_key_id", "line": 2},
    ]
    assert closed == [True]
    assert "notes/a.txt" not in caught.value.log_fields() and "line" not in caught.value.log_fields()


# ------------------------------------------------------------------------------------------------ no leak
def test_no_value_nor_any_eight_character_window_leaves_the_guard(caplog):
    caplog.set_level(logging.DEBUG)
    for case in fixture()["cases"]:
        if not case["expect"]:
            continue
        text = text_of(case)
        with pytest.raises(SecretRefused) as caught:
            DEFAULT.check("memory_chat_save", models.ChatSaveIn(messages=[{"role": "user", "content": text}]))
        refused = caught.value
        outputs = [str(refused), repr(refused), json.dumps(refused.response()), refused.log_fields(), caplog.text]
        for value in values(text):
            for window in windows(value):
                assert not any(window in output for output in outputs), (case["id"], window)
        assert str(refused) == secret_guard._MESSAGES["secret_detected"]
        assert set(refused.response()) == {"ok", "code", "outcome", "retryable", "catalog", "findings",
                                           "findings_truncated", "error"}


def test_an_internal_failure_is_a_closed_refusal_logged_without_any_message(caplog):
    caplog.set_level(logging.DEBUG)
    planted = "Synth3tic" + "Leak!value"

    def explode(match):
        raise ValueError(match.string)

    guard = Guard([Rule.compile("exploding_rule", r"Synth3tic", explode, "match")], catalog="test-only")
    with pytest.raises(SecretRefused) as caught:
        guard.check("memory_block_set", {"text": planted})
    assert caught.value.code == "secret_scan_failed" and caught.value.catalog == "test-only"
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert "ValueError (message withheld)" in caplog.text
    assert planted not in caplog.text and planted not in json.dumps(caught.value.response())


# ------------------------------------------------------------------------------------------- performance
ADVERSARIAL = {
    "url": lambda n: "https://a:" * (n // 10), "password": lambda n: "password=" * (n // 9),
    "sk": lambda n: "sk-" + "a" * n, "pem": lambda n: "-----BEGIN " * (n // 11), "bearer": lambda n: "Bearer " * (n // 7),
    "token": lambda n: "token: " + "1a" * (n // 2), "akia": lambda n: "AKIA" * (n // 4), "colon": lambda n: "a:" * (n // 2),
    "escaped": lambda n: '\\"password' * (n // 10),
    # Review of Lot 2: a run of labels whose last value is followed by a call, an attribute or an index (a check that
    # failed AFTER a possessive run made each label rescan the rest: quadratic), and camelCase labels.
    "call": lambda n: "password=" * (n // 9) + "(", "dotted": lambda n: "password=" * (n // 9) + ".x",
    "camel": lambda n: "aToken=" * (n // 7) + "[",
}


# 4.5.0 (Lot 0): the processor time of THIS thread, not the wall clock: what another process takes is not counted. A
# system whose thread clock is too coarse to see a small scan keeps the wall clock: Windows, which announces 100 ns and
# moves by 15.6 ms (trial r1: a small scan took 0 s).
_CLOCK = time.perf_counter if sys.platform == "win32" else time.thread_time
# 4.5.0 (Lot 0): sizes 16 times apart. Linear: 16; quadratic: 256. The bound is four times away from both, where the
# former one (N and 2N, 2 against 4, refused above 3) left a quarter to the noise: 3.35 stopped the run c2a-440-v2.
SPREAD, GROWTH_LIMIT = 16, 64.0


def _seconds(text, guard=DEFAULT):
    started = _CLOCK()
    guard.scan_text(text)
    return _CLOCK() - started


def _growth(measure, small, large, runs=8):
    """The ratio of the best times of ``large`` and ``small``, measured alternately. A busy machine only ever adds
    time, so the best times get closer to the real ones with more runs. Always ``runs`` of each: a favourable ratio never
    stops the measure early, since noise on ``small`` alone would excuse a quadratic scan (Codex r1)."""
    best_small = best_large = float("inf")
    for _ in range(runs):
        best_small, best_large = min(best_small, measure(small)), min(best_large, measure(large))
    return best_large / max(best_small, 1e-6)


@pytest.mark.parametrize("name", sorted(ADVERSARIAL))
def test_adversarial_inputs_scan_in_linear_time(name):
    # An N versus 16 N ratio, not an absolute bound (critique 1.h: runners differ).
    build = ADVERSARIAL[name]
    _seconds(build(1 << 14))
    assert _growth(_seconds, build(1 << 15), build(SPREAD << 15)) < GROWTH_LIMIT, name


def test_a_really_quadratic_rule_is_refused_by_the_same_measure():
    """4.5.0 (Lot 0), the negative control of the bound above, on the real engine: a rule that rescans the rest of the
    text from each label (no boundary before the label, a missing end) is far above the limit."""
    text = ADVERSARIAL["password"]
    quadratic = Guard([Rule.compile("quadratic_rule", r"(?:password=)++\(", secret_guard.not_placeholder, "match")],
                      catalog="test-only")
    assert _growth(lambda value: _seconds(value, quadratic), text(1 << 11), text(SPREAD << 11)) > GROWTH_LIMIT


def test_the_growth_measure_survives_a_busy_machine_and_still_refuses_a_quadratic_scan():
    # 4.4.1: deterministic, no clock. The first measures of each size are slowed down, then they are not.
    def machine(power, slow_large, slow_small=0, factor=5.0):
        calls, slow = {1: 0, 2: 0}, {1: slow_small, 2: slow_large}

        def measure(size):
            calls[size] += 1
            return size ** power * (factor if calls[size] <= slow[size] else 1.0)
        return measure

    assert _growth(machine(1, 0), 1, 2, runs=24) == 2.0
    assert _growth(machine(1, 10), 1, 2, runs=24) == 2.0              # 10 runs lost to the noise, then the real ratio
    assert _growth(machine(1, 10), 1, 2, runs=3) == 10.0              # what three runs measured
    assert _growth(machine(2, 0), 1, 2, runs=24) == 4.0
    assert _growth(machine(2, 10), 1, 2, runs=24) == 4.0              # never excused by more runs
    # Codex r1: the noise ends on ``large`` first. Stopped there, a quadratic scan had a ratio of 2.
    assert _growth(machine(2, 3, 6, factor=2.0), 1, 2, runs=6) == 2.0
    assert _growth(machine(2, 3, 6, factor=2.0), 1, 2, runs=24) == 4.0
    # 4.5.0 (Lot 0): with the sizes of the real measure, EVERY run of ``large`` (then of ``small``) may be slowed down
    # almost four times: a linear scan is still accepted, a quadratic one still refused.
    assert _growth(machine(1, 99, factor=3.9), 1, 2, runs=8) * SPREAD / 2 < GROWTH_LIMIT
    assert SPREAD ** 2 / _growth(lambda size: 3.9 if size == 2 else 1.0, 1, 2) > GROWTH_LIMIT


# -------------------------------------------------------------------------------------------------- D10
def test_no_switch_no_environment_no_configuration(monkeypatch):
    source = Path(secret_guard.__file__).read_text(encoding="utf-8")
    for forbidden in ("os.environ", "getenv", "Config", "import os", "from .config", "from . import"):
        assert forbidden not in source, forbidden
    for name in ("MEMORY_V4_SECRET_GUARD", "MEMORY_V4_SECRET_GUARD_DISABLE", "SECRET_GUARD"):
        monkeypatch.setenv(name, "off")
    with pytest.raises(SecretRefused):
        secret_guard.check("memory_block_set", models.BlockSetIn(name="n", text=GH))


# ------------------------------------------------------------------------------------------------- mask
def test_mask_keeps_labels_is_idempotent_and_leaves_no_window():
    for case in fixture()["cases"]:
        text = text_of(case)
        masked = secret_guard.mask(text)
        assert secret_guard.mask(masked) == masked, case["id"]
        assert ids(masked) == [], case["id"]
        if case["expect"]:
            assert masked != text and "[secret:" in masked, case["id"]
            for value in values(text):
                for window in windows(value):
                    assert window not in masked or window in text.replace(value, ""), (case["id"], window)
        else:
            assert masked == text, case["id"]
    assert secret_guard.mask("password: " + "Synth3tic!") == "password: [secret:credential_assignment]"
    assert secret_guard.mask("token=" + GH) == "token=[secret:github_token]"
    assert secret_guard.mask("https://user:" + "Synth3tic@h.invalid/x") == "https://user:[secret:url_credentials]@h.invalid/x"
    pem = ("before -----BEGIN PRIV" + "ATE KEY-----\n" + "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj" * 2
           + "\n-----END PRIVATE KEY----- after")
    assert secret_guard.mask(pem) == "before [secret:pem_private_key] after"


@pytest.mark.parametrize("indent", ["  ", "    ", "\t"])
def test_mask_hides_an_indented_private_key_up_to_its_end_marker(indent):
    """YAML (``tls.key: |``), Kubernetes, an indented Markdown block: every body line is indented. The mask covers the
    whole key, up to its END marker (review of Lot 2: it stopped at the first indentation, ~3/4 of the key visible)."""
    begin, end = "-----BEGIN RSA PRIV" + "ATE KEY-----", "-----END RSA PRIV" + "ATE KEY-----"
    body = [(f"Synth3ticKeyBody{i}AbCd/+" * 4)[:64] for i in range(4)]
    for lines in (body, [line[:24] for line in body]):                 # 64-character lines, then short ones
        text = ("tls.key: |\n" + indent + begin + "\n" + "".join(indent + line + "\n" for line in lines)
                + indent + end + "\nnext: value\n")
        assert ids(text) == ["pem_private_key"]
        masked = secret_guard.mask(text)
        assert masked == "tls.key: |\n" + indent + "[secret:pem_private_key]\nnext: value\n", masked
        assert secret_guard.mask(masked) == masked and ids(masked) == []


# ------------------------------------------------------------------------------------------- extension
def test_a_stricter_guard_only_adds_rules_under_its_own_catalog_id():
    extra = Rule.compile("example_rule", r"(?<![A-Za-z0-9])EXAMPLE-(?P<v>[0-9]{8})", secret_guard.not_placeholder, "match")
    stricter = DEFAULT.extended([extra], catalog="secret-guard-test")
    assert [rule.id for rule in stricter.rules] == RULE_IDS + ["example_rule"]
    assert stricter.catalog == "secret-guard-test" and DEFAULT.catalog == CATALOG_ID
    assert ids("EXAMPLE-12345678", stricter) == ["example_rule"] and ids("EXAMPLE-12345678") == []
    with pytest.raises(ValueError):
        DEFAULT.extended([extra], catalog=CATALOG_ID)
    with pytest.raises(ValueError):
        DEFAULT.extended([secret_guard.RULES_V1[0]], catalog="duplicate")
    with pytest.raises(ValueError):
        Rule.compile("Bad-Id", "x", secret_guard.not_placeholder, "match")
