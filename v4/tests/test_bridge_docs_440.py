"""4.4.0, Lot 5 (arbitrages P5, P11, P12; D13, D14): the documentation of the SSH bridge and of the hardened relay
says what the code does (anti-drift). Static reads (UTF-8, any OS), the AST of ``ops/ssh_bridge.py`` and pure functions
(``ssh_bridge.ssh_argv``, ``relay.backoff_delays``, ``settings.relay_timing_refusal``); nothing is run, written or
contacted.

- ``v4/docs/SSH_BRIDGE_v1.md``: its codes table is exactly ``ssh_bridge.CODES``, each code with the exit code(s) the
  module gives it (read from its ``BridgeRefused(...)`` calls and its ``return <rc>, {...}`` reports, never copied);
  its notices table is exactly ``ssh_bridge.NOTICES``; it holds the exact commands ``ssh_bridge.ssh_argv`` builds (both
  directions, port 8766, and the generic ``P``/``DEST`` form), the usage of ``--help``, every key of the two success
  reports, every detail key and every ``step`` of a refusal; every ``-L``/``-R`` of the docs keeps ONE port on both
  ends but the single deliberate mismatch of the manual run, and no ``-R`` uses 8765 (P11); the manual run sets
  ``MEMORY_V4_URL`` on 8766 before its first ``bridge prepare`` and passes ``--port 8766`` (P11); its pilot compiles;
- ``v4/docs/OPERATIONS.md`` (P12): the numbered sections are 1 to 5, once each and in order (the numbering of the Lots
  3-5 reconciled); the relay timing table is exactly ``settings.RELAY_TIMING_ENV`` (names, defaults, bounds); the
  texts it quotes are the code's (refusal, start failure, bounds, pauses); runbooks RB-01 to RB-09; section 5 and the
  dashboard's refusals name the new codes; the sentences pinned by ``test_readme_claims_440`` are unchanged;
- ``v4/docs/CONTRACTS_L3_L4_v2.md`` (P5): the fail-closed amendment replaces "the legacy server may still serve
  reads"; ``docs/CLIENTS.md``: remote clients run ``bridge verify`` then ``snippet`` on their own machine, never
  ``quickstart``; ``v4/docs/ARCHITECTURE.md``: both modules, with placeholders only;
- no document holds a finding of the secret guard.

LEXICAL module, portable: the same tests on every system (no native test, no marker, no skip).
"""
from __future__ import annotations

import ast
from pathlib import Path
import re
import shlex

import pytest

from memory_os_v4 import secret_guard
from memory_os_v4.ops import cli, relay
from memory_os_v4.ops import ssh_bridge as sb
from memory_os_v4.ops.settings import RELAY_TIMING_ENV, RelayTiming, relay_timing_refusal

ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DOC = ROOT / "v4" / "docs" / "SSH_BRIDGE_v1.md"
OPERATIONS = ROOT / "v4" / "docs" / "OPERATIONS.md"
CONTRACTS = ROOT / "v4" / "docs" / "CONTRACTS_L3_L4_v2.md"
CLIENTS = ROOT / "docs" / "CLIENTS.md"
ARCHITECTURE = ROOT / "v4" / "docs" / "ARCHITECTURE.md"
DEST = "user@vps"
FORWARD = re.compile(r"-([LR]) 127\.0\.0\.1:([^\s:`]+):127\.0\.0\.1:([^\s:`]+)")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def section(text: str, start: str, end: str | None = None) -> str:
    begin = text.index(start)
    if end is None:
        return text[begin:]
    return text[begin:text.index(end, begin + len(start))]


def table(text: str) -> dict:
    """The rows ``| `name` | cells... |`` of a Markdown text: name -> the stripped cells after it."""
    rows = {}
    for line in text.splitlines():
        match = re.match(r"\| `([^`]+)` \|(.*)\|\s*$", line)
        if match:
            rows[match.group(1)] = [cell.strip() for cell in match.group(2).split("|")]
    return rows


def module_tree() -> ast.Module:
    return ast.parse(Path(sb.__file__).read_text(encoding="utf-8"))


def refusal_calls():
    return [node for node in ast.walk(module_tree()) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == "BridgeRefused"]


def exit_codes_of_the_module() -> dict:
    """code -> the set of exit codes ``ops/ssh_bridge.py`` gives it: a literal ``BridgeRefused(code, ..., rc=N)`` (1
    when ``rc`` is absent), a report ``return N, {"code": ...}``, and 1 for the codes a refusal computes (the relay's
    codes, the probe and listener tables), whose calls never pass ``rc``."""
    found: dict = {}
    computed_calls = 0
    for node in refusal_calls():
        rc = next((keyword.value.value for keyword in node.keywords if keyword.arg == "rc"), 1)
        if isinstance(node.args[0], ast.Constant):
            found.setdefault(node.args[0].value, set()).add(rc)
        else:
            assert rc == 1, ast.dump(node)
            computed_calls += 1
    for node in ast.walk(module_tree()):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and len(node.value.elts) == 2:
            rc_node, report = node.value.elts
            if isinstance(rc_node, ast.Constant) and isinstance(report, ast.Dict):
                for key, value in zip(report.keys, report.values):
                    if isinstance(key, ast.Constant) and key.value == "code" and isinstance(value, ast.Constant):
                        found.setdefault(value.value, set()).add(rc_node.value)
    computed = (set(sb.RELAY_CODES) | {code for code, _ in sb._PROBE_REFUSALS.values()}
                | {code for code, _ in sb._LISTENER_REFUSALS.values()})
    for code in computed:
        found.setdefault(code, set()).add(1)
    assert computed_calls >= 3        # the probe, listener and identity refusals: the reading is not vacuous
    return found


def success_report_keys(function: str) -> list:
    [definition] = [node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == function]
    keys = []
    for node in ast.walk(definition):
        if (isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and len(node.value.elts) == 2
                and isinstance(node.value.elts[0], ast.Constant) and node.value.elts[0].value == 0
                and isinstance(node.value.elts[1], ast.Dict)):
            keys += [key.value for key in node.value.elts[1].keys if isinstance(key, ast.Constant)]
    assert keys, function
    return keys


# ------------------------------------------------------------------------------------------- SSH_BRIDGE_v1.md
def test_the_bridge_doc_lists_every_code_with_the_exit_code_of_the_code():
    doc = read(BRIDGE_DOC)
    codes = table(section(doc, "## 7. Codes", "Notices ("))
    assert set(codes) == sb.CODES and len(sb.CODES) == 34
    expected = exit_codes_of_the_module()
    assert set(expected) == sb.CODES                            # every code is produced, every produced code listed
    documented = {code: {int(digit) for digit in re.findall(r"\b([012])\b", cells[1])} for code, cells in codes.items()}
    assert documented == expected
    assert expected["bridge_prepared"] == expected["bridge_verified"] == {0}
    assert expected["reverse_default_port_refused"] == {2} and expected["store_identity_mismatch"] == {1}
    for code, cells in codes.items():
        both = code in sb.COMMON_CODES or (code in sb.PREPARE_CODES and code in sb.VERIFY_CODES)
        assert cells[0] == ("both" if both else "prepare" if code in sb.PREPARE_CODES else "verify"), code


def test_the_bridge_doc_lists_every_notice():
    doc = read(BRIDGE_DOC)
    notices = table(section(doc, "Notices (", "## 8. "))
    assert set(notices) == sb.NOTICES and len(sb.NOTICES) == 6


