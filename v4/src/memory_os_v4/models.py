"""Pydantic input models for the MCP tool surface (one per tool).

Field descriptions double as the JSON-schema descriptions an LLM client reads
when deciding how to call a tool, so they are written for that audience.
``extra="forbid"`` everywhere so a typo'd argument fails validation instead of
being silently ignored.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .code_anchors import MAX_ANCHORS, CodeAnchorIn, check_list
from .identity_policy import validate_new_identity

_PROJECT_DESC = (
    "Project label to scope this call to; defaults to MEMORY_V4_PROJECT or 'default'. "
    "'*' reads across all projects (writes then go to 'default')."
)
_ISO_DESC_SUFFIX = (" ISO date ('2026-09-12') or datetime, with or without timezone; naive values are read in UTC "
                    "(a date alone is midnight UTC); send an offset such as +01:00 to state another zone.")
_KEYWORDS_DESC = (
    "3-8 lowercase topical keywords (concrete nouns, activities, places, names) describing this "
    "content. Indexed for dense/BM25 recall alongside the text but never shown or appended to it."
)
_QUERIES_DESC = (
    "2-4 short, keyword-rich sub-questions that decompose this query -- name the person/entity for "
    "each piece of evidence needed, one sub-query per part of a comparison/counting/multi-part "
    "question. Each is searched independently and fused with the main query via RRF."
)
_HYPOTHESES_DESC = (
    "1-2 hypothetical sentences the user might have written that would directly answer this query "
    "(HyDE-style). Searched and fused alongside the query and any sub-queries."
)
_ExtraQuery = Annotated[str, Field(max_length=300)]
_FACETS_DESC = (
    "0-8 (subject, predicate, object) facts about this content -- predicate MUST be one of the "
    "closed-vocabulary predicates (see memory_os_v4.facets.PREDICATES / "
    "bench/data/enrich/PREDICATES.md); anything else normalizes to 'other'. Indexed for exact "
    "(subject, predicate) lookup; only fused into ranking when the server's facet channel is "
    "enabled, otherwise stored but unused."
)
# 4.4.0 (chantier 5, K1): the anchors of a statement; see code_anchors.py (no credit in what the model reads, K7).
_CODE_ANCHORS_DESC = (
    "Optional, max 8: code this statement points to (path relative to the repository root, POSIX, no ..; "
    "optional symbol, line, commit hex). Shown, never used for ranking."
)
_QUERY_FACETS_DESC = (
    "0-8 (subject, predicate) pairs this question is about -- no object, this is a query pattern "
    "not a value -- from the same closed predicate vocabulary as facts' facets. Only takes effect "
    "when the server's facet channel is enabled; otherwise ignored."
)


class FacetIn(BaseModel):
    """One (subject, predicate, object) fact-side facet (see PREDICATES.md)."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(..., min_length=1, max_length=80, description="Who/what this facet is about.")
    predicate: str = Field(
        ..., min_length=1, description="One of the closed-vocabulary predicates; anything else -> 'other'."
    )
    object: str | None = Field(None, max_length=200, description="The value, if any (e.g. the pet's name).")


