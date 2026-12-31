"""L3 relay policy on top of the single transport-owner queue."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import uuid
import time

import mcp.types as types

from .. import __version__
from ..engine_errors import STORE_FAILURES, store_remedy
from ..idempotency import _json, raw_args_sha256, receipt_of_project
from .request_journal import NOT_EXECUTED, RelayJournal, directory, key, not_executed

READS = {"memory_status", "memory_request_status", "memory_session_brief", "memory_search",
         "memory_get_context", "memory_timeline", "memory_block_get", "memory_list_documents", "memory_search_occurrences"}

MUTATIONS = {"memory_chat_save", "memory_add_facts", "memory_block_set", "memory_forget",
             "memory_ingest", "memory_migrate_v3", "memory_consolidate", "memory_compact"}
READS.update({'memory_task_get', 'memory_task_list', 'memory_task_preview'})
READS.update({'memory_open_dashboard', 'memory_list_items'})  # 4.4.0, Lot 3: MCP App reads (replayable)
MUTATIONS.update({'memory_task_create', 'memory_task_update', 'memory_block_compare_and_set'})
# 4.4.0 (D10): the server's write guard refuses credential-like content before any write (``secret_guard``).
SECRET_REFUSALS = frozenset({"secret_detected", "secret_scan_failed"})
# 4.4.0 (Lot 5, E4/E5): refusals raised BEFORE the mutation is sent (journal, conflicts, an unresolved earlier attempt):
# said "not sent on this attempt", never "uncertain".
NOT_SENT_CODES = frozenset({"journal_integrity_uncertain", "request_conflict", "unresolved_request",
                            "journal_not_durable", "request_purged"})


class IdentityChanged(RuntimeError):
    """The upstream is not the one verified first: locked until the client restarts. Recognised by its type (4.5.0);
    the prefix ``identity_changed:`` is for the reader."""

    def __init__(self, reason: str = "restart the client after operator review"):
        super().__init__(f"identity_changed: {reason}")


# 4.5.0: the server answers, its store is not open: it is starting, or the store is not served until an operator acts
# (``STORE_FAILURES``, Lot 5). Nothing was executed, and no receipt can be read yet.
STORE_NOT_OPEN = STORE_FAILURES | {"engine_initializing"}


def _relay_error(exc):
    """The relay's error of THIS call (``relay.Relay`` tags its exceptions: ``relay_error``), along the cause chain;
    None for a transport that does not tag them (then the shared ``last_error`` is read)."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        error = getattr(exc, "relay_error", None)
        if isinstance(error, dict):
            return error
        exc = exc.__cause__ or exc.__context__
    return None


def unserved(exc) -> str | None:
    """The ``STORE_FAILURES`` code that the relay found when it connected, or None."""
    code = (_relay_error(exc) or {}).get("code")
    return code if code in STORE_FAILURES else None


def _verified_store(transport):
    """The store identity verified by the relay's owner (``transport.state``, 4.4.0 Lot 5 P2), or None."""
    from .relay import valid_store_id

    value = getattr(getattr(transport, "state", None), "store_instance_id", None)
    return value if valid_store_id(value) else None


def body(result):
    if result.isError:
        raise RuntimeError("Upstream control call failed")
    data = result.structuredContent
    if data is None:
        data = json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))
    if not isinstance(data, dict) or data.get("ok") is False:
        raise RuntimeError("Upstream control contract unavailable")
    return data


def response(data):
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                                structuredContent=data)


class PreflightRefusal(RuntimeError):
    """A control read failed before preparing or sending this mutation."""

    def __init__(self, details):
        self.details = details
        super().__init__(json.dumps(details, ensure_ascii=False))