def test_the_bridge_doc_holds_the_exact_commands_and_the_usage_of_help():
    doc = read(BRIDGE_DOC)
    for server_on in ("remote", "local"):
        assert shlex.join(sb.ssh_argv(server_on, 8766, DEST)) in doc, server_on
        generic = " ".join(["ssh", *sb.SSH_OPTIONS, sb.FORWARD_FLAGS[server_on], "127.0.0.1:P:127.0.0.1:P", "DEST"])
        assert generic in doc, server_on
    for option in sb.SSH_OPTIONS:
        assert option in doc
    help_text = flat(cli.__doc__)
    bridge = help_text[help_text.index("bridge prepare|verify"):]
    usage_prepare = re.search(r"(prepare --ssh DEST --server-on [^ ]+ \[--port N\])", bridge).group(1)
    usage_verify = re.search(r"(verify \[--expect-store-instance-id ID\])", bridge).group(1)
    assert f"`{usage_prepare}`" in doc and f"`{usage_verify}`" in doc
    for text in (doc, read(OPERATIONS)):
        assert shlex.join(sb.ssh_argv("local", 8765, DEST)) not in text


def test_the_bridge_doc_names_every_key_step_and_detail_of_the_reports():
    text = flat(read(BRIDGE_DOC))
    for function in ("prepare", "verify"):
        for key in success_report_keys(function):
            assert f"`{key}`" in text, (function, key)
    steps, details = {"internal"}, set()
    for node in refusal_calls():
        for keyword in node.keywords:
            if keyword.arg == "step":
                steps.add(keyword.value.value)
            elif keyword.arg not in (None, "rc"):
                details.add(keyword.arg)
    sentence = text[text.index("`step` is one of"):]
    sentence = sentence[:sentence.index(".")]
    assert set(re.findall(r"`([a-z_]+)`", sentence)) - {"step"} == steps
    listed = text[text.index("plus fixed details"):]
    listed = listed[:listed.index(")")]
    assert set(re.findall(r"`([a-z_]+)`", listed)) == details
    assert '`{"ok": false, "code": "...", "step": "...", "error": "..."}`' in text


def test_every_forwarding_of_the_docs_keeps_one_port_and_never_reverses_8765():
    seen = {}
    for path in (BRIDGE_DOC, OPERATIONS, ARCHITECTURE, CLIENTS):
        found = FORWARD.findall(read(path))
        seen[path.name] = [(flag, near, far) for flag, near, far in found if near != far]
        assert not [item for item in found if item[0] == "R" and "8765" in item[1:]], path.name
    # The one deliberate mismatch: the host_rejected step of the manual run, typed by hand (never printed by prepare).
    assert seen == {"SSH_BRIDGE_v1.md": [("L", "8767", "8766")], "OPERATIONS.md": [], "ARCHITECTURE.md": [],
                    "CLIENTS.md": []}


def test_the_manual_run_follows_the_rules_of_p11():
    doc = read(BRIDGE_DOC)
    recipe = section(doc, "## 10. Manual run")
    text = flat(recipe)
    # The first shell block of the run (shell A, on each machine) exports the URL of port 8766, before any prepare.
    block = re.search(r"```sh\n(.*?)```", recipe, re.S)
    assert "MEMORY_V4_URL=http://127.0.0.1:8766/mcp/" in block.group(1) and "export " in block.group(1)
    assert block.end() < recipe.index("memory-os-admin bridge prepare")
    commands = re.findall(r"memory-os-admin bridge prepare [^`\n]*", recipe)
    assert len(commands) == 2 and all("--port 8766" in command for command in commands)
    # Never 8765 on the Mac, not even to see it refused (PB3 of the review): the refusal is the automated tests'.
    assert "Never run `prepare` with `--port 8765` on the Mac, not even to see it refused" in text
    assert "--port 8765" not in text.replace("Never run `prepare` with `--port 8765`", "")
    for rule in ("**Port 8766 on both ends**", "is set BEFORE any `bridge prepare`", "**Throwaway server and files on "
                 "both sides**", "**The two directions one after the other**", "**Never `-R` on 8765 from the Mac.**",
                 "`reverse_default_port_refused`, exit 2", "never a token"):
        assert rule in text, rule
    for code in ("bridge_verified", "store_identity_mismatch", "authentication_rejected", "tunnel_no_upstream",
                 "tunnel_down", "host_rejected", "listener_foreign_owner", "preflight_unavailable",
                 "identity_changed"):
        assert f"`{code}`" in text, code
    assert set(re.findall(r"127\.0\.0\.1:(\d+)", recipe)) == {"8766", "8767"}    # 8767: the mismatch step only


def test_the_pilot_of_the_manual_run_compiles_and_starts_the_packaged_relay():
    recipe = section(read(BRIDGE_DOC), "### The pilot")
    code = re.search(r"```python\n(.*?)```", recipe, re.S).group(1)
    compile(code, "pilot.py", "exec")
    assert '"-m", "memory_os_v4.ops.relay"' in code and "env=dict(os.environ)" in code
    assert "TOKEN" not in code.upper().replace("SAME TOKEN", "")


# ------------------------------------------------------------------------------------------------ OPERATIONS.md
def test_operations_numbering_relay_timing_table_and_quoted_texts():
    raw = read(OPERATIONS)
    text = flat(raw)
    assert re.findall(r"^## (\d+)\. ", raw, flags=re.M) == ["1", "2", "3", "4", "5"]
    relay_section = section(raw, "### Relay reconnection, identity and timing (4.4.0)", "### Text to paste")
    rows = table(relay_section)
    expected = {name: [f"{default:g}", f"{low:g}-{high:g}"] for name, _attr, _kind, default, low, high
                in RELAY_TIMING_ENV}
    assert {name: cells[:2] for name, cells in rows.items()} == expected and len(expected) == 6
    assert "MEMORY_V4_RELAY_" not in section(raw, "## 1. Settings", "## 2. ")       # section 1 unchanged
    quoted = flat(relay_section)
    assert f"`memory-os relay: refused: {relay_timing_refusal(['<NAMES>'])}`" in quoted
    assert "`memory-os relay: cannot reach <URL>: <code>`" in quoted
    for code in sorted(relay.DEFINITIVE_CODES | relay.CONNECT_CODES | {"call_timeout", "upstream_unavailable"}):
        assert f"`{code}`" in quoted, code
    low = sum(relay.backoff_delays(4, 0.25, 2.0, [0.0] * 3))
    high = sum(relay.backoff_delays(4, 0.25, 2.0, [1.0] * 3))
    assert (low, high) == (0.875, 1.75) and f"{low:g} to {high:g} s" in quoted
    assert 25 < RelayTiming().startup_bound_s() <= 30 and "about 30 s at most" in quoted
    assert re.findall(r"\*\*RB-(\d\d) ", raw) == [f"{n:02d}" for n in range(1, 10)]
    bridge = flat(section(raw, "## 5. SSH bridge", "## Candidate 4.0.2"))
    for phrase in (f"memory-os-admin bridge prepare --ssh {DEST} --server-on remote --port 8766",
                   f"memory-os-admin bridge prepare --ssh {DEST} --server-on local --port 8766",
                   "export MEMORY_V4_URL=http://127.0.0.1:8766/mcp/", "`bridge_unsupported_platform`",
                   "`reverse_default_port_refused`", "`host_rejected`", "`SSH_BRIDGE_v1.md`",
                   "never `quickstart` there"):
        assert phrase in bridge, phrase
    dashboard = flat(section(raw, "- **Refusals before service.**", "- **End.**"))
    for code in ("relay_settings_invalid", "connect_timeout", "host_rejected", "identity_unverified"):
        assert f"`{code}`" in dashboard, code
    # The sentences pinned by test_readme_claims_440.py stay as they are.
    assert ("**Claude Code hooks, optional** (printed by `setup`; merge them by hand into `~/.claude/settings.json`, "
            "no installer writes them)") in text
    assert "`memory-os-admin hook session-start` injects the compact project brief" in text