class QueryFacetIn(BaseModel):
    """One (subject, predicate) query-side facet -- a pattern, not a value."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(..., min_length=1, max_length=80, description="Who/what the question is about.")
    predicate: str = Field(
        ..., min_length=1, description="One of the closed-vocabulary predicates; anything else -> 'other'."
    )


class FactIdentityIn(BaseModel):
    """Opaque, caller-declared subject/property identity; never name inference."""
    model_config = ConfigDict(extra="forbid")
    subject_id: str = Field(..., min_length=1, description="Stable unique subject id; distinguish homonyms.")
    predicate: str = Field(..., min_length=1, description="Specific, extensible property; single rejects other/unknown/default. Distinct from retrieval facets.")
    cardinality: Literal["single", "multi"] = Field(..., description="single permits temporal state replacement; multi preserves multiple values.")

    @model_validator(mode="after")
    def guard_single_predicate(self):
        validate_new_identity(self.model_dump())
        return self


class FactIn(BaseModel):
    """One atomic, self-contained fact/summary/procedure/belief to add (ADD-only)."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        ...,
        min_length=1,
        description=(
            "Atomic, self-contained statement: one sentence, explicit subject, no pronouns. "
            "For corrections, provide replaces or a single-valued identity and validity date. "
            "Text similarity alone never supersedes another fact."
        ),
    )
    kind: Literal["fact", "summary", "procedure", "belief"] = Field(
        "fact",
        description=(
            "Item kind: 'fact' for a statement, 'procedure' for a lesson learned (from a success "
            "or a failure), 'summary' for a session/topic recap, 'belief' for a client-asserted "
            "inference."
        ),
    )
    entities: list[str] | None = Field(
        None,
        description=(
            "Specific entity names mentioned, kept specific (\"Nisha's dad\" not \"dad\"; \"NQ\" "
            "not \"index future\"). Auto-extracted from the text if omitted."
        ),
    )
    event_time: str | None = Field(
        None, description="When this became true." + _ISO_DESC_SUFFIX + " Defaults to now."
    )
    valid_from: str | None = Field(
        None, description="From when this is valid." + _ISO_DESC_SUFFIX + " Defaults to event_time."
    )
    valid_until: str | None = Field(
        None, description="When this stops being valid, if known." + _ISO_DESC_SUFFIX
    )
    importance: float = Field(0.5, ge=0.0, le=1.0, description="0-1 weight used for recall ranking.")
    tags: list[str] | None = Field(
        None, description="Freeform tags; use ['todo'] for a pending task the user or agent owes."
    )
    confidence: float = Field(
        1.0, ge=0.0, le=1.0, description="0-1 confidence; lower this instead of omitting an uncertain fact."
    )
    item_id: str | None = Field(
        None, description="Caller-supplied id for advanced/idempotent use; must be globally unique."
    )
    keywords: list[str] | None = Field(None, description=_KEYWORDS_DESC)
    facets: list[FacetIn] | None = Field(None, max_length=8, description=_FACETS_DESC)
    identity: FactIdentityIn | None = Field(None, description="Explicit subject/property identity for facts. Names or retrieval facets alone do not authorize replacement.")
    replaces: list[str] | None = Field(None, description="Ids of facts explicitly replaced in the same project; new validity must start later.")
    code_anchors: list[CodeAnchorIn] | None = Field(None, max_length=MAX_ANCHORS, description=_CODE_ANCHORS_DESC)

    @field_validator("code_anchors")
    @classmethod
    def anchors_list(cls, value):
        # 4.4.0 (K1): [] is absent; a repeated anchor refuses the call (fail-closed, fixed message).
        return check_list(value)


