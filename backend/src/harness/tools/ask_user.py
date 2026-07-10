"""``ask_user`` builtin tool — structured clarifying questions via HITL.

When ``agent_configs.ask_user_enabled`` is true (default), every subagent is
given this tool. The LLM calls it with a batch of 1-3 chip-shaped questions;
the graph pauses via a single ``interrupt(...)`` and the frontend renders one
card with N stacked question groups. The resume payload carries one answer
per question (position-matched), rendered to natural language before the
model sees it. See ``docs/adr/0007-ask-user-hitl-via-builtin-tool.md`` and
``docs/adr/0008-ask-user-batched-asks.md``.

Payload contract (frontend ↔ backend):

Interrupt payload (what the backend emits via ``interrupt(...)``):
    {
        "type": "ask_user",
        "request_id": "<hex>",     # deterministic per (call_id, full batch)
        "agent": "<subagent display name>",
        "agent_id": "<agent_config_id>",
        "questions": [
            {
                "question": "<the question>",
                "options": [{"id": "...", "label": "...", "value": "..."}, ...],
                "allow_other": true,
                "multi_select": false
            },
            ...
        ],
        "rationale": "<optional one-line context for the whole batch>"
    }

Resume payload (what the frontend sends via ``Command(resume=...)``):
    {"answers": [{"selected": ["<option id>", ...], "other"?: "<text>"}, ...]}

``answers[i]`` corresponds to ``questions[i]`` — position-matched, no ids.
Per-question Skip renders as ``{"selected": ["__skip__"]}``.

Batch cap: a subagent dispatch may emit at most ``ASK_USER_BATCH_CAP``
*distinct* batches. Distinctness is hashed from the batch in emit order so
LangGraph's replay-from-checkpoint (which re-executes the function after
``interrupt(...)`` returns) doesn't double-count. Beyond the cap, the tool
short-circuits and returns a directive to answer.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, cast

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from harness.logging_setup import get_logger

log = get_logger(__name__)

# One batch per dispatch. The per-batch question ceiling (3) is enforced by
# the args schema + _validate; together they keep the total question budget
# per dispatch identical to ADR-0007's old hard cap of 3.
ASK_USER_BATCH_CAP = 1

# Schema-enforced bounds on batch size (ADR-0008: past three, the card
# becomes a form — the questionnaire pattern ADR-0007 killed).
ASK_USER_MAX_QUESTIONS = 3

# Reserved option id signalling "user clicked Skip on this question".
SKIP_ID = "__skip__"

# Reserved option id used by the frontend when the user picks the "Other" chip
# and types a free-text answer. Never returned by the model.
OTHER_ID = "other"

# ---------------------------------------------------------------------------
# Per-dispatch context (contextvars, set by subagent_dispatch.invoke_subagent)
# ---------------------------------------------------------------------------


_call_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "ask_user_call_id", default=""
)
_agent_name: contextvars.ContextVar[str] = contextvars.ContextVar(
    "ask_user_agent_name", default=""
)
_agent_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "ask_user_agent_id", default=""
)


@contextmanager
def ask_user_context(
    call_id: str, agent_name: str, agent_id: str
) -> Generator[None, None, None]:
    """Bind dispatch identifiers for the lifetime of one ``invoke_subagent``.

    The tool reads these via contextvars instead of having them closured at
    compile time, because the deepagent graph is cached per ``(agent_id,
    version)`` and dispatched many times with different ``call_id``s.

    On LangGraph interrupt + resume, ``invoke_subagent`` is re-entered from
    the top; this context manager re-binds the same identifiers on every
    entry, keeping the tool's view consistent across the pause boundary.
    """
    t_call = _call_id.set(call_id)
    t_name = _agent_name.set(agent_name)
    t_id = _agent_id.set(agent_id)
    try:
        yield
    finally:
        _call_id.reset(t_call)
        _agent_name.reset(t_name)
        _agent_id.reset(t_id)
        # Clear the per-dispatch counter so a future dispatch on the same
        # call_id (rare; resume always re-enters under the same id) starts
        # fresh. The seen-set is the safety net, not the source of truth —
        # see _seen_request_ids docstring.
        _seen_request_ids.pop(call_id, None)


# ---------------------------------------------------------------------------
# Replay-safe batch counter
# ---------------------------------------------------------------------------


# Process-memory map: call_id → ordered list of seen request_ids. Cleared
# when the dispatch exits (see ``ask_user_context``). Survives across
# multiple ``_ask`` invocations within a dispatch but NOT across a process
# restart — that's acceptable, the soft prompt-side guidance is the primary
# defence; this is the floor.
_seen_request_ids: dict[str, list[str]] = {}


def _deterministic_request_id(
    questions: list[dict[str, Any]],
    rationale: str,
) -> str:
    """Hash the batch shape so LangGraph replays don't double-count.

    The LLM's tool call args are deterministic across replay (LangGraph's
    checkpointer caches them). Hashing them gives a stable id per unique
    batch, which we use as a set key for the batch-cap counter.

    The questions list stays in emit order — sorting would conflate distinct
    batches that ask the same questions in different orders. ``sort_keys``
    only stabilises field order *within* each question object. ``rationale``
    is part of the hash: changing it changes the visible card, so the user
    might answer differently.
    """
    blob = json.dumps(
        {
            "questions": [
                {
                    "question": q["question"],
                    "options": [o["id"] for o in q["options"]],
                    "allow_other": q["allow_other"],
                    "multi_select": q["multi_select"],
                }
                for q in questions
            ],
            "rationale": rationale,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Tool args schema
# ---------------------------------------------------------------------------


class OptionSpec(BaseModel):
    id: str = Field(..., description="Kebab-case stable identifier.")
    label: str = Field(..., description="Display text, ≤28 chars.")
    value: str = Field(
        "",
        description=(
            "The string you'll see if the user picks this option — usually "
            "same as label."
        ),
    )


class QuestionSpec(BaseModel):
    question: str = Field(
        ...,
        description="One sharp chip-shaped question. Maximum 140 characters.",
    )
    options: list[OptionSpec] = Field(
        ...,
        description=(
            "Between 2 and 6 answer options covering ~80% of likely answers."
        ),
    )
    multi_select: bool = Field(
        False,
        description=(
            "Set true when the question is naturally multi-valued — the "
            "user typically has more than one valid answer at once "
            "(genres, languages, themes, dietary restrictions, training "
            "days). Set false ONLY when answers are mutually exclusive "
            "(runtime length, the single mood for tonight, skill level). "
            "If the question reads 'which (plural)' / 'what kinds' / "
            "'any of' it is multi-select."
        ),
    )
    allow_other: bool = Field(
        True,
        description=(
            "When true (default), the user sees an 'Other' chip that "
            "expands into a free-text input. Keep true unless the answer "
            "space is genuinely closed (e.g. yes/no)."
        ),
    )


class _AskUserArgs(BaseModel):
    questions: list[QuestionSpec] = Field(
        ...,
        min_length=1,
        max_length=ASK_USER_MAX_QUESTIONS,
        description=(
            "1-3 chip-shaped questions rendered as one card with one "
            "Submit. Bundle 2-3 ONLY when every question is chip-shaped, "
            "the questions are independent of each other's answers, and "
            "they all feed the same downstream decision. If only one "
            "question matters, send one — don't pad the batch."
        ),
    )
    rationale: str = Field(
        "",
        description=(
            "Optional one-line context rendered under the card, shared by "
            "the whole batch. Keep ≤120 chars. Helps the user understand "
            "why you need this."
        ),
    )


# ---------------------------------------------------------------------------
# Tool factory
# ---------------------------------------------------------------------------


def build_ask_user_tool(description: str) -> BaseTool:
    """Return the singleton ``ask_user`` tool.

    The tool reads its per-dispatch identifiers (call_id, agent_name,
    agent_id) from contextvars so it can be safely cached as part of the
    compiled deepagent graph and reused across many dispatches.
    """

    async def _ask(
        questions: list[QuestionSpec | dict[str, Any]],
        rationale: str = "",
    ) -> str:
        raw_questions: list[dict[str, Any]] = [
            q.model_dump() if isinstance(q, QuestionSpec) else q for q in questions
        ]

        # ---- validation (before hash + counter: a rejected batch does not
        # consume the dispatch's one-batch budget) --------------------------
        err = _validate(raw_questions)
        if err is not None:
            return err
        normalised = _normalise_questions(raw_questions)
        rationale_str = rationale.strip()

        # ---- replay-safe batch cap ----------------------------------------
        call_id = _call_id.get()
        agent_name = _agent_name.get()
        agent_id = _agent_id.get()
        request_id = _deterministic_request_id(normalised, rationale_str)
        seen = _seen_request_ids.setdefault(call_id or "<no-call-id>", [])
        if request_id not in seen:
            seen.append(request_id)
            new_ask = True
        else:
            new_ask = False

        if len(seen) > ASK_USER_BATCH_CAP:
            log.warning(
                "ask_user.batch_cap_reached",
                agent=agent_name,
                call_id=call_id,
                request_id=request_id,
                count=len(seen),
            )
            return (
                "ask_user blocked: you've already used your one batch this "
                "turn. Produce an answer with the information you have — do "
                "not call ask_user again."
            )

        payload: dict[str, Any] = {
            "type": "ask_user",
            "request_id": request_id,
            "agent": agent_name,
            "agent_id": agent_id,
            "questions": normalised,
            "rationale": rationale_str,
        }

        # ---- live activity-log emission (best-effort) ---------------------
        # Only emit on first-seen request_id to avoid duplicate timeline rows
        # on LangGraph replay after resume. One event per batch — a batch is
        # one interrupt/resume cycle.
        if new_ask:
            _emit_asked_event(payload)

        log.info(
            "ask_user.interrupt",
            agent=agent_name,
            call_id=call_id,
            request_id=request_id,
            batch_size=len(normalised),
            had_other_enabled=any(q["allow_other"] for q in normalised),
            had_multi_select=any(q["multi_select"] for q in normalised),
        )

        # ---- pause + render decision --------------------------------------
        decision: Any = interrupt(payload)
        rendered = _render_decision(decision, normalised)

        # Mirror the user's choices to the live stream so the timeline can
        # close the loop visually as soon as resume re-enters.
        _emit_responded_event(call_id, agent_name, agent_id, request_id, decision)
        return rendered

    return StructuredTool.from_function(  # pyright: ignore[reportUnknownMemberType]
        coroutine=_ask,
        name="ask_user",
        description=description,
        args_schema=_AskUserArgs,
    )


# ---------------------------------------------------------------------------
# Validation + normalisation
# ---------------------------------------------------------------------------


def _validate(questions: list[dict[str, Any]]) -> str | None:
    """Whole-batch validation — first failure rejects the entire batch.

    Runs *before* hash + counter logic so a rejected batch does not consume
    the dispatch's one-batch budget. Errors carry the question position so
    the model can pinpoint and fix.
    """
    if not (1 <= len(questions) <= ASK_USER_MAX_QUESTIONS):
        return (
            f"ask_user error: batch must have 1-{ASK_USER_MAX_QUESTIONS} "
            f"questions (got {len(questions)})."
        )
    for i, q in enumerate(questions, start=1):
        err = _validate_question(q, position=i)
        if err is not None:
            return err
    return None


def _validate_question(q: dict[str, Any], position: int) -> str | None:
    prefix = f"ask_user error: question {position} — "
    question: Any = q.get("question")
    options: Any = q.get("options")
    if not isinstance(question, str) or not question.strip():
        return prefix + "question must be a non-empty string."
    if len(question) > 140:
        return prefix + "question too long (max 140 chars)."
    options_list = cast("list[Any] | None", options if isinstance(options, list) else None)
    if options_list is None or not (2 <= len(options_list) <= 6):
        got = 0 if options_list is None else len(options_list)
        return prefix + f"options must be 2-6 (got {got})."
    return None


def _normalise_questions(
    questions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "question": str(q["question"]).strip(),
            "options": _normalise_options(_option_dicts(q.get("options", []))),
            "allow_other": bool(q.get("allow_other", True)),
            "multi_select": bool(q.get("multi_select", False)),
        }
        for q in questions
    ]


def _option_dicts(options: list[Any]) -> list[dict[str, Any]]:
    return [o.model_dump() if isinstance(o, OptionSpec) else o for o in options]


def _normalise_options(options: list[Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_item in options:
        if not isinstance(raw_item, dict):
            continue
        raw = cast("dict[str, Any]", raw_item)
        oid = str(raw.get("id", "")).strip()
        label = str(raw.get("label", "")).strip()
        if not oid or not label:
            continue
        if len(label) > 28:
            # Caller's responsibility to keep labels short; truncate
            # defensively rather than reject the whole call.
            label = label[:27] + "…"
        if oid in seen or oid in (SKIP_ID, OTHER_ID):
            # Skip duplicates + the two reserved ids. Frontend uses them
            # to signal Skip / Other; we don't want them to collide.
            continue
        seen.add(oid)
        value = str(raw.get("value", label)).strip() or label
        out.append({"id": oid, "label": label, "value": value})
    return out


# ---------------------------------------------------------------------------
# Decision rendering
# ---------------------------------------------------------------------------


def _render_decision(
    decision: Any, questions: list[dict[str, Any]]
) -> str:
    """Translate the frontend's resume payload to a natural-language string.

    The LLM never sees the raw JSON — it sees a tool result like
    "User answers:\\n- Which genres? → Action, Sci-Fi" so the next
    reasoning step is fed clean text. ``answers[i]`` maps to
    ``questions[i]`` by position.
    """
    if not isinstance(decision, dict):
        return "User did not respond."
    decision_dict: dict[str, Any] = decision  # type: ignore[assignment]
    raw_answers: Any = decision_dict.get("answers")
    if not isinstance(raw_answers, list):
        return "User did not respond."
    answers_list = cast("list[Any]", raw_answers)
    if len(answers_list) != len(questions):
        # Contract violation — answers are position-matched to questions.
        return (
            f"ask_user error: resume carried {len(answers_list)} answers for "
            f"{len(questions)} questions. Treat all questions as unanswered "
            "and produce the best response you can without this information."
        )

    lines: list[str] = []
    all_skipped = True
    for q, raw in zip(questions, answers_list, strict=True):
        rendered = _render_answer(raw, q["options"])
        if rendered != "declined to answer":
            all_skipped = False
        lines.append(f"- {q['question']} → {rendered}")

    if all_skipped:
        return (
            "User declined to answer. Produce the best response you can "
            "without this information."
        )
    return "User answers:\n" + "\n".join(lines)


def _render_answer(answer: Any, options: list[dict[str, str]]) -> str:
    if not isinstance(answer, dict):
        return "declined to answer"
    answer_dict: dict[str, Any] = answer  # type: ignore[assignment]
    raw_selected: Any = answer_dict.get("selected") or []
    raw_other: Any = answer_dict.get("other")
    if not isinstance(raw_selected, list):
        return "declined to answer"
    selected: list[str] = [str(x) for x in raw_selected]  # type: ignore[arg-type]

    if selected == [SKIP_ID]:
        return "declined to answer"

    by_id: dict[str, str] = {o["id"]: o["value"] for o in options}
    values: list[str] = []
    for sid in selected:
        if sid == OTHER_ID:
            if isinstance(raw_other, str) and raw_other.strip():
                values.append(f'Other — "{raw_other.strip()}"')
        elif sid in by_id:
            values.append(by_id[sid])

    if not values:
        return "declined to answer"
    return ", ".join(values)


# ---------------------------------------------------------------------------
# Custom-event emission (best-effort — only present inside a streaming node)
# ---------------------------------------------------------------------------


def _emit_asked_event(payload: dict[str, Any]) -> None:
    """Emit a live ``subagent_asked_user`` custom event (one per batch)."""
    writer = _maybe_writer()
    if writer is None:
        return
    try:
        writer(
            {
                "kind": "subagent_asked_user",
                "ts": _now_iso(),
                "call_id": _call_id.get(),
                "agent_name": payload["agent"],
                "agent_id": payload["agent_id"],
                "request_id": payload["request_id"],
                "questions": payload["questions"],
                "rationale": payload["rationale"],
            }
        )
    except Exception:  # pragma: no cover - defensive
        pass


def _emit_responded_event(
    call_id: str,
    agent_name: str,
    agent_id: str,
    request_id: str,
    decision: Any,
) -> None:
    writer = _maybe_writer()
    if writer is None:
        return
    if not isinstance(decision, dict):
        return
    decision_dict: dict[str, Any] = decision  # type: ignore[assignment]
    raw_answers: Any = decision_dict.get("answers")
    if not isinstance(raw_answers, list):
        return
    answers_src = cast("list[Any]", raw_answers)
    answers: list[dict[str, Any]] = []
    for raw in answers_src:
        if not isinstance(raw, dict):
            answers.append({"selected": [SKIP_ID]})
            continue
        raw_dict: dict[str, Any] = raw  # type: ignore[assignment]
        raw_selected: Any = raw_dict.get("selected")
        selected: list[str] = (
            [str(x) for x in raw_selected]  # type: ignore[arg-type]
            if isinstance(raw_selected, list)
            else [SKIP_ID]
        )
        entry: dict[str, Any] = {"selected": selected}
        raw_other: Any = raw_dict.get("other")
        if isinstance(raw_other, str):
            entry["other"] = raw_other
        answers.append(entry)
    try:
        writer(
            {
                "kind": "subagent_user_responded",
                "ts": _now_iso(),
                "call_id": call_id,
                "agent_name": agent_name,
                "agent_id": agent_id,
                "request_id": request_id,
                "answers": answers,
            }
        )
    except Exception:  # pragma: no cover - defensive
        pass


def _maybe_writer() -> Any:
    try:
        from langgraph.config import get_stream_writer
    except Exception:  # pragma: no cover - very old langgraph
        return None
    try:
        return get_stream_writer()
    except Exception:
        return None


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()