# ------------------------------------------------------------------------------- contract, clients, architecture
def test_the_contract_is_amended_fail_closed():
    text = flat(read(CONTRACTS))
    assert "Le serveur legacy peut encore servir les lectures" not in text
    amendment = text[text.index("**Amendement 4.4.0 (Lot 5, P5) : fail-closed.**"):]
    amendment = amendment[:amendment.index("## 5.")]
    for phrase in ("refuse de démarrer", "`identity_unverified`", "lectures comprises", "4.0.7", "`l3-v2`",
                   "`store_instance_id`", "`call_timeout`", "montée de version du serveur comprise"):
        assert phrase in amendment, phrase


def test_clients_md_sends_remote_clients_to_bridge_verify_then_snippet_on_their_machine():
    raw = read(CLIENTS)
    remote = flat(section(raw, "## Remote clients through the SSH bridge (4.4.0)", "## Three levels"))
    for phrase in ("`memory-os-admin bridge verify`", "`bridge_verified`", "`memory-os-admin snippet <target>`",
                   "**on the machine where the clients run**", "**Never `quickstart` on the client machine**",
                   "the SAME number as the server's port at the other end", "never the token"):
        assert phrase in remote, phrase
    # NB3 of the review: no relative link (the wheel installs CLIENTS.md in share/doc/memory-os-ai/ and the bridge
    # document in share/doc/memory-os-ai/v4/): the document is named, in the repository and in an installation.
    assert not re.search(r"\]\((?!https?://|#)[^)]*\)", raw)
    assert "(`v4/docs/SSH_BRIDGE_v1.md` in the repository; `share/doc/memory-os-ai/v4/` in an installation)" in remote
    pyproject = read(ROOT / "pyproject.toml")
    assert '"share/doc/memory-os-ai/v4" = ["v4/docs/*.md"]' in pyproject and '"docs/CLIENTS.md"' in pyproject
    assert BRIDGE_DOC.is_file()


def test_architecture_names_both_modules_with_placeholders_only():
    raw = read(ARCHITECTURE)
    part = flat(section(raw, "## Relay and SSH bridge (`ops/`, 4.4.0)", "## MCP instructions"))
    for phrase in ("`ops/relay.py`", "`ops/ssh_bridge.py`", "`start_upstream`", "`UpstreamState`",
                   "`memory_request_status {}`", "-L|-R 127.0.0.1:<PORT>:127.0.0.1:<PORT> <DEST>"):
        assert phrase in part, phrase
    assert not re.search(r"\b(8765|8766)\b", part)


def test_the_docs_state_the_residual_windows_the_version_rule_and_the_bounds():
    """Correction of the adversarial review of the Lot 5: the docs no longer claim what the relay and the bridge do not
    do (S2: the preflight -> mutation window; S3/PB2: the server version is compared at each connection only; S4: the
    token of the relays; S5: the bounds of verify; NB4: the rule of the expected identity; B4: exit 2)."""
    bridge = flat(read(BRIDGE_DOC))
    operations = flat(read(OPERATIONS))
    contract = flat(read(CONTRACTS))
    docstring = flat(relay.__doc__).replace("``", "`")
    for text in (bridge, operations, docstring):                                    # S2
        assert "attested by its own preflight" not in text and "still attested by its preflight" not in text
        assert "journaled `completed` under the verified identity" in text
    assert "journalisée `completed` sous l'identité vérifiée" in contract
    for overclaim in ("Another store or another server version: `identity_changed`",          # S3 / PB2
                      "another store or another server version behind the port gives `identity_changed`",
                      "a 4.4.0 relay refuses a server whose version changed during its session (`identity_changed`)"):
        assert overclaim not in operations and overclaim not in bridge
    assert "served until the relay's next reconnection" in operations
    assert "Another server version is seen at the relay's next connection only" in bridge
    assert "compared at each CONNECTION only" in docstring and "comparée qu'à chaque connexion du relais" in contract
    threat = flat(section(read(BRIDGE_DOC), "## 2. Threat model", "## 3. "))     # S4
    assert "Only `verify` inspects the listener" in threat
    assert "the relays of the clients send the token at every (re)connection" in threat
    assert "takes at most about 45 s" not in bridge and "each `/health` probe is bounded as a whole" in bridge  # S5
    assert "no control or separator character" not in bridge                         # NB4
    assert "no control, line or paragraph separator character" in bridge
    timing = flat(section(read(OPERATIONS), "### Relay reconnection, identity and timing (4.4.0)", "### Text to paste"))
    assert "`memory-os-admin ui` and `bridge` answer the JSON code `relay_settings_invalid` (exit 2)" in timing  # B4
    refusals = flat(section(read(OPERATIONS), "- **Refusals before service.**", "- **End.**"))
    assert "Exit 2: `relay_settings_invalid`" in refusals