class MessageIn(BaseModel):
    """One raw chat turn."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant", "system", "doc"] = Field(..., description="Speaker role.")
    content: str = Field(..., min_length=1, description="Raw message text.")
    keywords: list[str] | None = Field(None, description=_KEYWORDS_DESC)
    facets: list[FacetIn] | None = Field(None, max_length=8, description=_FACETS_DESC)


class SessionBriefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str | None = Field(None, min_length=1, max_length=200, description="Declarative caller ID for other-client change ranking; the relay fills it from clientInfo. Never authentication or project authorization.")

    mode: Literal["compact", "detailed"] = Field("compact", description="compact bounds the entire MCP envelope; detailed explicitly requests the legacy full structure.")
    wire_format: Literal["legacy", "compact_v2"] = Field("legacy", description="Negotiate compact_v2 for one JSON body in content.text; legacy also returns structuredContent. Detailed mode is legacy only.")
    budget_tokens: int | None = Field(None, ge=200, le=1500, description="Compact mode only: exact cl100k_base budget for the entire final MCP envelope (default 1500); separate from detailed max_tokens.")
    expand: list[Annotated[str, Field(min_length=1, max_length=4096)]] = Field(default_factory=list, max_length=20, description="Expand IDs within this project, including valid direct children. detailed returns full item text.")

    focus_query: str | None = Field(
        None, description="Optional topic to additionally pull focused search hits for."
    )
    max_tokens: int = Field(
        3000, ge=200, le=20000, description="Detailed mode only: approximate rendered-text budget. Compact always bounds the full envelope to 6000 bytes and 1500 cl100k_base tokens."
    )
    project: str | None = Field(None, description=_PROJECT_DESC)

    @model_validator(mode="after")
    def compact_options(self):
        if self.mode == "detailed" and (self.wire_format != "legacy" or self.budget_tokens is not None):
            raise ValueError("wire_format=compact_v2 and budget_tokens require compact mode")
        return self


class FactClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(min_length=1, max_length=200)
    client_version: str | None = Field(None, max_length=80)


class MutationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_provenance: FactClientIn | None = Field(
        None, description="Relay-filled downstream clientInfo; declarative, never authentication. Direct callers may declare it."
    )

    request_id: str | None = Field(
        None, min_length=1, max_length=200,
        description="Unique retry key within the resolved project/scope. Same operation and payload "
        "replay the completed result, including after restart. Conflicting reuse is rejected; "
        "an interrupted request has an explicit uncertain outcome and must be inspected.",
    )


class FactMutationIn(MutationIn):
    mode: Literal["preview", "apply"] | None = Field(None, description="Controlled SQLite path; absent = legacy unless CAS fields supplied.")
    reason: str | None = Field(None, max_length=2000)
    expected_revisions: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] | None = None
    confirmed_impacts: list[str] | None = Field(None, max_length=1000)
    preview_digest: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")


class ChatSaveIn(FactMutationIn):
    model_config = ConfigDict(extra="forbid")

    messages: list[MessageIn] = Field(
        ..., min_length=1, description="Raw chat turns; one episode item is stored per message."
    )
    summary: str | None = Field(
        None,
        description="Memo-style summary for your future self, e.g. \"PR #5 merged — 14 tools, 95 tests\". "
        "Stored as a kind='summary' item (importance 0.8).",
    )
    project_label: str | None = Field(None, description=_PROJECT_DESC)
    facts: list[FactIn] | None = Field(
        None, description="Atomic ADD-only facts extracted from this exchange (see the fact-extraction rules)."
    )
    event_time: str | None = Field(
        None, description="When this exchange happened." + _ISO_DESC_SUFFIX + " Defaults to now."
    )


class CompensatesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audit_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    restore_id: str = Field(min_length=1)
    restore_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class FactAddIn(FactIn):
    compensates: CompensatesIn | None = None


class AddFactsIn(FactMutationIn):
    model_config = ConfigDict(extra="forbid")

    facts: list[FactAddIn] = Field(..., min_length=1, description="Atomic ADD-only facts to add.")
    project: str | None = Field(None, description=_PROJECT_DESC)
    parent_ids: list[str] | None = Field(
        None, description="Provenance: ids of the episodes/items these facts were derived from."
    )


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, description="Natural-language search query.")
    top_k: int = Field(10, ge=1, le=200, description="Maximum number of hits to return.")
    at_time: str | None = Field(
        None,
        description="For \"what was true on X\" queries: only items valid at this time are returned."
        + _ISO_DESC_SUFFIX,
    )
    kinds: list[str] | None = Field(
        None, description="Restrict results to these item kinds, e.g. ['fact', 'procedure']."
    )
    project: str | None = Field(None, description=_PROJECT_DESC)
    rerank: bool | None = Field(
        None, description="Force cross-encoder rerank on/off; omit to use the server's configured default."
    )
    queries: list[_ExtraQuery] | None = Field(None, max_length=8, description=_QUERIES_DESC)
    hypotheses: list[_ExtraQuery] | None = Field(None, max_length=8, description=_HYPOTHESES_DESC)
    facets: list[QueryFacetIn] | None = Field(None, max_length=8, description=_QUERY_FACETS_DESC)


class GetContextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, description="Natural-language query to build context for.")
    max_tokens: int = Field(1500, ge=200, le=20000, description="Approximate token budget for the context text.")
    at_time: str | None = Field(None, description="Only include items valid at this time." + _ISO_DESC_SUFFIX)
    project: str | None = Field(None, description=_PROJECT_DESC)
    queries: list[_ExtraQuery] | None = Field(None, max_length=8, description=_QUERIES_DESC)
    hypotheses: list[_ExtraQuery] | None = Field(None, max_length=8, description=_HYPOTHESES_DESC)
    facets: list[QueryFacetIn] | None = Field(None, max_length=8, description=_QUERY_FACETS_DESC)


class TimelineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(None, min_length=1, description="History query; omit for changes.")
    view: Literal["history", "changes"] = "history"
    since_cursor: str | None = Field(None, max_length=2048)

    @model_validator(mode="after")
    def timeline_options(self):
        if self.view == 'history' and (self.query is None or self.since_cursor is not None):
            raise ValueError('History requires query and does not accept a changes cursor')
        if self.view == 'changes' and (self.query is not None or self.project is None or self.project == '*'):
            raise ValueError('Changes requires an explicit project and no query')
        return self
    project: str | None = Field(None, description=_PROJECT_DESC)
    limit: int = Field(30, ge=1, le=200, description="Maximum number of facts/summaries to return.")


class BlockGetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["project", "global"] = Field("project", description="Project-local by default; global explicitly shares across projects.")

    project: str | None = Field(None, description=_PROJECT_DESC)

    name: str | None = Field(
        None, description="Block name, e.g. 'user_profile', 'project_state', 'working_rules'; omit for all blocks."
    )


class BlockSetIn(MutationIn):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["project", "global"] = Field("project", description="Project-local by default; global explicitly shares across projects.")

    project: str | None = Field(None, description=_PROJECT_DESC)

    name: str = Field(..., min_length=1, description="Block name, e.g. 'user_profile', 'project_state'.")
    text: str = Field(..., description="New block text.")
    mode: Literal["replace", "append"] = Field(
        "replace", description="'replace' overwrites the block; 'append' adds to it. Prefer replace to avoid drift."
    )


class ConsolidateIn(MutationIn):
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, description=_PROJECT_DESC)

    dry_run: bool = Field(True, strict=True, description="Preview by default; both preview and apply require operator policy authorization. Never grants permission.")


class CompactIn(ConsolidateIn):
    """Alias of memory_consolidate."""


class ForgetIn(MutationIn):
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, description=_PROJECT_DESC)

    item_id: str | None = Field(None, description="Exact item id to soft-delete.")
    query: str | None = Field(
        None, description="Query whose single best match will be soft-deleted; requires confirm=true."
    )
    confirm: bool = Field(False, description="Must be true when forgetting by query (safety guard).")
    reason: str = Field(..., min_length=1, description="Why this item is being forgotten (required; not stored with the item; only its length is logged).")
    expected_revision: str | None = Field(
        None, pattern=r"^[0-9a-f]{64}$",
        description="Compare-and-set: the item's revision as last read; requires item_id and request_id, no query. "
        "A different current revision forgets nothing (revision_conflict). Omit for the unconditional soft-delete.")

    @model_validator(mode="after")
    def compare_and_set(self):
        # 4.4.0 (Lot 3, A5, D8): the controlled soft-delete targets one known item, once.
        if self.expected_revision is not None and (self.item_id is None or self.query is not None
                                                   or self.request_id is None):
            raise ValueError("expected_revision requires item_id and request_id, and no query")
        return self


class IngestIn(MutationIn):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        ..., min_length=1, description="File or folder to ingest; must resolve under $HOME or MEMORY_WORKSPACE."
    )
    project: str | None = Field(None, description=_PROJECT_DESC)
    extensions: list[str] | None = Field(
        None,
        description="File extensions to include, e.g. ['.txt', '.md']; defaults to a safe text-file set. "
        "'.pdf' is supported if pymupdf is installed, otherwise skipped.",
    )


class MigrateV3In(MutationIn):
    model_config = ConfigDict(extra="forbid")

    log_path: str | None = Field(
        None,
        description="Path to the v3 _conversation_log.jsonl; defaults to "
        "~/.memory-os-ai/_conversation_log.jsonl. Read-only.",
    )


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, description=_PROJECT_DESC)


class ListDocumentsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, description=_PROJECT_DESC)


class SearchOccurrencesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keyword: str = Field(..., min_length=1, description="Keyword or short phrase to count exact occurrences of.")
    project: str | None = Field(None, description=_PROJECT_DESC)
    limit: int = Field(20, ge=1, le=200, description="Maximum number of matching snippets to return.")


class OpenDashboardIn(BaseModel):
    """4.4.0 (Lot 3, A6): the bootstrap of the local dashboard (MCP App); every argument optional."""
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, max_length=512, description=_PROJECT_DESC)
    view: Literal["facts", "tasks", "timeline"] | None = Field(None, description="Initial view; defaults to facts.")


class ListItemsIn(BaseModel):
    """4.4.0 (Lot 3, A15, A29, A31): the dashboard's listing of stored statements, without a query."""
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(None, max_length=512, description=_PROJECT_DESC)
    at_time: str | None = Field(
        None, description="Only items valid at this time; omitted: every item not deleted, superseded ones included "
        "(they carry valid_until and invalidated_by)." + _ISO_DESC_SUFFIX)
    kinds: list[Literal["fact", "summary", "procedure", "belief"]] | None = Field(
        None, min_length=1, max_length=4, description="Item kinds to list; defaults to all four.")
    tags: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = Field(
        None, min_length=1, max_length=8,
        description="Keep the items holding at least one of these tags (case-insensitive), e.g. ['decision'].")
    ids: list[Annotated[str, Field(min_length=1, max_length=512)]] | None = Field(
        None, min_length=1, max_length=100, description="Read back exactly these item ids (at most 100).")
    limit: int = Field(50, ge=1, le=100, description="Page size; newest event_time first.")
    cursor: str | None = Field(None, max_length=512, description="next_cursor of the previous page.")


