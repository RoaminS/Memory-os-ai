"""4.4.0, Lot 4 (contract chantier 5; arbitrages E1-E5, K3): ``memory-os-admin export-md``
(``memory_os_v4.ops.export_md``), a one-way, read-only export of a SQLite store to a Markdown file.

LEXICAL module: SQLite engines of the lexical profile only (``Config.lexical``, no model), no server over HTTP, no
marker, no skip. Groups, as in the other modules with natives (``test_logfile_440.py``):

- every system, without a store: the sealed rendering (``fixtures/export_md/render_v2.json``), determinism (hash seed,
  input order, no local time), the escape table and its properties, a structure that a memory text cannot forge, the
  fence, the mask (every field, after normalization, before the cut), selection and order (``brief.eligible``), the
  arguments, the writer (exclusive and atomic creation, refusals, ``--replace``, injected failures, a race) and
  ``BlockStore.project_names``;
- ``test_posix_*`` (POSIX only): every test that reads a store (the read-only open is refused on Windows in 4.4.0,
  ``readonly_open_unqualified_platform``), symbolic links, the 0600 mode, a volume without hard links;
- ``test_windows_*`` (Windows only): the refusal of the store read, LF bytes and the private DACL, a previous export
  held open (``file_busy``), a junction as target.

Lot 4 correction (review securite-donnees): the invisible characters are checked against an ORACLE written here
(Unicode 15.1: Default_Ignorable_Code_Point and the format characters), never against the product's own ranges; a
token cut by a variation selector or the combining grapheme joiner is masked, hidden text in variation selectors is
removed; an anchor line has labelled fields (two different anchors never give the same line); POSIX: the write is
relative to the descriptor of the inspected directory (a parent swapped by name after the inspection is refused).

Lot 4 correction codex-r1 (six blocking findings, arbitrages R1-R5): the mask applies to what the reader sees (lines
joined, soft line breaks, runs of spaces, what follows a metadata value; a final guard refuses the whole export
otherwise), checked by the exact case of the review and a property test against the test's own reader oracle; POSIX
threat model "another local account": a chain of trust of the directories (``target_parent_unsafe``), the temporary
file created relative to the directory's descriptor (``_winfs.open_at``), the published entry checked after the
publication (``published_unverified``) and a failed directory sync after it (``written_not_synced``), both
``published: true``; the read bound counts every record decoded (another project's task history included).

Lot 4 correction codex-r1 complement (four non-blocking findings of the adversarial reviews): T1, the doc and the
docstrings say what the check after the publication proves and what not (a pinned limit: out of the model, a deleted
then recreated destination is replaced unreported); T2, a previous export of ANOTHER owner in a sticky parent is never
replaced (``target_foreign``); T3, the spaces of Unicode (an oracle of category Zs written here) are spaces for the
mask; T4, a cut that removes what exempted a value masks its kept part again, never a refusal of the whole export.

The tests of the OTHER system are not collected (removed at the end of this module), never skipped. Every test runs
with HOME, the store, ops and backup directories, the token file and an EPHEMERAL ``MEMORY_V4_URL`` below its
``tmp_path`` (autouse ``isolated``, which asserts that ``OpsSettings.from_env()`` never points at the real store);
the children get ``ui_client_440.child_env`` (port 8765 refused). Credential-shaped values are built by concatenation
at run time; times are fixed UTC instants (the TZ gate).
"""
from __future__ import annotations

import ast
import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time

import pytest

import export_md_fixture_440 as golden
import ui_client_440 as ui_client
from memory_os_v4 import Config, MemoryV4, _winfs, brief, code_anchors, secret_guard, server
from memory_os_v4.blocks import BlockStore
from memory_os_v4.ops import client_fragments, export_md
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.projects import ProjectScope

WINDOWS = os.name == "nt"
REAL_HOME = Path.home()                                      # read before any test changes HOME
SRC = Path(export_md.__file__).resolve().parents[2]          # the v4/src of the tree under test
ROOT = SRC.parents[1]
FIXTURE = golden.FIXTURE
# sha256 of the fixture's bytes (export_md_fixture_440.py write), sealed with this module.
FIXTURE_SHA256 = "03fef6256caf3b605a41916cc76c0e63019b400a998606435ae4ffd3aa9cfbfa"
# The fixture of 4.4.x, never rewritten: the same snapshot, the same text but for the name of the mask's catalog.
FIXTURE_V1_SHA256 = "b186c99c05852b75493c728c5d439f4a6e95636ed6e892cc5849ecf32ada076c"
MARK = "MEMTEXT-" + "export440-" + "beef"                     # planted in memory texts and labels
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"
PASSWORD = "password=" + "Synth3tic" + "Value9"
URL_CREDENTIALS = "https://user:" + "Synth3ticPass9" + "@h.example/x"
OPENAI = "sk-" + "proj-" + "Synth3ticTestValue0nly" + "Ab12"
AWS_ID = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL"
PEM_BODY = ["MIIEv" + "Synth3ticTestValue0nlyAbCdEfGh12" + "x" * 27, "Synth3ticTestValue0nly" + "y" * 42]
TOKENS = {"github_token": GH, "credential_assignment": PASSWORD, "url_credentials": URL_CREDENTIALS,
          "openai_api_key": OPENAI, "aws_access_key_id": AWS_ID}
SECRET_VALUES = (GH, "Synth3ticValue9", "Synth3ticPass9", OPENAI, AWS_ID, PEM_BODY[0], PEM_BODY[1])
AT = golden.AT
AT_TEXT = golden.AT_TEXT
HEADING = re.compile(r"#{1,6} ")
# The oracle of "invisible" (never the product's constant): Default_Ignorable_Code_Point of Unicode 15.1
# (DerivedCoreProperties-15.1.0.txt) and the format characters (Cf) of Unicode 15.1 that are not default-ignorable.
DEFAULT_IGNORABLE_15_1 = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180D),
    (0x180E, 0x180E), (0x180F, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0x2065, 0x2065),
    (0x2066, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0000), (0xE0001, 0xE0001), (0xE0002, 0xE001F),
    (0xE0020, 0xE007F), (0xE0080, 0xE00FF), (0xE0100, 0xE01EF), (0xE01F0, 0xE0FFF),
)
CF_NOT_IGNORABLE_15_1 = ((0x0600, 0x0605), (0x06DD, 0x06DD), (0x070F, 0x070F), (0x0890, 0x0891), (0x08E2, 0x08E2),
                         (0xFFF9, 0xFFFB), (0x110BD, 0x110BD), (0x110CD, 0x110CD), (0x13430, 0x1343F))
INVISIBLE_ORACLE = frozenset(code for first, last in DEFAULT_IGNORABLE_15_1 + CF_NOT_IGNORABLE_15_1
                             for code in range(first, last + 1))


def visible_only(text: str) -> bool:
    return not any(ord(char) in INVISIBLE_ORACLE for char in text)


def pem(separator="\n") -> str:
    return separator.join(["-----BEGIN " + "RSA PRIVATE KEY-----", *PEM_BODY, "-----END " + "RSA PRIVATE KEY-----"])


# ------------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Throwaway HOME, store, ops and backup directories, token file and an ephemeral URL (never 8765)."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith("MEMORY_V4_")]:
        monkeypatch.delenv(name)
    values = {"HOME": home, "USERPROFILE": home, "MEMORY_V4_DIR": tmp_path / "store",
              "MEMORY_V4_OPS_DIR": tmp_path / "ops", "MEMORY_V4_BACKUP_DIR": tmp_path / "backups",
              "MEMORY_V4_TOKEN_FILE": tmp_path / "token",
              "MEMORY_V4_URL": f"http://127.0.0.1:{ui_client.free_port()}/mcp/"}
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    ui_client.assert_not_production(dict(os.environ))
    settings = OpsSettings.from_env()
    for directory in (settings.store_dir, settings.ops_dir, settings.backup_dir, Path.home()):
        assert directory.is_relative_to(tmp_path), directory
    assert settings.store_dir != REAL_HOME / ".memory-os-v4"
    return settings


@pytest.fixture
def served(tmp_path, monkeypatch):
    """``open_engine(path)``: a lexical SQLite engine with work state behind the server's dispatch."""
    opened = []

    def open_engine(path=None):
        engine = MemoryV4(config=Config.lexical(data_dir=str(path or tmp_path / "store"), work_state=True))
        opened.append(engine)
        monkeypatch.setattr(server, "_engine", engine)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
        return engine

    yield open_engine
    for engine in opened:
        engine.close()


def call(tool, /, **arguments):
    result = server.local_call(tool, arguments)
    assert result.get("ok") is not False, result
    return result


@contextlib.contextmanager
def legacy(monkeypatch):
    """A write as a store written before 4.4.0 holds it: the secret guard did not exist."""
    with monkeypatch.context() as patch:
        patch.setattr(secret_guard, "check", lambda *args, **kwargs: None)
        yield


def export(settings, **arguments):
    arguments.setdefault("registry", None)
    return export_md.export(settings, **arguments)


def item(item_id, text, **fields):
    return golden.item(item_id, text, **fields)


def task(task_id, title, status, **fields):
    return golden.task(task_id, title, status, **fields)


def snapshot(projects, scope="all"):
    return export_md.snapshot_from_document({"scope": scope, "projects": projects})


def view(label="alpha", labels=None, blocks=(), items=(), tasks=()):
    return {"label": label, "labels": labels or [label], "blocks": [list(pair) for pair in blocks],
            "items": list(items), "tasks": list(tasks)}


def rendered(projects, scope="all", at=AT, show_at=True):
    result = export_md.render(snapshot(projects, scope), at, show_at=show_at)
    return result.data.decode("utf-8"), result.stats


def body(text) -> str:
    """The body text of a fact as rendered (normalized, masked, cut, escaped, continuation lines)."""
    return export_md._Renderer().inline(text, line_start=True, multiline=True)


def outside_fences(text: str) -> list[str]:
    """The lines of a rendered document that are not inside a fenced block (fences included)."""
    lines, fence = [], None
    for line in text.split("\n"):
        if fence is None:
            lines.append(line)
            if re.fullmatch(r"`{3,}", line):
                fence = line
        elif line == fence:
            lines.append(line)
            fence = None
    assert fence is None, "an unclosed fence"
    return lines


def listing(directory: Path) -> dict:
    return {path.name: path.read_bytes() for path in sorted(directory.iterdir()) if path.is_file()}