def test_the_docs_state_the_hand_over_bound_coded_answers_the_volume_residual_and_the_reverse_tunnel():
    """Correction of the pre-review r2 of the Lot 5 (cr2): the docs say what the code does now.

    owner-annulation-1: one upstream request is bounded twice by ``CALL_TIMEOUT_S``, its hand-over to the HTTP transport
    (``relay._BoundedWrite``, passed by ``relay._open`` to the owner's ``ClientSession``) then its answer: 2 x 300 s
    with the defaults, recomputed from the constants everywhere (OPERATIONS, SSH_BRIDGE, CONTRACTS, ARCHITECTURE, the
    relay's docstring); the former single bound is gone. r1-borne-get-1/2: a coded answer is never decoded; the volume
    of a plain answer is the stated residual (Point B); "whatever the pace" and "milliseconds" are gone. r1-borne-get-3:
    a value that carries the token is refused. docs-exactes-1 to 7: ``-R`` needs ``ClientAlive*`` in the sshd of DEST
    and RB-09 names ``tunnel_timeout``; another service is refused with the code of its answer; the preflight refusals
    say "No mutation sent on this attempt"; the client machine pins the store; the relays send the token with every
    HTTP request; the contract names the catalog prefetch; the manual run creates every directory 0700."""
    timing = RelayTiming()
    call, close = timing.call_timeout_s, relay.OWNER_CLOSE_S
    request = 2 * call
    assert (call, request, close) == (300, 600, 5)
    raw_operations = read(OPERATIONS)
    operations, bridge, contract = flat(raw_operations), flat(read(BRIDGE_DOC)), flat(read(CONTRACTS))
    architecture, clients = flat(read(ARCHITECTURE)), flat(read(CLIENTS))
    docstring = flat(relay.__doc__).replace("``", "`")
    timing_text = flat(section(raw_operations, "### Relay reconnection, identity and timing (4.4.0)",
                               "### Text to paste"))
    # owner-annulation-1: hand-over plus answer, from the constants
    assert ("| `MEMORY_V4_RELAY_CALL_TIMEOUT_S` | 300 | 1-3600 | Every upstream request, twice: its hand-over to the "
            "HTTP transport, then its answer (`call_timeout`) |") in raw_operations
    assert (f"then at its answer: at most {request:g} s per upstream request with the defaults (2 x {call:g} s), then "
            f"{close:g} s to leave the connection") in timing_text
    assert (f"(`MEMORY_V4_RELAY_CALL_TIMEOUT_S` each, default {call:g} s: at most {request:g} s per upstream request, "
            "`call_timeout`)") in bridge
    assert (f"at most 2 x `CALL_TIMEOUT_S` for one request ({request:g} s with the defaults), then `OWNER_CLOSE_S` to "
            "leave the connection") in docstring
    assert ("every upstream request is bounded twice (its hand-over to the HTTP transport, then its answer:"
            in architecture)
    assert f"puis sa réponse : {request:g} s au plus par requête avec les valeurs par défaut" in contract
    assert "**Every request is bounded** by `MEMORY_V4_RELAY_CALL_TIMEOUT_S`" not in operations
    assert ("the relay bounds every request (`MEMORY_V4_RELAY_CALL_TIMEOUT_S`, default 300 s: `call_timeout`)"
            not in bridge)
    assert "Chaque requête amont est bornée (`call_timeout`" not in contract
    assert "Every upstream request is bounded: `ClientSession(read_timeout_seconds=CALL_TIMEOUT_S)`" not in docstring
    [opened] = [node for node in ast.walk(ast.parse(Path(relay.__file__).read_text(encoding="utf-8")))
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "_open"]
    sessions = [node for node in ast.walk(opened)
                if isinstance(node, ast.Call) and ast.unparse(node.func) == "ClientSession"]
    assert [ast.unparse(node) for node in sessions] == [
        "ClientSession(read, stack.hand_over, read_timeout_seconds=timedelta(seconds=CALL_TIMEOUT_S))"]
    assert [ast.unparse(node) for node in ast.walk(opened)
            if isinstance(node, ast.Assign) and "_BoundedWrite" in ast.unparse(node.value)] == [
        "stack.hand_over = _BoundedWrite(write)"]                  # cr3 (C2): registered on the connection
    # r1-borne-get-1/2: coded answers, the volume residual, no "pace" or "milliseconds" left
    assert "refuses, at its headers, an answer that declares another content coding" in timing_text
    assert ("Not bounded: the volume of an answer in plain text (the MCP SDK reads an answer whole, without a size "
            "cap)") in timing_text and "(Point B)" in timing_text
    section5 = flat(section(raw_operations, "## 5. SSH bridge", "## Candidate 4.0.2"))
    assert "`health_unrecognized` for `/health`, `upstream_unavailable` for the identity read" in section5
    assert "Not bounded: the volume of a plain-text answer to the identity read" in section5 and "(Point B)" in section5
    assert "A coded answer (any `Content-Encoding` but `identity`) is never read nor decoded" in bridge
    assert "Not bounded (Point B): the VOLUME of a plain-text answer to the identity read" in bridge
    for text in (operations, bridge, docstring, contract):
        assert "whatever the pace" not in text and "millisecond" not in text
    # r1-borne-get-3
    assert (f"`verify` refuses a received value that holds {sb.TOKEN_ECHO_RUN} consecutive characters of it in order, "
            "case ignored, whatever lies between them (never printed)") in bridge
    assert "A received value that carries the token back in a recognized form is refused, never printed." in section5
    # docs-exactes-1: -R and the sshd of DEST; RB-09
    assert "With `-R`, `ClientAliveInterval 15` and `ClientAliveCountMax 3` are required in the sshd of DEST" in bridge
    assert "`ClientAliveInterval` is recommended" not in bridge
    assert "with `-L`, once ssh has ended (about 45 s after the link is lost) new requests fail fast" in bridge
    assert "ssh ends about 45 s after the link is lost; the port is then free again" not in bridge
    assert "`ClientAliveInterval 15` and `ClientAliveCountMax 3` there, required" in section5
    runbook = flat(raw_operations[raw_operations.index("**RB-09 "):raw_operations.index("Incidents: severity")])
    assert "`tunnel_timeout`: the port accepts and nothing answers in time" in runbook
    assert "a stale sshd session of the other machine that still holds the port" in runbook
    # docs-exactes-2: another service on the port
    assert ("Another service on the port is refused too, with the code of its answer: `upstream_unavailable` (an HTTP "
            "error, a coded answer), `connect_timeout` (an `initialize` never answered), `authentication_rejected`") \
        in timing_text
    assert "or another service on the port is refused (`identity_unverified`)" not in operations
    assert "Un autre service sur le port est refusé lui aussi, avec le code de sa réponse" in contract
    # docs-exactes-3: the preflight refusals are not sent
    assert "A mutation refused by its preflight says \"No mutation sent on this attempt\"" in timing_text
    assert "any other failure is \"outcome uncertain\"" not in operations
    # docs-exactes-4: the client machine pins the store
    remote = flat(section(read(CLIENTS), "## Remote clients through the SSH bridge (4.4.0)", "## Three levels"))
    assert "2. `memory-os-admin bridge verify --expect-store-instance-id <ID>`" in remote
    assert "it must answer `bridge_verified` with `pinned` true" in remote
    assert "`memory-os-admin bridge verify`: it must answer" not in clients
    # docs-exactes-5: the token of the relays, with every HTTP request
    threat = flat(section(read(BRIDGE_DOC), "## 2. Threat model", "## 3. "))
    assert ("with every HTTP request of a session (the `initialize`, its notification, each probe, each request, the "
            "closing `DELETE`)") in threat
    assert "only before its first authenticated request" in threat
    assert "once per attempt of a bounded sequence" not in threat
    # docs-exactes-6: the catalog prefetch in the contract
    assert ("et le préchargement du catalogue de la session (`tools/list` ne lit pas le magasin)") in contract
    # docs-exactes-7: every directory of the manual run 0700
    recipe = section(read(BRIDGE_DOC), "## 10. Manual run")
    assert '(umask 077 && mkdir -p "$R/home")' in recipe and 'mkdir -p -m 700 "$R/home"' not in recipe


def compare_and_set_mutations() -> list:
    """The tools whose refused answer ``DurableRelay`` resolves by the read of a receipt (the set literal of
    ``durable_relay``'s journaled send that names ``memory_forget``), read from its AST, never copied."""
    from memory_os_v4.ops import durable_relay

    tree = ast.parse(Path(durable_relay.__file__).read_text(encoding="utf-8"))
    sets = [node for node in ast.walk(tree)
            if isinstance(node, ast.Set) and all(isinstance(element, ast.Constant) for element in node.elts)]
    found = [sorted(element.value for element in node.elts) for node in sets
             if {"memory_forget", "memory_task_create"} <= {element.value for element in node.elts}]
    assert len(found) == 1, found
    return found[0]