class RequestStatusIn(BaseModel):
    """No ID: server capability/preflight, or relay-local unresolved entries."""
    model_config = ConfigDict(extra="forbid")
    request_id: str | None = Field(None, min_length=1, max_length=200)
    scope: str | None = Field(None, max_length=4096)
    operation: str | None = Field(None, max_length=80)
    raw_args_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    store_instance_id: str | None = Field(None, min_length=1, max_length=200)
    arguments: dict | None = None
    project: str | None = Field(
        None, min_length=1, max_length=512,
        description="The project you work in (its id or an alias): a receipt of another project is then answered as if "
                    "it did not exist.")


class WorkEvidenceIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['item', 'artifact', 'decision']
    ref: str = Field(min_length=1, max_length=1024)
    sha256: str | None = Field(None, pattern=r'^[0-9a-f]{64}$')
    note: str | None = Field(None, max_length=1000)


class WorkOwnerIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_id: str | None = Field(None, max_length=200)
    client_version: str | None = Field(None, max_length=80)
    actor_label: str | None = Field(None, max_length=200)


class WorkProjectIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project: str = Field(min_length=1, max_length=512, description="Concrete nonempty project, never '*'; no implicit scope.")

    @field_validator('project')
    @classmethod
    def concrete_project(cls, value):
        if not value.strip() or value == '*':
            raise ValueError('Concrete nonempty project required')
        return value

    @field_validator('title', 'reason', check_fields=False)
    @classmethod
    def meaningful_text(cls, value):
        if value is not None and not value.strip():
            raise ValueError('Nonempty text required')
        return value


