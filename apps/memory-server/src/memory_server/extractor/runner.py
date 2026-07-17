"""Extractor orchestration: guards → LLM → apply (insert + supersede).

The two public entry points (`run_for_document`, `run_for_thread`) both
funnel through `_extract_and_apply`. They differ only in (a) where the
source text comes from, (b) how the `source` cursor is computed, and (c)
how they handle errors — the document path is fire-and-forget per ADR-0004,
the thread path is awaitable per ADR-0006 so callers know memory is fresh.

`source` cursor format (locked in ADR-0006):
  * `doc:{interaction_id}` — one extraction per interaction, ever. We
    check for the existence of any row with this source; if any exists,
    we skip the LLM call entirely (idempotent re-run).
  * `thread:{thread_id}:up_to_msg:{message_id}` — monotonic per thread.
    Before extracting, we look up the largest existing cursor for the
    thread, slice the transcript to messages strictly after it, and only
    call the LLM if the slice is non-trivial.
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
        already = await semantic.find_last_source_cursor(
            owner_user_id=owner_user_id, source_prefix=source
        )
        if already is not None:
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

    cursor_prefix = f"thread:{thread_id}:up_to_msg:"
    last_cursor = await semantic.find_last_source_cursor(
        owner_user_id=owner_user_id,
        source_prefix=cursor_prefix,
    )
    last_msg_id: str | None = None
    if last_cursor and last_cursor.startswith(cursor_prefix):
        last_msg_id = last_cursor[len(cursor_prefix):] or None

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
    new_cursor = slice_msgs[-1].id
    source = f"{cursor_prefix}{new_cursor}"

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
    """
    existing_facts = await semantic.recall_facts(owner_user_id=owner_user_id, scope="global")
    return await _apply_payload(
        owner_user_id=owner_user_id,
        source=source,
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
    return await _apply_payload(
        owner_user_id=owner_user_id,
        source=source,
        existing_facts=existing_facts,
        payload=payload,
    )


async def _apply_payload(
    *,
    owner_user_id: str,
    source: str,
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

    # 1. Insert new facts. Track the new ids by index so `supersedes` can
    #    reference them via `new_fact_index`.
    inserted_ids: list[str | None] = []
    for entry in new_facts_raw:
        if not isinstance(entry, dict):
            inserted_ids.append(None)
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
            inserted_ids.append(None)
            continue
        new_id = await semantic.insert_fact(
            owner_user_id=owner_user_id,
            scope="global",
            agent_id="*",
            fact=fact_text.strip(),
            confidence=float(confidence),
            source=source,
        )
        inserted_ids.append(new_id)

    # 2. Apply supersession judgments. Enforce STRICTLY higher confidence
    #    server-side — the prompt asks for it but the server is the
    #    authority (advisor #6 + ADR-0006).
    superseded_ids: list[str] = []
    for s in supersedes_raw:
        if not isinstance(s, dict):
            continue
        old_id = s.get("old_fact_id")
        new_idx = s.get("new_fact_index")
        if not isinstance(old_id, str) or not isinstance(new_idx, int):
            continue
        if new_idx < 0 or new_idx >= len(inserted_ids):
            continue
        new_id = inserted_ids[new_idx]
        if new_id is None:
            continue
        old = existing_by_id.get(old_id)
        if old is None:
            # Either an unknown id or one already superseded — both
            # benign. Don't crash; future runs may catch up.
            continue
        old_conf = old.confidence if old.confidence is not None else 0.0
        new_entry = new_facts_raw[new_idx]
        new_conf = (
            float(new_entry.get("confidence") or 0.0)
            if isinstance(new_entry, dict)
            else 0.0
        )
        if new_conf <= old_conf:
            log.debug(
                "extractor.supersede.skipped_low_confidence",
                old_id=old_id,
                old_conf=old_conf,
                new_conf=new_conf,
            )
            continue
        ok = await semantic.mark_superseded(
            owner_user_id=owner_user_id,
            loser_id=old_id,
            winner_id=new_id,
        )
        if ok:
            superseded_ids.append(old_id)

    inserted_actual = [i for i in inserted_ids if i is not None]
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
    "PrepareResult",
    "TranscriptMessage",
    "apply_extracted",
    "prepare_thread_slice",
    "reset_rate_limit_for_tests",
    "run_for_document",
    "run_for_thread",
]
