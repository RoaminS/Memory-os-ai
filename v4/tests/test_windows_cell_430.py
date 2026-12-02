"""4.3.0, W7: portable tests of the Windows cell tooling (``tools/qualify413/windows_cell.py`` and its helpers), as
``test_qualify_tooling_410.py`` tests the Linux one. They run on every system: the gates themselves need the
``windows-2025`` runner, but the refusal of a qualifying report, the P1 list and marker inventory, the firewall log
reader, the store digest, the uninstall judgement and the workflow's frozen form are decided here."""
import ast
import importlib.util
import json
from pathlib import Path
import re
import sqlite3

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools/qualify413"
LIST = TOOLS / "p1_deselection_windows-x86_64-py311.json"
WORKFLOW = ROOT / ".github/workflows/windows-cell.yml"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"w7_test_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wc = _load("windows_cell")
GITHUB = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch", wc.QUALIFYING_INPUT: "true"}


# ---------------------------------------------------------------- trial / qualifying
def test_a_trial_is_always_allowed_and_says_so():
    assert wc.qualifying_refusal("trial", {}) is None
    assert wc.report_header("trial") == {"mode": "trial", "qualifying": False, "trial": True}
    assert wc.report_header("qualifying") == {"mode": "qualifying", "qualifying": True, "trial": False}


@pytest.mark.parametrize("missing", ["GITHUB_ACTIONS", "GITHUB_EVENT_NAME", wc.QUALIFYING_INPUT])
def test_a_qualifying_report_needs_github_a_dispatch_and_the_explicit_input(missing):
    assert wc.qualifying_refusal("qualifying", GITHUB) is None
    assert wc.qualifying_refusal("qualifying", {k: v for k, v in GITHUB.items() if k != missing})
    for wrong in ("false", "True", "1", ""):
        assert wc.qualifying_refusal("qualifying", {**GITHUB, missing: wrong})
    assert wc.qualifying_refusal("qualifying", {**GITHUB, "GITHUB_EVENT_NAME": "push"})


@pytest.mark.parametrize("environ", [{}, {**GITHUB, "GITHUB_EVENT_NAME": "push"},
                                     {**GITHUB, wc.QUALIFYING_INPUT: "false"}])
def test_the_tool_refuses_a_qualifying_run_before_doing_anything(tmp_path, capsys, monkeypatch, environ):
    output = tmp_path / "report"

    class Sentinel:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Run reached: the refusal must come before any action")

    monkeypatch.setattr(wc, "Run", Sentinel)
    rc = wc.main(["--cell", wc.CELL, "--dist", str(tmp_path / "dist"), "--cpython", "3.11.18", "--output",
                  str(output), "--mode", "qualifying"], environ=environ)
    assert rc == 2 and not output.exists()
    refusal = json.loads(capsys.readouterr().err)
    assert refusal["ok"] is False and refusal["mode"] == "qualifying" and refusal["refused"]


def test_the_workflow_never_asks_for_a_qualifying_report_unless_dispatched_with_the_input():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.findall(r"runs-on: (\S+)", text) and all(
        label in ("windows-2025", "ubuntu-24.04") for label in re.findall(r"runs-on: (\S+)", text))
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "windows-latest" not in code and "ubuntu-latest" not in code
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", use) for use in uses), uses
    # the only place where the mode can become "qualifying": an explicit dispatch input, false by default
    assert "--mode qualifying" not in text
    assert text.count("inputs.qualifying") == 2 and re.search(r"qualifying:\n\s+description: .+\n\s+type: boolean\n"
                                                              r"\s+default: false", text)
    assert "github.event_name == 'workflow_dispatch' && inputs.qualifying" in text


def test_the_d6_image_family_is_the_label_windows_2025_whatever_its_tool_set():
    assert wc.image_family("win25-vs2026") == wc.IMAGE_OS == wc.image_family("win25")
    assert wc.image_family("win22") != wc.IMAGE_OS and wc.image_family(None) is None and wc.image_family("") is None


