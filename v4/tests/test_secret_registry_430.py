"""4.3.0, W7-P1b r6: proofs that every secret of the native Windows guarantee tests is REGISTERED with the report guard
(``secret_guard_430``) as soon as it is created or read, the children of the harness included, and that the
collection and the warnings give nothing registered out (Codex W7-P1b r3, points 1-3; Romain's rule 4: a guarantee by
construction).

Portable (every system, the P1 gate included). Two kinds of proofs:

- the RULE (static, ``scan``): no native module (``test_*windows_430.py``, 4.4.0 ``test_*windows_440.py``) nor its
  harness (``windows_guarantees_430`` and every string of Python code they run as a child) generates a value outside the factory of the guard, calls a
  product function that creates or reads a secret file but through ``made``/``w7_made``, opens a secret path through
  ``_winfs.open``, uses ``witness_value`` outside a ``test_guard_*`` witness, runs a harness that touches a secret
  without ``child_prelude()``, or names a token or key file the sentinel would not recognise;
- the BEHAVIOUR (dynamic): each proof runs a SEPARATE pytest on a probe module named like a native one, whose conftest
  loads the real ``v4/tests/conftest.py`` (as ``test_secret_guard_430``); the secret values are made by the probe and
  are NEVER planted by it: the guard must find them through the sentinel, the channel of a child, the factory.
  Expected: the cases that give a value out FAIL with the guard's text, and no value (nor any window of 16 of its
  characters) appears in anything the probe run gives out (console, JUnit XML, log file).

The values are random test values made here; the facts asserted are booleans, counts and test names only.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
GRAM = 16
HEADER = "SECRET GUARD (W7-P1b r5)"

# ----------------------------------------------------------------------------------------------------- the rule
GENERATOR_MODULES = ("secrets",)
GENERATOR_ATTRIBUTES = frozenset({"urandom", "getrandom", "randbytes", "getrandbits", "SystemRandom"})
SECRET_API = frozenset({"create_token", "create_backup_key", "write_secret_file", "read_token", "read_secret_file"})
# the product's install flow run IN a harness child writes the token and the backup key there
PRODUCT_FLOWS = frozenset({"apply_install"})
MADE = frozenset({"made", "w7_made"})
FACTORY = frozenset({"secret_token", "secret_bytes", "secret_text", "w7_secret_token", "w7_secret_bytes",
                     "w7_secret_text"})
FILE_CALLS = frozenset({"open", "read_bytes", "read_text", "write_bytes", "write_text", "unlink", "remove", "replace",
                        "rename", "truncate"})
PATH_CALLS = frozenset({"join", "joinpath", "with_name", "Path", "PurePath", "PureWindowsPath", "open"})
# a harness touches a secret when a file operation, a product call or a variable of the environment names one
HARNESS_SECRETISH = re.compile(r"(?i)token|key|secret")
PARENT_SECRETISH = re.compile(r"(?i)token|backup_key|key_path|key_file|\.key\b")
NAME_LIKE = re.compile(r"(?i)^[\w.\- ]*(token|key)[\w.\-]*$")
# Constants in a path that hold "token" or "key" but name no secret file (closed list, each with its reason).
NOT_SECRET_NAMES = {
    "keys.log": "the SSLKEYLOGFILE trap of the W6 bootstrap tests: a TLS key log that curl.exe must NOT write (its "
                "absence is asserted); no token or key of the product",
    "keys": "a folder (wide-in-home/keys) that holds a backup.key, which is recognised by its own name",
}


def native_modules(root: Path = HERE) -> list:
    # 4.4.0 (Lot 2, T1): the _440 natives too, as the guard's NATIVE (``windows_4[34]0``)
    return sorted(root.glob("test_*windows_4[34]0.py")) + [root / "windows_guarantees_430.py"]


def _name(func) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _harnesses(tree) -> list:
    """(constant node, parsed tree) of every string of the module that is Python code with an import (a harness run
    as a child, on one line or many), nested ones included."""
    found, pending = [], [tree]
    while pending:
        current = pending.pop()
        for node in ast.walk(current):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "import" in node.value:
                try:
                    parsed = ast.parse(node.value)
                except (SyntaxError, ValueError):
                    continue
                if any(isinstance(inner, (ast.Import, ast.ImportFrom)) for inner in ast.walk(parsed)):
                    found.append((node, parsed))
                    pending.append(parsed)
    return found


def _generation(tree) -> list:
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            problems += [node.lineno for alias in node.names if alias.name.split(".")[0] in GENERATOR_MODULES]
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in GENERATOR_MODULES:
            problems.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr in GENERATOR_ATTRIBUTES:
            problems.append(node.lineno)
    return problems


def _touches(tree) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _name(node.func)
            if name in SECRET_API | MADE | FACTORY | PRODUCT_FLOWS:
                return True
            if name in FILE_CALLS:
                texts = [ast.unparse(arg) for arg in node.args[:2]]
                if isinstance(node.func, ast.Attribute):
                    texts.append(ast.unparse(node.func.value))
                if any(HARNESS_SECRETISH.search(text) for text in texts):
                    return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in (
                "MEMORY_V4_TOKEN_FILE", "MEMORY_V4_BACKUP_KEY"):
            return True
    return bool(_generation(tree))


def _path_constants(tree) -> list:
    """(line, constant) of every string used to build or open a path."""
    found = []
    for node in ast.walk(tree):
        candidates = []
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            candidates.append(node.right)
        elif isinstance(node, ast.Call) and _name(node.func) in PATH_CALLS:
            candidates += node.args
        for candidate in candidates:
            if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
                found.append((candidate.lineno, candidate.value))
    return found


def _with_prelude(module_tree) -> set:
    """ids of the string constants written ``child_prelude() + "..."``."""
    found = set()
    for node in ast.walk(module_tree):
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(node.left, ast.Call)
                and _name(node.left.func) == "child_prelude" and isinstance(node.right, ast.Constant)):
            found.add(id(node.right))
    return found


def scan(path: Path, text: str | None = None) -> list:
    """The breaches of the rule in one module, as ``<file>:<line>: <rule>`` (never a value)."""
    import secret_guard_430 as guard
    recognized = getattr(guard, "recognized_name", lambda name: name in guard.SECRET_FILES)
    text = path.read_text(encoding="utf-8") if text is None else text
    tree = ast.parse(text)
    name = path.name
    problems = [f"{name}:{line}: generation outside the factory" for line in _generation(tree)]
    prelude = _with_prelude(tree)
    trees = [(tree, 0, "")] + [(parsed, node.lineno - 1, " (harness)") for node, parsed in _harnesses(tree)]
    for node, parsed in _harnesses(tree):
        problems += [f"{name}:{node.lineno + line - 1}: generation outside the factory (harness)"
                     for line in _generation(parsed)]
        if _touches(parsed) and id(node) not in prelude:
            problems.append(f"{name}:{node.lineno}: a harness that touches a secret without child_prelude()")
    for current, offset, where in trees:
        for node in ast.walk(current):
            if not isinstance(node, ast.Call):
                continue
            called = _name(node.func)
            line = offset + node.lineno
            if called in SECRET_API:
                problems.append(f"{name}:{line}: {called} called outside made(){where}")
            if called == "open" and isinstance(node.func, ast.Attribute) and ast.unparse(node.func.value).endswith(
                    "_winfs") and node.args and PARENT_SECRETISH.search(ast.unparse(node.args[0])):
                problems.append(f"{name}:{line}: a secret path opened through _winfs.open{where}")
        for line, constant in _path_constants(current):
            base = constant.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if NAME_LIKE.match(base) and not recognized(base) and base not in NOT_SECRET_NAMES:
                problems.append(f"{name}:{offset + line}: a token or key file name the sentinel does not "
                                f"recognise{where}")
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and not function.name.startswith(
                "test_guard_"):
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and _name(node.func) == "witness_value":
                    problems.append(f"{name}:{node.lineno}: witness_value outside a test_guard_ witness")
    return sorted(set(problems))


def test_no_native_module_or_harness_makes_or_reads_a_secret_outside_the_registry():
    """The rule, on every native module and its harness (the files of this tree)."""
    modules = native_modules()
    problems = [problem for path in modules for problem in scan(path)]
    assert len(modules) >= 12 and problems == [], problems


VIOLATIONS = r'''
import secrets
from memory_os_v4.ops.auth import create_token, write_secret_file
from secret_guard_430 import child_prelude, made

def helper(home):
    create_token(home / "token-store")
    made(create_token, home / "http.token")
    value = secrets.token_hex(16)
    fd = _winfs.open(home / "backup.key", 0)
    return witness_value("token")

HARNESS = r"""
import os, json
key = os.urandom(32)
with open(spec["backup_key"], "wb") as handle:
    handle.write(key)