class TaskCreateIn(MutationIn, WorkProjectIn):
    client_provenance: WorkOwnerIn | None = Field(None, description='Relay-filled declarative downstream clientInfo; never authentication.')
    project: str = Field(min_length=1, max_length=512)
    request_id: str = Field(min_length=1, max_length=200)
    task_id: str | None = Field(None, max_length=36)
    title: str = Field(min_length=1, max_length=512)
    next_action: str = Field('', max_length=1000)
    owner: WorkOwnerIn | None = None
    context_id: str | None = Field(None, max_length=200)
    evidence: list[WorkEvidenceIn] = Field(default_factory=list, max_length=32)


class TaskPatchIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str | None = Field(None, min_length=1, max_length=512)
    status: Literal['open', 'blocked', 'done'] | None = None
    owner: WorkOwnerIn | None = None
    next_action: str | None = Field(None, max_length=1000)
    blocked_reason: str | None = Field(None, max_length=1000)
    resolution: str | None = Field(None, max_length=2000)
    reopen: bool = Field(False, strict=True)

    @model_validator(mode='after')
    def no_null_required_fields(self):
        for key in ('title', 'status', 'next_action'):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError(key + ' cannot be null')
        if self.title is not None and not self.title.strip():
            raise ValueError('Nonempty title required')
        return self


class TaskUpdateIn(MutationIn, WorkProjectIn):
    client_provenance: WorkOwnerIn | None = Field(None, description='Declarative mutation author, distinct from owner; relay overwrites model-supplied identity.')
    project: str = Field(min_length=1, max_length=512)
    request_id: str = Field(min_length=1, max_length=200)
    task_id: str = Field(min_length=1, max_length=36)
    expected_etag: str = Field(min_length=1, max_length=200)
    patch: TaskPatchIn
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[WorkEvidenceIn] | None = Field(None, max_length=32)


class TaskGetIn(WorkProjectIn):
    model_config = ConfigDict(extra='forbid')
    project: str = Field(min_length=1, max_length=512)
    task_id: str = Field(min_length=1, max_length=36)
    include_history: bool = False


class TaskListIn(WorkProjectIn):
    model_config = ConfigDict(extra='forbid')
    project: str = Field(min_length=1, max_length=512)
    status: list[Literal['open', 'blocked', 'done']] = Field(default_factory=lambda: ['open', 'blocked'], min_length=1, max_length=3)
    owner: str | None = Field(None, max_length=200)
    limit: int = Field(50, ge=1, le=100)
    cursor: str | None = Field(None, max_length=2048)


class TaskPreviewIn(WorkProjectIn):
    model_config = ConfigDict(extra='forbid')
    project: str = Field(min_length=1, max_length=512)
    title: str | None = Field(None, min_length=1, max_length=512)
    import_todos: bool = False


class BlockCasIn(MutationIn, WorkProjectIn):
    client_provenance: WorkOwnerIn | None = None
    project: str = Field(min_length=1, max_length=512)
    request_id: str = Field(min_length=1, max_length=200)
    scope: Literal['project', 'global']
    name: str = Field(min_length=1, max_length=200)
    expected_etag: str | None = Field(..., max_length=200)
    text: str = Field(max_length=8000)
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[WorkEvidenceIn] | None = Field(None, max_length=32, description='Omit to retain prior evidence; explicit list replaces it.')