class DurableRelay:
    def __init__(self, transport, settings, *, client_label=None):
        self.transport, self.settings = transport, settings
        # 4.4.0 (Lot 3, A16): the label of this relay's journal files and observations, given by its owner
        # (``memory-os-admin ui``: "admin-ui"); None keeps MEMORY_V4_CLIENT_ID (the stdio relay, unchanged).
        self.client_label = client_label
        self.journal = None
        self.identity = None
        self.connection_observation = None
        self.preflight_failure = None
        self.brief_wire_formats = {"legacy"}
        self.brief_budget_supported = False
        self.brief_client_supported = False
        # 4.4.0 (Lot 3, A17): set by the stdio relay at its handshake; None when not a relay serving a client.
        self.resources = None           # "relayed" | "not_offered_upstream"
        self.ui_extension = None        # the UI extension declared downstream (as the upstream declares it)
        # 4.5.0 (Lot 2): does the server that answered the last mutation preflight refuse, before any execution, a
        # request meant for another store (``http_security``)? None: no preflight yet.
        self.expected_store = None      # "enforced" | "not_offered_upstream"
        self._refused = set()           # attempts refused by a server that could not read its store yet (``_refusal``)
        self._sent = set()              # 4.5.0 (Lot 3): the mutations of THIS session (journal keys)

    def label(self):
        return self.client_label or os.environ.get("MEMORY_V4_CLIENT_ID", "unknown")

    def ledger(self):
        if self.journal is None:
            self.journal = RelayJournal(directory(self.settings), self.settings.url, self.label(),
                                        max_bytes=int(os.environ.get("MEMORY_V4_RELAY_JOURNAL_MAX_BYTES", 10 * 1024**2)),
                                        max_days=float(os.environ.get("MEMORY_V4_RELAY_JOURNAL_MAX_DAYS", 30)))
        return self.journal

    def close(self):
        if self.journal is not None:
            self.journal.close()

    def brief_refusal(self, args, data):
        """The compact brief's own refusal, with the notices of the local journal."""
        from ..brief import compact_error, envelope
        wire = args.get("wire_format", "compact_v2" if "compact_v2" in self.brief_wire_formats else "legacy")
        local = self.ledger().status()
        notices = ["unresolved_requests"] if (local["unresolved_count"] or local["errors"] or local["journal_poisoned"]) else []
        return envelope(compact_error(data, wire_format=wire if wire in {"legacy", "compact_v2"} else "legacy",
                                      budget_tokens=args.get("budget_tokens"), notices=notices))

    async def control(self, op):
        if hasattr(self.transport, "control"):
            return await self.transport.control(op)
        return await self.transport.submit(op, replay=True)

    async def _resolved(self, project):
        """4.5.0 (Lot 3): the project id the server gives ``project`` (an alias...), read by the preflight of a soft-delete
        that is never sent; ``(None, code)`` when it cannot be read now (unknown project, read-only window, no server)."""
        arguments = {"project": project, "item_id": "-", "reason": "-"}
        try:
            checked = await self.control(lambda s: s.call_tool(
                "memory_request_status", {"operation": "memory_forget", "arguments": arguments}))
            data = checked.structuredContent
            if data is None:
                data = json.loads("".join(c.text for c in checked.content if isinstance(c, types.TextContent)))
            kind, target = json.loads(data["scope"]) if isinstance(data, dict) and data.get("ok") is not False else (
                None, None)
        except Exception:  # noqa: BLE001 - no server, no contract: unresolved
            return None, "upstream_unavailable"
        if kind != "project" or not isinstance(target, str):
            return None, data.get("code") if isinstance(data, dict) and isinstance(data.get("code"), str) else "unresolved"
        return target, None

    async def _status(self, session, row):
        arguments = {k: row[k] for k in ("request_id", "scope", "operation", "raw_args_sha256", "store_instance_id")}
        data = body(await session.call_tool("memory_request_status", arguments))
        if data.get("contract") == "l3-v2" and data.get("store_instance_id") != row["store_instance_id"]:
            raise IdentityChanged("the receipt belongs to another store; no replay")
        if (data.get("contract") != "l3-v2" or data.get("request_id") != row["request_id"] or data.get("replay_permitted") is not False):
            raise RuntimeError("Receipt contract unavailable; no replay")
        if data.get("status") == "purged":
            # 4.5.0 (Lot 5): the mutation WAS applied, then its content was purged: no uncertainty is left, no result.
            known = self.ledger().records.get(self._key(row))
            if not (known and known["state"] == "completed"
                    and (not not_executed(known) or known.get("result_sha256") == row.get("result_sha256"))):
                # 4.5.0 (Lot 3): journaled once, as a ``completed`` status below; nothing new to write afterwards.
                self.ledger().append(row, "completed")
        if data.get("status") == "completed":
            if "result" not in data:
                raise RuntimeError("Invalid completed receipt; no replay")
            digest = hashlib.sha256(_json(data["result"]).encode()).hexdigest()
            known = self.ledger().records.get(self._key(row))
            if not (known and known["state"] == "completed" and known.get("result_sha256") == digest):
                # 4.5.0 (Lot 3): a status read again is journaled once (each line is an fsync).
                self.ledger().append({**row, "result_sha256": digest}, "completed")
        elif data.get("status") == "not_found" and self._key(row) in self._refused:
            self._close_unexecuted(row)
        return data

    async def _purged(self, session, row, result):
        """4.5.0 (Lot 5): the server refused a purged request_id. The receipt says so too: no uncertainty is kept."""
        try:
            data = result.structuredContent or json.loads(
                "".join(c.text for c in result.content if isinstance(c, types.TextContent)))
            return (data.get("code") == "request_purged"
                    and (await self._status(session, row)).get("status") == "purged")
        except Exception:
            return False  # preserve uncertainty

    async def _refusal(self, session, row, result):
        """4.5.0 (Lot 2): what a refusal of this mutation (``ok: false`` and a ``code``) proves. ``(False, None)``:
        nothing, the entry stays ``blocked``. ``(True, None)``: the RIGHT store did not execute it and holds no receipt of
        it: the attempt is closed, neither uncertain nor in the way of the next one. ``(True, receipt)``: an earlier
        attempt with this ``request_id`` was executed: here is its result.

        An answer alone closes nothing: the server says what it did with THIS attempt, the receipt says whether another
        one succeeded. So the receipt is read, in the same attested store (JSONL reserves the request before it runs the
        handler: ``pending`` there may have applied a part). One exception: ``store_mismatch``, the answer of a store
        that is not the one of this entry. A server whose store is not open yet cannot be read (``outcome: unknown``):
        the attempt is remembered, and closed by the first reading that finds no receipt (:meth:`_status`)."""
        data = result.structuredContent
        try:
            if data is None:
                data = json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))
            if (result.isError or not isinstance(data, dict) or data.get("ok") is not False
                    or not isinstance(data.get("code"), str)):
                return False, None
            if data["code"] in STORE_NOT_OPEN and data.get("outcome") == "unknown":
                self._refused.add(self._key(row))
            elif data.get("outcome") != "not_started":
                return False, None
            elif data["code"] == "store_mismatch" and self.expected_store == "enforced":
                return True, None
            status = await self._status(session, row)
            return status.get("status") in ("not_found", "completed"), status.get("result")
        except Exception:  # noqa: BLE001 - no proof
            return False, None

    @staticmethod
    def _named(result, request_id):
        """A refusal that asks for the SAME ``request_id`` (``outcome: unknown``) says which one: this relay may have made
        it up. Any other answer: unchanged."""
        data = result.structuredContent
        try:
            if data is None:
                data = json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))
        except ValueError:
            return result
        if isinstance(data, dict) and data.get("ok") is False and data.get("outcome") == "unknown":
            return response({**data, "request_id": request_id})
        return result

    def status_required(self, request_id) -> bool:
        """Whether an attempt with ``request_id`` may have been executed before (journaled here or by another relay of
        this endpoint, still running or not, and not refused before any execution), or the journals cannot say: the
        logical operation must then be read (``memory_request_status``) before any new attempt. A journal that cannot be
        read says yes."""
        try:
            journal = self.ledger()
            from .request_journal import held_attempt, scan
            if journal.poisoned or scan(journal.path.parent, exclude=journal.path)["errors"]:
                return True
            return held_attempt(journal.path.parent, journal.endpoint, request_id, exclude=journal.path) or any(
                r["request_id"] == request_id and not not_executed(r) for r in list(journal.records.values()))
        except Exception:  # noqa: BLE001 - no journal, no proof
            return True

    def _key(self, row):
        return key({**row, "endpoint_sha256": self.ledger().endpoint})

    def _close_unexecuted(self, row):
        current = self.ledger().records.get(self._key(row))
        if current is None or not not_executed(current):
            self.ledger().append({**row, "result_sha256": NOT_EXECUTED}, "blocked")
        self._refused.discard(self._key(row))

    async def call(self, name, arguments):
        args = dict(arguments or {})
        journal = self.ledger()
        if name == "memory_request_status":
            if not args.get("request_id"):
                upstream = getattr(self.transport, "upstream_report", None)
                local = journal.status()
                local["recent_completed"] = [{**row, "outcome": "not_started"} if not_executed(row) else row
                                             for row in local["recent_completed"]]
                return response({**local, "connection": {
                    "last_error": getattr(self.transport, "last_error", None),
                    "observation": self.connection_observation,
                    "live_probe": False, "control_deadline_s": getattr(self.transport, "control_timeout_s", 4),
                    "catalog": "session_snapshot", "relay_version": __version__,
                    "preflight_failure": self.preflight_failure,
                    "resources": self.resources, "ui_extension": self.ui_extension,
                    "expected_store": self.expected_store,
                    # 4.4.0 (Lot 5, P4): the identity state, in memory (no request): state, identity, last sequence.
                    "upstream": upstream() if callable(upstream) else None}})
            # Includes resolved local entries so an explicit retry is a status read, never a replay.
            from .request_journal import scan
            records = scan(journal.path.parent, exclude=journal.path)["entries"] + list(journal.records.values())
            # 4.5.0 (Lot 3): the journals of every client and project are here. A call of another project than ``project``
            # is answered as an unknown one, a call of this session too (Codex r1 B1). The journal holds the project id
            # the server resolved: an alias, or a label that the journal does not hold, is resolved by the server
            # (``_resolved``), never sent as such (a 4.4.x server refuses the argument). Among the calls that remain,
            # those of this session come first.
            project = None if args.get("project") == "*" else args.get("project")
            candidates = {key(r): r for r in records if r["request_id"] == args["request_id"]
                          and r["endpoint_sha256"] == journal.endpoint
                          and all(args.get(k) in (None, r[k]) for k in ("scope", "raw_args_sha256", "store_instance_id"))}
            visible = {k: r for k, r in candidates.items() if receipt_of_project(r["scope"], project)}
            if not visible and project is not None:
                # Asked whatever the journal holds, so that the answer tells nothing of the other projects.
                resolved, why = await self._resolved(project)
                if resolved is None:
                    return response({"status": "unknown", "reason": "project_unresolved", "code": why,
                                     "replay_permitted": False, "notice": (
                                         "The server could not resolve this project now; give the project id written "
                                         "in scope, or the scope itself.")})
                visible = {k: r for k, r in candidates.items() if receipt_of_project(r["scope"], resolved)}
            matches = {k: r for k, r in visible.items() if k in self._sent} or visible
            if len(matches) != 1:
                return response({"status": "unknown", "reason": "local_identity_missing_or_ambiguous", "replay_permitted": False})
            row = next(iter(matches.values()))
            data = await self.control(lambda s: self._status(s, row))
            if "result" in data and not (args.get("project") or args.get("scope") or key(row) in self._sent):
                # An identifier alone settles what became of a call of another session; its result, which belongs to a
                # project, goes to who names that project.
                data = {**{k: v for k, v in data.items() if k != "result"}, "reason": "project_required_for_result"}
            return response(data)
        mutation = name in MUTATIONS and not (name in {'memory_add_facts', 'memory_chat_save'} and args.get('mode') == 'preview')
        compact_brief = name == "memory_session_brief" and args.get("mode", "compact") == "compact"
        brief_wire = args.get("wire_format", "compact_v2" if "compact_v2" in self.brief_wire_formats else "legacy")
        brief_budget = args.get("budget_tokens")
        def brief_error(data):
            return self.brief_refusal(args, data)
        upstream_args = args
        if compact_brief:
            from ..brief import compact_error, envelope
            if (brief_wire not in {"legacy", "compact_v2"}
                    or (brief_budget is not None and (not isinstance(brief_budget, int)
                        or isinstance(brief_budget, bool) or not 200 <= brief_budget <= 1500))):
                return envelope(compact_error({"code": "brief_unavailable"}))
            if brief_wire == "compact_v2" and brief_wire not in self.brief_wire_formats:
                return brief_error({"code": "wire_format_unavailable"})
            upstream_args = dict(args)
            if "compact_v2" in self.brief_wire_formats:
                upstream_args["wire_format"] = brief_wire
            else:
                upstream_args.pop("wire_format", None)
            if not self.brief_budget_supported:
                upstream_args.pop("budget_tokens", None)
            if not self.brief_client_supported:
                upstream_args.pop('client_id', None)
        if name in {"memory_consolidate", "memory_compact"} and args.get("dry_run", True) is True:
            mutation = False
        if not mutation:
            if name == "memory_status":
                result = await self.control(lambda s: s.call_tool(name, args))
                data = body(result)
                caps = data.get("capabilities")
                if isinstance(caps, dict):
                    from .connection_proof import artifact
                    self.connection_observation = {
                        "client_id": self.label(),
                        "endpoint_sha256": hashlib.sha256(self.settings.url.encode()).hexdigest(),
                        "observed_at": time.time(), "successful_control": True,
                        "relay": artifact(), "server": {**caps.get("engine", {}),
                            "store_instance_id": caps.get("store", {}).get("instance_id")}}

            else:
                try:
                    result = await self.transport.submit(lambda s: s.call_tool(name, upstream_args), replay=name in READS)
                except Exception as exc:
                    if name != "memory_session_brief" or args.get("mode", "compact") == "detailed":
                        raise
                    return brief_error({"code": unserved(exc) or "upstream_unavailable"})
            if name == "memory_session_brief":
                report = journal.status()
                if args.get("mode", "compact") == "compact":
                    try:
                        data = result.structuredContent
                        if data is None:
                            data = json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))
                    except (ValueError, TypeError, AttributeError):
                        return brief_error({"code": "brief_unavailable"})
                    if not isinstance(data, dict):
                        return brief_error({"code": "brief_unavailable"})
                    if data.get("ok") is False:
                        return brief_error(data)
                    if data.get("mode") == "compact":
                        from ..brief import rebudget, envelope
                        from ..brief_tokens import TokenizerUnavailable
                        notices = ["unresolved_requests"] if (report["unresolved_count"] or report["errors"] or report["journal_poisoned"]) else []
                        try:
                            return envelope(rebudget(data, notices, wire_format=brief_wire, budget_tokens=brief_budget))
                        except TokenizerUnavailable:
                            return brief_error({"code": "tokenizer_unavailable"})
                        except (ValueError, TypeError, AttributeError):
                            return brief_error({"code": "brief_unavailable"})
                    return brief_error({"code": "brief_unavailable"})
                if report["unresolved_count"] or report["errors"] or report["journal_poisoned"]:
                    data = body(result)
                    notice = (f"{report['unresolved_count']} uncertain operations; see memory_request_status. "
                              f"Journal errors: {len(report['errors'])}; never repeat unresolved mutations.")
                    data["request_status_notice"] = notice
                    data["text"] = str(data.get("text", "")) + "\n" + notice
                    result = response(data)
            return result
        request_id = args.get("request_id") or uuid.uuid4().hex
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise ValueError("Invalid logical request_id; nothing sent")
        args["request_id"] = request_id
        raw = raw_args_sha256(args)
        captured = {"code": "preflight_unavailable"}
        executed = None                         # False: sent, and refused by the server before any execution

        async def send(session):
            # Server resolves defaults/scope. This is READ ONLY and is never the mutation itself.
            checked = await session.call_tool("memory_request_status", {"operation": name, "arguments": args})
            checked_data = checked.structuredContent
            if checked_data is None:
                try:
                    checked_data = json.loads("".join(c.text for c in checked.content if isinstance(c, types.TextContent)))
                except ValueError:
                    checked_data = None
            # Preserve a server-authorized preflight refusal; no mutation was sent.
            if not checked.isError:
                if isinstance(checked_data, dict) and checked_data.get("code") in {"maintenance_denied", "project_unknown"}:
                    return checked
                if isinstance(checked_data, dict) and checked_data.get("code") in SECRET_REFUSALS:
                    # 4.4.0 (D10): a definitive refusal of the CONTENT, nothing prepared or sent: no journal line,
                    # no uncertainty, not a readiness failure. The server's answer (code, findings, catalog, outcome
                    # not_started, retryable false) is kept and this attempt is stated as never sent. "Nothing
                    # stored" is said of THIS attempt only: if this request_id already has an entry in a relay
                    # journal (sent by a relay or to a server of 4.3.x, whose answer was lost, or completed), or if
                    # the journals are uncertain, an earlier attempt may have stored the content:
                    # logical_status_required, as for the other preflight refusals.
                    from .request_journal import scan
                    report = scan(journal.path.parent, exclude=journal.path)
                    prior = report["entries"] + list(journal.records.values())
                    status_required = bool(report["errors"] or journal.poisoned or any(
                        r["request_id"] == request_id and r["endpoint_sha256"] == journal.endpoint for r in prior))
                    refusal = {**checked_data, "request_id": request_id, "attempt_outcome": "not_sent",
                               "mutation_sent": False, "automatic_retry": False,
                               "logical_status_required": status_required}
                    if status_required:
                        refusal["message"] = (
                            "No mutation sent on this attempt, but this request_id has an earlier attempt in the "
                            "relay journal (or the journal is uncertain): that attempt may have stored this content. "
                            "Read its status with memory_request_status and this request_id before anything else.")
                    return response(refusal)
            # A timeout, error result or malformed body does not attest an old
            # contract. Only a successful control response can prove its absence.
            if isinstance(checked_data, dict) and checked_data.get("code") == "maintenance_window":
                captured["code"] = "maintenance_window"
                raise RuntimeError("Operator write window; mutation not started")
            if isinstance(checked_data, dict) and checked_data.get("code") == "invalid_arguments":
                captured["code"] = "invalid_arguments"
                raise RuntimeError("Mutation arguments invalid; nothing sent")
            if isinstance(checked_data, dict) and checked_data.get('code') in {'backend_unsupported', 'capability_disabled'}:
                captured['code'] = checked_data['code']
                raise RuntimeError('Work-state capability unavailable; nothing sent')
            if isinstance(checked_data, dict) and checked_data.get("code") in {
                "upstream_not_ready", "engine_not_ready", "engine_initializing"
            }:
                captured["code"] = "upstream_not_ready"
                raise RuntimeError("Upstream is not ready; mutation not sent")
            if isinstance(checked_data, dict) and checked_data.get("code") in STORE_FAILURES:
                captured["code"] = checked_data["code"]             # not a start: waiting changes nothing
                raise RuntimeError("The server does not serve its store; mutation not sent")
            if isinstance(checked_data, dict) and checked_data.get("code") == "retrieval_unavailable":
                captured["code"] = "retrieval_unavailable"
                raise RuntimeError("The server has no usable retrieval model; mutation not sent")
            preflight = body(checked)
            if preflight.get("contract") != "l3-v2":
                captured["code"] = "legacy_unattested"
                raise RuntimeError("Server does not advertise l3-v2")
            captured["code"] = "preflight_invalid"
            operation = "memory_consolidate" if name == "memory_compact" else name
            from .relay import valid_store_id
            if (not valid_store_id(preflight.get("store_instance_id"))
                    or preflight.get("raw_args_sha256") != raw or not preflight.get("scope")
                    or preflight.get("operation") != operation
                    or preflight.get("replay_permitted") is not False):
                raise RuntimeError("Invalid l3-v2 attestation; mutation not sent")
            identity = preflight["store_instance_id"]
            offered = getattr(session, "expected_store_offered", None)
            self.expected_store = "enforced" if offered is not None and offered() else "not_offered_upstream"
            # 4.4.0 (Lot 5, P1): compared to the store the relay's owner VERIFIED (``transport.state``), so the first
            # mutation of a session is attested too; a transport without that state keeps the first preflight's.
            verified = _verified_store(self.transport)
            expected = verified if verified is not None else self.identity
            if expected is not None and identity != expected:
                captured["code"] = "identity_changed"
                if verified is not None:
                    self.transport.state.lock_store(identity)
                raise IdentityChanged("restart client after operator review; mutation not sent")
            self.identity = identity
            self.preflight_failure = None
            row = {k: preflight[k] for k in ("scope", "operation", "raw_args_sha256", "store_instance_id")}
            row["request_id"] = request_id
            captured.update(row)
            from .request_journal import scan
            report = scan(journal.path.parent, exclude=journal.path)
            if report["errors"] or journal.poisoned:
                captured["code"] = "journal_integrity_uncertain"
                raise RuntimeError("Journal integrity uncertain: mutation not sent")
            records = report["entries"] + list(journal.records.values())
            prior = [r for r in records if r["endpoint_sha256"] == journal.endpoint
                     and r["request_id"] == request_id and r["scope"] == row["scope"] and not not_executed(r)]
            if prior:
                if any(r["raw_args_sha256"] != raw or r["store_instance_id"] != identity
                       or r["operation"] != row["operation"] for r in prior):
                    captured["code"] = "request_conflict"
                    raise RuntimeError("Logical request identity conflict; mutation not sent")
                captured["code"] = "preflight_unavailable"  # 4.4.0 (Lot 5, E4): a failed status read sent nothing
                self._sent.add(self._key(row))              # the same arguments: the call is this session's too
                status = await self._status(session, row)
                if status["status"] == "completed":
                    return response(status["result"])
                if status["status"] == "purged":
                    captured["code"] = "request_purged"
                    raise RuntimeError("Request applied earlier, then its content was purged; mutation not sent")
                # 4.5.0: this relay's own attempt, refused by a starting server, was just closed by that reading.
                prior = [r for r in prior if "journal" in r or not not_executed(journal.records[key(r)])]
            if prior:
                captured["code"] = "unresolved_request"
                raise RuntimeError("Unresolved logical request; mutation not sent, no replay")
            captured["code"] = "journal_not_durable"
            self._sent.add(self._key(row))
            journal.append(row, "prepared")
            journal.append(row, "sending")  # fsync must succeed BEFORE entering call_tool.
            captured["code"] = "outcome_uncertain"
            # 4.5.0 (Lot 2): the store may have changed since the preflight: the mutation names the one it is meant for.
            expecting = getattr(session, "expecting_store", None)
            with expecting(identity) if expecting is not None else contextlib.nullcontext():
                result = await session.call_tool(name, args)
            # Tool errors may follow partial writes: the answer alone resolves nothing. A durable receipt does, or
            # (4.5.0) an explicit ``not_started`` together with the proven absence of a receipt (``_refusal``).
            try:
                data = body(result)
            except (ValueError, RuntimeError):
                # Final, and judged first: ``not_started`` is also true of it, but a purged receipt IS a receipt, and the
                # closing below would call the request never executed.
                if await self._purged(session, row, result):
                    return result
                if name in {'memory_task_create', 'memory_task_update', 'memory_block_compare_and_set',
                            'memory_forget'}:
                    # A CAS refusal has a final receipt too. Resolve through a
                    # read, never infer completion from an error or replay it.
                    # 4.4.0 (Lot 3, A5): memory_forget by compare-and-set (revision_conflict) as well.
                    try:
                        resolved = await self._status(session, row)
                        if resolved.get('status') == 'completed':
                            return response(resolved['result'])
                    except Exception:  # noqa: S110 - the outcome stays uncertain, as it was
                        pass  # preserve uncertainty if the receipt is unavailable
                proved, receipt = await self._refusal(session, row, result)
                if receipt is not None:
                    return response(receipt)
                if proved:
                    captured["code"] = "completion_not_durable"
                    self._close_unexecuted(row)
                    return self._named(result, request_id)
                journal.append(row, "blocked")
                return self._named(result, request_id)
            captured["code"] = "completion_not_durable"
            journal.append({**row, "result_sha256": hashlib.sha256(_json(data).encode()).hexdigest()}, "completed")
            return result

        # 4.4.0 (Lot 5, P1): a journaled mutation is not preceded by the owner's store probe: its preflight attests the
        # store (compared above to the verified one) on the same session, just before it.
        verify = {"verify": False} if getattr(self.transport, "verifies_store", False) is True else {}
        try:
            return await self.transport.submit(send, replay=False, **verify)
        except BaseException as exc:
            # Cancellation keeps the last durable sending record. Never swallow cancellation.
            if not isinstance(exc, Exception):
                raise
            if captured["code"] == "outcome_uncertain":
                # 4.5.0 (Lot 2): refused by its HTTP status before any execution (429, 413, 412 another store): proven by
                # the refused request itself, never deduced from the code alone (``relay.refused_call``).
                from .relay import refused_call
                refused = refused_call(exc.__cause__ or exc, name, request_id)
                if refused is not None:
                    row = {k: captured[k] for k in ("scope", "operation", "raw_args_sha256", "store_instance_id",
                                                    "request_id")}
                    journal.append({**row, "result_sha256": NOT_EXECUTED}, "blocked")
                    captured["code"], executed = refused, False
            if captured["code"] == "preflight_unavailable":
                transport_code = ((_relay_error(exc) or getattr(self.transport, "last_error", None) or {})
                                  .get("code"))
                if transport_code in {"authentication_rejected", "token_missing", "token_invalid", "identity_changed",
                                      "host_rejected", "rate_limited", "payload_too_large", "upstream_not_ready",
                                      *STORE_FAILURES}:
                    captured["code"] = transport_code
            if captured["code"] in {"preflight_unavailable", "upstream_not_ready", "legacy_unattested", "preflight_invalid",
                                    "maintenance_window", "invalid_arguments", "backend_unsupported", "capability_disabled", "authentication_rejected", "token_missing", "token_invalid", "identity_changed",
                                    "host_rejected", "rate_limited", "payload_too_large", "retrieval_unavailable", *STORE_FAILURES}:
                status_required = self.status_required(request_id)
                details = {"ok": False, "request_id": request_id, "code": captured["code"],
                           "attempt_outcome": "not_sent", "mutation_sent": False,
                           "outcome": "not_started",
                           "retryable": captured["code"] in {"preflight_unavailable", "upstream_not_ready", "maintenance_window",
                                                              "rate_limited"} and not status_required,
                           "automatic_retry": False, "logical_status_required": status_required,
                           "message": "No mutation sent on this attempt. Retry manually only after readiness and any prior logical status are resolved."}
                if executed is False:
                    details.update(attempt_outcome="refused_before_execution", mutation_sent=True, message=(
                        "The server refused this mutation before running it: this attempt was not executed. It is not "
                        "repeated automatically; to try again, send it with the SAME request_id."))
                elif captured["code"] == "upstream_not_ready":
                    details["message"] += " Use the SAME request_id: an earlier attempt may have been executed."
                elif captured["code"] in STORE_FAILURES:
                    details["message"] = (f"No mutation sent on this attempt: {store_remedy(captured['code'])}. After that, "
                                          "use the SAME request_id: an earlier attempt may have been executed.")
                self.preflight_failure = {**details, "observed_at": time.time()}
                raise PreflightRefusal(details) from exc
            # 4.4.0 (Lot 5, E4/E5): the codes raised before the mutation was sent say so; every other one is uncertain.
            outcome = ("mutation not sent on this attempt" if captured["code"] in NOT_SENT_CODES
                       else "outcome uncertain")
            raise RuntimeError(f"memory-os: request_id={request_id}; code={captured['code']}; {outcome}. "
                               "Use memory_request_status; do not repeat the mutation.") from exc