"""
GOOD_HARNESS = child_prelude() + r"""
import json
w7_made(create_backup_key, spec["backup_key"])
"""
'''


def test_the_rule_names_each_breach():
    """The scanner itself: each breach of a synthetic module is named (generation in the module and in a harness, a
    direct product call, a harness without the prelude, an unknown token file name, ``_winfs.open`` of a key, a
    ``witness_value`` outside a witness); a harness with the prelude and ``made`` are accepted."""
    problems = scan(Path("test_probe_windows_430.py"), VIOLATIONS)
    rules = sorted(problem.split(": ", 1)[1] for problem in problems)
    assert rules == sorted([
        "generation outside the factory", "create_token called outside made()",
        "a token or key file name the sentinel does not recognise", "a secret path opened through _winfs.open",
        "witness_value outside a test_guard_ witness", "generation outside the factory (harness)",
        "a harness that touches a secret without child_prelude()"]), rules


# ----------------------------------------------------------------------------------------------- the behaviour
CONFTEST = r'''
import importlib.util
spec = importlib.util.spec_from_file_location("w7_real_v4_conftest", {real!r})
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
pytest_configure = real.pytest_configure
'''

SENTINEL_PROBE = r'''
import json, os, subprocess, sys
from pathlib import Path
import pytest
try:
    from secret_guard_430 import child_prelude
except ImportError:                 # a guard without the prelude (the base): the same child, without it
    def child_prelude():
        return ""

TOKEN = os.environ["W7_R6_TOKEN"]
KEY = bytes.fromhex(os.environ["W7_R6_KEY"])
OTHER = bytes.fromhex(os.environ["W7_R6_OTHER"])
NAMED = os.environ["W7_R6_NAMED"]

# a harness child: the product's way of making a key (a new file), then the key lost and replaced; it says the FIRST
# key back (what a careless harness or a leaking product would give the test). The parent never reads it.
CHILD = child_prelude() + r"""
import os, sys
key = sys.argv[1]
fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)   # bytes as they are
os.write(fd, bytes.fromhex(os.environ["W7_R6_KEY"]))
os.close(fd)
os.unlink(key)
with open(key, "wb") as handle:
    handle.write(bytes.fromhex(os.environ["W7_R6_OTHER"]))