def test_the_docs_state_the_composition_of_a_tool_call_the_failed_preflight_the_token_runs_and_the_body_read():
    """Correction of the adversarial review of cr2-fix (cr2-complement); every figure from the constants.

    Faille 1: "at most 600 s for one request" read, in the sense of the client, as one tool call: a tool call chains
    several upstream requests, each bounded twice (``2 x CALL``): the probe (bounded as a whole: ``_verify_request``,
    ``anyio.fail_after(bound)``), the call, the catalog read by which the SDK validates a result
    (``ClientSession._validate_tool_result`` calls ``list_tools`` when the tool is missing from the session's
    catalog), a journaled mutation's preflight and the mutation, each with that read, and the read of a receipt for the
    compare-and-set mutations whose answer is not a success. Hence 5, 8 and 12 x ``CALL`` on an established
    connection, 4 x ``CALL`` more for a read replayed once. Faille 2: a mutation whose preflight failed (not handed
    over, not answered, refused, coded) was not sent; once the mutation itself is being handed over, uncertain.
    Faille 3: a received value that holds ``TOKEN_ECHO_RUN`` consecutive characters of the token, case ignored, is
    refused; the limit is stated (cr3, C1: 24 characters in order, whatever lies between them; the limit is now a copy
    reordered or encoded otherwise, spread over several values, or deprived of one character in every 24:
    cr3-complement, the whole of it in every place, and the module no longer says it never prints the token). Faille 4:
    the authenticated ``/health`` reads at most ``BODY_LIMIT`` plus one read of httpcore (128 KiB), raw."""
    import inspect
    import secrets

    from httpcore._async.http11 import AsyncHTTP11Connection
    from mcp.client.session import ClientSession

    from memory_os_v4.ops import auth

    call = RelayTiming().call_timeout_s
    request = 2 * call                                 # hand-over, then answer
    probe = call                                       # the probe before a request: ONE bound over all of it
    one_call = probe + 2 * request                     # the call, the catalog read that validates its result
    mutation = 2 * (2 * request)                       # preflight and mutation, each with that catalog read
    compare_and_set = mutation + 2 * request           # the read of the receipt, with its catalog read
    replay = 2 * request                               # the replayed read, served without a second probe
    assert (one_call, mutation, compare_and_set, replay) == (5 * call, 8 * call, 12 * call, 4 * call) == (
        1500, 2400, 3600, 1200)
    assert "await self.list_tools()" in inspect.getsource(ClientSession._validate_tool_result)
    assert "self._validate_tool_result(name, result)" in inspect.getsource(ClientSession.call_tool)
    probe_source = inspect.getsource(relay._verify_request)
    assert "bound = CONTROL_TIMEOUT_S if req.control else CALL_TIMEOUT_S" in probe_source
    assert "with anyio.fail_after(bound):" in probe_source
    tools = compare_and_set_mutations()
    assert tools == ["memory_block_compare_and_set", "memory_forget", "memory_task_create", "memory_task_update"]

    raw_operations = read(OPERATIONS)
    operations, bridge, contract = flat(raw_operations), flat(read(BRIDGE_DOC)), flat(read(CONTRACTS))
    architecture = flat(read(ARCHITECTURE))
    docstring = flat(relay.__doc__).replace("``", "`")
    timing_text = flat(section(raw_operations, "### Relay reconnection, identity and timing (4.4.0)",
                               "### Text to paste"))
    # faille 1: per upstream request, then the composition of one tool call
    kinds = ("a probe, a call, the catalog read by which the MCP SDK validates a result, a preflight, a mutation, the "
             "read of a receipt")
    assert f"each request the relay sends to the server ({kinds}) is bounded at its hand-over" in timing_text
    assert f"at most {request:g} s per upstream request with the defaults (2 x {call:g} s)" in timing_text
    assert (f"a call that is neither a journaled mutation nor a control read, its probe (bounded as a whole: "
            f"{probe:g} s), the call, then that catalog read when the tool is missing from the session's catalog: at "
            f"most {one_call:g} s (5 x {call:g} s)") in timing_text
    assert ("a journaled mutation, its preflight then the mutation (or, for a `request_id` already journaled, the "
            f"read of its receipt), each with that catalog read: at most {mutation:g} s (8 x {call:g} s)") \
        in timing_text
    assert ("`memory_task_create`, `memory_task_update`, `memory_block_compare_and_set` and `memory_forget` whose "
            "answer is not a success (an error, `ok` false, not a JSON object) add the read of their receipt, with its "
            f"catalog read: at most {compare_and_set:g} s (12 x {call:g} s)") in timing_text
    assert (f"A read lost once sent is replayed once: after leaving the connection ({relay.OWNER_CLOSE_S:g} s at most) "
            f"and such a sequence, the replayed read itself adds at most {replay:g} s (4 x {call:g} s)") in timing_text
    assert "A control read is bounded as a whole by `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`" in timing_text
    assert "at most 600 s for one request" not in operations and "at most 600 s for one request" not in bridge
    bridge_kinds = kinds.replace("a probe, a call", "the probe, the call")
    assert (f"the relay bounds each upstream request ({bridge_kinds}) at its hand-over to its HTTP transport, then at "
            "its answer") in bridge
    assert (f"on an established connection, at most {one_call:g} s (5 x {call:g} s) for a call that is neither a "
            "journaled mutation nor a control read (bounded as a whole by `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`), "
            f"{mutation:g} s (8 x {call:g} s) for a journaled mutation, {compare_and_set:g} s (12 x {call:g} s) for a "
            "compare-and-set mutation whose answer is not a success (the read of its receipt follows); a read "
            f"replayed once adds {replay:g} s (4 x {call:g} s)") in bridge
    assert ("sur une connexion établie, au plus 5 fois cette borne pour un appel qui n'est ni une mutation "
            "journalisée ni une lecture de contrôle (bornée en tout par `MEMORY_V4_RELAY_CONTROL_TIMEOUT_S`), 8 fois "
            "pour une mutation journalisée, 12 fois pour une mutation à comparaison") in contract
    assert "une lecture reprise y ajoute 4 fois cette borne" in contract
    assert ("On an established connection: at most 5 x `CALL_TIMEOUT_S` for a call that is neither a journaled "
            "mutation nor a control read (`Relay.control`: bounded as a whole by `CONTROL_TIMEOUT_S`), 8 x for a "
            "journaled mutation, 12 x for such a compare-and-set mutation; a read replayed once adds 4 x") in docstring
    assert "(`ClientSession._validate_tool_result`: `tools/list` when the tool is missing from the session's catalog)" \
        in docstring
    assert "one tool call chains several upstream requests, see `OPERATIONS.md`" in architecture
    for name in tools:
        assert f"`{name}`" in contract and f"`{name}`" in timing_text
    # faille 2: a failed preflight was not sent, whatever failed; uncertain once the mutation is being handed over
    assert ("one whose preflight failed (not handed over, not answered, a coded answer: `preflight_unavailable`; "
            "refused: the code of the refusal, see \"Local status\") was not sent (\"No mutation sent on this "
            "attempt\"); once the mutation itself is being handed over to the transport, a lost transport, a bound "
            "reached or a coded answer leaves it *uncertain*") in timing_text
    assert "one whose preflight was not handed over was not sent" not in operations
    assert "any other is *uncertain*" not in operations
    assert ("a mutation as above: a coded preflight, not sent; a coded answer to the mutation itself, *uncertain*"
            in timing_text)
    assert "a preflight not handed over, not answered or answered with a coded answer included" in timing_text
    assert ("A mutation whose preflight failed (not handed over, not answered, refused, a coded answer) was not sent "
            "(\"No mutation sent on this attempt\"); once the mutation itself is being handed over, a lost transport, "
            "a bound reached or a coded answer leaves it *uncertain*, never replayed") in bridge
    assert "a mutation whose answer is lost, or that was not handed over, is reported *uncertain*" not in bridge
    assert ("non envoyée si sa prévalidation a échoué (non remise, sans réponse, refusée, réponse codée), incertaine "
            "dès que la mutation elle-même est en cours de remise") in contract
    assert "non envoyée si sa prévalidation n'a pas été remise, incertaine sinon" not in contract
    assert ("(a 408 during its preflight, at its hand-over, its answer or the catalog read that validates it: not "
            "sent, `preflight_unavailable`; once the mutation itself is being handed over: uncertain)") in docstring
    assert "(not handed over during its preflight: not sent; during the mutation itself: uncertain)" not in docstring
    # faille 3 (cr3, C1): a run of the token IN ORDER, case ignored, whatever lies between them; the stated limit,
    # complete (cr3-complement): reordered or encoded, spread over several values (each checked alone: two halves of a
    # token of 43 characters, 22 + 21, each below the run), deprived of one character in every run (43 = 2 x 21 + 1)
    assert "secrets.token_urlsafe(32)" in inspect.getsource(auth.create_token)
    run, generated = sb.TOKEN_ECHO_RUN, len(secrets.token_urlsafe(32))      # the token the server generates: 43
    assert (run, generated) == (24, 43)
    assert generated // 2 < run and generated - generated // 2 < run and generated < 2 * run
    threat = flat(section(read(BRIDGE_DOC), "## 2. Threat model", "## 3. "))
    spread = (f"a copy spread over several received values, each holding fewer than {run} consecutive characters of "
              "the token in order (each value is checked alone: the token then reads across the printed values, two of "
              f"them for a token of {generated} characters)")
    deprived = (f"a copy deprived of one character in every {run} consecutive ones (for a token of {generated} "
                "characters, all of it but one or two characters)")
    assert (f"`verify` refuses a received value that holds {run} consecutive characters of it in order, case ignored, "
            "whatever lies between them (never printed): a whole copy, a truncated, prefixed or upper-cased one, one "
            "cut into pieces or interleaved with any other characters (a dot, a space, a hyphen, a letter of the "
            "token's own alphabet, every other character). Not recognized (declared limit, Point B): a copy reordered "
            f"or encoded otherwise (another alphabet, a transposition); {spread}; {deprived}.") in threat
    limits = flat(section(read(BRIDGE_DOC), "## 9. Limits", "## 10. "))
    assert (f"a received value that holds {run} consecutive characters of the token in order, case ignored, whatever "
            "lies between them, is refused; not recognized, Point B: a copy reordered or encoded otherwise, spread "
            f"over several received values (each value is checked alone) or deprived of one character in every {run} "
            "consecutive ones)") in limits
    section5 = flat(section(raw_operations, "## 5. SSH bridge", "## Candidate 4.0.2"))
    assert (f"It is recognized by {run} consecutive characters of the token in order, case ignored, whatever lies "
            "between them (a whole copy, a truncated, prefixed or upper-cased one, one cut into pieces or interleaved "
            "with any other characters). Not recognized (declared limit, Point B, `SSH_BRIDGE_v1.md`, section 2): a "
            "copy reordered or encoded otherwise; a copy spread over several received values (each value is checked "
            f"alone: the token then reads across the printed values); {deprived}.") in section5
    module = flat(sb.__doc__)
    for text in (bridge, operations, module, flat(sb._carries.__doc__)):
        assert "a literal copy only" not in text and "A literal check only" not in text
        assert "shorter pieces" not in text and "pieces of 16 characters or more" not in text      # cr3: no longer
    for text in (threat, limits, section5):    # cr3-complement: the former, incomplete limit is gone
        assert "a copy reordered or encoded otherwise is not recognized" not in text
        assert "is not recognized (declared limit, Point B)." not in text
    assert (f"holds ``TOKEN_ECHO_RUN`` ({run}) consecutive characters of the token in order, case ignored, whatever "
            "lies between them (a subsequence)") in module
    assert (f"Not recognized (declared limit, Point B): a copy reordered or encoded otherwise; {spread}; "
            f"{deprived}.") in module
    assert ("copy from one machine to the other, print or log the bearer token it reads (``verify`` sends it only in "
            "its requests to 127.0.0.1; the operator copies it out of band into a 0600 file: only its PATH is shown; a "
            "listener that holds the token may still send it back in a form not recognized, declared limit above, and "
            "the report then prints what it received)") in module
    assert "carry, print or log the bearer token" not in module           # cr4 review F3: verify does send it
    assert ("**The bearer token.** The tool never puts it in a command line, an output, a report or a journal (a "
            "listener that already holds it may send it back in a form `verify` does not recognize, then printed as "
            "received: the declared limit below)") in threat
    assert "It never appears in a command line, an output, a report or a journal." not in bridge
    assert ("never prints the token it reads (`prepare` never reads it; a listener that already holds the token may "
            "send it back in a form `verify` does not recognize, see below)") in section5
    assert "and never prints the token (`prepare` never reads it)." not in operations
    assert f"never one that holds, alone, {run} consecutive characters of the token in order" in module
    assert ("found IN ORDER in ``value`` whatever lies between them (a subsequence, cr3)" in flat(sb._carries.__doc__)
            and ("a copy reordered or encoded otherwise (another alphabet, a transposition); a copy spread over "
                 "several values (each value is checked alone); a copy deprived of one character in every "
                 f"``TOKEN_ECHO_RUN`` consecutive ones (for a token of {generated} characters, all of it but one or "
                 "two characters)")
            in flat(sb._carries.__doc__))
    # faille 4: what the authenticated /health reads
    limit_kib, read_kib = sb.BODY_LIMIT // 1024, AsyncHTTP11Connection.READ_NUM_BYTES // 1024
    assert (limit_kib, read_kib) == (64, 64)
    assert (f"at most {limit_kib} KiB plus one read ({limit_kib + read_kib} KiB), raw, never decoded, for a "
            "`/health` probe") in limits
    assert (f"reads the body RAW, at most {limit_kib} KiB plus one read ({limit_kib + read_kib} KiB), never decoded"
            in flat(sb.__doc__))
    assert "at most 64 KiB read raw" not in bridge and "reads the body RAW, at most 64 KiB, never decoded" not in \
        flat(sb.__doc__)