# ---------------------------------------------------------------- the P1 list and the markers
def test_the_windows_p1_list_is_usable_and_every_entry_and_family_is_motivated():
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    assert wc.p1_list_problems(listed) == []
    assert listed["familles_marqueurs"]["posix_only"] and set(listed["marqueurs_attendus"]) <= set(wc.P1_MARKERS)
    selection = wc.p1_selection(listed)
    assert len([a for a in selection if a.startswith("--ignore=")]) == listed["comptes"]["ignore"]
    assert len([a for a in selection if a.startswith("--deselect=")]) == (listed["comptes"]["deselect_commun"]
                                                                          + listed["comptes"]["deselect_cellule"])


@pytest.mark.parametrize("mutate, expected", [
    (lambda d: d["familles_marqueurs"]["posix_only"]["host-sim"].update(motif=" "), "family not motivated"),
    (lambda d: d["familles_marqueurs"]["posix_only"]["host-sim"].pop("decision"), "family not motivated"),
    (lambda d: d["marqueurs_attendus"]["posix_only"].update({"ghost": {"tests/test_x.py": 1}}), "unknown family"),
    (lambda d: d["marqueurs_attendus"]["posix_only"].update({"host-sim": {"tests/test_x.py": 0}}), "counts per"),
    (lambda d: d["familles_marqueurs"].pop("windows_only"), "familles_marqueurs: exactly"),
    (lambda d: d["par_cellule"]["windows-x86_64-py311"]["deselect"][0].pop("preuve"), "entry not motivated"),
    (lambda d: d.update(cellule="ubuntu2404-x86_64-py311"), "list of cell"),
    (lambda d: d.update(format="qualify413-p1-deselection-v1"), "format is not"),
])
def test_an_unmotivated_family_or_entry_makes_the_list_unusable(mutate, expected):
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    mutate(listed)
    assert any(expected in problem for problem in wc.p1_list_problems(listed)), wc.p1_list_problems(listed)


def _collected(marks):
    return {"collected": 10, "markers": {"posix_only": marks, "windows_only": {}}, "deselected": []}


def test_the_marker_inventory_is_judged_exactly():
    listed = {"familles_marqueurs": {"posix_only": {"a": {}}, "windows_only": {}},
              "marqueurs_attendus": {"posix_only": {"a": {"tests/test_x.py": 2}}}}
    one = [{"args": ["a"], "kwargs": []}]
    ok = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": one})
    assert wc.marker_problems(ok, listed) == ([], {"posix_only": {"a": {"tests/test_x.py": 2}}, "windows_only": {}})
    assert wc.marker_problems(_collected({"tests/test_x.py::f[1]": one}), listed)[0]          # one missing
    three = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": one, "tests/test_x.py::g": one})
    assert wc.marker_problems(three, listed)[0]                                                # one more
    unknown = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": [{"args": ["b"], "kwargs": []}]})
    assert any("unknown family" in p for p in wc.marker_problems(unknown, listed)[0])
    loose = _collected({"tests/test_x.py::f[1]": one, "tests/test_x.py::f[2]": [{"args": [], "kwargs": ["family"]}]})
    assert any("exactly one mark" in p for p in wc.marker_problems(loose, listed)[0])
    both = {"collected": 2, "markers": {"posix_only": {"tests/test_x.py::f": one},
                                        "windows_only": {"tests/test_x.py::f": one}}}
    assert any("both markers" in p for p in wc.marker_problems(both, listed)[0])


