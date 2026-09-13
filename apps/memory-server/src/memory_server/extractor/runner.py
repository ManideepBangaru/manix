"""Extractor orchestration: guards → LLM → apply (insert + supersede).

The two public entry points (`run_for_document`, `run_for_thread`) both
funnel through `_extract_and_apply`. They differ only in (a) where the
source text comes from, (b) how the `source` cursor is computed, and (c)
how they handle errors — the document path is fire-and-forget per ADR-0004,
the thread path is awaitable per ADR-0006 so callers know memory is fresh.

`source` cursor format (locked in ADR-0006), parsed and validated by
:func:`parse_source` — `apply_extracted` is reachable as an MCP tool, so the
string arrives from a client and is not trusted:
  * `doc:{interaction_id}` — one extraction per interaction, ever. Idempotency
    is an existence check on `semantic_facts.source`: a document summary is
    immutable, so "have we ever done this" is the whole question.
  * `thread:{thread_id}:up_to_msg:{message_id}` — monotonic per thread. The
    high-water mark lives in `extraction_cursors` (migration 004) and advances
    on every apply including one that produced zero facts. It used to be
    recovered from the `source` of the last inserted fact, so a zero-fact
    extraction — which the prompt says is the common outcome — left it
    unmoved and the same growing slice was re-sent every turn, forever.

Retrying a *failed* extraction is a different thing and is deliberately kept:
the cursor only advances on a successful apply, so the next turn re-sends the
slice plus whatever is new. That converges as soon as one call succeeds, and it
costs at most one LLM call per user turn — the budget the design already
assumes — because extraction is triggered per turn, not on a timer.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal, Sequence

import structlog

from ..config import get_settings
from ..storage import semantic
from . import llm

log = structlog.get_logger(__name__)

_THREAD_CURSOR_MID = ":up_to_msg:"


@dataclass(frozen=True, slots=True)
class ParsedSource:
    """A `source` cursor broken into its parts.

    ADR-0006 locks exactly two formats and `apply_extraction` is an MCP tool —
    it accepted any string at all, including one that had already been applied,
    so a retry double-inserted every fact in the batch. Parsing is both the
    validation and the "have we done this already?" key.
    """

    kind: Literal["thread", "doc"]
    #: Thread path only: the two halves of `thread:<tid>:up_to_msg:<mid>`.
    thread_id: str = ""
    last_msg_id: str = ""


def parse_source(source: str) -> ParsedSource | None:
    """Return the parts of a valid ADR-0006 source, or None if malformed."""
    if source.startswith("doc:"):
        return ParsedSource(kind="doc") if source[4:].strip() else None
    if not source.startswith("thread:"):
        return None
    rest = source[len("thread:"):]
    # rsplit, not split: a thread id containing the separator would otherwise
    # truncate silently, and the message id is the tail by construction.
    head, sep, msg_id = rest.rpartition(_THREAD_CURSOR_MID)
    if not sep or not head.strip() or not msg_id.strip():
        return None
    return ParsedSource(kind="thread", thread_id=head, last_msg_id=msg_id)


def thread_source(thread_id: str, last_msg_id: str) -> str:
    return f"thread:{thread_id}{_THREAD_CURSOR_MID}{last_msg_id}"


# Cheap pre-LLM guards (ADR-0006).
_MIN_NEW_MESSAGES = 2
_RECENT_EXTRACT_WINDOW_SECONDS = 30.0

# Per-process rate-limit memory. Keyed by (owner_user_id, thread_id) so a
# fast back-to-back send doesn't drive two LLM calls. The dict is bounded
# by the number of active threads per process — tiny.
_last_extract_ts: dict[tuple[str, str], float] = {}


# Visibility shim for tests / external callers — there's no leaking state
# guarantee, but a public clear() makes intent obvious in test setup.
def reset_rate_limit_for_tests() -> None:
    _last_extract_ts.clear()


@dataclass(frozen=True, slots=True)
class TranscriptMessage:
    """One message in the slice handed to `run_for_thread`.

    `id` is the supervisor's message id (used to compute the
    `up_to_msg:{id}` cursor). The caller is responsible for filtering to
    user + assistant turns; system messages and tool messages should not
    appear here — they carry no user assertions.
    """

    id: str
    role: Literal["user", "assistant"]
    content: str


@dataclass
class ExtractionResult:
    """Telemetry payload — returned by the awaitable entry point.

    The fire-and-forget document path discards this; the thread path
    returns it so verify.py and future debug tools can assert outcomes.
    """

    inserted_ids: list[str] = field(default_factory=list)
    superseded_ids: list[str] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str | None = None


@dataclass
class PrepareResult:
    """The pre-LLM half of a thread extraction (ADR-0006, v1.9 split).

    The harness runs the extraction LLM with the user's default model, so the
    memory server exposes the two halves separately: ``prepare`` (guards +
    cursor slice + current facts) and ``apply`` (insert + supersede). When
    ``skipped`` the caller does nothing; otherwise it feeds ``source_label`` /
    ``source_text`` / ``existing_facts`` to the LLM and passes the result plus
    ``source`` back to :func:`apply_extracted`.
    """

    skipped: bool = False
    skip_reason: str | None = None
    source: str | None = None
    source_label: str | None = None
    source_text: str | None = None
    existing_facts: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


async def run_for_document(
    *,
    owner_user_id: str,
    interaction_id: str,
    doc_summary: str,
    context_tags: Sequence[str] | None = None,
) -> None:
    """Fire-and-forget extraction triggered by `record_document_interaction`.

    Errors are caught and logged here so an extractor crash never affects
    the original tool response (ADR-0004 contract).
    """
    source = f"doc:{interaction_id}"
    try:
        # Idempotency: if we've ever derived facts from this interaction,
        # don't re-run. The doc summary is immutable; no cursor concept
        # like the thread path needs.
        if await semantic.source_exists(owner_user_id=owner_user_id, source=source):
            log.debug("extractor.doc.skip_already_done", interaction_id=interaction_id)
            return

        tag_block = (
            f"\n\nContext tags: {', '.join(context_tags)}"
            if context_tags
            else ""
        )
        await _extract_and_apply(
            owner_user_id=owner_user_id,
            source=source,
            source_label="document summary",
            source_text=doc_summary + tag_block,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "extractor.doc.failed",
            interaction_id=interaction_id,
            error=str(exc),
        )


async def prepare_thread_slice(
    *,
    owner_user_id: str,
    thread_id: str,
    transcript: Sequence[TranscriptMessage],
) -> PrepareResult:
    """Pre-LLM half: guards + cursor slice + current facts (ADR-0006 / v1.9).

    Returns a :class:`PrepareResult`. On a guard hit it is ``skipped`` and the
    caller does nothing. Otherwise it carries the ``source`` cursor, the
    rendered slice text, and the owner's current global facts — everything the
    (harness-side) LLM needs. Reserves the rate-limit slot so concurrent
    triggers serialise, exactly as the old in-process path did.
    """
    if not thread_id:
        return PrepareResult(skipped=True, skip_reason="missing thread_id")

    last_msg_id = await semantic.get_thread_cursor(
        owner_user_id=owner_user_id, thread_id=thread_id
    )

    # Slice the transcript to messages strictly after the cursor.
    if last_msg_id is None:
        slice_msgs = list(transcript)
    else:
        seen_cursor = False
        slice_msgs = []
        for m in transcript:
            if not seen_cursor:
                if m.id == last_msg_id:
                    seen_cursor = True
                continue
            slice_msgs.append(m)
        # Cursor pointed at a message older than the transcript we were
        # handed. Two harmless causes: (a) transcript was trimmed by the
        # caller, (b) cursor row predates this transcript. Treat the whole
        # transcript as new.
        if not seen_cursor and last_msg_id not in {m.id for m in transcript}:
            slice_msgs = list(transcript)

    # Guard 1: too few messages to bother.
    if len(slice_msgs) < _MIN_NEW_MESSAGES:
        return PrepareResult(skipped=True, skip_reason="too_few_new_messages")

    # Guard 2: no user assertions in the slice. The whole point of the
    # extractor is to learn from the user — pure assistant chatter has
    # nothing to extract.
    user_msgs = [m for m in slice_msgs if m.role == "user"]
    if not user_msgs:
        return PrepareResult(skipped=True, skip_reason="no_user_messages")

    # Guard 3: rate-limit back-to-back turns on the same thread.
    rate_key = (owner_user_id, thread_id)
    now = time.monotonic()
    last_ts = _last_extract_ts.get(rate_key)
    if last_ts is not None and (now - last_ts) < _RECENT_EXTRACT_WINDOW_SECONDS:
        return PrepareResult(skipped=True, skip_reason="rate_limited")
    # Reserve the slot before the LLM call so concurrent triggers serialise.
    _last_extract_ts[rate_key] = now

    # Cursor for THIS extraction = the id of the last message in the slice.
    source = thread_source(thread_id, slice_msgs[-1].id)

    existing_facts = await semantic.recall_facts(owner_user_id=owner_user_id, scope="global")
    existing_payload = [
        {"id": f.id, "fact": f.fact, "confidence": f.confidence} for f in existing_facts
    ]
    return PrepareResult(
        source=source,
        source_label="thread transcript slice",
        source_text=_render_transcript(slice_msgs),
        existing_facts=existing_payload,
    )


async def apply_extracted(
    *,
    owner_user_id: str,
    source: str,
    new_facts: Sequence[dict[str, Any]],
    supersedes: Sequence[dict[str, Any]],
) -> ExtractionResult:
    """Post-LLM half: insert new facts + apply supersedes (server is authority).

    Re-reads current facts so the strictly-higher-confidence supersede
    adjudication uses truth as of apply time, not prepare time.

    This is an MCP tool surface, so `source` arrives from a client and is
    checked here rather than trusted: malformed sources are rejected, and one
    that has already been applied short-circuits. Without that, any retry of a
    successful apply — a dropped response, a caller with its own retry loop —
    inserted every fact in the batch a second time.
    """
    parsed = parse_source(source)
    if parsed is None:
        log.warning("extractor.apply.bad_source", source=source)
        return ExtractionResult(skipped=True, skip_reason="bad_source")

    if parsed.kind == "thread":
        applied_through = await semantic.get_thread_cursor(
            owner_user_id=owner_user_id, thread_id=parsed.thread_id
        )
        if applied_through == parsed.last_msg_id:
            return ExtractionResult(skipped=True, skip_reason="already_applied")
    elif await semantic.source_exists(owner_user_id=owner_user_id, source=source):
        return ExtractionResult(skipped=True, skip_reason="already_applied")

    existing_facts = await semantic.recall_facts(owner_user_id=owner_user_id, scope="global")
    return await _apply_payload(
        owner_user_id=owner_user_id,
        source=source,
        parsed=parsed,
        existing_facts=existing_facts,
        payload={"new_facts": list(new_facts), "supersedes": list(supersedes)},
    )


async def run_for_thread(
    *,
    owner_user_id: str,
    thread_id: str,
    transcript: Sequence[TranscriptMessage],
) -> ExtractionResult:
    """Awaitable all-in-one extraction (legacy / non-harness MCP clients).

    The harness path now calls ``prepare`` + its own LLM + ``apply`` so it can
    use the user's default model. This in-process variant still runs the
    OpenAI extractor (``llm.extract``) for callers like Claude Desktop that
    invoke ``extract_now`` directly.
    """
    prep = await prepare_thread_slice(
        owner_user_id=owner_user_id, thread_id=thread_id, transcript=transcript
    )
    if prep.skipped:
        return ExtractionResult(skipped=True, skip_reason=prep.skip_reason)
    assert prep.source is not None and prep.source_label is not None and prep.source_text is not None
    try:
        payload = await llm.extract(
            settings=get_settings(),
            source_label=prep.source_label,
            source_text=prep.source_text,
            existing_facts=prep.existing_facts,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("extractor.thread.failed", thread_id=thread_id, error=str(exc))
        return ExtractionResult(skipped=True, skip_reason=f"error:{exc}")
    return await apply_extracted(
        owner_user_id=owner_user_id,
        source=prep.source,
        new_facts=payload.get("new_facts") or [],
        supersedes=payload.get("supersedes") or [],
    )


# ---------------------------------------------------------------------------
# Core: LLM call + apply
# ---------------------------------------------------------------------------


async def _extract_and_apply(
    *,
    owner_user_id: str,
    source: str,
    source_label: str,
    source_text: str,
) -> ExtractionResult:
    """In-process extract (OpenAI) + apply. Used by the document path."""
    settings = get_settings()

    # Load current-truth globals only. Superseded rows are not handed to
    # the LLM — they're stale by definition.
    existing_facts = await semantic.recall_facts(
        owner_user_id=owner_user_id,
        scope="global",
    )
    existing_payload = [
        {
            "id": f.id,
            "fact": f.fact,
            "confidence": f.confidence,
        }
        for f in existing_facts
    ]

    payload = await llm.extract(
        settings=settings,
        source_label=source_label,
        source_text=source_text,
        existing_facts=existing_payload,
    )
    parsed = parse_source(source)
    assert parsed is not None, f"internal source is always well-formed: {source}"
    return await _apply_payload(
        owner_user_id=owner_user_id,
        source=source,
        parsed=parsed,
        existing_facts=existing_facts,
        payload=payload,
    )


async def _apply_payload(
    *,
    owner_user_id: str,
    source: str,
    parsed: ParsedSource,
    existing_facts: list[Any],
    payload: dict[str, Any],
) -> ExtractionResult:
    """Insert new facts + apply supersedes. The server is the authority for
    the strictly-higher-confidence supersede rule (advisor #6 + ADR-0006)."""
    new_facts_raw = payload.get("new_facts") or []
    supersedes_raw = payload.get("supersedes") or []
    if not isinstance(new_facts_raw, list) or not isinstance(supersedes_raw, list):
        log.warning(
            "extractor.bad_payload_shape",
            source=source,
            new_facts_type=type(new_facts_raw).__name__,
            supersedes_type=type(supersedes_raw).__name__,
        )
        return ExtractionResult(skipped=True, skip_reason="bad_payload_shape")

    # Index existing facts for O(1) confidence lookup during supersede
    # adjudication.
    existing_by_id = {f.id: f for f in existing_facts}

    # 1. Normalise the LLM's facts. `accepted_index` maps a position in the
    #    model's `new_facts` list to a position in what we will actually
    #    insert, so `supersedes.new_fact_index` still resolves after rejects.
    to_insert: list[tuple[str, float]] = []
    accepted_index: dict[int, int] = {}
    for i, entry in enumerate(new_facts_raw):
        if not isinstance(entry, dict):
            continue
        fact_text = entry.get("fact")
        confidence = entry.get("confidence")
        scope = entry.get("scope") or "global"
        if (
            not isinstance(fact_text, str)
            or not fact_text.strip()
            or not isinstance(confidence, (int, float))
            or scope != "global"
        ):
            continue
        accepted_index[i] = len(to_insert)
        to_insert.append((fact_text.strip(), float(confidence)))

    # 2. Adjudicate supersession BEFORE writing anything. The server is the
    #    authority on the strictly-higher-confidence rule (advisor #6 +
    #    ADR-0006) — the prompt asks for it, the model does not decide it.
    #    Doing it up front is what lets the write be one dumb transaction.
    resolved: list[tuple[str, int]] = []
    for entry_raw in supersedes_raw:
        if not isinstance(entry_raw, dict):
            continue
        old_id = entry_raw.get("old_fact_id")
        new_idx = entry_raw.get("new_fact_index")
        if not isinstance(old_id, str) or not isinstance(new_idx, int):
            continue
        if new_idx not in accepted_index:
            continue
        old = existing_by_id.get(old_id)
        if old is None:
            # Either an unknown id or one already superseded — both benign.
            # Don't crash; future runs may catch up.
            continue
        old_conf = old.confidence if old.confidence is not None else 0.0
        new_conf = to_insert[accepted_index[new_idx]][1]
        if new_conf <= old_conf:
            log.debug(
                "extractor.supersede.skipped_low_confidence",
                old_id=old_id,
                old_conf=old_conf,
                new_conf=new_conf,
            )
            continue
        resolved.append((old_id, accepted_index[new_idx]))

    # 3. One transaction: inserts, supersedes and the cursor. Previously three
    #    kinds of auto-committing call, so a crash between them could leave a
    #    superseded pair half-applied — two rows both claiming current truth.
    #    The cursor moves even when `to_insert` is empty, which is the common
    #    outcome and the entire reason migration 004 exists.
    inserted_actual, superseded_ids = await semantic.write_extraction(
        owner_user_id=owner_user_id,
        source=source,
        new_facts=to_insert,
        supersedes=resolved,
        thread_cursor=(
            (parsed.thread_id, parsed.last_msg_id) if parsed.kind == "thread" else None
        ),
    )

    log.info(
        "extractor.applied",
        source=source,
        inserted=len(inserted_actual),
        superseded=len(superseded_ids),
    )
    return ExtractionResult(
        inserted_ids=inserted_actual,
        superseded_ids=superseded_ids,
    )


def _render_transcript(messages: Sequence[TranscriptMessage]) -> str:
    """Flatten the slice into a single prompt-ready string.

    Plain `Role: content` lines — the LLM doesn't need timestamps or ids,
    and including them just bloats tokens.
    """
    parts: list[str] = []
    for m in messages:
        role = "User" if m.role == "user" else "Assistant"
        content = (m.content or "").strip()
        if not content:
            continue
        parts.append(f"{role}: {content}")
    return "\n\n".join(parts)


__all__ = [
    "ExtractionResult",
    "ParsedSource",
    "PrepareResult",
    "TranscriptMessage",
    "apply_extracted",
    "parse_source",
    "prepare_thread_slice",
    "reset_rate_limit_for_tests",
    "run_for_document",
    "run_for_thread",
    "thread_source",
]