def store_files(store: Path) -> dict:
    return {path.name: (path.stat().st_size, path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
            for path in sorted(store.iterdir())}


def temporaries(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir() if path.name.startswith(export_md.TEMP_PREFIX))


# ------------------------------------------------------------------------------------------- the sealed rendering
def test_render_golden_v2_is_v1_but_for_the_catalog_of_the_mask_and_the_name():
    data = FIXTURE.with_name("render_v1.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == FIXTURE_V1_SHA256
    old, new = json.loads(data), json.loads(FIXTURE.read_bytes())
    assert old["snapshot"] == new["snapshot"] and old["expected_text"].count("secret-guard-v1") == 1
    assert old["expected_text"].count("Memory OS " + "AI") == 1                       # 4.5.0 (Lot 3): the title
    assert old["expected_text"].replace("secret-guard-v1", secret_guard.CATALOG_ID).replace(
        "# Memory OS " + "AI export", export_md.TITLE) == new["expected_text"]


def test_render_golden_bytes():
    data = FIXTURE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == FIXTURE_SHA256
    document = json.loads(data)
    assert golden.fixture_bytes(document) == data and document["format"] == export_md.FORMAT
    assert document["snapshot"] == golden.snapshot_document() and document["at"] == AT_TEXT
    result = export_md.render(export_md.snapshot_from_document(document["snapshot"]),
                              export_md.parse_at(document["at"]), show_at=document["show_at"])
    assert result.data == document["expected_text"].encode("utf-8")
    assert hashlib.sha256(result.data).hexdigest() == document["expected_sha256"]
    text = result.data.decode("utf-8")
    assert not result.data.startswith(export_md.BOM) and text.split("\n", 1)[0] == export_md.MARKER
    assert text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text and "\x00" not in text
    assert not any(line.endswith((" ", "\t")) for line in text.split("\n"))
    assert visible_only(text)
    for volatile in (str(ROOT), str(Path.home()), "4.4.0", "4.3.1", "store_cut", "sha256"):
        assert volatile not in text
    assert result.stats == {"projects": 2, "counts": {"blocks": 2, "decisions": 1, "facts": 7, "tasks": 4,
                                                       "anchors": 2},
                            "excluded_sensitive": 1, "masked_fields": 0, "truncated_fields": 0, "anchors_hidden": 1}
    assert "omega" not in text and "Done task" not in text and "Private" not in text and "empty_block" not in text


def _render_in_child(tmp_path, seed: str) -> str:
    env = ui_client.child_env(tmp_path / f"child-{seed}", PYTHONHASHSEED=seed)
    code = ("import hashlib, json, sys\n"
            "from memory_os_v4.ops import export_md\n"
            "document = json.loads(open(sys.argv[1], 'rb').read())\n"
            "result = export_md.render(export_md.snapshot_from_document(document['snapshot']),\n"
            "                          export_md.parse_at(document['at']), show_at=True)\n"
            "sys.stdout.write(hashlib.sha256(result.data).hexdigest())\n")
    done = subprocess.run([sys.executable, "-B", "-c", code, str(FIXTURE)], env=env, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return done.stdout


def test_render_is_independent_of_hash_seed(tmp_path):
    expected = json.loads(FIXTURE.read_bytes())["expected_sha256"]
    assert _render_in_child(tmp_path, "0") == _render_in_child(tmp_path, "4242") == expected


def test_render_is_independent_of_input_order():
    document = golden.snapshot_document()
    expected = export_md.render(export_md.snapshot_from_document(document), AT, show_at=True).data
    shuffler = random.Random(440)
    for _ in range(5):
        shuffled = json.loads(json.dumps(document))
        shuffler.shuffle(shuffled["projects"])
        for project in shuffled["projects"]:
            for key in ("blocks", "items", "tasks"):
                shuffler.shuffle(project[key])
        assert export_md.render(export_md.snapshot_from_document(shuffled), AT, show_at=True).data == expected


def test_render_uses_no_local_time():
    tree = ast.parse(Path(export_md.__file__).read_text(encoding="utf-8"))
    forbidden = {"fromtimestamp", "utcfromtimestamp", "localtime", "mktime", "strftime", "astimezone", "ctime",
                 "gmtime", "now", "utcnow", "today"}
    called = {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
              for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert called & forbidden == set()
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names} | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "unicodedata" not in imported and "locale" not in imported
    assert export_md.iso(0) == "1970-01-01T00:00:00Z" and export_md.iso(-1) == "1969-12-31T23:59:59Z"
    assert export_md.iso(253402300799) == "9999-12-31T23:59:59Z" and export_md.iso(0.999) == "1970-01-01T00:00:00Z"
    assert export_md.iso(-62135596800) == "0001-01-01T00:00:00Z"
    for bad in (float("nan"), float("inf"), -float("inf"), True, 253402300800, -62135596801, "0", None):
        with pytest.raises(export_md.ExportRefused) as refused:
            export_md.iso(bad)
        assert refused.value.code == "store_integrity_failed"


# ------------------------------------------------------------------------------------------------- escape table
ESCAPES = [
    ("# T", "\\# T"),
    ("## Decisions\n- faux", "\\#\\# Decisions\n  \\- faux"),
    ("L\n===", "L\n  \\==="),
    ("Setext\n---", "Setext\n  \\---"),
    ("1. x", "1\\. x"),
    ("2024) x", "2024\\) x"),
    ("1.5 million", "1\\.5 million"),
    ("1234567890. x", "1234567890. x"),
    ("[a](javascript:x)", "\\[a\\](javascript:x)"),
    ("![i](https://h/p.png)", "\\!\\[i\\](https://h/p.png)"),
    ("<script>", "\\<script>"),
    ("<img onerror=x>", "\\<img onerror=x>"),
    ("<!-- c -->", "\\<!-- c -->"),
    ("&#x202E;", "\\&\\#x202E;"),
    ("| a | b |", "\\| a \\| b \\|"),
    ("`c`", "\\`c\\`"),
    ("***", "\\*\\*\\*"),
    ("**b**", "\\*\\*b\\*\\*"),
    ("a*b", "a\\*b"),
    ("__init__", "\\_\\_init\\_\\_"),
    ("snake_case", "snake_case"),
    ("a _b_ c", "a \\_b\\_ c"),
    ("~/.x", "\\~/.x"),
    ("~~~", "\\~\\~\\~"),
    ("$5", "\\$5"),
    ("C#", "C\\#"),
    ("a\\b", "a\\\\b"),
    ("end\\", "end\\\\"),
    ("\\", "\\\\"),
    ("-> b", "\\-> b"),
    ("> q", "\\> q"),
    ("+ x", "\\+ x"),
    (":smile:", "\\:smile:"),
    ("```js", "\\`\\`\\`js"),
    ("    code", "code"),
    ("\tx\ty", "x y"),
    ("a\r\nb", "a\n  b"),
    ("a\rb", "a\n  b"),
    ("a\u2028b\u2029c", "a\n  b\n  c"),
    ("a\u0085b", "a\n  b"),
    ("x\n\n\ny", "x\n  y"),
    ("a\u202eb\u200bc\ufeffd\u2066e\u00adf", "abcdef"),
    ("a\x00b", "ab"),
    ("a\x07b\x1bc\x7fd\x9be", "a\ufffdb\ufffdc\ufffdd\ufffde"),
    ("   ", "(empty)"),
    ("\u200b", "(empty)"),
    ("http://x.example/a_b", "http://x.example/a_b"),
]


@pytest.mark.parametrize("text,expected", ESCAPES)
def test_escape_table(text, expected):
    assert body(text) == expected


def test_escape_inline_values_and_titles_join_lines_without_the_line_start_rule():
    renderer = export_md._Renderer()
    assert renderer.inline("- a\n# b") == "- a \\# b"
    assert renderer.inline("x (y); id z)", meta=True) == "x \\(y\\)\\; id z\\)"
    assert renderer.inline("x (y); z") == "x (y); z"
    assert renderer.inline("1. x") == "1. x" and renderer.inline("") == "(empty)"
    assert renderer.inline(" \u200b ", empty="") == ""


ALPHABET = list("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~0123456789abZ ") + [
    "\n", "\r", "\t", "\x00", "\x07", "\u2028", "\u0085", "\u202e", "\u200b", "\ufeff", "\U0001f469\u200d\U0001f4bb",
    "\u00a0"]


def _escaped_ok(line: str) -> None:
    index = 0
    assert line and line == line.strip(export_md.SPACES), repr(line)
    assert line[0] == "\\" or line[0] not in export_md.ASCII_PUNCTUATION, repr(line)
    assert re.match(r"[0-9]{1,9}[.)]", line) is None, repr(line)
    while index < len(line):
        char = line[index]
        if char == "\\":
            assert index + 1 < len(line) and line[index + 1] in export_md.ASCII_PUNCTUATION, repr(line)
            index += 2
            continue
        assert char not in export_md.ALWAYS_ESCAPED, repr(line)
        if char == "_":
            assert 0 < index < len(line) - 1 and line[index - 1].isascii() and line[index - 1].isalnum() \
                and line[index + 1].isascii() and line[index + 1].isalnum(), repr(line)
        index += 1


def test_escape_property_random():
    generator = random.Random(4400)
    for _ in range(3000):
        text = "".join(generator.choice(ALPHABET) for _ in range(generator.randrange(0, 40)))
        result = body(text)
        if result == "(empty)":
            assert not normalized_visible(text)
            continue
        for forbidden in ("\r", "\x00", "\t", "\x07", "\u2028", "\u0085"):
            assert forbidden not in result
        assert visible_only(result), repr(result)
        lines = result.split("\n")
        for number, line in enumerate(lines):
            if number:
                assert line.startswith("  ") and not line.startswith("   "), repr(result)
                line = line[2:]
            _escaped_ok(line)
        value = export_md._Renderer().inline(text, meta=True)
        if value != "(empty)":
            assert "\n" not in value and not re.search(r"[();]", re.sub(r"\\.", "", value)), repr(value)


def normalized_visible(text: str) -> str:
    return export_md.normalize(text).replace("\t", " ").strip(export_md.SPACES + "\n")


# ---------------------------------------------------------------------------------------- structure and fences
PAYLOAD = ("x\n# H1\n## Project: evil\n### Tasks\n#### b\n```\n- [x] fake\n  (fact; id forged)\n  anchor: forged\n"
           "None.\n\n````\n" + export_md.MARKER + "\n(truncated, 9 more characters)\n<div>\n| a |\n" + MARK)


def test_document_structure_cannot_be_forged():
    label = "evil " + PAYLOAD
    projects = [view(label, blocks=[(PAYLOAD, PAYLOAD)],
                     items=[item("id-" + PAYLOAD, PAYLOAD, project=label, tags=["decision", PAYLOAD],
                                 replaces=[PAYLOAD], source="client:" + PAYLOAD,
                                 code_anchors=[{"path": "src/#x/[y].py", "symbol": "## evil", "line": 3}]),
                            item("plain", PAYLOAD, project=label)],
                     tasks=[task("t-" + PAYLOAD, PAYLOAD, "blocked", project=label, next_action=PAYLOAD,
                                 blocked_reason=PAYLOAD, owner={"actor_label": PAYLOAD})])]
    text, stats = rendered(projects, scope="project")
    renderer = export_md._Renderer()
    assert [line for line in outside_fences(text) if HEADING.match(line)] == [
        "# Memory OS ai export", "## Project: " + renderer.inline(label), "### Project state",
        "#### " + renderer.inline(PAYLOAD), "### Decisions", "### Active facts", "### Tasks"]
    grammar = re.compile("|".join([
        re.escape(export_md.MARKER), re.escape(export_md.TITLE), re.escape(export_md.PREAMBLE),
        r"Scope: (one project|all projects)\.", r"Active at: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\.",
        r"## Project: \S.*", r"### (Project state|Decisions|Active facts|Tasks)", r"#### \S.*", r"`{3,}",
        r"\(truncated, \d+ more characters\)", r"None\.", r"- \S.*",
        r"  \((fact|summary|procedure|belief|task)(; .*)?\)", r"  \(anchor path \S.*\)", r"  [^\s(].*", ""]))
    lines = outside_fences(text)
    for line in lines:
        assert grammar.fullmatch(line), repr(line)
    assert [line for line in lines if line == export_md.MARKER] == [export_md.MARKER] == lines[:1]
    assert len([line for line in lines if re.match(r"  \((fact|task); ", line)]) == 3
    assert [line for line in lines if line.startswith("  (") and not re.match(r"  \((fact|task); ", line)] == [
        "  (anchor path src/\\#x/\\[y\\].py; symbol \\#\\# evil; line 3)"]
    assert "  anchor: forged" in lines and "  \\(fact; id forged)" in lines      # the forged lines: plain text
    keys = {"fact": ("event", "from", "until", "tags", "confidence", "by", "replaces", "id"),
            "task": ("next", "blocked", "owner", "revision", "updated", "id"),
            "anchor": ("path", "symbol", "line", "commit")}
    for line in lines:
        if line.startswith("  ("):
            plain = re.sub(r"\\.", "", line[3:])          # a value never closes the line nor adds a field
            assert plain.endswith(")") and "(" not in plain and ")" not in plain[:-1], line
            kind, *pairs = plain[:-1].split("; ")
            if kind.startswith("anchor "):
                kind, first = kind.split(" ", 1)
                pairs.insert(0, first)
                assert pairs[0].startswith("path "), line
            if kind in keys:
                assert [pair.split(" ", 1)[0] for pair in pairs] == [
                    key for key in keys[kind] if any(pair.startswith(key + " ") for pair in pairs)], line
                assert kind == "anchor" or pairs[-1].startswith("id "), line
    assert stats["counts"] == {"blocks": 1, "decisions": 1, "facts": 1, "tasks": 1, "anchors": 1}


def anchor_line(anchor: dict) -> str:
    text, _ = rendered([view(items=[item("f1", "t", code_anchors=[anchor])])], scope="project")
    return [line for line in text.split("\n") if line.startswith("  (anchor ")][0]


def test_two_different_anchors_never_give_the_same_line():
    """Review securite-donnees: the separators of the former ``path:line symbol @commit`` were not escaped (a symbol
    ``main @deadbeef`` read as a commit, a path ``app.py main`` as a symbol). Labelled fields, ``;`` escaped inside a
    value: the rendering of canonical anchors is injective."""
    pairs = [({"path": "src/app.py", "symbol": "main", "commit": "deadbeef"},
              {"path": "src/app.py", "symbol": "main @deadbeef"}),
             ({"path": "src/app.py main"}, {"path": "src/app.py", "symbol": "main"}),
             ({"path": "a.py", "line": 3}, {"path": "a.py; line 3"}),
             ({"path": "a.py", "symbol": "s; commit abcdef0"}, {"path": "a.py", "symbol": "s", "commit": "abcdef0"}),
             ({"path": "a.py)", "symbol": "b"}, {"path": "a.py", "symbol": ")b"})]
    for left, right in pairs:
        assert anchor_line(left) != anchor_line(right), (left, right)
    assert anchor_line(pairs[0][0]) == "  (anchor path src/app.py; symbol main; commit deadbeef)"
    assert anchor_line(pairs[2][1]) == "  (anchor path a.py\\; line 3)"
    generator = random.Random(4401)
    pieces = ["a", "b", " ", ";", "@", "(", ")", ":", "line", "symbol", "commit", "path", "\\", "_", "#", "/", "1", "."]
    lines = {}
    for _ in range(3000):
        anchor = {"path": "".join(generator.choice(pieces) for _ in range(generator.randrange(1, 8)))}
        if generator.random() < 0.5:
            anchor["symbol"] = "".join(generator.choice(pieces) for _ in range(generator.randrange(1, 6)))
        if generator.random() < 0.3:
            anchor["line"] = generator.randrange(1, 50)
        if generator.random() < 0.3:
            anchor["commit"] = "abcdef0"
        try:
            canonical = code_anchors.normalize([anchor])[0]
        except ValueError:
            continue
        key = json.dumps(canonical, sort_keys=True)
        line = anchor_line(canonical)
        assert lines.setdefault(line, key) == key, (line, key, lines[line])
    assert len(lines) > 1000


def test_fence_is_longer_than_any_backtick_run():
    content = "a ``` b\n````````\n  ~~~\n```\n" + MARK
    text, _ = rendered([view(blocks=[("rules", "\n\n" + content + "   \n\n")])], scope="project")
    nine = "`" * 9
    assert f"#### rules\n\n{nine}\n{content}\n{nine}\n" in text
    assert export_md.fence("x\n\n") == "```\nx\n```" and export_md.fence(" \n\t\n") == ""


# ------------------------------------------------------------------------------------------------------- masking
def test_mask_applied_to_every_rendered_field():
    pem_text = pem()
    for rule, token in TOKENS.items():
        label = "proj " + token
        projects = [view(label, blocks=[("block " + token, "Block " + token), ("key", pem_text)],
                         items=[item("id " + token, "Text " + token, project=label, tags=["decision", "t " + token],
                                     replaces=["r " + token], source="client:" + token,
                                     code_anchors=[{"path": "src/" + GH + ".py", "symbol": "S." + GH}])],
                         tasks=[task("task " + token, "Title " + token, "blocked", project=label,
                                     next_action="Next " + token, blocked_reason="Why " + token,
                                     owner={"actor_label": "Owner " + token})])]
        text, stats = rendered(projects, scope="project")
        unescaped = text.replace("\\", "")
        for value in SECRET_VALUES:
            assert value not in text and value not in unescaped, (rule, value)
        assert f"[secret:{rule}]" in unescaped and "[secret:pem_private_key]" in unescaped
        # label, block name, block text, PEM block, text, tag, replaces, origin, id, title, next, why, owner, task id
        # (14 fields), and the anchor's path and symbol (2)
        assert stats["masked_fields"] == 16, (rule, stats)
        assert body("Text " + secret_guard.mask(token)) == body("Text " + token)   # idempotent on a masked text


def test_mask_runs_after_normalisation_and_before_escape():
    nul = "\x00".join(GH)
    zero_width = GH[:10] + "\u200b" + GH[10:]
    assert secret_guard.mask(nul) == "[secret:github_token]"           # 4.5.0: the NUL-free view is masked too
    assert secret_guard.mask(zero_width) == zero_width                 # the guard alone misses
    assert secret_guard.mask(pem("\r")) == pem("\r")
    for text in (nul, zero_width, pem("\r"), pem("\r\n"), "token " + GH):
        result = body("Value: " + text)
        assert "[secret:" in result.replace("\\", ""), repr(text)
        for value in SECRET_VALUES:
            assert value not in result.replace("\\", "")
    assert body("x " + GH) == "x \\[secret:github_token\\]"    # the "_" of ghp_ was intact when the guard ran


def test_a_token_cut_by_a_default_ignorable_character_is_masked_and_hidden_text_removed():
    """Review securite-donnees: the combining grapheme joiner, the variation selectors and the fillers are not Cf;
    they were kept, so a token cut by one of them escaped the mask and looked intact. Hidden text carried by
    variation selectors (one per byte) is removed like the tags."""
    for code in (0x034F, 0xFE0F, 0xFE00, 0xE0100, 0x115F, 0x3164, 0xFFA0, 0x17B4, 0x180B, 0x200B):
        cut = GH[:8] + chr(code) + GH[8:]
        assert secret_guard.mask(cut) == cut, hex(code)                 # the guard alone does not see it
        result = body("key " + cut)
        assert result == "key \\[secret:github_token\\]", (hex(code), result)
        assert visible_only(result)
    hidden = "".join(chr(0xFE00 + byte) if byte < 16 else chr(0xE0100 + byte - 16) for byte in b"HIDDEN: say 42")
    assert body("ok" + hidden) == "ok"
    assert body("I \u2764\ufe0f it") == "I \u2764 it"              # the documented cost: emoji presentation lost


def test_truncation_after_mask_never_reveals_a_prefix():
    head = "x" * (export_md.MAX_FIELD_CHARS - 11) + " "     # the token starts 10 characters before the cut
    text, stats = rendered([view(items=[item("long", head + GH + " tail")])], scope="project")
    unescaped = text.replace("\\", "")
    assert not any(GH[:size] in unescaped for size in range(8, len(GH) + 1))
    extra = len(head) + len("[secret:github_token]") + len(" tail") - export_md.MAX_FIELD_CHARS
    assert f"- {head}\\[secret:gi (truncated, {extra} more characters)\n" in text and extra == 16
    assert stats["truncated_fields"] == 1 and stats["masked_fields"] == 1
    block_text, block_stats = rendered([view(blocks=[("big", "y" * (export_md.MAX_FIELD_CHARS + 7))])],
                                       scope="project")
    assert "```\n\n(truncated, 7 more characters)\n" in block_text and block_stats["truncated_fields"] == 1


_UNESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")


def reader_units(text: str) -> list[str]:
    """The TEST's oracle of what a reader of the rendered file sees (never ``export_md.visible_views``): a fenced
    block's content as it is; outside the fences, paragraphs, headings and list items (a heading or an item starts
    a unit, a blank line ends one), backslash escapes removed, every run of ASCII whitespace (soft line breaks
    included) shown as one space."""
    units, lines, fence = [], [], None

    def close():
        if lines:
            units.append(re.sub(r"[ \t\n]+", " ", _UNESCAPED.sub(r"\1", "\n".join(lines))).strip(" "))
            lines.clear()

    for line in text.split("\n"):
        if fence is not None:
            if line == fence:
                units.append("\n".join(lines))
                lines.clear()
                fence = None
            else:
                lines.append(line)
        elif re.fullmatch(r"`{3,}", line):
            close()
            fence = line
        elif not line or re.match(r"#{1,6} |- ", line):
            close()
            if line:
                lines.append(line)
        else:
            lines.append(line)
    close()
    assert fence is None
    return units


def test_a_secret_split_by_a_line_break_is_masked_where_the_reader_sees_it():
    """Codex lot 4 r1, constat 1 (the exact case): a ``next_action`` ``password=\\nDemo12345`` escaped the mask
    (the line break) and became ``password= Demo12345`` once its lines were joined. R1: every transformation that
    changes what stands next to what (lines joined, a soft line break of a list item, TAB, runs of spaces) happens
    BEFORE the mask; a field whose joined view reveals more is rendered from it, masked, on one line."""
    value = "Demo" + "12345"
    split = "password" + "=\n" + value
    renderer = export_md._Renderer()
    assert renderer.inline(split, meta=True) == "password= \\[secret:credential_assignment\\]"
    assert renderer.masked == 1
    item_text = "Note:\n" + "token" + ":\n" + value + "x"                  # a soft line break in a list item
    spaced = "secret" + "=" + " " * 12 + value + "y"                         # a renderer shows one space
    projects = [view("P", items=[item("f1", item_text, project="P"), item("f2", spaced, project="P")],
                     tasks=[task("t1", "T", "blocked", project="P", next_action=split, blocked_reason=split,
                                 owner={"actor_label": split})])]
    text, stats = rendered(projects, scope="project")
    assert "- Note: token: \\[secret:credential_assignment\\]\n" in text
    assert "- secret= \\[secret:credential_assignment\\]\n" in text
    assert "  (task; next password= \\[secret:credential_assignment\\]; blocked password= " in text
    shown = " ".join(reader_units(text))
    assert value not in shown and value not in text and stats["masked_fields"] == 5
    for unit in reader_units(text):
        assert secret_guard.mask(unit) == unit, unit
    assert body("a\n  b") == "a\n  b" and body("password\nis long") == "password\n  is long"   # nothing to join


def test_a_value_is_masked_with_what_follows_it_on_its_line():
    """R1: a value of a metadata line is followed by ``;``, ``,`` or ``)``, which the reader sees: a URL ending in
    ``user:pass@`` is a credential there (``url_credentials`` needs a host character after ``@``), not alone. Found by
    the property test below (two neighbouring ``replaces``); masked in its field now, never left to a refusal."""
    value = "https://user:" + "Synth3ticPass9" + "@"
    assert secret_guard.mask(value) == value and secret_guard.mask(value + ")") != value + ")"
    text, stats = rendered([view(items=[item(value, "Fact.", replaces=["# " + value, "h.example/x"])],
                                 tasks=[task("t1", "T", "blocked", next_action=value, owner={"actor_label": value})])],
                           scope="project")
    assert "Synth3ticPass9" not in text and stats["masked_fields"] == 4
    assert "; id https://user:\\[secret:url_credentials\\]@)" in text
    assert "replaces \\# https://user:\\[secret:url_credentials\\]@, h.example/x;" in text
    for unit in reader_units(text):
        assert secret_guard.mask(unit) == unit, unit


def test_a_key_whose_lines_end_with_spaces_is_masked_whole():
    """R1 (the same defect, found while correcting it): the trailing spaces of a block's lines stopped the private
    key's body for the mask, and the fence removed them AFTER it: the next lines of the key were exported. They are
    removed BEFORE the mask now, in a block and in a fact's text."""
    key = "\n".join(["-----BEGIN " + "RSA PRIVATE KEY-----   ", PEM_BODY[0] + "   ", PEM_BODY[1] + "  ",
                     "-----END " + "RSA PRIVATE KEY-----"])
    text, stats = rendered([view(blocks=[("key", key)], items=[item("f1", "key:\n" + key)])], scope="project")
    for value in PEM_BODY:
        assert value not in text, value
    assert "```\n[secret:pem_private_key]\n```" in text
    assert "- key:\n  \\[secret:pem_private_key\\]\n" in text and stats["masked_fields"] == 2


def test_the_final_guard_refuses_the_whole_export_when_a_value_stays_visible(monkeypatch):
    """R1, the final guard: every view a reader has of the rendering (escapes removed, soft line breaks joined, a
    fenced block literal) must be a fixed point of ``secret_guard.mask``, otherwise the whole export is refused
    (``export_secret_visible``, fixed message, nothing written). Proven by bypassing the mask of the fields (as a
    future change could): the guard refuses; the sealed snapshot, which holds nothing to mask, still renders the
    same bytes (no false refusal)."""
    views = export_md.visible_views("- a\\_b\n  password=\n  " + "Demo12345\n\n```\nx  \\_y\n```\n\n## T\\#\n")
    assert views == ["a_b password= Demo12345", "a_b\npassword=\nDemo12345", "x  \\_y", "T#", "T#"]
    document = json.loads(FIXTURE.read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(export_md._Renderer, "field",
                      lambda self, text, multiline=False, after="": (
                          export_md.reader_lines(export_md.normalize(text)), 0))
        with pytest.raises(export_md.ExportRefused) as caught:
            rendered([view(tasks=[task("t1", "T", "open", next_action="Use " + PASSWORD)])], scope="project")
        assert caught.value.report() == {"ok": False, "code": "export_secret_visible",
                                         "error": export_md.MESSAGES["export_secret_visible"]}
        assert "Synth3ticValue9" not in json.dumps(caught.value.report())
        same = export_md.render(export_md.snapshot_from_document(document["snapshot"]), AT, show_at=True)
    assert same.data == document["expected_text"].encode("utf-8")


SPLITS = ["\n", "\r\n", "\r", "\t", "  ", " " * 9, " " * 13, "\n\n", " \n ", "\t\n", "\u2028", "\u0085", "\x00",
          "\u200b", "\u034f", "\ufe0f", "\U000e0100", "\u00ad"]
VANISHING = ("\x00", "\u200b", "\u034f", "\ufe0f", "\U000e0100", "\u00ad")          # removed by the normalization
SPLIT_SECRETS = {PASSWORD: "Synth3ticValue9", "token" + ": " + "Synth3ticValue8": "Synth3ticValue8",
                 "api_key" + " = " + "Synth3ticValue7!": "Synth3ticValue7", GH: GH, OPENAI: OPENAI, AWS_ID: AWS_ID,
                 URL_CREDENTIALS: "Synth3ticPass9", "Bearer " + "Synth3ticBearer0123456789": "Synth3ticBearer0123456789"}
FIELDS = ("label", "text", "id", "tag", "replaces", "client", "anchor_path", "anchor_symbol", "title", "next",
          "blocked", "owner", "task_id", "block_name", "block_text")
PAIRS = ("tags", "title+next", "next+blocked", "blocked+owner", "text+tag", "path+symbol", "anchor+anchor",
         "replaces2")


def _placed(field, whole=None, pair=("", "")):
    """One project with ``whole`` in one field, or ``pair`` in two neighbouring fields of a line or an item."""
    values = {"label": "P", "text": "Fact.", "id": "f1", "tags": [], "replaces": [], "source": None, "anchors": [],
              "title": "T", "next": "", "blocked": None, "owner": None, "task_id": "t1", "blocks": []}
    left, right = pair
    single = {"label": ("label", whole), "text": ("text", whole), "id": ("id", whole), "tag": ("tags", [whole]),
              "replaces": ("replaces", [whole]), "client": ("source", f"client:{whole}"),
              "anchor_path": ("anchors", [{"path": f"src/{whole}"}]),
              "anchor_symbol": ("anchors", [{"path": "src/a.py", "symbol": whole}]), "title": ("title", whole),
              "next": ("next", whole), "blocked": ("blocked", whole), "owner": ("owner", {"actor_label": whole}),
              "task_id": ("task_id", whole), "block_name": ("blocks", [(whole, "Body.")]),
              "block_text": ("blocks", [("rules", whole)])}
    double = {"tags": {"tags": [left, right]}, "title+next": {"title": left, "next": right},
              "next+blocked": {"next": left, "blocked": right},
              "blocked+owner": {"blocked": left, "owner": {"actor_label": right}},
              "text+tag": {"text": left, "tags": [right]},
              "path+symbol": {"anchors": [{"path": f"src/{left}", "symbol": right}]},
              "anchor+anchor": {"anchors": [{"path": f"src/{left}"}, {"path": f"src/{right}"}]},
              "replaces2": {"replaces": [left, right]}}
    if field in single:
        key, value = single[field]
        values[key] = value
    else:
        values.update(double[field])
    label = values["label"]
    return view(label, blocks=values["blocks"], items=[item(
        values["id"], values["text"], project=label, tags=values["tags"], replaces=values["replaces"],
        source=values["source"], code_anchors=values["anchors"])], tasks=[task(
            values["task_id"], values["title"], "blocked", project=label, next_action=values["next"],
            blocked_reason=values["blocked"], owner=values["owner"])])


def test_property_no_secret_stays_visible_once_rendered():
    """R1, property: values of the catalog cut by a line break (LF, CRLF, CR, NEL, LS), a TAB, runs of spaces, an
    invisible character, put in every rendered field, or across two neighbouring fields of a line or an item
    (anchor lines included). Whatever the place, no view a reader has (the test's own oracle) holds a value the
    guard would mask; a value whose cut vanishes (an invisible character) never appears; a single field is never
    refused (the field itself is masked as it is seen); neighbouring fields may only be refused as a whole
    (``export_secret_visible``)."""
    generator = random.Random(4402)
    refusals = 0
    for case in range(700):
        secret = generator.choice(sorted(SPLIT_SECRETS))
        cut = generator.randrange(1, len(secret))
        separator = generator.choice(SPLITS)
        noise = generator.choice(["", "x ", "- ", "# ", "1. "])
        placement = generator.choice(FIELDS + PAIRS)
        if placement in FIELDS:
            project = _placed(placement, whole=noise + secret[:cut] + separator + secret[cut:])
        else:
            project = _placed(placement, pair=(noise + secret[:cut] + separator.strip(" \t"), secret[cut:]))
        try:
            text, _ = rendered([project], scope="project")
        except export_md.ExportRefused as exc:
            assert placement in PAIRS and exc.code == "export_secret_visible", (case, placement, exc.code)
            refusals += 1
            continue
        units = reader_units(text)
        for unit in units:
            assert secret_guard.mask(unit) == unit, (case, placement, repr(separator), unit)
        if separator in VANISHING and placement in FIELDS:
            plain = _UNESCAPED.sub(r"\1", text)
            assert SPLIT_SECRETS[secret] not in plain, (case, placement, repr(separator))
    assert refusals < 700


# The ORACLE of the spaces of Unicode (never the product's constant): general category Zs of Unicode 15.1
# (UnicodeData-15.1.0.txt) but U+0020. The catalog v1 accepts only U+0020, TAB, U+00A0 and U+202F around an operator.
ZS_15_1 = ("\u00a0", "\u1680", *(chr(code) for code in range(0x2000, 0x200B)), "\u202f", "\u205f", "\u3000")
LABELS = ("password", "passwd", "passphrase", "secret", "token", "api_key", "api key", "access-key", "secret_key",
          "private key", "apikey", "mot de passe", "jeton", "jeton d\u2019acc\u00e8s", "cl\u00e9 API")
OPERATORS = ("=", ":", ":=", "=>", "\uff1a", "\uff1d")
AS_SPACE = {ord(char): " " for char in ZS_15_1}


def test_the_spaces_of_unicode_are_spaces_for_the_mask():
    """Relecture masque PB-2 (complement T3): R1 masks what the reader sees, and a reader sees a space of Unicode
    (U+2003, U+3000...) as a space, which the catalog v1 does not accept around an operator: ``mot de passe`` EM
    SPACE ``:`` IDEOGRAPHIC SPACE ``<value>`` was exported in clear. In a text in a line they become U+0020 BEFORE the
    mask; a block stays literal, but is also masked with them as U+0020 and, when that view reveals more, rendered
    from it, masked. A sane text stays readable (U+0020 in a line, literal in a block)."""
    value = "Synth3tic" + "Value9"
    assert len(ZS_15_1) == 16
    exact = "mot de passe" + "\u2003:\u3000" + value
    assert secret_guard.mask(exact) == exact                       # the guard alone does not see it (catalog v1)
    assert body(exact) == "mot de passe : \\[secret:credential_assignment\\]"
    renderer = export_md._Renderer()
    for index, space in enumerate(ZS_15_1):
        for number, label in enumerate(LABELS):
            operator = OPERATORS[(index + number) % len(OPERATORS)]
            assert secret_guard.mask(f"{label} {operator} {value}") != f"{label} {operator} {value}", label
            around = (space + operator + space, space + operator, operator + space)[(index + number) % 3]
            text = label + around + value
            for shown in (body(text), renderer.inline(text, meta=True), renderer.inline("Why: " + text)):
                assert value not in shown.replace("\\", "") and "[secret:" in shown.replace("\\", ""), (
                    hex(ord(space)), label, shown)
            block, _ = rendered([view(blocks=[("rules", "Rule:\n" + text)])], scope="project")
            assert value not in block and "[secret:credential_assignment]" in block, (hex(ord(space)), label)
        inside = "mot" + space + "de" + space + "passe" + space + "=" + space + value          # inside the label too
        bearer = "Authorization: Bearer" + space + "Synth3ticBearer0123456789"
        assert body(inside) == "mot de passe = \\[secret:credential_assignment\\]"
        assert body(bearer) == "Authorization: Bearer \\[secret:bearer_token\\]", hex(ord(space))
        sane = "Le vendredi" + space + ": d\u00e9ploiement" + space + space + "du lot" + space
        assert body(sane) == "Le vendredi : d\u00e9ploiement du lot" == renderer.inline(sane, meta=True)
        kept, _ = rendered([view(blocks=[("rules", sane + "\nnext")])], scope="project")
        assert "```\nLe vendredi" + space + ": d\u00e9ploiement" + space + space + "du lot\nnext\n```" in kept
    # Every rendered field, as the property test places a value: no view a reader has holds a value to mask.
    for index, field in enumerate(FIELDS):
        for number, space in enumerate(ZS_15_1):
            label = LABELS[(index + number) % len(LABELS)]
            text, _ = rendered([_placed(field, whole=label + space + ":" + space + value)], scope="project")
            assert value not in _UNESCAPED.sub(r"\1", text), (field, hex(ord(space)))
            for unit in reader_units(text):
                seen = unit.translate(AS_SPACE)                     # a reader sees a space of Unicode as one
                assert secret_guard.mask(seen) == seen, (field, hex(ord(space)), unit)
    # A block whose second view reveals more is rendered from it (its spaces of Unicode then U+0020), masked once.
    text, stats = rendered([view(blocks=[("rules", "Note\u3000: ok\npassword\u2009=\u2009" + value)])], scope="project")
    assert "```\nNote : ok\npassword = [secret:credential_assignment]\n```" in text and stats["masked_fields"] == 1
    # The final guard reads a fenced block with its spaces of Unicode as U+0020 too.
    assert export_md.visible_views("```\na\u3000b\n```\n") == ["a\u3000b", "a b"]
    with pytest.raises(export_md.ExportRefused) as caught:
        export_md.guard_visible("```\npassword\u3000=\u3000" + value + "\n```\n")
    assert caught.value.code == "export_secret_visible"


def test_a_cut_never_reveals_a_value_nor_refuses_the_export():
    """Relecture masque NB-1 (complement T4): the cut at ``MAX_FIELD_CHARS`` removed the ``(`` right after a value
    (a call for ``generic_ok``, which the write guard accepts): the kept part became a credential, and the final
    guard refused the WHOLE export (``export_secret_visible``) for that one field. The kept part is masked again, as
    the field shows it (its lines joined, followed by the truncation suffix), until a fixed point: the export is
    accepted and the value masked, in a fact, a title, a metadata value and a block; a key of fixed length that the
    cut makes look complete (``AKIA`` and 20 characters cut after 16) is masked; a secret cut by the limit stays
    masked (never a prefix)."""
    value = "Synth3tic" + "Value9"
    limit = export_md.MAX_FIELD_CHARS
    exact = "y" * (limit - len(" password=" + value)) + " password=" + value + "(x)"       # the reviewer's exact case
    assert exact.index("(") == limit and secret_guard.mask(exact) == exact and not secret_guard.DEFAULT.matches(exact)
    projects = [view("P", items=[item("f1", exact, project="P")], blocks=[("rules", exact)],
                     tasks=[task("t1", exact, "blocked", project="P", next_action=exact, blocked_reason=exact)])]
    text, stats = rendered(projects, scope="project")
    assert value not in text and stats["truncated_fields"] == 5 and stats["masked_fields"] == 5
    masked = " password=\\[secret:credential_assignment\\] (truncated, 3 more characters)"
    assert "- " + "y" * (limit - len(" password=" + value)) + masked + "\n" in text
    assert "y" + masked + "; blocked " in text and "y" + masked + "; revision 1;" in text
    assert "- Blocked: " + "y" * (limit - len(" password=" + value)) + masked + "\n" in text
    assert " password=[secret:credential_assignment]\n```\n\n(truncated, 3 more characters)\n" in text
    for unit in reader_units(text):
        assert secret_guard.mask(unit) == unit, unit[-120:]
    index = "y" * (limit - len(" api_key=" + value)) + " api_key=" + value + "[0]"
    assert body(index).endswith(" api_key=\\[secret:credential_assignment\\] (truncated, 3 more characters)")
    split = "y" * (limit - len(" token:\n" + value)) + " token:\n" + value + "(x)"     # the reader joins the lines
    assert body(split).endswith("y token: \\[secret:credential_assignment\\] (truncated, 3 more characters)")
    assert "\n" not in body(split)
    key = "AK" + "IA" + "SYNTH3TIC" + "TEST0NL" + "WXYZ"                           # 24 characters: not a key id
    assert secret_guard.mask(key) == key
    shown = body("y" * (limit - 21) + " " + key)
    assert key[:20] not in shown and shown.endswith(" \\[secret:aws_access_key_id\\] (truncated, 4 more characters)")
    straddling = "y" * (limit - len(" password=") - 5) + " password=" + value + " tail"
    shown = body(straddling)
    assert shown.endswith(" password=\\[secr (truncated, 30 more characters)"), shown[-80:]
    assert not any(value[:size] in shown for size in range(3, len(value) + 1))
    for shift in range(-3, 4):                       # the ``(`` around the limit: never a refusal, never a value
        text = "y" * (limit - len(" password=" + value) + shift) + " password=" + value + "(x)"
        result, _ = rendered([view(items=[item("f1", text)], blocks=[("rules", text)])], scope="project")
        for unit in reader_units(result):
            assert secret_guard.mask(unit) == unit, (shift, unit[-120:])
        assert (value in result) == (shift < 0), shift      # kept with its ``(``: a call, shown as the catalog says


# ------------------------------------------------------------------------------------------- selection and order
def test_sections_selection_and_order():
    utc = golden.utc
    items = [
        item("z-decision", "Decision Z.", tags=["DeCiSiOn"], event=utc(2026, 5, 1)),
        item("a-tie", "Tie A.", event=utc(2026, 4, 1)), item("b-tie", "Tie B.", event=utc(2026, 4, 1)),
        item("first", "First.", event=utc(2026, 1, 1)),
        item("k-summary", "Summary.", kind="summary"), item("k-procedure", "Procedure.", kind="procedure"),
        item("k-belief", "Belief.", kind="belief"),
        item("x-sensitive", "Sensitive.", tags=["sensitive"]),
        item("x-sensitive-expired", "Sensitive and expired.", tags=["sensitive"], valid_until=utc(2026, 2, 1)),
        item("x-replaced", "Replaced.", invalidated_by="first"),
        item("x-closed", "Closed but valid until later.", invalidated_by="first", valid_until=utc(2027, 1, 1)),
        item("x-expired", "Expired.", valid_until=AT), item("x-future", "Future.", valid_from=AT + 1),
        item("x-deleted", "Deleted.", deleted=True),
    ]
    tasks = [task("t-open-2", "Open two", "open", created="2026-03-02T00:00:00+00:00"),
             task("t-open-1", "Open one", "open", created="2026-03-01T00:00:00+00:00"),
             task("t-blocked", "Blocked", "blocked", created="2026-04-01T00:00:00+00:00"),
             task("t-done", "Done", "done")]
    projects = [view("zeta", items=[item("zz", "Zeta fact.", project="zeta")]),
                view("Alpha", items=[{**record, "project": "Alpha"} for record in items],
                     tasks=[{**record, "project": "Alpha"} for record in tasks], blocks=[("rules", "R.")]),
                view("beta", items=[item("expired-only", "Gone.", project="beta", valid_until=AT - 1)])]
    text, stats = rendered(projects)
    assert [line[len("## Project: "):] for line in text.split("\n") if line.startswith("## ")] == ["Alpha", "zeta"]
    alpha = text[text.index("## Project: Alpha"):text.index("## Project: zeta")]
    decisions = alpha[alpha.index("### Decisions"):alpha.index("### Active facts")]
    facts = alpha[alpha.index("### Active facts"):alpha.index("### Tasks")]
    ids = re.compile(r"; id ([^)]+)\)$", re.M)
    assert ids.findall(decisions) == ["z-decision"]
    assert ids.findall(facts) == ["first", "k-belief", "k-procedure", "k-summary", "x-closed", "a-tie", "b-tie"]
    assert re.findall(r"^- (\w+): ", alpha[alpha.index("### Tasks"):], re.M) == ["Blocked", "Open", "Open"]
    assert ids.findall(alpha[alpha.index("### Tasks"):]) == ["t-blocked", "t-open-1", "t-open-2"]
    scope = ProjectScope("Alpha", ("Alpha",))
    for record in projects[1]["items"]:
        shown = export_md.item_from_record(record)
        assert (f"; id {shown.id})" in alpha) == brief.eligible(shown, scope, AT), shown.id
    assert stats["excluded_sensitive"] == 1 and stats["projects"] == 2
    one, _ = rendered([view("beta", items=[item("expired-only", "Gone.", project="beta", valid_until=AT - 1)])],
                      scope="project")
    assert one.count("None.") == 4 and "Scope: one project." in one
    empty, empty_stats = rendered([], show_at=False)
    assert "Active at" not in empty and empty_stats["projects"] == 0 and "## " not in empty


def test_snapshot_refuses_malformed_records():
    good = item("ok", "Fine.")
    for change in ({"event_time": float("nan")}, {"event_time": True}, {"event_time": 1e300}, {"tags": "x"},
                   {"tags": [1]}, {"text": 3}, {"kind": "episode"}, {"deleted": 0}, {"valid_until": "2026"},
                   {"replaces": None}, {"confidence": "high"}, {"source": 1}, {"invalidated_by": 2}):
        with pytest.raises(export_md.ExportRefused) as refused:
            snapshot([view(items=[{**good, **change}])])
        assert refused.value.code == "store_integrity_failed", change
    for change in ({"status": "later"}, {"title": None}, {"revision": "1"}, {"created_at": "2026-01-01T00:00:00"},
                   {"updated_at": "2026-01-01T00:00:00+01:00"}, {"owner": "me"}, {"blocked_reason": 3}):
        with pytest.raises(export_md.ExportRefused):
            snapshot([view(tasks=[{**task("t", "T", "open"), **change}])])
    with pytest.raises(export_md.ExportRefused):
        snapshot([view(items=[item("elsewhere", "X.", project="other")])])


# --------------------------------------------------------------------------------------------- arguments
def test_cli_arguments_are_checked_before_anything(isolated, tmp_path):
    out = str(tmp_path / "MEMORY.md")
    for arguments in ({}, {"project": "P", "all_projects": True}, {"project": "*"}, {"project": ""},
                      {"project": "a\nb"}, {"project": "x" * 513}, {"project": 3}, {"project": "P", "replace": True},
                      {"all_projects": True, "output": ""}, {"all_projects": True, "output": None}):
        report = export(isolated, **{"output": out, **arguments})
        assert report["code"] == "invalid_arguments" and export_md.exit_status(report) == 2, arguments
    for at in ("tomorrow", "2026-13-01", "1969-12-31T23:59:59Z", "", 5):
        report = export(isolated, project="P", output=out, at=at)
        assert report["code"] == "invalid_time" and export_md.exit_status(report) == 1, at
    assert export_md.parse_at("2026-12-12") == export_md.parse_at("2026-12-12T01:00:00+01:00") == AT
    assert export_md.valid_project("P") and not export_md.valid_project("*")
    assert export(isolated, project="P", output=out)["code"] == "store_missing"
    assert not (tmp_path / "MEMORY.md").exists() and not isolated.store_dir.exists()
    assert export_md.exit_status({"ok": True}) == 0


# ---------------------------------------------------------------------------------------------------- the writer
DATA = (export_md.MARKER + "\n# Memory OS ai export\n\nbody " + MARK + "\n").encode("utf-8")


def write(output, data=DATA, *, forbidden=(), replace=False) -> bool:
    target = export_md.inspect_target(output, forbidden, replace=replace)
    return export_md.commit(target, data, forbidden, replace=replace)


def refused(code, action, *args, **kwargs):
    with pytest.raises(export_md.ExportRefused) as caught:
        action(*args, **kwargs)
    assert caught.value.code == code, caught.value.code
    assert MARK not in json.dumps(caught.value.report())
    return caught.value


def test_writer_creates_exclusively_and_atomically(tmp_path):
    directory = tmp_path / "repo"
    directory.mkdir()
    assert write(directory / "MEMORY.md") is False
    assert listing(directory) == {"MEMORY.md": DATA} and temporaries(directory) == []
    refused("target_exists", write, directory / "MEMORY.md", b"other")
    assert listing(directory) == {"MEMORY.md": DATA}
    nested = directory / "sub" / ".." / "OTHER.md"
    (directory / "sub").mkdir()
    write(nested)
    assert (directory / "OTHER.md").read_bytes() == DATA


def test_writer_refusals(tmp_path, isolated):
    directory = tmp_path / "repo"
    directory.mkdir()
    foreign = directory / "MEMORY.md"
    foreign.write_bytes(b"# my own notes\n")
    before = (foreign.read_bytes(), foreign.stat().st_mtime_ns)
    refused("target_exists", write, foreign)
    refused("target_foreign", write, foreign, replace=True)
    almost = directory / "ALMOST.md"
    almost.write_bytes(export_md.MARKER.encode() + b" trailing\n")
    refused("target_foreign", write, almost, replace=True)
    (directory / "dir.md").mkdir()
    refused("target_not_regular", write, directory / "dir.md")
    refused("target_not_regular", write, directory / "dir.md", replace=True)
    linked = directory / "LINKED.md"
    linked.write_bytes(DATA)
    os.link(linked, directory / "second-name.md")
    refused("target_linked", write, linked, replace=True)
    refused("target_parent_missing", write, directory / "missing" / "MEMORY.md")
    refused("target_not_regular", write, directory / "..")
    forbidden = export_md.forbidden_locations(isolated)
    for location in forbidden:
        (location / "deeper").mkdir(parents=True)
        refused("target_forbidden_location", write, location / "MEMORY.md", forbidden=forbidden)
        refused("target_forbidden_location", write, location / "deeper" / "MEMORY.md", forbidden=forbidden)
        variant = location.parent / location.name.upper()
        if variant.exists():                         # a case-insensitive volume: the same directory, refused too
            refused("target_forbidden_location", write, variant / "MEMORY.md", forbidden=forbidden)
        assert not (location / "MEMORY.md").exists()
    assert (foreign.read_bytes(), foreign.stat().st_mtime_ns) == before
    assert temporaries(directory) == []


def test_writer_replace_only_a_previous_export(tmp_path, monkeypatch):
    directory = tmp_path / "repo"
    directory.mkdir()
    target = directory / "MEMORY.md"
    for previous in (DATA, DATA.replace(b"\n", b"\r\n"), export_md.BOM + DATA, export_md.MARKER.encode()):
        target.write_bytes(previous)
        assert write(target, b"new " + MARK.encode(), replace=True) is True
        assert target.read_bytes() == b"new " + MARK.encode()
        target.write_bytes(previous)
        write(target, DATA, replace=True)
        assert target.read_bytes() == DATA and temporaries(directory) == []
    plan = export_md.inspect_target(target, replace=True)
    target.write_bytes(DATA + b"changed\n")                    # changed between the inspection and the commit
    refused("target_changed", export_md.commit, plan, b"x", replace=True)
    assert target.read_bytes() == DATA + b"changed\n"
    plan = export_md.inspect_target(target, replace=True)
    if WINDOWS:
        original = _winfs.replace

        def racing(source, destination, *, before=None):
            Path(destination).write_bytes(DATA + b"raced\n")      # after the second inspection, before the swap
            return original(source, destination, before=before)

        monkeypatch.setattr(_winfs, "replace", racing)
    else:
        original = export_md._swap                         # POSIX: the swap relative to the directory's descriptor

        def racing(directory, source, name, before):
            target.write_bytes(DATA + b"raced\n")
            return original(directory, source, name, before)

        monkeypatch.setattr(export_md, "_swap", racing)
    refused("target_changed", export_md.commit, plan, b"x", replace=True)
    assert target.read_bytes() == DATA + b"raced\n" and temporaries(directory) == []


def _fail(*args, **kwargs):
    raise OSError(errno.EIO, "injected")


@pytest.mark.parametrize("where", ["write", "short", "fsync", "create", "replace", "mkstemp"])
def test_writer_failure_leaves_no_partial_file(tmp_path, monkeypatch, where):
    directory = tmp_path / "repo"
    directory.mkdir()
    target = directory / "MEMORY.md"
    replace = where == "replace"
    if replace:
        target.write_bytes(DATA)
    plan = export_md.inspect_target(target, replace=replace)
    with monkeypatch.context() as patch:
        if where == "write":
            patch.setattr(os, "write", _fail)
        elif where == "short":
            patch.setattr(os, "write", lambda fd, data: 0)
        elif where == "fsync":
            patch.setattr(os, "fsync", _fail)
        elif where == "create":
            patch.setattr(os, "rename" if WINDOWS else "link", _fail)
        elif where == "replace":
            patch.setattr(_winfs if WINDOWS else export_md, "replace" if WINDOWS else "_swap", _fail)
        else:                       # the creation of the temporary file (POSIX: relative to the directory, R2 (b))
            patch.setattr(_winfs, "mkstemp" if WINDOWS else "open_at", _fail)
        caught = refused("write_failed", export_md.commit, plan, b"new data", replace=replace)
    assert "OSError" in caught.report()["error"] and "injected" not in caught.report()["error"]
    assert listing(directory) == ({"MEMORY.md": DATA} if replace else {}) and temporaries(directory) == []


def test_writer_race_target_created_before_commit(tmp_path, monkeypatch):
    directory = tmp_path / "repo"
    directory.mkdir()
    target = directory / "MEMORY.md"
    plan = export_md.inspect_target(target)
    hook = "mkstemp" if WINDOWS else "open_at"             # POSIX: the temporary file is created relative (R2 (b))
    original = getattr(_winfs, hook)

    def concurrent(*args, **kwargs):
        made = original(*args, **kwargs)
        target.write_bytes(b"concurrent " + MARK.encode())     # created after the second inspection
        return made

    monkeypatch.setattr(_winfs, hook, concurrent)
    refused("target_exists", export_md.commit, plan, DATA)
    assert target.read_bytes() == b"concurrent " + MARK.encode() and temporaries(directory) == []


def test_block_project_names_matches_all(tmp_path):
    blocks = BlockStore(tmp_path / "blocks.jsonl")
    blocks.set("user_profile", "Global profile.", scope="global")
    blocks.set("rules", "Global rules.", scope="global")
    blocks.set("rules", "P rules.", project="P")
    blocks.set("state", "P state.", project="P")
    blocks.set("state", "Alias state.", project="alias")
    blocks.set("other", "Q other.", project="Q")
    assert blocks.project_names("P") == {"rules", "state"} and blocks.project_names("nothing") == set()
    scope = ProjectScope("prj", ("prj", "alias"))
    assert blocks.project_names(scope) == {"state"}
    for project in ("P", "Q", scope):
        values = blocks.all(project=project)
        own = {name: block.text for (target, name), block in blocks._blocks.items()
               if target in getattr(project, "labels", (project,))}
        assert {name: values[name] for name in blocks.project_names(project)} == own
    for bad in (None, "*"):
        with pytest.raises(ValueError):
            blocks.project_names(bad)


def test_unicode_ranges_are_explicit_and_cover_unicode_15_1_format_characters():
    # The format characters (Cf) of Unicode 15.1, pinned here: the export never asks unicodedata (its tables change
    # with the Python version, the bytes would too).
    cf_15_1 = [0xAD, *range(0x600, 0x606), 0x61C, 0x6DD, 0x70F, 0x890, 0x891, 0x8E2, 0x180E, *range(0x200B, 0x2010),
               *range(0x202A, 0x202F), *range(0x2060, 0x2065), *range(0x2066, 0x2070), 0xFEFF, *range(0xFFF9, 0xFFFC),
               0x110BD, 0x110CD, *range(0x13430, 0x13440), *range(0x1BCA0, 0x1BCA4), *range(0x1D173, 0x1D17B),
               0xE0001, *range(0xE0020, 0xE0080)]
    for code in cf_15_1:
        assert export_md.normalize("a" + chr(code) + "b") == "ab", hex(code)
    for code in [*range(0x01, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20), *range(0x7F, 0x85), *range(0x86, 0xA0), 0xD800,
                 0xDFFF, 0xFFFE, 0xFFFF]:
        assert export_md.normalize("a" + chr(code) + "b") == "a\ufffdb", hex(code)
    # The list shared with the client fragments: refused in a fragment, never left as it is in an export.
    assert export_md.FORBIDDEN_RANGES is client_fragments.FORBIDDEN_RANGES
    for first, last in client_fragments.FORBIDDEN_RANGES:
        for code in range(first, last + 1):
            if code not in (0x09, 0x0A):
                assert export_md.normalize("a" + chr(code) + "b") != "a" + chr(code) + "b", hex(code)
    assert export_md.normalize("a\r\nb\rc\x85d\u2028e\u2029f\tg\x00h") == "a\nb\nc\nd\ne\nf\tgh"
    assert export_md.normalize("\u00e9\u6f22\u5b57\U0001f469\u200d\U0001f4bb") == "\u00e9\u6f22\u5b57\U0001f469\U0001f4bb"
    # Review securite-donnees: every default-ignorable code point of the ORACLE disappears (not only the Cf ones), and
    # the product's list of them is the one that code anchors refuse.
    for first, last in DEFAULT_IGNORABLE_15_1:
        for code in range(first, last + 1):
            assert export_md.normalize("a" + chr(code) + "b") == "ab", hex(code)
    assert export_md.IGNORABLE_RANGES is code_anchors.IGNORABLE_RANGES
    for code in (0x00A0, 0x00E9, 0x0300, 0x200A, 0x2010, 0x3000, 0xFE10, 0xFFEF, 0x1F469, 0xE1000):  # neighbours kept
        assert export_md.normalize("a" + chr(code) + "b") == "a" + chr(code) + "b", hex(code)


def test_the_doc_states_the_format_and_holds_no_finding():
    doc = (ROOT / "v4" / "docs" / "EXPORT_MD_v1.md").read_text(encoding="utf-8")
    assert secret_guard.DEFAULT.scan_text(doc) == []
    for phrase in (export_md.MARKER, export_md.FORMAT, "readonly_open_unqualified_platform", "--replace", "--at",
                   "0600", "brief.eligible", "code_anchors.render", "anchors_hidden"):
        assert phrase in doc, phrase
    for code in export_md.MESSAGES:
        assert f"`{code}`" in doc, code
    for constant in ("MAX_FIELD_CHARS", "MAX_READ_BYTES", "MAX_EXPORT_BYTES"):
        assert constant in doc
    # Codex lot 4 r1 (non-blocking): the Windows tests are provided, never run; the threat model and its limits (R2).
    flat = " ".join(doc.split())
    assert "tested on Windows" not in flat and "tests provided, Windows run pending" in flat
    for phrase in ("another local account", "ACLs are not inspected", "bind mount", "`published`: true",
                   "every version of every task of every project"):
        assert phrase in flat, phrase
    # Complement T1 (relecture ecrivain NB-1): out of the model, the check after the publication detects SOME
    # substitutions, without a guarantee; a link count of 0 proves nothing about the object replaced; NFS, overlayfs.
    for phrase in ("In the threat model (another account), a swap between the last check and `os.replace` is "
                   "impossible (the chain of trust)", "some substitutions are detected after the fact "
                   "(`published_unverified`), without a guarantee", "a link count of 0 does not prove that the "
                   "object replaced is the previous export", "On NFS (a \"silly rename\") or overlayfs"):
        assert phrase in flat, phrase
    for claim in ("never hidden", "it is the object replaced", "is always detected"):
        assert claim not in flat, claim
    # Complements T3 and T4: the spaces of Unicode are spaces for the mask; the cut masks its kept part again.
    for phrase in ("U+1680, U+2000-U+200A, U+202F, U+205F, U+3000", "masked again", "until a fixed point"):
        assert phrase in flat, phrase
    operations = " ".join((ROOT / "v4" / "docs" / "OPERATIONS.md").read_text(encoding="utf-8").split())
    for phrase in ('`"published": true`', "`written_not_synced`", "`published_unverified`", "`target_parent_unsafe`"):
        assert phrase in operations, phrase


# ------------------------------------------------------------------------------------------------ POSIX: stores
def _seed(served, monkeypatch, *, secrets=True):
    """A lexical store: anchors, a decision, kinds, an episode, a document, sensitive, project and global blocks,
    tasks (open, blocked, done), a second project; with ``secrets``, values written as before 4.4.0 (no guard)."""
    engine = served()
    call("memory_add_facts", project="P", request_id="facts", facts=[
        {"text": "Billing uses the blue cluster " + MARK + ".", "item_id": "p-decision", "tags": ["decision"],
         "event_time": "2026-03-01T09:00:00Z",
         "code_anchors": [{"path": "src/billing/service.py", "symbol": "Billing.run", "line": 42,
                           "commit": "0123abcd"}]},
        {"text": "The deploy runs on Fridays.", "item_id": "p-fact", "event_time": "2026-02-01T09:00:00Z"},
        {"text": "Run migrations first.", "item_id": "p-procedure", "kind": "procedure",
         "event_time": "2026-01-01T09:00:00Z"},
        {"text": "Private detail " + MARK + ".", "item_id": "p-sensitive", "tags": ["sensitive"],
         "event_time": "2026-01-02T09:00:00Z"}])
    call("memory_add_facts", project="Q", request_id="facts-q", facts=[
        {"text": "Q has one fact.", "item_id": "q-fact", "event_time": "2026-01-03T09:00:00Z"}])
    engine.add_episode("Episode text " + MARK + ".", project="P", item_id="p-episode")
    engine.add_document("doc.md", "Document text " + MARK + ".", project="P")
    call("memory_block_set", project="P", name="project_state", text="State of P " + MARK + ".", request_id="b1")
    call("memory_block_set", scope="global", name="user_profile", text="GLOBAL PROFILE " + MARK, request_id="b2")
    opened = call("memory_task_create", project="P", request_id="t1", title="Open task " + MARK,
                  next_action="Review")
    blocked = call("memory_task_create", project="P", request_id="t2", title="Blocked task", next_action="Wait")
    call("memory_task_update", project="P", request_id="t2u", task_id=blocked["task_id"],
         expected_etag=blocked["etag"], reason="blocked", patch={"status": "blocked", "blocked_reason": "Needs ops"})
    done = call("memory_task_create", project="P", request_id="t3", title="Done task " + MARK, next_action="x")
    call("memory_task_update", project="P", request_id="t3u", task_id=done["task_id"], expected_etag=done["etag"],
         reason="finished", patch={"status": "done", "resolution": "ok"},
         evidence=[{"type": "artifact", "ref": "ci"}])
    if secrets:
        with legacy(monkeypatch):
            call("memory_add_facts", project="P", request_id="legacy", facts=[
                {"text": "Legacy token " + GH, "item_id": "p-legacy", "event_time": "2026-02-02T09:00:00Z"}])
            call("memory_block_set", project="P", name="working_rules", text=pem(), request_id="b3")
            call("memory_task_create", project="P", request_id="t4", title="Rotate", next_action="Use " + PASSWORD)
    return engine, {"open": opened["task_id"], "blocked": blocked["task_id"], "done": done["task_id"]}


def test_posix_store_export_end_to_end(served, monkeypatch, isolated, tmp_path):
    engine, tasks = _seed(served, monkeypatch)
    engine.close()
    store = isolated.store_dir
    before = store_files(store)
    assert sorted(before) == ["store.sqlite3", "writer.lock"]
    output = tmp_path / "MEMORY.md"
    report = export(isolated, project="P", output=str(output), at=AT_TEXT, apply=True)
    assert report["ok"] and report["mode"] == "written" and report["replaced"] is False, report
    text = output.read_text(encoding="utf-8")
    assert hashlib.sha256(output.read_bytes()).hexdigest() == report["sha256"] and report["bytes"] == len(
        output.read_bytes())
    assert "Billing uses the blue cluster " + MARK in text
    assert "  (anchor path src/billing/service.py; symbol Billing.run; line 42; commit 0123abcd)" in text
    assert "Legacy token \\[secret:github_token\\]" in text and GH not in text
    assert "\n[secret:pem_private_key]\n" in text                        # the block: fenced, literal
    assert "Use password=\\[secret:credential_assignment\\]" in text and "Synth3ticValue9" not in text
    for absent in ("GLOBAL PROFILE", "Private detail", "Episode text", "Document text", "Done task",
                   tasks["done"], "## Project: Q"):
        assert absent not in text, absent
    assert text.index("Blocked: Blocked task") < text.index("Open: Open task") and "blocked Needs ops" in text
    assert report["counts"] == {"blocks": 2, "decisions": 1, "facts": 3, "tasks": 3, "anchors": 1}
    assert report["excluded_sensitive"] == 1 and report["masked_fields"] == 3 and report["anchors_hidden"] == 0
    assert report["store_cut"]["item_versions"] >= 7 and report["at"] == AT_TEXT and report["projects"] == 1
    assert store_files(store) == before                                 # nothing written, no -wal/-shm created
    everything = tmp_path / "ALL.md"
    report = export(isolated, all_projects=True, output=str(everything), at=AT_TEXT, apply=True)
    assert report["ok"] and report["projects"] == 2 and "## Project: Q" in everything.read_text(encoding="utf-8")
    assert "Scope: all projects." in everything.read_text(encoding="utf-8")
    assert stat.S_IMODE(everything.stat().st_mode) == 0o600 and store_files(store) == before


def test_posix_preview_writes_nothing_and_matches_apply(served, monkeypatch, isolated, tmp_path):
    engine, _ = _seed(served, monkeypatch)
    engine.close()
    directory = tmp_path / "repo"
    directory.mkdir()
    output = directory / "MEMORY.md"
    preview = export(isolated, project="P", output=str(output), at=AT_TEXT)
    assert preview["ok"] and preview["mode"] == "preview" and listing(directory) == {}
    assert sorted(path.name for path in directory.iterdir()) == []
    written = export(isolated, project="P", output=str(output), at=AT_TEXT, apply=True)
    assert written["sha256"] == preview["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert export(isolated, project="P", output=str(output), at=AT_TEXT, apply=True)["code"] == "target_exists"
    again = export(isolated, project="P", output=str(output), at=AT_TEXT, apply=True, replace=True)
    assert again["replaced"] is True and again["target"] == "previous_export" and again["sha256"] == preview["sha256"]
    assert sorted(path.name for path in directory.iterdir()) == ["MEMORY.md"]


def test_posix_export_is_byte_stable_across_reads_and_access_flush(served, monkeypatch, isolated, tmp_path):
    engine, _ = _seed(served, monkeypatch)
    engine.close()
    first = export(isolated, all_projects=True, output=str(tmp_path / "A.md"), at=AT_TEXT, apply=True)
    engine = served()
    assert call("memory_search", query="billing cluster deploy", project="P")["hits"]
    engine.flush()
    engine.close()
    second = export(isolated, all_projects=True, output=str(tmp_path / "B.md"), at=AT_TEXT, apply=True)
    # 4.5.0 (Lot 3): the access flush wrote its counts, and no version of an item any more.
    with contextlib.closing(sqlite3.connect(isolated.store_dir / "store.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM store_metadata WHERE key LIKE 'access:%'").fetchone()[0] > 0
    assert second["store_cut"]["item_versions"] == first["store_cut"]["item_versions"]
    assert (tmp_path / "A.md").read_bytes() == (tmp_path / "B.md").read_bytes()


def test_posix_insertion_order_does_not_matter(served, monkeypatch, isolated, tmp_path):
    from memory_os_v4 import work_state

    facts = [{"text": f"Fact number {i}.", "item_id": f"f{i}", "event_time": f"2026-01-0{1 + i % 3}T00:00:00Z"}
             for i in range(6)]
    blocks = [("project_state", "State."), ("working_rules", "Rules.")]
    monkeypatch.setattr(work_state, "stamp", lambda: "2026-02-01T00:00:00+00:00")
    tasks = [("00000000-0000-4000-8000-00000000000" + str(i), f"Task {i}") for i in range(3)]
    outputs = []
    for name, order in (("one", 1), ("two", -1)):
        engine = served(tmp_path / name)
        for index, fact in enumerate(facts[::order]):
            call("memory_add_facts", project="P", request_id=f"{name}-{index}", facts=[fact])
        for index, (block, text) in enumerate(blocks[::order]):
            call("memory_block_set", project="P", name=block, text=text, request_id=f"{name}-b{index}")
        for index, (task_id, title) in enumerate(tasks[::order]):
            call("memory_task_create", project="P", request_id=f"{name}-t{index}", task_id=task_id, title=title)
        engine.close()
        monkeypatch.setenv("MEMORY_V4_DIR", str(tmp_path / name))
        report = export(OpsSettings.from_env(), project="P", output=str(tmp_path / f"{name}.md"), at=AT_TEXT,
                        apply=True)
        assert report["ok"], report
        outputs.append((tmp_path / f"{name}.md").read_bytes())
    assert outputs[0] == outputs[1]


CHILD = r"""
import sys
from memory_os_v4 import Config, MemoryV4
engine = MemoryV4(config=Config.lexical(data_dir=sys.argv[1], work_state=True))
print("ready", flush=True)
for line in sys.stdin:
    if line.strip() == "write":
        engine.add_facts([{"text": "Live fact %d." % i, "item_id": "live-%d" % i,
                           "event_time": "2026-01-1%dT00:00:00Z" % i} for i in range(3)], project="P")
        print("done", flush=True)
    else:
        break
engine.close()
print("closed", flush=True)
"""


def test_posix_live_read_while_engine_runs_in_child(served, monkeypatch, isolated, tmp_path):
    engine, _ = _seed(served, monkeypatch, secrets=False)
    engine.close()
    env = ui_client.child_env(tmp_path / "child", MEMORY_V4_DIR=str(isolated.store_dir))
    child = subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(isolated.store_dir)], env=env, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == "ready"
        base = export(isolated, project="P", output=str(tmp_path / "base.md"), at=AT_TEXT)
        assert base["ok"], base
        child.stdin.write("write\n")
        child.stdin.flush()
        seen, attempt, deadline = set(), 0, time.monotonic() + 60
        while 3 not in seen and time.monotonic() < deadline:
            attempt += 1
            report = export(isolated, project="P", output=str(tmp_path / f"live-{attempt}.md"), at=AT_TEXT,
                            apply=True)
            if not report["ok"]:
                assert report["code"] in ("store_busy_retry", "store_side_files_recreated"), report
                continue
            text = (tmp_path / f"live-{attempt}.md").read_text(encoding="utf-8")
            count = sum(f"Live fact {i}." in text for i in range(3))
            assert count in (0, 3), count                          # one snapshot: all three facts or none
            cut = report["store_cut"]["item_versions"] - base["store_cut"]["item_versions"]
            assert (count, cut) in ((0, 0), (3, 3)), (count, cut)
            seen.add(count)
        assert child.stdout.readline().strip() == "done" and 3 in seen
    finally:
        child.stdin.close()
        child.wait(timeout=60)
    assert child.returncode == 0, child.stderr.read()[-3000:]


def test_posix_store_refusals(served, monkeypatch, isolated, tmp_path):
    engine, _ = _seed(served, monkeypatch, secrets=False)
    item_id = "p-fact"
    stored = engine.store.get(item_id)
    stored.code_anchors = [{"path": "/absolute"}, {"path": "src/ok.py"}, {"path": "src/" + GH + ".py"}]
    engine.store.append(stored)
    engine.close()
    source = isolated.store_dir
    before = store_files(source)
    output = str(tmp_path / "OUT.md")

    def copy(name, *, lock=True):
        target = tmp_path / name
        target.mkdir()
        shutil.copy2(source / "store.sqlite3", target / "store.sqlite3")
        if lock:
            shutil.copy2(source / "writer.lock", target / "writer.lock")
        return target

    def run(directory, **arguments):
        monkeypatch.setenv("MEMORY_V4_DIR", str(directory))
        report = export(OpsSettings.from_env(), **{"project": "P", "output": output, "at": AT_TEXT, **arguments})
        assert MARK not in json.dumps(report) and not Path(output).exists()
        return report

    anchors = run(source, apply=False)
    assert anchors["ok"] and anchors["anchors_hidden"] == 1 and anchors["counts"]["anchors"] == 3
    assert anchors["masked_fields"] == 1
    (tmp_path / "empty").mkdir()
    assert run(tmp_path / "empty")["code"] == "store_missing"
    jsonl = tmp_path / "jsonl"
    jsonl.mkdir()
    (jsonl / "items.jsonl").write_text("", encoding="utf-8")
    assert run(jsonl)["code"] == "backend_unsupported"
    old = copy("old-schema")
    with sqlite3.connect(old / "store.sqlite3") as connection:
        connection.execute("PRAGMA user_version=7")
    connection.close()
    assert run(old)["code"] == "schema_unsupported"
    altered = copy("altered")
    with sqlite3.connect(altered / "store.sqlite3") as connection:
        connection.execute("DROP TRIGGER item_versions_no_update")
        connection.execute("UPDATE item_versions SET record_json=replace(record_json,'Fridays','Mondays') "
                           "WHERE item_id=?", (item_id,))
    connection.close()
    report = run(altered)
    assert report["code"] == "store_integrity_failed" and "item_versions" in report["error"]
    assert run(copy("no-lock", lock=False))["code"] == "writer_lock_missing"
    linked = copy("linked")
    (linked / "store.sqlite3").rename(linked / "real.sqlite3")
    (linked / "store.sqlite3").symlink_to(linked / "real.sqlite3")
    assert run(linked)["code"] == "store_database_linked"
    assert run(source, project="nothing-here")["code"] == "project_not_found"
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"schema_version": 1, "projects": [{"id": "prj_p", "aliases": ["P"]}]}),
                        encoding="utf-8")
    registry.chmod(0o600)
    assert run(source, project="unknown", registry=str(registry))["code"] == "project_unknown"
    registry.chmod(0o666)
    assert run(source, registry=str(registry))["code"] == "project_registry_invalid"
    assert store_files(source) == before


def test_posix_registry_aliases_are_grouped(served, monkeypatch, isolated, tmp_path):
    engine = served()
    for label, name in (("beta-alias", "alias"), ("prj_beta", "canonical"), ("loose", "loose")):
        call("memory_add_facts", project=label, request_id="r-" + name, facts=[
            {"text": f"Fact under {name}.", "item_id": "f-" + name, "event_time": "2026-01-05T00:00:00Z"}])
    call("memory_block_set", project="beta-alias", name="rules", text="Alias rules.", request_id="b1")
    engine.close()
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"schema_version": 1, "projects": [
        {"id": "prj_beta", "aliases": ["beta-alias", "beta-two"]}]}), encoding="utf-8")
    registry.chmod(0o600)
    output = tmp_path / "OUT.md"
    report = export(isolated, project="beta-alias", output=str(output), at=AT_TEXT, apply=True,
                    registry=str(registry))
    assert report["ok"], report
    text = output.read_text(encoding="utf-8")
    assert "## Project: prj_beta" in text and "Fact under alias." in text and "Fact under canonical." in text
    assert "Alias rules." in text and "loose" not in text
    report = export(isolated, all_projects=True, output=str(tmp_path / "ALL.md"), at=AT_TEXT, apply=True,
                    registry=str(registry))
    text = (tmp_path / "ALL.md").read_text(encoding="utf-8")
    assert [line for line in text.split("\n") if line.startswith("## ")] == [
        "## Project: loose", "## Project: prj_beta"] and report["projects"] == 2
    engine = served()
    call("memory_block_set", project="beta-two", name="rules", text="Other rules.", request_id="b2")
    engine.close()
    conflict = export(isolated, project="prj_beta", output=str(tmp_path / "C.md"), at=AT_TEXT,
                      registry=str(registry))
    assert conflict["code"] == "project_alias_block_conflict" and not (tmp_path / "C.md").exists()