def test_every_platform_marker_of_the_suite_names_a_family_of_the_list():
    """Static mirror of the gate's inventory: each ``pytest.mark.posix_only`` / ``windows_only`` decorator in
    ``v4/tests`` carries ONE string family code of the list, and the files that carry markers are exactly the files of
    ``marqueurs_attendus`` (the gate counts the collected items on the runner)."""
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    files = {marker: set() for marker in wc.P1_MARKERS}
    for path in sorted((ROOT / "v4/tests").rglob("test_*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in wc.P1_MARKERS:
                code = [a.value for a in node.args if isinstance(a, ast.Constant)]
                assert len(node.args) == 1 and len(code) == 1 and not node.keywords, (path.name, node.lineno)
                assert code[0] in listed["familles_marqueurs"][node.func.attr], (path.name, code)
                files[node.func.attr].add(path.relative_to(ROOT / "v4").as_posix())
    expected = {marker: {f for by_file in listed["marqueurs_attendus"].get(marker, {}).values() for f in by_file}
                for marker in wc.P1_MARKERS}
    assert files == expected and files["posix_only"]


def test_a_deselection_is_explained_by_its_marker_or_by_a_list_prefix_as_pytest_matches_it():
    listed = {"tests/test_a.py::test_f", "tests/test_b.py::Class"}
    assert wc.deselection_explained("tests/test_a.py::test_f[x]", set(), listed)
    assert wc.deselection_explained("tests/test_b.py::Class::test_g", set(), listed)
    assert wc.deselection_explained("tests/test_c.py::test_h", {"tests/test_c.py::test_h"}, listed)
    assert not wc.deselection_explained("tests/test_c.py::test_h", set(), listed)


def test_a_collection_error_is_a_case_without_item(tmp_path):
    junit = tmp_path / "j.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="" name="v4.tests.test_x"><error message="collection '
                     'failure"/></testcase><testcase classname="v4.tests.test_y" name="test_a"><failure/></testcase>'
                     '<testcase classname="v4.tests.test_y" name="test_b"/></testsuite></testsuites>')
    assert wc.collection_errors(junit) == 1


# ---------------------------------------------------------------- P3 firewall log, P5W judgement, store digest
HEADER = ("#Version: 1.5\n#Software: Microsoft Windows Firewall\n#Time Format: Local\n#Fields: date time action "
          "protocol src-ip dst-ip src-port dst-port size tcpflags tcpsyn tcpack tcpwin icmptype icmpcode info path pid\n")


def _drop(pid, dst="1.1.1.1", port=443, action="DROP", path="SEND", protocol="TCP"):
    return f"2026-12-02 10:00:01 {action} {protocol} 10.1.0.4 {dst} 49752 {port} 0 - 0 0 0 - - - {path} {pid}\n"


def test_the_firewall_log_reader_keeps_outbound_drops_with_their_pid():
    text = HEADER + _drop(4242) + _drop(4, dst="10.1.0.4", port=137, path="RECEIVE", protocol="UDP") + \
        _drop(900, action="ALLOW") + "short line\n"
    drops = wc.firewall_drops(text)
    assert [(d["dst"], d["dport"], d["pid"]) for d in drops if "malformed" not in d] == [("1.1.1.1", "443", "4242")]
    assert [d["malformed"] for d in drops if "malformed" in d] == ["short line"]


def _verdict(head, region, pid=4242, **kw):
    data = (head + region).encode("ascii") if isinstance(region, str) else head.encode() + region
    return wc.firewall_log_verdict(data, offset=len(head), probe_pid=pid,
                                   prefix_sha256=kw.get("prefix") or __import__("hashlib").sha256(head.encode()).hexdigest())


def test_b1_every_drop_of_the_region_is_judged_even_one_logged_after_the_previews_ended():
    """Codex W7 r1 (B1): a preview attempt logged LATE (after the previews, even after the control) is an attempt;
    the control is the probe's own pid only."""
    head = HEADER + _drop(111)                       # the pre-control, before the judged region
    clean = _verdict(head, _drop(4242))
    assert clean == {"problems": [], "control": clean["control"], "others": []} and len(clean["control"]) == 1
    late = _verdict(head, _drop(4242) + _drop(5150, dst="20.1.1.1"))          # a preview drop written after the control
    assert late["control"] and [d["pid"] for d in late["others"]] == ["5150"]
    early = _verdict(head, _drop(5150, dst="20.1.1.1") + _drop(4242))
    assert [d["pid"] for d in early["others"]] == ["5150"]
    other_pid = _verdict(head, _drop(5150))                                     # same target, another process
    assert other_pid["control"] == [] and len(other_pid["others"]) == 1


@pytest.mark.parametrize("data, offset_head, expected", [
    (None, HEADER, "absent"),
    (HEADER[:10].encode(), HEADER, "truncated"),
    (("#Version: 9\n" + HEADER[12:]).encode(), HEADER, "truncated"),          # same length, rewritten before
    ((HEADER + HEADER + _drop(4242)).encode(), HEADER, "restarted"),
    ((HEADER + "2026-12-02 10:00:01 DROP \xe9\n").encode("latin-1"), HEADER, "unreadable"),
    ((HEADER + "2026-12-02 10:00:01 DROP TCP 1 2\n" + _drop(4242)).encode(), HEADER, "malformed"),
])
def test_b1_an_absent_truncated_reset_or_unreadable_log_refuses(data, offset_head, expected):
    verdict = wc.firewall_log_verdict(data, offset=len(offset_head), probe_pid=4242,
                                      prefix_sha256=__import__("hashlib").sha256(offset_head.encode()).hexdigest())
    assert any(expected in problem for problem in verdict["problems"]), verdict


def _rule(program, **kw):
    return {"Name": "r", "Enabled": "True", "Direction": "Outbound", "Action": "Block", "Profile": "Any",
            "Program": program, **kw}


def test_b1_the_effective_state_of_each_rule_is_judged():
    programs = [r"C:\mos-w7\py\python.exe", r"D:\a\uv.EXE"]
    good = [_rule(programs[0]), _rule(programs[1].lower())]
    assert wc.firewall_rule_problems(good, programs) == []
    for bad in ({"Enabled": "False"}, {"Direction": "Inbound"}, {"Action": "Allow"}, {"Profile": "Public"}):
        assert wc.firewall_rule_problems([_rule(programs[0], **bad), _rule(programs[1])], programs), bad
    assert wc.firewall_rule_problems([_rule(programs[0])], programs)                            # one missing
    assert wc.firewall_rule_problems([*good, _rule(r"C:\other.exe")], programs)                 # one more
    assert wc.firewall_rule_problems([_rule(programs[0]), _rule(r"D:\a\uv2.EXE")], programs)   # another program
    log = wc.Path(r"C:\Windows\System32\LogFiles\Firewall\pfirewall.log")
    profiles = [{"Name": n, "Enabled": "True", "LogBlocked": "True", "LogFileName": str(log)}
                for n in ("Domain", "Private", "Public")]
    assert wc.firewall_profile_problems(profiles, log) == []
    assert wc.firewall_profile_problems([{**profiles[0], "LogBlocked": "False"}, *profiles[1:]], log)
    assert wc.firewall_profile_problems(profiles[:2], log)


def test_the_store_digest_reads_a_copy_and_names_the_identity(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("CREATE TABLE store_metadata (key TEXT, value TEXT)")
    con.execute("INSERT INTO store_metadata VALUES ('metadata', ?)", (json.dumps({"store_instance_id": "s-1"}),))
    con.execute("CREATE TABLE items (id TEXT)")
    con.execute("INSERT INTO items VALUES ('a')")
    con.commit()
    con.close()
    raw = (store / "store.sqlite3").read_bytes()
    first = wc.store_digest(store)
    assert first["store_instance_id"] == "s-1" and first["tables"] == {"items": 1, "store_metadata": 1}
    assert (store / "store.sqlite3").read_bytes() == raw and sorted(p.name for p in store.iterdir()) == ["store.sqlite3"]
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("INSERT INTO items VALUES ('b')")
    con.commit()
    con.close()
    assert wc.store_digest(store)["logical_sha256"] != first["logical_sha256"]


def test_the_uninstall_judgement_admits_only_its_protocol():
    record = {"client": "vscode", "revoked": False}
    old = json.dumps({"stamp": "s", "records": [record]}).encode()
    revoked = json.dumps({"stamp": "s", "records": [{**record, "revoked": True, "revoked_by": "uninstall"}]}).encode()
    assert wc.revocation_only(old, revoked) and not wc.revocation_only(old, old)
    assert not wc.revocation_only(old, json.dumps({"stamp": "t", "records": [record]}).encode())
    before = {".copilot/mcp-config.json": "file:a", ".copilot": "dir", ".local/state/memory-os/quickstart/j.json": "file:j",
              "AppData/Roaming/x": "file:x"}
    after = {".local/state/memory-os/quickstart/j.json": "file:k", ".local/state/memory-os/uninstall/u.json": "file:u",
             "AppData/Roaming/x": "file:x"}
    unexpected = wc.uninstall_unexpected(before, after, created={".copilot/mcp-config.json"}, logs_prefix={},
                                         journals_ok=lambda rel: rel.endswith("j.json"))
    assert unexpected == []
    assert wc.uninstall_unexpected(before, {**after, "AppData/Roaming/x": "file:y"},
                                   created={".copilot/mcp-config.json"}, logs_prefix={},
                                   journals_ok=lambda rel: False)


def _small_store(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    con = sqlite3.connect(store / "store.sqlite3")
    con.execute("CREATE TABLE store_metadata (key TEXT, value TEXT)")
    con.execute("INSERT INTO store_metadata VALUES ('metadata', ?)", (json.dumps({"store_instance_id": "s-1"}),))
    con.execute("PRAGMA user_version = 8")
    con.commit()
    con.close()
    (store / "writer.lock").write_bytes(b"")
    return store


SCAN = {"backend": "sqlite", "facts_valid": 12, "forgotten_24h": 0, "live_total": 12, "malformed_lines": 0,
        "truncated_tail": False}
PRODUCT = {"mode": "product", "code": "readonly_open_unqualified_platform",
           "refused": "readonly_open_unqualified_platform: no lock-protected read-only open on Windows"}


def test_b2_offline_d10_judges_the_bytes_of_every_file_not_only_the_rows(tmp_path):
    """Codex W7 r1 (B2): a byte of writer.lock changed is a change, although every table row is the same."""
    store = _small_store(tmp_path)
    digest = wc.store_digest(store)
    expected = {"master_tables": digest["master_tables"], "user_version": digest["user_version"], "facts": 12}
    assert expected == {"master_tables": 1, "user_version": 8, "facts": 12}
    offline = {"mode": "ported-offline", "read": {"tables": 1, "user_version": 8}, "scan": dict(SCAN)}
    before = wc.physical_inventory(store)
    assert wc.offline_readonly_problems(before, wc.physical_inventory(store), PRODUCT, offline, expected) == []
    (store / "writer.lock").write_bytes(b"\x00")
    assert wc.store_digest(store)["logical_sha256"] == digest["logical_sha256"]          # rows unchanged...
    after = wc.physical_inventory(store)
    assert any("changed physically" in p for p in wc.offline_readonly_problems(before, after, PRODUCT, offline,
                                                                                 expected))  # ...bytes changed
    (store / "store.sqlite3-shm").write_bytes(b"")                                          # a file more
    assert any("writer.lock" in p and "shm" in p
               for p in wc.offline_readonly_problems(before, wc.physical_inventory(store), PRODUCT, offline, expected))


@pytest.mark.parametrize("product, offline, expected_problem", [
    ({**PRODUCT, "code": "writer_lock_missing"}, None, "the bail did not refuse"),
    ({"mode": "product", "read": {"tables": 1, "user_version": 8}}, None, "the bail did not refuse"),
    (PRODUCT, {"read": {"tables": 1, "user_version": 8}, "scan": {}}, "scan_sqlite"),
    (PRODUCT, {"read": {"tables": 1, "user_version": 8}, "scan": {**SCAN, "facts_valid": 11}}, "scan_sqlite"),
    (PRODUCT, {"read": {"tables": 2, "user_version": 8}, "scan": SCAN}, "offline read"),
    (PRODUCT, {"read": {}, "scan": SCAN}, "offline read"),
    (PRODUCT, {"error": "OSError", "scan": SCAN}, "offline read"),
])
def test_b2_offline_d10_needs_the_bail_and_the_expected_schema_and_data(tmp_path, product, offline,
                                                                        expected_problem):
    inventory = {"store.sqlite3": {"kind": "file", "size": 1, "sha256": "a"}}
    offline = offline or {"read": {"tables": 1, "user_version": 8}, "scan": SCAN}
    problems = wc.offline_readonly_problems(inventory, inventory, product, offline,
                                            {"master_tables": 1, "user_version": 8, "facts": 12})
    assert any(expected_problem in p for p in problems), problems


WRITER = {"alive_before": True, "alive_after": True, "exit": 0, "opened": {"pid": 7, "facts": 12},
          "closed": {"facts": 12}, "files_during": ["store.sqlite3", "store.sqlite3-shm", "store.sqlite3-wal",
                                                    "writer.lock"]}
EXPECTED = {"master_tables": 15, "user_version": 8, "facts": 12}


@pytest.mark.parametrize("live, writer, ok", [
    ({"read": {"tables": 15, "user_version": 8}}, WRITER, True),
    ({"refused": "store_busy_retry: …", "code": "store_busy_retry"}, WRITER, True),
    ({"refused": "writer_lock_missing: …", "code": "writer_lock_missing"}, WRITER, False),
    ({"refused": "x", "code": "readonly_open_in_writer_process"}, WRITER, False),
    ({"refused": "x", "code": "readonly_open_unqualified_platform"}, WRITER, False),
    ({"error": "OSError: …"}, WRITER, False),
    ({}, WRITER, False),
    ({"read": {"tables": 14, "user_version": 8}}, WRITER, False),
    ({"read": {"tables": 15, "user_version": 8}}, {**WRITER, "alive_after": False}, False),
    ({"read": {"tables": 15, "user_version": 8}}, {**WRITER, "files_during": ["store.sqlite3", "writer.lock"]}, False),
    ({"read": {"tables": 15, "user_version": 8}}, {**WRITER, "closed": None}, False),
    ({"read": {"tables": 15, "user_version": 8}}, {**WRITER, "exit": 1}, False),
])
def test_b2_live_d10_admits_only_a_read_or_a_refusal_of_the_closed_list_while_the_writer_runs(live, writer, ok):
    assert (wc.live_readonly_problems(live, EXPECTED, writer=writer) == []) is ok
    assert "writer_lock_missing" not in wc.LIVE_READONLY_REFUSALS


def _apply(**changes):
    result = {"ok": True, "stamp": "20261202", "steps": {"service": {"created": False, "mode": "foreground"}},
              "responder": {"same_process": True, "identified": True}, "relay": {"connected": True},
              "foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                                  "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 0.2},
              "next_step": {"command": "memory-os-admin serve --profile lexical"},
              "doctor": [{"area": area, "status": "WARN" if area.startswith("connection:") else "PASS"}
                         for area in sorted(wc.P5W_DOCTOR_AREAS)]}
    result.update(changes)
    return result


@pytest.mark.parametrize("change", [
    {"doctor": None}, {"doctor": []}, {"doctor": "not a list"},
    {"doctor": [{"area": a, "status": "PASS"} for a in sorted(wc.P5W_DOCTOR_AREAS) if a != "token"]},
    {"doctor": [{"area": a, "status": "FAIL" if a == "token" else "PASS"} for a in sorted(wc.P5W_DOCTOR_AREAS)]},
    {"foreground_stop": {"event": "CTRL_C_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 1, "port": "free", "writer_lease": "free", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "held", "seconds": 0.2}},
    {"foreground_stop": {"event": "CTRL_BREAK_EVENT", "outcome": "stopped", "exit_code": 0, "child_code": 0,
                         "active_processes": 0, "port": "free", "writer_lease": "free", "seconds": 9.0}},
    {"responder": {"same_process": True}}, {"relay": {}},
])
def test_b3_the_apply_needs_doctor_inventory_and_every_field_of_the_temporary_stop(change):
    assert wc.p5w_apply_problems(_apply(), bound=8.0) == []
    assert wc.p5w_apply_problems(_apply(**change), bound=8.0), change


HOST = {"console_window": True, "ready": True, "ready_payload": {"ready": True, "pid": 1, "version": "4.2.0",
                                                                 "commit": "c" * 40},
        "ready_profile": "lexical", "ready_unauthenticated": 401, "health_unauthenticated": 401,
        "uninstall_while_serving": {"rc": 1, "out": {"blocker_codes": ["uninstall_serve_running"]}},
        "exit_code": 0, "stop_seconds": 0.7, "port_listening_after_stop": False}


@pytest.mark.parametrize("change", [
    {"ready_unauthenticated": 200}, {"ready_unauthenticated": None}, {"health_unauthenticated": 200},
    {"ready_payload": {**HOST["ready_payload"], "commit": "d" * 40}},
    {"ready_payload": {**HOST["ready_payload"], "version": "4.3.0"}},
    {"exit_code": 3}, {"killed_at_the_end": True}, {"port_listening_after_stop": True},
    {"uninstall_while_serving": {"rc": 0, "out": {"blocker_codes": []}}},
])
def test_b3_serve_needs_a_private_ready_and_the_commit_of_the_run(change):
    assert wc.p5w_serve_problems(HOST, commit="c" * 40, version="4.2.0", bound=8.0) == []
    assert wc.p5w_serve_problems({**HOST, **change}, commit="c" * 40, version="4.2.0", bound=8.0), change
    assert wc.p5w_serve_problems(HOST, commit=None, version="4.2.0", bound=8.0)          # no commit to compare


def test_the_d12_control_must_fail_on_the_pywin32_import_itself():
    good = {"rc": 1, "err": "Traceback ...\nModuleNotFoundError: No module named 'win32api'"}
    assert wc.d12_control_problems(good) == []
    assert wc.d12_control_problems({"rc": 1, "err": "SyntaxError"})
    assert wc.d12_control_problems({"rc": 2, "err": good["err"]})


def test_p8bw_readers_need_both_moments_and_the_five_comparisons():
    full = {key: True for key in wc.P8BW_SAME_KEYS}
    assert wc.p8bw_same_problems({"opened": full, "restored": full}) == []
    for bad in ({}, None, {"opened": full}, {"opened": {}, "restored": full},
                {"opened": {**full, "marker": False}, "restored": full},
                {"opened": {k: v for k, v in full.items() if k != "facts"}, "restored": full}):
        assert wc.p8bw_same_problems(bad), bad


def test_free_ports_are_never_the_production_ones():
    assert all(wc.free_port() not in wc.FORBIDDEN_PORTS for _ in range(20))


# ---------------------------------------------------------------- helpers run on Windows: their form
@pytest.mark.parametrize("name", ["windows_console_host", "windows_relay_case", "windows_cell", "p8bw_worker",
                                  "p8bw_create", "p1_marker_plugin"])
def test_no_helper_ever_stops_a_process_with_terminate(name):
    """D11/P5W/P7: a stop is CTRL_BREAK_EVENT; ``terminate()`` (TerminateProcess on Windows) is never called."""
    tree = ast.parse((TOOLS / f"{name}.py").read_text(encoding="utf-8"))
    calls = [node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute)]
    assert "terminate" not in calls


def test_the_token_is_only_ever_an_authorization_header():
    """P5W/P7: the token is read from the product's file and only put in the Authorization header: no print, no
    argument, no write of it anywhere."""
    for name in ("windows_console_host", "windows_relay_case"):
        text = (TOOLS / f"{name}.py").read_text(encoding="utf-8")
        assert "Bearer " in text
        tree = ast.parse(text)
        printed = [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Name) and node.func.id == "print"]
        assert all("token" not in call for call in printed), printed
    assert "token" not in json.dumps(wc.P5W_CLIENT_FILES)


def test_p8bw_admits_only_the_published_420_wheel():
    create = _load("p8bw_create")
    assert create.P8BW_WHEEL_420 == wc.P8BW_WHEEL_420
    assert wc.P8BW_WHEEL_420["sha256"] == "2782308691d7968bbe4e115ab05efe56114886ba00d4dbc74597f4b6af49a2af"


def test_p8bw_sums_cover_every_file_but_themselves(tmp_path):
    create = _load("p8bw_create")
    (tmp_path / "store").mkdir()
    (tmp_path / "store/store.sqlite3").write_bytes(b"x")
    (tmp_path / "report.json").write_text("{}")
    (tmp_path / "SHA256SUMS").write_text("old")
    lines = create.sums_text(tmp_path).splitlines()
    assert [line.split("  ", 1)[1] for line in lines] == ["report.json", "store/store.sqlite3"]
    assert all(re.fullmatch(r"[0-9a-f]{64}  \S+", line) for line in lines)
