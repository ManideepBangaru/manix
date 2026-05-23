"""``ask_user`` builtin tool — batched chip-card clarifying questions via HITL.

When ``agent_configs.ask_user_enabled`` is true (default), every subagent is
given this tool. The LLM calls it with **1-3 chip-shaped questions** in a
single batch; the graph pauses via ``interrupt(...)``; the resume payload
(N per-question answers) is rendered to natural language and returned to
the model as the tool result. See ``docs/adr/0008-ask-user-batched-asks.md``
(amends ``docs/adr/0007-ask-user-hitl-via-builtin-tool.md``).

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
            ...                    # 1-3 entries
        ],
        "rationale": "<optional one-line context shared by the batch>"
    }

Resume payload (what the frontend sends via ``Command(resume=...)``):
    {"answers": [{"selected": [...], "other"?: "..."}, ...]}

``answers[i]`` corresponds to ``questions[i]`` — position-matched, no ids.
Per-question Skip: ``{"selected": ["__skip__"]}``.
Per-question Other: ``{"selected": ["other"], "other": "free text"}``.

Hard cap: a subagent dispatch may invoke ``ask_user`` at most
``ASK_USER_BATCH_CAP`` *distinct* batches (1 by default). Distinctness is
hashed from the batch args in emit order so LangGraph's replay-from-
checkpoint (which re-executes the function after ``interrupt(...)``
returns) doesn't double-count. Beyond the cap, the tool short-circuits
and returns a directive to answer.

Validation: a malformed batch is rejected **whole** before the
``_seen_request_ids`` counter increments, so the model can fix and retry
within the same dispatch's budget.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from harness.logging_setup import get_logger

log = get_logger(__name__)

# At most one batch per dispatch. Each batch has up to 3 questions, so the
# per-dispatch question budget matches ADR-0007's prior cap of 3 — we are
# only collapsing the round-trips, not enabling more elicitation.
ASK_USER_BATCH_CAP = 1

# Schema limits, enforced in _validate. Mirrored in the tool description so
# the LLM knows them up front.
MIN_QUESTIONS_PER_BATCH = 1
MAX_QUESTIONS_PER_BATCH = 3
MIN_OPTIONS_PER_QUESTION = 2
MAX_OPTIONS_PER_QUESTION = 6
MAX_QUESTION_CHARS = 140
MAX_OPTION_LABEL_CHARS = 28

# Reserved option id signalling "user clicked Skip on the chip card".
SKIP_ID = "__skip__"

# Reserved option id used by the frontend when the user picks the "Other"
# chip and types a free-text answer. Never returned by the model.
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
    """Hash the batch shape in emit order so LangGraph replays don't double-count.

    The LLM's tool call args are deterministic across replay (LangGraph's
    checkpointer caches them). Hashing in emit order gives a stable id per
    unique batch, which we use as a set key for the hard-cap counter. We do
    NOT sort the questions list — sorting would conflate distinct batches
    that ask the same questions in different orders (a legitimate signal:
    the LLM may re-prioritise on a second turn).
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
        sort_keys=True,  # stable field-order WITHIN each object (defensive)
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Tool args schema
# ---------------------------------------------------------------------------