def test_posix_export_too_large_writes_nothing(served, monkeypatch, isolated, tmp_path):
    engine, _ = _seed(served, monkeypatch, secrets=False)
    engine.close()
    directory = tmp_path / "repo"
    directory.mkdir()
    for name, value in (("MAX_EXPORT_BYTES", 100), ("MAX_READ_BYTES", 100)):
        with monkeypatch.context() as patch:
            patch.setattr(export_md, name, value)
            report = export(isolated, project="P", output=str(directory / "MEMORY.md"), at=AT_TEXT, apply=True)
        assert report["code"] == "export_too_large", (name, report)
        assert listing(directory) == {} and sorted(directory.iterdir()) == []


def test_posix_report_and_errors_never_hold_memory_text(served, monkeypatch, isolated, tmp_path, capsys, caplog):
    engine = served()
    label = "P " + MARK
    call("memory_add_facts", project=label, request_id="r", facts=[
        {"text": "Text " + MARK, "item_id": "id-" + MARK, "tags": ["decision", MARK], "event_time": "2026-01-01"}])
    call("memory_block_set", project=label, name="name " + MARK, text="Block " + MARK, request_id="b")
    call("memory_task_create", project=label, request_id="t", title="Title " + MARK, next_action=MARK)
    engine.close()
    capsys.readouterr()
    caplog.clear()
    output = tmp_path / "MEMORY.md"
    reports = [export(isolated, project=label, output=str(output), at=AT_TEXT, apply=True)]
    assert reports[0]["ok"] and MARK in output.read_text(encoding="utf-8")
    reports.append(export(isolated, project=label, output=str(output), at=AT_TEXT, apply=True))
    foreign = tmp_path / "FOREIGN.md"
    foreign.write_text("notes " + MARK, encoding="utf-8")
    reports.append(export(isolated, project=label, output=str(foreign), apply=True, replace=True))
    reports.append(export(isolated, project=label, output=str(tmp_path / "x.md"), at="not " + MARK))
    reports.append(export(isolated, project=label + " other", output=str(tmp_path / "x.md")))
    with monkeypatch.context() as patch:
        patch.setattr(export_md, "MAX_EXPORT_BYTES", 10)
        reports.append(export(isolated, project=label, output=str(tmp_path / "x.md")))
    assert [report.get("code") for report in reports] == [None, "target_exists", "target_foreign", "invalid_time",
                                                          "project_not_found", "export_too_large"]
    captured = capsys.readouterr()
    for text in (json.dumps(reports), captured.out, captured.err, caplog.text):
        assert MARK not in text