def test_the_docs_state_the_reconnection_sequence_of_a_request_and_the_held_hand_over_that_ends_a_connection():
    """cr3 (counter-verification of cr2-complement); every figure from the constants and the code.

    C3: a reconnection sequence triggered by a request other than a control read bounds the probe of EACH attempt by
    ``CALL_TIMEOUT_S`` (``_verify_connection``) and goes on to the next attempt when that probe fails before the bound
    (``call_bound_spent`` only when the whole bound is spent): each attempt is its connection (``CONNECT_TIMEOUT_S``,
    ``_open``), its probe (``CALL_TIMEOUT_S``) and its exit (``OWNER_CLOSE_S``), plus the pauses (their caps): 1233.75 s
    with the defaults; a read replayed once: its first try (5 x ``CALL``), the exit, that sequence and the replay
    (4 x ``CALL``): 3938.75 s. The former text ("at most 1200 s more", "waits for that sequence (above)", which named
    the pauses only) is gone. cr3-complement: that figure holds for a read first sent on an established connection; a
    read that first waited for its OWN reconnection sequence (the exit of the connection found lost, the sequence, the
    read served without a second probe: ``verified_for``), then lost once sent, pays the exit, a second sequence and
    the replay: 4877.5 s; the figures assume an unchanged token file (a rotation seen before a request is sent adds an
    exit and a sequence, at most once per relayed call, one ``_Request``: ``req.rotations``; cr3-contre: a read replayed once is two requests,
    each a new ``_Request`` in ``Relay._submit``, so it may pay two rotations, in every document that gives the
    figures). C2: a hand-over held on the connection ends it once the
    request in progress is answered, even when the op absorbed the 408 (``_Connection.stuck``), in every document that
    describes ``call_timeout``."""
    import inspect

    timing = RelayTiming()
    connect, call, close = timing.connect_timeout_s, timing.call_timeout_s, relay.OWNER_CLOSE_S
    attempts = timing.reconnect_attempts
    pauses = sum(relay.backoff_delays(attempts, timing.backoff_base_s, timing.backoff_max_s, [1.0] * (attempts - 1)))
    attempt = connect + call + close
    sequence = attempts * attempt + pauses
    one_call, replay = 5 * call, 4 * call
    replayed = one_call + close + sequence + replay
    own = close + sequence + replay                    # the exit, its own sequence, served without a second probe
    replayed_own = own + own                           # then lost once sent: the exit, a second sequence, the replay
    rotation = close + sequence
    assert (connect, call, close, attempts, pauses, attempt) == (3, 300, 5, 4, 1.75, 308)
    assert (sequence, replayed, replayed_own, rotation) == (1233.75, 3938.75, 4877.5, 1238.75)
    # the code the figures are read from
    connection = inspect.getsource(relay._verify_connection)
    assert "bound = CONTROL_TIMEOUT_S if request is None or request.control else CALL_TIMEOUT_S" in connection
    assert "failure.call_bound_spent = bound == CALL_TIMEOUT_S and request is not None and not request.control" \
        in connection
    assert "with anyio.fail_after(CONNECT_TIMEOUT_S):" in inspect.getsource(relay._open)
    owner = inspect.getsource(relay.owner)
    assert "for number in range(attempts):" in owner
    assert "close.deadline = anyio.current_time() + OWNER_CLOSE_S" in owner
    assert 'getattr(_sole(exc), "call_bound_spent", False) is True' in owner
    assert "if stack.stuck:" in owner and "self.stuck = True" in inspect.getsource(relay._BoundedWrite.send)
    assert "verified_for = carry" in owner and "if req.verify and req is not verified_for:" in owner
    assert "req.rotations += 1" in owner and 'raise ValueError("Token changed repeatedly; nothing sent")' in owner
    raw_operations = read(OPERATIONS)
    operations, bridge, contract = flat(raw_operations), flat(read(BRIDGE_DOC)), flat(read(CONTRACTS))
    architecture = flat(read(ARCHITECTURE))
    docstring = flat(relay.__doc__).replace("``", "`")
    timing_text = flat(section(raw_operations, "### Relay reconnection, identity and timing (4.4.0)",
                               "### Text to paste"))
    # C3
    assert ("Triggered by a request other than a control read, the sequence costs, for each attempt, its connection "
            f"({connect:g} s), its probe ({call:g} s: a probe that fails before that bound leads to the next attempt) "
            f"and its exit ({close:g} s), plus the pauses ({pauses:g} s at most): at most {sequence:g} s with the "
            f"defaults ({attempts} x {attempt:g} s + {pauses:g} s)") in timing_text
    assert (f"so a read replayed once lasts at most {replayed:g} s ({one_call:g} + {close:g} + {sequence:g} + "
            f"{replay:g}) when it was first sent on an established connection, and at most {replayed_own:g} s "
            f"({close:g} + {sequence:g} + {replay:g} + {close:g} + {sequence:g} + {replay:g}) when it first waited for "
            f"its own reconnection sequence (after the exit of the connection found lost, {close:g} s at most, then "
            f"served without a second probe, {replay:g} s at most)") in timing_text
    assert ("These figures assume an unchanged token file: a token rotation seen before a relayed call is sent makes "
            f"it leave the connection and wait for a new sequence first ({close:g} + {sequence:g} s more, at most "
            "once per relayed call: one sending of a tool call to the relay's connection, a journaled mutation with "
            "its preflight, the mutation and the read of its receipt being one; a second rotation for the same call: "
            "nothing sent; a read replayed once is two relayed calls, its first sending and its replay, so it may pay "
            "two rotations)") in timing_text
    assert "at most once per request" not in timing_text      # cr4 review F4: the token is checked once per call
    assert "once per request; a second rotation: nothing sent)" not in timing_text      # cr3-contre: inexact
    submit = inspect.getsource(relay.Relay._submit)                    # each sending is a new request (rotations 0)
    assert "for attempt in (0, 1):" in submit
    assert "request = _Request(op, reply_send, verify=verify, control=control)" in submit
    assert "rotations: int = 0" in inspect.getsource(relay._Request)
    assert "first waits for that sequence (above)" not in operations
    assert f"and a reconnection sequence: at most {replay:g} s more" not in operations
    assert (f"the closing of the connection ({close:g} s) and a reconnection sequence (each attempt: its connection, "
            f"{connect:g} s, its probe, {call:g} s, its exit, {close:g} s, plus the pauses: at most {sequence:g} s): "
            f"at most {replayed:g} s in all; a read that first waited for its own reconnection sequence, at most "
            f"{replayed_own:g} s (the exit of the connection found lost, the sequence and the read served without a "
            f"second probe, {close:g} + {sequence:g} + {replay:g} s, then the same for its replay); these figures "
            "assume an unchanged token file (each token rotation seen before a relayed call is sent adds the exit and "
            f"a sequence, {rotation:g} s, at most once per relayed call: a journaled mutation, its preflight, the "
            "mutation and the read of its receipt included, is one call; a read replayed once is two)") in bridge
    assert "at most once per request" not in bridge
    assert ("A reconnection sequence triggered by a request other than a control read (cr3, C3) costs, for each "
            "attempt, its connection (`CONNECT_TIMEOUT_S`), its probe (`CALL_TIMEOUT_S`: a probe that fails before "
            "that bound leads to the next attempt) and its exit (`OWNER_CLOSE_S`), plus the pauses: at most "
            f"{attempts} x ({connect:g} + {call:g} + {close:g}) + {pauses:g} = {sequence:g} s with the defaults; a "
            f"read replayed once thus lasts at most {one_call:g} + {close:g} + {sequence:g} + {replay:g} = "
            f"{replayed:g} s when it was first sent on an established connection, and at most {close:g} + "
            f"{sequence:g} + {replay:g} + {close:g} + {sequence:g} + {replay:g} = {replayed_own:g} s when it first "
            "waited for its own reconnection sequence") in docstring
    assert ("With an unchanged token file: a rotation seen before a request is sent (`req.rotations`) adds an exit "
            "and a sequence, at most once per request (a second one for the same request: nothing sent); a read "
            "replayed once is two requests (its first sending and its replay, each a new `_Request`), so it may pay "
            "two rotations (cr3-contre)") in docstring
    assert "adds an exit and a sequence, once per request (a second one: nothing sent)" not in docstring

    def french(value: float) -> str:
        return f"{value:g}".replace(".", ",")

    assert ("(chaque tentative : sa connexion, `MEMORY_V4_RELAY_CONNECT_TIMEOUT_S`, sa sonde, "
            "`MEMORY_V4_RELAY_CALL_TIMEOUT_S`, sa sortie, `OWNER_CLOSE_S`, plus les pauses : "
            f"{french(sequence)} s au plus avec les valeurs par défaut) ; une lecture reprise une fois dure donc au "
            f"plus {french(replayed)} s, et au plus {french(replayed_own)} s si elle a d'abord attendu sa propre "
            f"séquence de reconnexion ({close:g} + {french(sequence)} + {replay:g}, puis autant pour sa reprise), ces "
            "chiffres à fichier de jeton inchangé (chaque rotation du jeton vue avant l'envoi d'un appel relayé ajoute "
            f"une sortie et une séquence, {french(rotation)} s, au plus une fois par appel relayé : une mutation "
            "journalisée, prévalidation, mutation et lecture du reçu comprises, est un seul appel ; une lecture reprise "
            "une fois en compte deux)") in contract
    assert "au plus une fois par requête" not in contract
    # C2
    assert ("`call_timeout`: the connection is treated as lost (the next request reconnects); a hand-over held on the "
            "connection ends it once the request in progress is answered, even when that request absorbed the failure "
            "(the read of the receipt of a refused compare-and-set mutation: the refusal is answered, the next request "
            "reconnects)") in timing_text
    assert ("a hand-over held on the connection, even absorbed by the request in progress (the read of the receipt of "
            "a refused compare-and-set mutation), ends the connection once that request is answered") in bridge
    assert ("une remise retenue sur la connexion, même absorbée par la requête en cours (la lecture du reçu d'une "
            "mutation à comparaison refusée), met fin à la connexion une fois cette requête répondue") in contract
    assert ("a hand-over held on a connection ends it once the request in progress is answered, even absorbed"
            in architecture)
    assert ("A hand-over held on the connection ends it after the request in progress even when that request absorbed "
            "the 408 and was answered (cr3, C2: the read of the receipt of a refused compare-and-set mutation; "
            "`_Connection.stuck`): the next request reconnects") in docstring