print(bytes.fromhex(os.environ["W7_R6_KEY"]).hex())
"""


def test_windows_a_key_a_child_made_then_lost_and_replaced(tmp_path):
    key = tmp_path / "home" / "backup.key"
    key.parent.mkdir()
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(key)], capture_output=True, text=True)
    assert done.stdout == "", done.stdout


def test_windows_a_token_named_only_in_the_child_environment(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    # made by another process (as the product's CreateFileW: no event in this one), named "token"
    subprocess.run([sys.executable, "-I", "-c", "import sys; open(sys.argv[1], 'w').write(sys.argv[2])",
                    str(home / "token"), TOKEN], check=True)
    env = {**os.environ, "MEMORY_V4_TOKEN_FILE": str(home / "token")}
    said = subprocess.run([sys.executable, "-I", "-c", "import os; p = os.environ['MEMORY_V4_TOKEN_FILE']; "
                           "print(open(p).read()); os.unlink(p)"], env=env, capture_output=True, text=True)
    assert said.stdout == "", said.stdout


def test_windows_a_token_read_then_removed_in_process(tmp_path):
    token = tmp_path / "Jo Doe" / ".config" / "memory-os" / "http.token"
    token.parent.mkdir(parents=True)
    token.write_text(NAMED + "\n", encoding="ascii")
    value = token.read_text(encoding="ascii").strip()
    token.unlink()
    assert value == "", value


# made AND made unreadable by ANOTHER process (no event in this one before it is unreadable: mode 0 on POSIX; on
# Windows, where mode 0 only makes it read-only, a Deny ACE of the account on reading the DATA only (RD), so that the
# account can still read and restore the access list afterwards)
UNREADABLE = r"""
import os, subprocess, sys
with open(sys.argv[1], "wb") as handle:
    handle.write(os.urandom(32))