def test_posix_no_network(served, monkeypatch, isolated, tmp_path):
    import socket

    engine, _ = _seed(served, monkeypatch, secrets=False)
    engine.close()

    def no_network(*args, **kwargs):
        raise AssertionError("export-md opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(tmp_path / "absent-token"))
    report = export(OpsSettings.from_env(), all_projects=True, output=str(tmp_path / "OUT.md"), apply=True)
    assert report["ok"] and "at" in report and "Active at" not in (tmp_path / "OUT.md").read_text(encoding="utf-8")


def test_posix_target_symlink_refused(tmp_path):
    directory = tmp_path / "repo"
    directory.mkdir()
    real = tmp_path / "real.md"
    real.write_bytes(DATA)
    before = (real.read_bytes(), real.stat().st_mtime_ns)
    (directory / "MEMORY.md").symlink_to(real)
    (directory / "DANGLING.md").symlink_to(tmp_path / "never-created.md")
    for name in ("MEMORY.md", "DANGLING.md"):
        for replace in (False, True):
            refused("target_link", write, directory / name, replace=replace)
    assert (real.read_bytes(), real.stat().st_mtime_ns) == before and not (tmp_path / "never-created.md").exists()
    parent_link = tmp_path / "repo-link"
    parent_link.symlink_to(directory, target_is_directory=True)
    write(parent_link / "VIA-LINK.md")                     # a linked PARENT is resolved: the file lands in the target
    assert (directory / "VIA-LINK.md").read_bytes() == DATA and temporaries(directory) == []


def test_posix_export_mode_is_0600(tmp_path):
    previous = os.umask(0)
    try:
        write(tmp_path / "MEMORY.md")
    finally:
        os.umask(previous)
    assert stat.S_IMODE((tmp_path / "MEMORY.md").stat().st_mode) == 0o600
    assert (tmp_path / "MEMORY.md").stat().st_nlink == 1


def test_posix_a_parent_swapped_after_the_inspection_never_receives_the_export(tmp_path, monkeypatch):
    """Review securite-donnees, then Codex lot 4 r1 (constat 4): the parent is swapped for a link to a forbidden
    directory right after the directory was opened. ``mkstemp(dir=<path>)`` followed the swapped name and created a
    file in the forbidden directory (empty, removed at once: still a write there). R2 (b): the temporary file is
    created relative to the descriptor of the inspected directory, so NOTHING is ever created through the swapped
    name (every removal is observed: the forbidden directory is empty each time) and the export lands in the
    inspected directory only."""
    shared = tmp_path / "shared"
    (shared / "out").mkdir(parents=True)
    claude = tmp_path / "home" / ".claude"
    claude.mkdir(parents=True, exist_ok=True)
    forbidden = (claude,)
    opened, seen = export_md._open_directory, []
    real_unlink = os.unlink

    def open_then_swap(*args, **kwargs):
        descriptor = opened(*args, **kwargs)
        os.rename(shared / "out", shared / "out.old")
        os.symlink(claude, shared / "out", target_is_directory=True)
        return descriptor

    def watched_unlink(path, *args, **kwargs):
        seen.append(sorted(entry.name for entry in claude.iterdir()))
        return real_unlink(path, *args, **kwargs)

    plan = export_md.inspect_target(shared / "out" / "MEMORY.md", forbidden)
    with monkeypatch.context() as patch:
        patch.setattr(export_md, "_open_directory", open_then_swap)
        patch.setattr(os, "unlink", watched_unlink)
        try:
            result = export_md.commit(plan, DATA, forbidden)
        except export_md.ExportRefused as exc:
            result = exc.code
    assert seen and all(entries == [] for entries in seen), seen     # never a file there, not even for an instant
    assert sorted(path.name for path in claude.iterdir()) == []
    assert result is False and listing(shared / "out.old") == {"MEMORY.md": DATA}
    assert temporaries(shared / "out.old") == []


def test_posix_an_unsafe_parent_is_refused_before_anything_is_created(tmp_path, monkeypatch):
    """R2 (a), threat model: another local account. The directory of ``--output`` and each of its parents must be
    owned by root or this user and not writable by group or others unless sticky; otherwise ``target_parent_unsafe``
    before anything is created (the preview answers it too: ``inspect_target``), checked again from the directory's
    descriptor at the commit."""
    base = tmp_path / "chain"
    base.mkdir()
    modes = {"open": 0o777, "group": 0o775, "others": 0o757, "sticky": 0o1777, "private": 0o700}
    for name, mode in modes.items():
        (base / name / "inner").mkdir(parents=True)
        (base / name / "inner").chmod(0o700)
        (base / name).chmod(mode)
    before = {name: sorted(path.name for path in (base / name).iterdir()) for name in modes}
    for name in ("open", "group", "others"):
        refused("target_parent_unsafe", write, base / name / "MEMORY.md")               # the directory itself
        refused("target_parent_unsafe", write, base / name / "inner" / "MEMORY.md")     # a parent
        refused("target_parent_unsafe", export_md.inspect_target, base / name / "MEMORY.md")
    write(base / "sticky" / "MEMORY.md")                         # sticky: nobody else may rename nor remove it
    write(base / "private" / "inner" / "MEMORY.md")
    opened = export_md._open_directory

    def loosened_then_opened(*args, **kwargs):
        (base / "private").chmod(0o777)            # after the second inspection by name: refused from the descriptor
        return opened(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(export_md, "_open_directory", loosened_then_opened)
        refused("target_parent_unsafe", write, base / "private" / "LATE.md")
    (base / "private").chmod(0o700)
    real = os.geteuid()
    with monkeypatch.context() as patch:
        patch.setattr(os, "geteuid", lambda: real + 1)            # owned by neither root nor the effective user
        refused("target_parent_unsafe", write, base / "private" / "OTHER.md")
    for name, entries in before.items():
        expected = sorted(entries + (["MEMORY.md"] if name == "sticky" else []))
        assert sorted(path.name for path in (base / name).iterdir()) == expected, name
    assert listing(base / "private" / "inner") == {"MEMORY.md": DATA}
    for name in modes:
        (base / name).chmod(0o700)


def test_posix_a_previous_export_of_another_owner_in_a_sticky_parent_is_never_replaced(tmp_path, monkeypatch, served,
                                                                                      isolated):
    """Relecture ecrivain NB-4 (complement T2), R2 (a): a sticky parent is accepted by the chain of trust, and
    another account may create a file there whose line 1 is the marker. ``--apply --replace`` replaces only a previous
    export OWNED by the effective uid, otherwise ``target_foreign`` and nothing is changed: at the inspection (the
    command), at the commit's inspection and from the directory's descriptor (``target_changed`` there). The other
    owner is simulated (no second account here): ``_winfs.is_owned`` keeps its real comparison but reads, for that
    file only, its stat with another ``st_uid``; ``os.geteuid`` is not patched, the chain of trust stays real. The
    same file owned by the effective uid is replaced."""
    engine, _ = _seed(served, monkeypatch, secrets=False)
    engine.close()
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    target = shared / "MEMORY.md"
    target.write_bytes(DATA)
    target.chmod(0o600)
    info = target.stat()
    before = (info.st_ino, info.st_size, info.st_mtime_ns)
    real_is_owned, foreign = _winfs.is_owned, []

    class OtherOwner:
        """The stat of the previous export as the file of another account: another ``st_uid``, the rest unchanged."""

        def __init__(self, real):
            self._real = real

        @property
        def st_uid(self):
            return os.geteuid() + 1

        def __getattr__(self, name):
            return getattr(self._real, name)

    def is_owned(stat_info, **kwargs):
        if (stat_info.st_dev, stat_info.st_ino) == (info.st_dev, info.st_ino):
            foreign.append(stat_info.st_uid)
            stat_info = OtherOwner(stat_info)
        return real_is_owned(stat_info, **kwargs)

    output = str(target)
    with monkeypatch.context() as patch:
        patch.setattr(_winfs, "is_owned", is_owned)
        report = export(isolated, project="P", output=output, at=AT_TEXT, apply=True, replace=True)
        assert report == {"ok": False, "code": "target_foreign", "error": export_md.MESSAGES["target_foreign"]}
        assert export_md.exit_status(report) == 1
        refused("target_foreign", export_md.inspect_target, target, replace=True)
    plan = export_md.inspect_target(target, replace=True)             # owned at the inspection, not at the commit
    with monkeypatch.context() as patch:
        patch.setattr(_winfs, "is_owned", is_owned)
        refused("target_foreign", export_md.commit, plan, b"x", replace=True)
    opened = export_md._open_directory

    def opened_then_foreign(*args, **kwargs):                    # not owned any more once the directory is open
        descriptor = opened(*args, **kwargs)
        monkeypatch.setattr(_winfs, "is_owned", is_owned)
        return descriptor

    with monkeypatch.context() as patch:
        patch.setattr(export_md, "_open_directory", opened_then_foreign)
        refused("target_changed", export_md.commit, plan, b"x", replace=True)
    monkeypatch.setattr(_winfs, "is_owned", real_is_owned)
    assert len(foreign) == 4 and set(foreign) == {os.geteuid()}       # the real owner was the effective uid
    info = target.stat()
    assert (info.st_ino, info.st_size, info.st_mtime_ns) == before and listing(shared) == {"MEMORY.md": DATA}
    assert temporaries(shared) == []
    report = export(isolated, project="P", output=output, at=AT_TEXT, apply=True, replace=True)   # owned: replaced
    assert report["ok"] and report["replaced"] is True and report["target"] == "previous_export", report
    assert target.read_bytes().split(b"\n", 1)[0] == export_md.MARKER.encode() and temporaries(shared) == []
    assert stat.S_IMODE(target.stat().st_mode) == 0o600 and stat.S_IMODE(shared.stat().st_mode) == 0o1777
    shared.chmod(0o700)


def test_posix_a_temporary_substituted_before_its_publication_is_never_reported_written(tmp_path, monkeypatch):
    """Codex lot 4 r1, constat 2: after the identity check and before ``os.link``, the temporary name is replaced by
    another object, which got published while the report said "written". R2 (c): after the publication the entry is
    compared with the descriptor of the temporary file written; a divergence is ``published_unverified``
    (``published: true``, exit 1), never a success nor "absent or unchanged". In the threat model (another account)
    the substitution itself is impossible: the directory is not writable by others (R2 (a)), or sticky (the
    temporary file is this user's); this test plays a process of this account, which is out of the model."""
    directory = tmp_path / "repo"
    directory.mkdir()
    target = directory / "MEMORY.md"
    plan = export_md.inspect_target(target)
    real_link = os.link
    other = b"another object " + MARK.encode()

    def substituted(source, destination, **kwargs):
        os.unlink(source, dir_fd=kwargs["src_dir_fd"])
        (directory / source).write_bytes(other)                  # another object under the temporary name
        return real_link(source, destination, **kwargs)

    monkeypatch.setattr(os, "link", substituted)
    report = refused("published_unverified", export_md.commit, plan, DATA).report()
    assert report == {"ok": False, "code": "published_unverified", "published": True,
                      "error": export_md.MESSAGES["published_unverified"]}
    assert export_md.exit_status(report) == 1 and "absent or unchanged" not in report["error"]
    assert target.read_bytes() == other and temporaries(directory) == []     # what is in place is said, not hidden


def test_posix_a_destination_substituted_before_the_replace_is_reported_published(tmp_path, monkeypatch):
    """Codex lot 4 r1, constat 3: between ``before()`` and ``os.replace`` the previous export is moved away and a
    personal file takes its name: ``--replace`` overwrote it and reported a success. R2 (c): the previous export is
    opened relative to the directory, checked (marker, identity, owner) and kept open until after the swap; its link
    count must then be 0, otherwise ``published_unverified`` (``published: true``). In the model, the directory
    cannot be changed by another account (R2 (a)). Out of the model (this account), never prevented (no atomic
    exchange in the standard library) and only partly detected (complement T1, relecture ecrivain NB-1): a MOVE of
    the previous export is detected and said; its DELETION followed by a new file under its name is not (the object
    kept open has no link left either): a documented limit, pinned at the end."""
    directory = tmp_path / "repo"
    directory.mkdir()
    target = directory / "MEMORY.md"
    target.write_bytes(DATA)
    plan = export_md.inspect_target(target, replace=True)
    real_replace = os.replace

    def substituted(source, destination, **kwargs):
        real_replace(destination, "moved.md", src_dir_fd=kwargs["src_dir_fd"], dst_dir_fd=kwargs["dst_dir_fd"])
        (directory / destination).write_bytes(b"# my own notes " + MARK.encode())
        return real_replace(source, destination, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", substituted)
        report = refused("published_unverified", export_md.commit, plan, b"new export\n", replace=True).report()
    assert report["published"] is True and export_md.exit_status(report) == 1
    assert target.read_bytes() == b"new export\n" and (directory / "moved.md").read_bytes() == DATA
    assert temporaries(directory) == []
    target.write_bytes(DATA)                      # without a substitution: the previous export is the one replaced
    assert write(target, b"new export\n", replace=True) is True and listing(directory) == {
        "MEMORY.md": b"new export\n", "moved.md": DATA}
    target.write_bytes(DATA)
    plan = export_md.inspect_target(target, replace=True)

    def deleted_then_created(source, destination, **kwargs):
        os.unlink(destination, dir_fd=kwargs["dst_dir_fd"])
        (directory / destination).write_bytes(b"# my own notes " + MARK.encode())
        return real_replace(source, destination, **kwargs)

    with monkeypatch.context() as patch:            # the limit, pinned: replaced and NOT reported (out of the model)
        patch.setattr(os, "replace", deleted_then_created)
        assert export_md.commit(plan, b"newer export\n", replace=True) is True
    assert listing(directory) == {"MEMORY.md": b"newer export\n", "moved.md": DATA} and temporaries(directory) == []


def test_posix_a_failed_directory_sync_after_the_publication_says_published(tmp_path, monkeypatch, served,
                                                                           isolated, capsys):
    """Codex lot 4 r1, constat 6, R4: the ``fsync`` of the directory (the SECOND ``fsync``, after the temporary
    file's) fails once the target is created or replaced: ``written_not_synced``, ``published: true``, exit 1, a
    fixed message that never says "absent or unchanged"; the target holds the export's bytes. Through the command:
    exit 1 and the same JSON."""
    directory = tmp_path / "repo"
    directory.mkdir()
    real_fsync = os.fsync
    for replace in (False, True):
        target = directory / "MEMORY.md"
        if replace:
            target.write_bytes(DATA)
        plan = export_md.inspect_target(target, replace=replace)
        calls = []

        def second_fails(fd):
            calls.append(stat.S_ISDIR(os.fstat(fd).st_mode))
            if len(calls) == 2:
                raise OSError(errno.EIO, "injected")
            return real_fsync(fd)

        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", second_fails)
            report = refused("written_not_synced", export_md.commit, plan, b"new " + MARK.encode(),
                             replace=replace).report()
        assert calls == [False, True], calls                       # the temporary file, then the directory
        assert report["published"] is True and export_md.exit_status(report) == 1
        assert report["error"].startswith(export_md.MESSAGES["written_not_synced"]) and "injected" not in report[
            "error"] and "absent or unchanged" not in report["error"]
        assert listing(directory) == {"MEMORY.md": b"new " + MARK.encode()} and temporaries(directory) == []
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        target.unlink()
    from memory_os_v4.ops import cli

    engine, _ = _seed(served, monkeypatch, secrets=False)
    engine.close()
    output = directory / "CLI.md"

    def directory_fails(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.EIO, "injected")
        return real_fsync(fd)

    capsys.readouterr()
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", directory_fails)
        code = cli.main(["export-md", "--project", "P", "--output", str(output), "--at", AT_TEXT, "--apply"])
    out, err = capsys.readouterr()
    printed = json.loads(out)
    assert (code, printed["code"], printed["published"], err) == (1, "written_not_synced", True, "")
    assert output.read_bytes().split(b"\n", 1)[0] == export_md.MARKER.encode()


def test_posix_the_read_bound_counts_every_record_decoded_before_any_decoding(served, monkeypatch, isolated,
                                                                             tmp_path):
    """Codex lot 4 r1, constat 5, R3: the bound counted the current tasks selected, while ``check_integrity``
    decodes every version of every task of every project. The history of ANOTHER project beyond the bound (the
    bound reduced) now refuses ``export_too_large``, and nothing was decoded (``json.loads`` never called)."""
    engine = served()
    call("memory_add_facts", project="P", request_id="p", facts=[
        {"text": "P has one fact.", "item_id": "p-1", "event_time": "2026-01-01T00:00:00Z"}])
    created = call("memory_task_create", project="Q", request_id="q0", title="Q task", next_action="start")
    etag = created["etag"]
    for index in range(40):
        etag = call("memory_task_update", project="Q", request_id=f"q{index + 1}", task_id=created["task_id"],
                    expected_etag=etag, reason="history",
                    patch={"next_action": f"{index:03d} " + "h" * 900})["etag"]
    history, own = (engine.store._connection.execute(sql).fetchone()[0] for sql in (
        "SELECT sum(length(CAST(record_json AS BLOB))) FROM task_versions",
        "SELECT sum(length(CAST(record_json AS BLOB))) FROM item_versions WHERE item_id='p-1'"))
    engine.close()
    assert history > 40 * 900 and own < 2000
    assert export(isolated, project="P", output=str(tmp_path / "P.md"), at=AT_TEXT)["ok"]     # within the bound
    decoded = []
    real_loads = json.loads

    def counting(data, *args, **kwargs):
        decoded.append(len(data))
        return real_loads(data, *args, **kwargs)

    monkeypatch.setattr(export_md, "MAX_READ_BYTES", history // 2)    # far above P's own records
    monkeypatch.setattr(json, "loads", counting)
    report = export(isolated, project="P", output=str(tmp_path / "P.md"), at=AT_TEXT)
    monkeypatch.setattr(json, "loads", real_loads)
    assert report == {"ok": False, "code": "export_too_large", "error": export_md.MESSAGES["export_too_large"]}
    assert decoded == []
    monkeypatch.setattr(export_md, "MAX_READ_BYTES", history * 4)
    assert export(isolated, project="P", output=str(tmp_path / "P.md"), at=AT_TEXT)["ok"]


def test_posix_link_unsupported_fs(tmp_path, monkeypatch):
    def unsupported(*args, **kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", unsupported)
    refused("target_filesystem_unsupported", write, tmp_path / "MEMORY.md")
    assert sorted(path.name for path in tmp_path.iterdir() if path.name != "home") == []


# --------------------------------------------------------------------------------------------- Windows natives
def test_windows_store_read_is_refused_unqualified(isolated, tmp_path):
    with MemoryV4(config=Config.lexical(data_dir=str(isolated.store_dir), work_state=True)) as engine:
        engine.add_facts([{"text": "A fact.", "event_time": "2026-01-01T00:00:00Z"}], project="P")
    before = {path.name: (path.stat().st_size, path.stat().st_mtime_ns) for path in isolated.store_dir.iterdir()}
    report = export(isolated, project="P", output=str(tmp_path / "MEMORY.md"), apply=True)
    assert report["code"] == "readonly_open_unqualified_platform" and export_md.exit_status(report) == 1
    assert not (tmp_path / "MEMORY.md").exists()
    assert {path.name: (path.stat().st_size, path.stat().st_mtime_ns)
            for path in isolated.store_dir.iterdir()} == before


def test_windows_writer_lf_and_private_dacl(tmp_path):
    data = DATA + b"line one\nline two\n"
    write(tmp_path / "MEMORY.md", data)
    target = tmp_path / "MEMORY.md"
    assert target.read_bytes() == data and b"\r" not in target.read_bytes()
    assert _winfs.is_private(os.stat(target), mode=0o600, path=target)
    refused("target_exists", write, target)
    assert temporaries(tmp_path) == []


def test_windows_replace_waits_then_file_busy(tmp_path):
    target = tmp_path / "MEMORY.md"
    write(target)
    plan = export_md.inspect_target(target, replace=True)
    holder = _winfs.open(target, os.O_RDONLY)                   # no FILE_SHARE_DELETE: the rename cannot happen
    try:
        refused("file_busy", export_md.commit, plan, b"new", replace=True)
        assert target.read_bytes() == DATA and temporaries(tmp_path) == []
    finally:
        os.close(holder)
    assert write(target, b"new", replace=True) is True and target.read_bytes() == b"new"


def test_windows_target_reparse_point_refused(tmp_path):
    import _winapi

    real = tmp_path / "real"
    real.mkdir()
    _winapi.CreateJunction(str(real), str(tmp_path / "MEMORY.md"))
    refused("target_link", write, tmp_path / "MEMORY.md")
    refused("target_link", write, tmp_path / "MEMORY.md", replace=True)
    assert list(real.iterdir()) == []


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