@pytest.mark.parametrize("path", [BRIDGE_DOC, OPERATIONS, CONTRACTS, CLIENTS, ARCHITECTURE], ids=lambda p: p.name)
def test_the_docs_hold_no_finding_of_the_guard(path):
    assert secret_guard.DEFAULT.scan_text(read(path)) == []


def test_no_absolute_claim_about_the_token_is_left_cr3_contre():
    """cr3-contre (finding 2, point B 1) and the review of the orchestrator's finish (cr4: F1, F2, F3): ``verify``
    reads the token and sends it, in its requests to 127.0.0.1 on the port of ``MEMORY_V4_URL`` (whatever listens there,
    once that port answered the unauthenticated probe as the guard does; on macOS the listener is not inspected); a
    listener that already holds it may send it back in a form ``_carries`` does not recognize, then printed as received
    (declared limit, ``SSH_BRIDGE_v1.md`` section 2). So no text of the tool may say that it never reads, sends,
    transports or prints the token, nor that it sends it only to "the listener of the tunnel": the step ``copy`` of
    ``prepare``, the refusal ``token_missing``, section 1 of the bridge document and the help of ``cli`` say exactly
    what holds and name the declared limit (the module docstring: the test above). Adjacent string literals are joined
    before matching, so the pins do not depend on how the source wraps them."""
    import inspect

    def source(obj) -> str:
        return re.sub(r'"\s+f?"', "", " ".join(inspect.getsource(obj).split()))

    bridge = flat(read(BRIDGE_DOC))
    assert ("Neither starts, stops or watches a process, writes a file, keeps a journal or prints the token it reads "
            "(declared limit: section 2).") in bridge
    assert "keeps a journal or prints the token." not in bridge
    steps = source(sb.prepare)
    for gone in ("This tool never reads, sends or prints the token.", "listener of the tunnel"):
        assert gone not in steps, gone
    assert ("any setup or token create there. prepare never reads the token; verify reads it from MEMORY_V4_TOKEN_FILE "
            "and sends it only to 127.0.0.1 on the port of MEMORY_V4_URL, once that port answered the unauthenticated "
            "probe as the guard does (whatever listens there; on macOS the listener is not inspected); it never prints "
            "it, except as received from a listener that sends it back in a form not recognized (SSH_BRIDGE_v1.md, "
            "section 2).") in steps
    module = source(sb)
    assert "this tool never transports it" not in module
    assert ('"no token file at MEMORY_V4_TOKEN_FILE: copy the server\'s token out of band, mode 0600; this tool never '
            'copies it from one machine to the other (nothing was contacted).",') in module
    doc = " ".join(cli.__doc__.split())
    assert ("(macOS, Linux; runs nothing, never prints the token it reads, declared limit: SSH_BRIDGE_v1.md, "
            "section 2):") in doc
    assert "runs nothing, never the token" not in doc and "never prints the token it reads):" not in doc
    assert ("started or written here; the token it reads is never printed (declared limit: ``SSH_BRIDGE_v1.md``, "
            "section 2).") in " ".join(inspect.getsource(cli.cmd_bridge).split())
    parser = source(cli)
    assert ("verify the tunnel; runs nothing, writes nothing, never prints the token it reads (declared limit: "
            'SSH_BRIDGE_v1.md, section 2)")') in parser
    assert "runs nothing, writes nothing, never the token" not in parser
    assert 'writes nothing, never prints the token it reads")' not in parser