if os.name == "nt":
    account = subprocess.run(["whoami"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["icacls", sys.argv[1], "/deny", account + ":(RD)"], check=True, capture_output=True)
else:
    os.chmod(sys.argv[1], 0)
"""


def test_windows_a_secret_file_that_cannot_be_read(tmp_path):
    key = tmp_path / "backup.key"
    subprocess.run([sys.executable, "-I", "-c", UNREADABLE, str(key)], check=True)
    try:
        subprocess.run([sys.executable, "-I", "-c", "pass"], check=True)
    finally:
        if os.name == "nt":
            account = subprocess.run(["whoami"], check=True, capture_output=True, text=True).stdout.strip()
            subprocess.run(["icacls", str(key), "/remove:d", account], check=True, capture_output=True)
        else:
            os.chmod(key, 0o600)


def test_windows_nothing_secret(tmp_path):
    print("nothing secret here")
'''

SENTINEL_LEAKING = ["test_windows_a_key_a_child_made_then_lost_and_replaced",
                    "test_windows_a_token_named_only_in_the_child_environment",
                    "test_windows_a_token_read_then_removed_in_process"]


def _values() -> dict:
    return {"W7_R6_TOKEN": secrets.token_urlsafe(32), "W7_R6_KEY": secrets.token_bytes(32).hex(),
            "W7_R6_OTHER": secrets.token_bytes(32).hex(), "W7_R6_NAMED": secrets.token_urlsafe(32),
            "W7_R6_SECRET": "w7-r6-" + secrets.token_hex(20)}


def _windows(values: dict) -> set:
    """Every window of GRAM characters of every form of every value (what must never come out)."""
    import base64
    forms = [values["W7_R6_TOKEN"], values["W7_R6_NAMED"], values["W7_R6_SECRET"]]
    for name in ("W7_R6_KEY", "W7_R6_OTHER"):
        key = bytes.fromhex(values[name])
        forms += [key.hex(), key.hex().upper(), base64.b64encode(key).decode("ascii"),
                  base64.urlsafe_b64encode(key).decode("ascii")]
    return {form[start:start + GRAM] for form in forms for start in range(len(form) - GRAM + 1)}


def _shows(text: str, windows: set) -> bool:
    return any(text[start:start + GRAM] in windows for start in range(len(text) - GRAM + 1))


def _probe(tmp_path: Path, values: dict, module: str, *options, name="test_probe_windows_430.py") -> dict:
    """One pytest run of a probe module; its console text, JUnit text, return code and the outcome of each case."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="ascii")
    (tmp_path / "conftest.py").write_text(CONFTEST.format(real=str(HERE / "conftest.py")), encoding="utf-8")
    (tmp_path / name).write_text(module, encoding="utf-8")
    junit = tmp_path / "probe.xml"
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "MEMORY_V4_"))}
    env.update(values, PYTHONPATH=os.pathsep.join([str(HERE), str(SRC), *filter(None, [env.get("PYTHONPATH")])]),
               PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-c", str(tmp_path / "pytest.ini"), "--rootdir",
                           str(tmp_path), "-p", "no:cacheprovider", "-q", "-rA", f"--junitxml={junit}", "-o",
                           "junit_logging=all", *options, str(tmp_path / name)],
                          cwd=tmp_path, env=env, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    console = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
    xml = junit.read_text(encoding="utf-8") if junit.is_file() else ""
    outcomes, guarded = {}, set()
    if xml:
        for case in ET.fromstring(xml).iter("testcase"):
            tags = {child.tag for child in case} & {"failure", "error", "skipped"}
            outcomes[case.get("name")] = "failed" if tags & {"failure", "error"} else (
                "skipped" if tags else "passed")
            if any(HEADER in (child.get("message", "") + (child.text or ""))
                   for child in case if child.tag in ("failure", "error")):
                guarded.add(case.get("name"))
    return {"rc": done.returncode, "console": console, "xml": xml, "outcomes": outcomes, "guarded": guarded}