class _QuestionSpec(BaseModel):
    question: str = Field(
        ...,
        description=(
            f"One sharp question. Maximum {MAX_QUESTION_CHARS} characters. "
            "Must be chip-shaped — the answer is a small constrained set "
            "you can enumerate. Open-ended answers (titles, names, free "
            "prose) DO NOT belong in ask_user."
        ),
    )
    options: list[dict[str, Any]] = Field(
        ...,
        description=(
            f"Between {MIN_OPTIONS_PER_QUESTION} and "
            f"{MAX_OPTIONS_PER_QUESTION} answer options. Each option is an "
            "object with keys 'id' (kebab-case stable identifier), 'label' "
            f"(display text, ≤{MAX_OPTION_LABEL_CHARS} chars), and 'value' "
            "(the string you'll see if the user picks this option — usually "
            "same as label)."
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
    multi_select: bool = Field(
        False,
        description=(
            "Set true when the question is naturally multi-valued — the "
            "user typically has more than one valid answer at once. "
            "Examples: genres they enjoy, languages they watch in, themes "
            "that resonate, dietary restrictions, training days. Set false "
            "ONLY when answers are mutually exclusive (runtime length, the "
            "single mood for tonight, skill level). If the question reads "
            "'which (plural)' / 'what kinds' / 'any of' it is multi-select."
        ),
    )


class _AskUserArgs(BaseModel):
    questions: list[_QuestionSpec] = Field(
        ...,
        min_length=MIN_QUESTIONS_PER_BATCH,
        max_length=MAX_QUESTIONS_PER_BATCH,
        description=(
            f"{MIN_QUESTIONS_PER_BATCH}-{MAX_QUESTIONS_PER_BATCH} "
            "chip-shaped questions in one batch. Bundle ONLY when all "
            "questions are (a) chip-shaped, (b) independent — no question "
            "depends on the answer to another, (c) feeding the same "
            "downstream decision. Do not pad batches; ask 1 when 1 "
            "suffices."
        ),
    )
    rationale: str = Field(
        "",
        description=(
            "Optional one-line context rendered under the batch. Keep "
            "≤120 chars. Helps the user understand why you need this."
        ),
    )


# ---------------------------------------------------------------------------
# Strategic instructions woven into the subagent's system prompt
# ---------------------------------------------------------------------------


INSTRUCTION_BLOCK = """\
## Asking for clarification

You have an `ask_user` tool that pauses the run and asks the user 1-3
chip-shaped questions via a single card. Use it when missing information
would meaningfully change your answer — never as a safety blanket.

Strict rules:
- **Batch only when batching is correct.** Bundle 2-3 questions in
  one call ONLY when ALL of these hold:
  1. Every question is chip-shaped — the answer is a small constrained
     set you can enumerate. Open-ended questions (titles, names, free
     prose) are NEVER in a batch.
  2. The questions are independent — none depends on the answer to
     another. If question B's options depend on A's answer, ask A first
     in its own batch, see the answer, then ask B in a separate batch.
  3. All questions feed the same downstream decision. Don't bundle
     "what genre?" with "what's your favourite restaurant?" just
     because you have the room.
- **Don't pad batches.** If only one question would meaningfully
  change your answer, ask one. Two related ones, ask two. Three is the
  ceiling, not the goal. Padding to fill the cap is a UX harm.
- **One batch per turn.** You have one batch per dispatch. Use it well
  or skip it.
- **Open-ended answers still go in prose.** Movie titles, names,
  anything from an unbounded set — ask in your final answer, not via
  `ask_user`, even alongside a chip batch.
- **Prefer not asking.** If you can produce a reasonable response and
  confirm in the answer, do that. Most users prefer a sharp draft to a
  questionnaire.
- **Coherence: options must actually answer the question.** Before
  sending, mentally check each question: *if a user picked exactly one
  (or several) of these chips, would that answer my question?* If not,
  you've designed an incoherent ask — fix the question or the chips
  before sending.

  Bad: question "Can you share movies you've loved recently?" with chips
       ["Last year", "Last 2 years", "Last month"]
       → the chips answer "when?", not "which movies?". Don't send this.
  Bad: question "Pick a genre" with chips ["Yes", "No", "Maybe"]
       → the chips don't fit the question. Don't send this.
- **Never use ask_user for open-ended answer spaces.** If a reasonable
  answer is a movie title, a song, a person's name, a paragraph of
  context, or any free-form value — chips cannot enumerate it, and the
  user should not be forced into 'Other' for the *only* sensible answer.
  Do NOT call ask_user. Instead, mention it in your final answer in plain
  prose: "If you'd like to share a couple titles you've loved recently,
  I can tailor further — for now I'll start with what I have." The user
  can answer in the next turn if they choose.
- **Design options that cover ~80% of likely answers** so the 'Other'
  chip is a genuine escape hatch, not the default. Keep labels short
  (≤28 chars).

### Options must directly answer the question

Every option, when read after the question mark, should form a coherent
answer. If you can't write "[Question]? → [Option]" as a natural-sounding
reply, the chips don't match the question — rewrite the question or
abandon the ask. This is the single most common failure mode; check it
before calling the tool.

Coherent (option *answers* the question):
- "Which genres do you enjoy?" → "Action" ✓
- "How long should this movie be?" → "Under 90 min" ✓
- "How recent should recommendations skew?" → "Last 6 months" ✓

Incoherent (option is on a *different axis* — reject):
- "Can you share recent movies you loved?" → "Last year" ✗
  (chips are time windows; question asks for movie titles)
- "What's your favorite cuisine?" → "Twice a week" ✗
  (chips are frequencies; question asks for a cuisine)

### Choosing `multi_select` (per question)

This is one of the most important decisions you make on every question.

- **Set `multi_select=true`** when the question is *naturally multi-valued* —
  the user almost certainly has more than one valid answer at once. Examples:
  * "Which genres do you enjoy?" → Action + Sci-Fi + Comedy is normal
  * "Which languages are you comfortable watching in?" → English + Hindi
  * "Which themes resonate with you tonight?" → Adventure + Heartwarming
  * "Which dietary restrictions apply?" → Vegetarian + Gluten-free
  * "Which days do you train?" → Mon + Wed + Fri

- **Set `multi_select=false`** (the default) when the answer is *mutually
  exclusive* by nature — only one value applies at a time. Examples:
  * "How long should the movie run?" → one bucket
  * "What's the mood for tonight specifically?" → one vibe
  * "How confident are you in Python?" → one level
  * "How much time do you have for a workout today?" → one duration

If in doubt and the question reads "which (plural)" / "what kinds" /
"any of" — it's multi-select. If it reads "what" / "how much" / "which one"
— it's single-select.

### Staged refinement across batches

You have one batch per dispatch, but staged refinement across turns is
still possible — if a later question genuinely depends on what the user
picked earlier, ask the first batch, observe the answers, then ask a
follow-up batch on the next turn with options tailored to what was
picked.

Example flow (movie recommender):
  Turn 1 batch:
    Q1: "Which genres do you enjoy?" (multi_select, [action, sci-fi,
        comedy, drama, horror, romance])
    Q2: "How long tonight?" (single_select, [under 90 min, 90-120, 2h+])
  → user picks "Action + Sci-Fi" and "90-120 min"

  Turn 2 batch (if still ambiguous):
    Q1: "Which Action/Sci-Fi vibe tonight?" (single, [Mad-Max chaos,
        Inception-cerebral, Marvel-team-up, Blade-Runner-noir])

Most flows should need at most one batch. When you decide NOT to ask,
just answer. When you decide TO ask, call `ask_user` once with the
right 1-3 questions and the right `multi_select` setting on each.
"""


# ---------------------------------------------------------------------------
# Tool factory
# ---------------------------------------------------------------------------


def build_ask_user_tool() -> BaseTool:
    """Return the singleton ``ask_user`` tool.

    The tool reads its per-dispatch identifiers (call_id, agent_name,
    agent_id) from contextvars so it can be safely cached as part of the
    compiled deepagent graph and reused across many dispatches.
    """

    async def _ask(
        questions: list[Any],
        rationale: str = "",
    ) -> str:
        # Pydantic's args_schema wraps each question in _QuestionSpec; the
        # downstream validators / hash / event emit all expect plain dicts.
        # Unwrap at the entry point so the rest of the pipeline is uniform.
        questions = [
            q.model_dump() if hasattr(q, "model_dump") else q
            for q in (questions or [])
        ]
        # ---- validation (whole-batch reject before hash/counter) ------------
        err = _validate(questions)
        if err is not None:
            return err
        normalised_questions = _normalise_questions(questions)

        # ---- replay-safe hard cap -------------------------------------------
        call_id = _call_id.get()
        agent_name = _agent_name.get()
        agent_id = _agent_id.get()
        request_id = _deterministic_request_id(
            normalised_questions, rationale.strip() if isinstance(rationale, str) else ""
        )
        seen = _seen_request_ids.setdefault(call_id or "<no-call-id>", [])
        if request_id not in seen:
            seen.append(request_id)
            new_batch = True
        else:
            new_batch = False

        if len(seen) > ASK_USER_BATCH_CAP:
            log.warning(
                "ask_user.batch_cap_reached",
                agent=agent_name,
                call_id=call_id,
                request_id=request_id,
                count=len(seen),
            )
            return (
                f"ask_user blocked: you've already used your "
                f"{ASK_USER_BATCH_CAP} batch this turn. Produce an answer "
                "with the information you have — do not call ask_user again."
            )

        payload: dict[str, Any] = {
            "type": "ask_user",
            "request_id": request_id,
            "agent": agent_name,
            "agent_id": agent_id,
            "questions": normalised_questions,
            "rationale": rationale.strip() if isinstance(rationale, str) else "",
        }

        # ---- live activity-log emission (best-effort) -----------------------
        # Only emit on first-seen request_id to avoid duplicate timeline rows
        # on LangGraph replay after resume.
        if new_batch:
            _emit_asked_event(payload)

        log.info(
            "ask_user.interrupt",
            agent=agent_name,
            call_id=call_id,
            request_id=request_id,
            n_batches=len(seen),
            # ADR-0008 observability tags
            batch_size=len(normalised_questions),
            had_other_enabled=any(q["allow_other"] for q in normalised_questions),
            had_multi_select=any(q["multi_select"] for q in normalised_questions),
        )

        # ---- pause + render decision ----------------------------------------
        decision = interrupt(payload)
        rendered = _render_decision(decision, normalised_questions)

        # Mirror the user's choices to the live stream so the timeline can
        # close the loop visually as soon as resume re-enters.
        _emit_responded_event(
            call_id, agent_name, agent_id, request_id, decision, normalised_questions
        )
        return rendered

    return StructuredTool.from_function(
        coroutine=_ask,
        name="ask_user",
        description=(
            "Pause and ask the user 1-3 chip-shaped clarifying questions "
            "via a single card. Use only when missing information would "
            "meaningfully change your answer, AND every question's answer "
            "space is a small constrained set you can enumerate. Each "
            "question gets 2-6 options (labels ≤28 chars) covering ~80% of "
            "likely answers; keep allow_other=true so the user can type a "
            "custom answer. "
            "CRITICAL #1 — batch ONLY when correct: every question must be "
            "chip-shaped (no open-ended titles/names/prose), questions must "
            "be independent (none depends on another's answer), and all "
            "must feed the same decision. Don't pad — three is the ceiling, "
            "not the goal. "
            "CRITICAL #2 — coherence: every option, when read as a reply "
            "to its question, must form a coherent answer. If chips are on "
            "a different axis than the question (e.g. asking 'movies you "
            "loved?' with chips 'Last year/Last month' — time, not titles), "
            "rewrite or skip. Do not use this tool for open-ended answers "
            "like titles, names, or descriptions — produce a draft from "
            "defaults instead, or ask an adjacent chip-shaped question. "
            "CRITICAL #3 — multi_select per question: set true when the "
            "answer is naturally multi-valued (genres, languages, themes, "
            "dietary preferences, days of week). Set false ONLY when "
            "answers are mutually exclusive (runtime length, single mood, "
            "skill level). "
            "Returns the user's choices as multi-line text. You get one "
            "batch per dispatch — use it well."
        ),
        args_schema=_AskUserArgs,
    )


# ---------------------------------------------------------------------------
# Validation + normalisation
# ---------------------------------------------------------------------------


def _validate(questions: Any) -> str | None:
    """Whole-batch validation. Runs BEFORE hash + counter logic so a
    malformed batch does not consume the dispatch's one-batch budget."""
    if not isinstance(questions, list):
        return "ask_user error: 'questions' must be a list."
    n = len(questions)
    if not (MIN_QUESTIONS_PER_BATCH <= n <= MAX_QUESTIONS_PER_BATCH):
        return (
            f"ask_user error: batch must have "
            f"{MIN_QUESTIONS_PER_BATCH}-{MAX_QUESTIONS_PER_BATCH} "
            f"questions (got {n})."
        )
    for i, q in enumerate(questions, start=1):
        err = _validate_question(q, position=i)
        if err is not None:
            return err
    return None


def _validate_question(q: Any, position: int) -> str | None:
    prefix = f"ask_user error: question {position} — "
    if not isinstance(q, dict):
        return prefix + "must be an object with 'question' and 'options'."
    raw_question = q.get("question")
    if not isinstance(raw_question, str) or not raw_question.strip():
        return prefix + "'question' must be a non-empty string."
    if len(raw_question) > MAX_QUESTION_CHARS:
        return prefix + f"question too long (max {MAX_QUESTION_CHARS} chars)."
    raw_options = q.get("options")
    if not isinstance(raw_options, list) or not (
        MIN_OPTIONS_PER_QUESTION <= len(raw_options) <= MAX_OPTIONS_PER_QUESTION
    ):
        return prefix + (
            f"provide between {MIN_OPTIONS_PER_QUESTION} and "
            f"{MAX_OPTIONS_PER_QUESTION} options (got "
            f"{len(raw_options) if isinstance(raw_options, list) else 'non-list'})."
        )
    return None


def _normalise_questions(
    questions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Normalise the batch in emit order. Drops reserved/duplicate option
    ids per question (does NOT short-circuit the batch — invalid options
    inside one question are filtered, the question itself stays)."""
    out: list[dict[str, Any]] = []
    for q in questions:
        out.append(
            {
                "question": str(q.get("question", "")).strip(),
                "options": _normalise_options(q.get("options") or []),
                "allow_other": bool(q.get("allow_other", True)),
                "multi_select": bool(q.get("multi_select", False)),
            }
        )
    return out


def _normalise_options(options: list[Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in options:
        if not isinstance(raw, dict):
            continue
        oid = str(raw.get("id", "")).strip()
        label = str(raw.get("label", "")).strip()
        if not oid or not label:
            continue
        if len(label) > MAX_OPTION_LABEL_CHARS:
            # Caller's responsibility to keep labels short; truncate
            # defensively rather than reject the whole call.
            label = label[: MAX_OPTION_LABEL_CHARS - 1] + "…"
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
    """Translate the frontend's resume payload to a multi-line natural-
    language string. The LLM never sees the raw JSON — it sees one bullet
    per question/answer pair so the next reasoning step is fed clean text.
    """
    if not isinstance(decision, dict):
        return "User did not respond."
    decision_dict: dict[str, Any] = decision  # type: ignore[assignment]
    raw_answers: Any = decision_dict.get("answers")
    if not isinstance(raw_answers, list):
        return "User did not respond."
    answers: list[Any] = raw_answers  # type: ignore[assignment]

    # Pair questions to answers positionally. Missing trailing answers are
    # treated as "no response" for that question; extra answers are
    # ignored (defensive — frontend should never send more than asked).
    lines: list[str] = ["User answers:"]
    for i, q in enumerate(questions):
        ans = answers[i] if i < len(answers) else None
        lines.append(f"- {q['question']} → {_render_single_answer(ans, q['options'])}")
    return "\n".join(lines)


def _render_single_answer(
    answer: Any, options: list[dict[str, str]]
) -> str:
    if not isinstance(answer, dict):
        return "no response"
    answer_dict: dict[str, Any] = answer  # type: ignore[assignment]
    raw_selected: Any = answer_dict.get("selected") or []
    raw_other: Any = answer_dict.get("other")
    if not isinstance(raw_selected, list):
        return "no response"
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
        return "no response"
    return ", ".join(values)


# ---------------------------------------------------------------------------
# Custom-event emission (best-effort — only present inside a streaming node)
# ---------------------------------------------------------------------------


def _emit_asked_event(payload: dict[str, Any]) -> None:
    """Emit a live ``subagent_asked_user`` custom event for the batch."""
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
    questions: list[dict[str, Any]],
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
    raw_answers_list: list[Any] = raw_answers  # type: ignore[assignment]

    answers_out: list[dict[str, Any]] = []
    for i, _q in enumerate(questions):
        ans = raw_answers_list[i] if i < len(raw_answers_list) else None
        answers_out.append(_normalise_answer_for_event(ans))

    try:
        writer(
            {
                "kind": "subagent_user_responded",
                "ts": _now_iso(),
                "call_id": call_id,
                "agent_name": agent_name,
                "agent_id": agent_id,
                "request_id": request_id,
                "answers": answers_out,
            }
        )
    except Exception:  # pragma: no cover - defensive
        pass


def _normalise_answer_for_event(ans: Any) -> dict[str, Any]:
    if not isinstance(ans, dict):
        return {"selected": [], "other": None}
    raw_selected: Any = ans.get("selected") or []
    selected: list[str] = (
        [str(x) for x in raw_selected] if isinstance(raw_selected, list) else []
    )
    raw_other: Any = ans.get("other")
    other_text: str | None = raw_other if isinstance(raw_other, str) else None
    return {"selected": selected, "other": other_text}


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