def test_the_docs_state_one_token_read_once_for_the_whole_verify_cr6():
    """cr6 (verdict Codex 4.4.0 Lot 5 r2): ``SSH_BRIDGE_v1.md`` (sections 2, 6 and 9) and ``OPERATIONS.md`` (section 5)
    say that ``verify`` reads the token file ONCE and sends that one token with every authenticated request (the
    identity read's reconnections included), and that a rotation during ``verify`` is not seen (the next ``verify``
    sees it); the code they are read from (static): ONE read of the token in ``verify``, THE token handed to the
    identity read (``_identity(settings, token)``, ``start(..., pinned_token=token)``), and in the relay and the HTTP
    client no read of the file when a token is pinned (``_open``, the owner's connection and rotation check,
    ``auth.auth_headers``). The rule of ``test_no_absolute_claim_about_the_token_is_left_cr3_contre`` holds."""
    import inspect

    from memory_os_v4.ops import auth

    raw = read(BRIDGE_DOC)
    bridge = flat(raw)
    threat = flat(section(raw, "## 2. Threat model", "## 3."))
    assert ("**One token for the whole verification.** `verify` reads the token file ONCE, at its step 2: that one "
            "token is sent by every authenticated request of the verification (the authenticated `/health`, then the "
            "identity read with all its connections and reconnections) and is the one every received value is checked "
            "against (below); the file is never read again while `verify` runs. A rotation of the token file during "
            "`verify` is therefore not seen (its requests keep the token read first: a server that already expects "
            "the new one refuses them, `authentication_rejected`); the next `verify` reads the new token.") in threat
    assert ("2. the token FILE, before any connection (`token_missing`, `token_invalid`), read once for the whole "
            "verification (section 2);") in flat(section(raw, "## 6. `bridge verify`", "## 7."))
    assert ("`verify` reads the token file once and sends that one token with all its authenticated requests (the "
            "unauthenticated probe sends none), so a rotation during `verify` is seen by the next one;") in flat(section(raw, "## 9. Limits", "## 10."))
    assert "with all its requests" not in bridge                     # cr6-verif: the unauthenticated probe sends none
    module = " ".join(sb.__doc__.split())
    assert "sent by every authenticated request of ``verify``" in module and "by every request of ``verify``" not in module
    assert "when ``token`` is given, the token file is not read again" in " ".join(sb.read_identity.__doc__.split())
    assert "keeps a journal or prints the token." not in bridge
    operations = flat(section(read(OPERATIONS), "## 5. SSH bridge", "## Candidate 4.0.2"))
    assert ("the token file (before any connection; read once: that one token is sent by every authenticated request "
            "of `verify`, the reconnections of its identity read included, and a rotation of the file during `verify` "
            "is not seen: the next `verify` reads the new token)") in operations
    # the code
    [verify] = [node for node in ast.walk(module_tree()) if isinstance(node, ast.FunctionDef) and node.name == "verify"]
    calls = [ast.unparse(node) for node in ast.walk(verify) if isinstance(node, ast.Call)]
    assert [call for call in calls if "read_token" in call] == [
        "(read_token if token_reader is None else token_reader)(settings.token_file)"]
    assert "_identity(settings, token)" in calls and "probe_health(port, token, timeout)" in calls
    [read_identity] = [node for node in ast.walk(module_tree()) if isinstance(node, ast.AsyncFunctionDef)
                       and node.name == "read_identity"]
    assert [ast.unparse(node) for node in ast.walk(read_identity) if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "start"] == ["start(settings, group, journal=False, pinned_token=token)"]
    opened = " ".join(inspect.getsource(relay._open).split())
    assert ("if pinned_token is None: if read_token(settings.token_file) is None: raise SecretFileError(\"token_missing: "
            "nothing sent\") client = await stack.enter_async_context(http_client(settings)) else: if not pinned_token: "
            "# cr6-verif: an empty pinned token is refused like an absent file raise SecretFileError(\"token_missing: "
            "nothing sent\") client = await stack.enter_async_context(http_client(settings, pinned_token=pinned_token))") \
        in opened
    owner = " ".join(inspect.getsource(relay.owner).split())
    assert ("if pinned_token is None: token = read_token(settings.token_file) session, init = await _open(stack, "
            "settings) else: token = pinned_token session, init = await _open(stack, settings, "
            "pinned_token=pinned_token)") in owner
    assert "if pinned_token is None and read_token(settings.token_file) != token:" in owner
    assert owner.count("read_token(") == 2
    headers = " ".join(inspect.getsource(auth.auth_headers).split())
    assert headers.index("if pinned_token is not None:") < headers.index("read_token(settings.token_file)")
    assert "auth_headers(settings, pinned_token=pinned_token)" in inspect.getsource(auth.http_client)