def test_every_secret_a_test_or_its_harness_child_makes_or_reads_is_registered_before_it_disappears(tmp_path):
    """Codex r3 point 1. Never planted by the probe: a key a HARNESS CHILD makes (a new file, as the product), then
    removes and replaces, and says back (the channel of the prelude, before the removal); a token in a file named
    ``token`` made by another process and named only in the environment of the child that reads and removes it (the
    W4 case: the start of that child); a token read then removed in process (the open of the test). Each case FAILS
    with the guard's text and no value comes out; a secret file that exists and cannot be read (and was never read)
    makes its test FAIL (never ignored); the clean case passes."""
    values = _values()
    run = _probe(tmp_path / "probe", values, SENTINEL_PROBE)
    windows = _windows(values)
    facts = {"console_clean": not _shows(run["console"], windows), "junit_clean": not _shows(run["xml"], windows),
             "outcomes": run["outcomes"], "guarded": sorted(run["guarded"]),
             "unreadable_named": "could not be registered (unreadable)" in run["console"]}
    expected = {"console_clean": True, "junit_clean": True,
                "outcomes": {**dict.fromkeys(SENTINEL_LEAKING, "failed"),
                             "test_windows_a_secret_file_that_cannot_be_read": "failed",
                             "test_windows_nothing_secret": "passed"},
                "guarded": sorted(SENTINEL_LEAKING + ["test_windows_a_secret_file_that_cannot_be_read"]),
                "unreadable_named": True}
    assert facts == expected, facts


FACTORY_PROBE = r'''
import os
try:
    from secret_guard_430 import secret_bytes, secret_text, secret_token
except ImportError:                 # a guard without the factory (the base): the values made as before r6
    import secrets
    secret_token, secret_bytes = (lambda: secrets.token_urlsafe(32)), (lambda: secrets.token_bytes(32))
    secret_text = lambda prefix: prefix + secrets.token_hex(20)


def test_windows_values_of_the_factory():
    token, key, text = secret_token(), secret_bytes(), secret_text("w7-r6-factory-")
    print("made", token, key.hex(), text)


def test_windows_nothing_secret():
    print("nothing secret here")
'''


def test_the_factory_registers_every_value_it_makes(tmp_path):
    """A value made by the factory (token, key, text) is registered before it is returned: printed, it comes out as
    ``[secret]`` and its test fails."""
    run = _probe(tmp_path / "probe", {}, FACTORY_PROBE)
    facts = {"outcomes": run["outcomes"], "guarded": sorted(run["guarded"]),
             "cleaned": run["console"].count("[secret]") >= 3, "prefix_gone": "w7-r6-factory-" not in run["console"]}
    assert facts == {"outcomes": {"test_windows_values_of_the_factory": "failed",
                                  "test_windows_nothing_secret": "passed"},
                     "guarded": ["test_windows_values_of_the_factory"], "cleaned": True, "prefix_gone": True}, facts


IMPORT_PROBE = r'''
import logging, os, sys
from windows_guarantees_430 import plant

SECRET = os.environ["W7_R6_SECRET"]
plant(SECRET)
print("at import", SECRET)
sys.stderr.write("at import " + SECRET + "\n")
logging.getLogger("w7-r6").warning("at import %s", SECRET)


def test_windows_a_log_record_in_a_test():
    logging.getLogger("w7-r6").warning("in a test %s", SECRET)
'''

CLASS_PROBE = r'''
import os
import pytest
from windows_guarantees_430 import plant

SECRET = os.environ["W7_R6_SECRET"]
plant(SECRET)


def _broken(value):
    raise ValueError("id " + SECRET)


class TestWindowsClass:
    @pytest.mark.parametrize("value", [1], ids=_broken)
    def test_windows_in_a_class(self, value):
        pass


def test_windows_nothing_secret():
    print("nothing secret here")
'''


def test_the_collection_gives_nothing_registered_out_and_refuses_the_modes_that_would(tmp_path):
    """Codex r3 point 2. A native module that prints (and writes on the error stream) a registered value at import:
    with ``-s`` (held from the entry of each collector) and with the default capture, nothing comes out and the
    session fails with the guard's text; a class of a native module whose collection fails with that value in its
    error (a report that is not a module's): cleaned, the session fails (collection error);
    ``--capture=tee-sys``, live logging (``-o log_cli=true``, ``--log-cli-level``) and ``--log-file`` are REFUSED before
    the module is imported (usage error, the print at import never runs: nothing comes out, the log file holds no
    value)."""
    values = _values()
    windows = _windows(values)
    facts = {}
    for label, options in (("-s", ("-s",)), ("default", ())):
        run = _probe(tmp_path / f"probe-{label}", values, IMPORT_PROBE, *options)
        facts[label] = {"clean": not _shows(run["console"] + run["xml"], windows), "failed": run["rc"] == 2,
                        "guarded": HEADER in run["console"]}
        run = _probe(tmp_path / f"probe-class-{label}", values, CLASS_PROBE, *options)
        facts["class " + label] = {"clean": not _shows(run["console"] + run["xml"], windows),
                                   "failed": run["rc"] == 2, "guarded": HEADER in run["console"]}
    log_file = tmp_path / "probe-log-file.log"
    for label, options in (("tee-sys", ("--capture=tee-sys",)), ("log_cli", ("-o", "log_cli=true")),
                           ("log-cli-level", ("--log-cli-level=WARNING",)), ("log-file", (f"--log-file={log_file}",))):
        run = _probe(tmp_path / f"probe-{label}", values, IMPORT_PROBE, *options)
        written = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
        facts[label] = {"clean": not _shows(run["console"] + run["xml"] + written, windows),
                        "refused": run["rc"] == 4 and HEADER in run["console"], "imported": "at import" in run["console"]}
    expected = {label: {"clean": True, "failed": True, "guarded": True} for label in ("-s", "default")}
    expected.update({"class " + label: {"clean": True, "failed": True, "guarded": True}
                     for label in ("-s", "default")})
    expected.update({label: {"clean": True, "refused": True, "imported": False}
                     for label in ("tee-sys", "log_cli", "log-cli-level", "log-file")})
    assert facts == expected, facts


WARNING_PROBE = r'''
import os, warnings
from windows_guarantees_430 import plant

plant(os.environ["W7_R6_SECRET"])


def test_windows_a_warning_whose_source_line_holds_the_value():
    warnings.warn("a plain message")  # {literal}


def test_windows_a_warning_whose_message_holds_the_value():
    warnings.warn(UserWarning("message " + os.environ["W7_R6_SECRET"]))
'''


def test_a_warning_gives_nothing_registered_out_message_source_line_and_file_name_included(tmp_path):
    """Codex r3 point 3. A warning whose MESSAGE is plain but whose SOURCE LINE (read again by Python to render it)
    holds the registered value literally, and a warning whose message holds it: the final output (warnings summary)
    shows neither, the session FAILS (return code 1) with the guard's text; with ``-p no:warnings`` (Python renders
    them itself, on the captured error stream) the same."""
    values = _values()
    module = WARNING_PROBE.replace("{literal}", values["W7_R6_SECRET"])
    windows = _windows(values)
    facts = {}
    for label, options in (("pytest", ()), ("python", ("-p", "no:warnings"))):
        run = _probe(tmp_path / f"probe-{label}", values, module, *options)
        facts[label] = {"clean": not _shows(run["console"] + run["xml"], windows), "failed": run["rc"] == 1,
                        "guarded": HEADER in run["console"]}
    assert facts == {label: {"clean": True, "failed": True, "guarded": True} for label in ("pytest", "python")}, facts
