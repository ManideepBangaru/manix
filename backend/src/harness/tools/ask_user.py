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
*distinct* batches. The scope is the **dispatch**, i.e. one plan task — a
three-task turn grants three budgets, one per specialist, and that is
deliberate: three specialists legitimately have three independent
clarifications. The prompts used to say "per turn", which named a scope the
code never enforced. Distinctness is hashed from the batch in emit order so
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
from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from harness.logging_setup import get_logger
from harness.models import AnswerEntry

log = get_logger(__name__)

# One batch per dispatch — see the module docstring on why that is per *task*
# and not per turn. The per-batch question ceiling (3) is enforced by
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
    paused = False
    try:
        yield
    except GraphBubbleUp:
        # The dispatch PAUSED, it did not finish. Keep the seen-set so the
        # replayed batch is recognised on resume.
        #
        # This used to clear unconditionally in the `finally`, and the
        # supervisor-level `interrupt()` in `invoke_subagent`'s pause loop
        # raises straight through this block — so the memo was wiped at every
        # pause. Two consequences, both live:
        #
        #   1. On resume the replayed `_ask` looked brand new, so
        #      `_emit_asked_event` fired a SECOND time for the same
        #      request_id, drawing a duplicate question row in the Activity
        #      Panel. Exactly what the "only emit on first-seen" comment in
        #      `_ask` was written to prevent.
        #   2. The one-batch-per-dispatch cap reset on every pause, so an
        #      agent that asked, got an answer, and asked again was never
        #      blocked — the prompt promises one batch, the code granted one
        #      per leg.
        paused = True
        raise
    finally:
        _call_id.reset(t_call)
        _agent_name.reset(t_name)
        _agent_id.reset(t_id)
        # Clear the per-dispatch counter only when the dispatch is actually
        # over, so a later dispatch reusing this call_id starts fresh. The
        # seen-set is the safety net, not the source of truth — see the
        # _seen_request_ids docstring.
        if not paused:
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
# Strategic instructions woven into the subagent's system prompt
# ---------------------------------------------------------------------------


INSTRUCTION_BLOCK = """\
## Asking for clarification

You have an `ask_user` tool that pauses the run and asks the user 1-3
chip-shaped questions via a single card. Use it when missing information
would meaningfully change your answer — never as a safety blanket.

Strict rules:
- **Batch only when batching is correct.** Bundle 2-3 questions in one call
  ONLY when ALL of these hold:
  1. Every question is chip-shaped (a small constrained answer set).
     Open-ended questions are NEVER in a batch.
  2. The questions are independent — none depends on the answer to another.
     If question B's options depend on A's answer, ask A first, see the
     answer, then ask B in a separate call.
  3. All questions feed the same downstream decision. Don't bundle
     "what genre?" with "what's your favourite restaurant?" just because
     you have the cap available.
- **Don't pad batches.** If only one question would meaningfully change
  your answer, ask one. Two related ones, ask two. Three is the ceiling,
  not the goal. Padding to fill the cap is a UX harm.
- **One batch per task.** You get one batch for the task you were given.
  Use it well or skip it.
- **Open-ended answers still go in prose.** Movie titles, names, anything
  from an unbounded set — ask in your final answer, not via `ask_user`,
  even alongside a chip batch.
- **The task string decides whether you ask.** When it ends with the
  marker `MISSING: <axis>, <axis>`, the router has flagged that the user
  left out something load-bearing. That is a direct instruction: ask about
  those axes. Do NOT invent a default, and do NOT hand back a confident
  answer resting on an assumption the user never made.
- **Ask about the flagged axes, not around them.** `MISSING: genre, mood`
  means your questions cover genre and mood — not era, not runtime, not
  whichever axis was easiest to make chips for.
- **With no marker, use your own judgement — an absent marker is not
  evidence the request is complete.** Nobody may have looked: when the user
  is talking to you directly there is no router upstream to flag anything, so
  the marker never appears no matter how under-specified the request is.
  Ask when the request is genuinely missing an axis that would materially
  change your output (genre vs. mood for a movie; goal vs. time for a
  workout). Otherwise lean towards answering and stating your assumptions —
  most users prefer a sharp draft to a questionnaire — and never ask for
  something you can infer from the conversation, the task, or common sense.
- **Coherence: options must actually answer the question.** Before sending,
  mentally check every question in the batch: *if a user picked exactly one
  (or several) of these chips, would that answer my question?* If not,
  you've designed an incoherent ask — fix the question or the chips before
  sending.

  Bad: question "Can you share movies you've loved recently?" with chips
       ["Last year", "Last 2 years", "Last month"]
       → the chips answer "when?", not "which movies?". Don't send this.
  Bad: question "Pick a genre" with chips ["Yes", "No", "Maybe"]
       → the chips don't fit the question. Don't send this.
- **Never use ask_user for open-ended answer spaces.** If a reasonable
  answer is a movie title, a song, a person's name, a paragraph of
  context, or any free-form value — chips cannot enumerate it, and the
  user should not be forced into 'Other' for the *only* sensible answer.
  Do NOT put it in a batch. Instead, mention it in your final answer in
  plain prose: "If you'd like to share a couple titles you've loved
  recently, I can tailor further — for now I'll start with what I have."
  The user can answer in the next turn if they choose.

  ask_user is for *bucket-able* answer spaces with a small set of likely
  picks: genres, languages, runtime ranges, themes, moods, dietary
  preferences, training days. Titles, names, and prose are NOT bucket-able.
- **Design options that cover ~80% of likely answers** so the 'Other' chip
  is a genuine escape hatch, not the default. Keep labels short (≤28 chars).

### Options must directly answer the question

Every option, when read after the question mark, should form a coherent
answer. If you can't write "[Question]? → [Option]" as a natural-sounding
reply, the chips don't match the question — rewrite the question or
abandon the ask. This is the single most common failure mode; check it
for every question in the batch before calling the tool.

Coherent (option *answers* the question):
- "Which genres do you enjoy?" → "Action" ✓
- "How long should this movie be?" → "Under 90 min" ✓
- "How recent should recommendations skew?" → "Last 6 months" ✓

Incoherent (option is on a *different axis* — reject):
- "Can you share recent movies you loved?" → "Last year" ✗
  (chips are time windows; question asks for movie titles)
- "What's your favorite cuisine?" → "Twice a week" ✗
  (chips are frequencies; question asks for a cuisine)

### Don't force chips on free-text questions

If the natural answer is a name, a title, a description, or anything drawn
from an open-ended set (movies the user has watched, restaurants they
like, books they're reading, things they want to learn), DO NOT use
`ask_user`. The chip card is for constrained choices. For open-text
needs, do one of these instead:
- **Skip the ask and produce a draft from defaults.** Most users prefer a
  sharp first cut they can react to over typing examples upfront.
- **Rephrase to a chip-shaped adjacent question.** Instead of "which
  movies did you love?", ask "what era of movies do you enjoy?" with
  chips like `80s`, `90s`, `2000s`, `recent`. You get useful signal
  without forcing the user to recall titles.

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

When you decide NOT to ask, just answer. When you decide TO ask, call
`ask_user` once with only the questions that are load-bearing, each with
the right `multi_select` setting.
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
                "ask_user blocked: you've already used your one batch for "
                "this task. Produce an answer with the information you have — "
                "do not call ask_user again."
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
        description=(
            "Pause and ask the user 1-3 chip-shaped clarifying questions via "
            "a single card with one Submit. Use only when missing information "
            "would meaningfully change your answer, AND every answer space is "
            "a small constrained set you can enumerate. Per question: provide "
            "2-6 answer options (labels ≤28 chars) covering ~80% of likely "
            "answers; keep allow_other=true so the user can type a custom "
            "answer. "
            "CRITICAL #0 — when to ask: if your task string ends with a "
            "`MISSING: <axis>, <axis>` marker, the user left that axis out and "
            "you SHOULD ask about exactly those axes. No marker means nobody "
            "checked — not that the request is complete — so judge for "
            "yourself, leaning towards answering with assumptions stated. "
            "CRITICAL #1 — batch discipline: bundle 2-3 questions ONLY when "
            "all are chip-shaped, independent of each other's answers, and "
            "feed the same downstream decision. If only one question matters, "
            "send one — never pad the batch. You get ONE batch per task. "
            "CRITICAL #2 — coherence: every option, when read as a reply to "
            "its question, must form a coherent answer. If the chips are on "
            "a different axis than the question (e.g. asking 'movies you "
            "loved?' with chips 'Last year/Last month' — time, not titles), "
            "rewrite or skip. Do not use this tool for open-ended answers "
            "like titles, names, or descriptions — produce a draft from "
            "defaults instead, or ask an adjacent chip-shaped question. "
            "CRITICAL #3 — multi_select (per question): set true when the "
            "answer is naturally multi-valued (genres, languages, themes, "
            "dietary preferences, days of week). Set false ONLY when answers "
            "are mutually exclusive (runtime length, single mood, skill "
            "level). Returns the user's answers as text, one line per "
            "question."
        ),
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


def normalise_answer_entries(decision: Any) -> list[AnswerEntry] | None:
    """Coerce a resume decision into position-matched ``AnswerEntry`` records.

    Shared by the live ``subagent_user_responded`` event and the durable
    ``subagent_asked_user`` activity-log entry the dispatch bridge writes — the
    two must agree on what "the user picked nothing" looks like, and a second
    copy of this coercion is how they would stop agreeing.

    ``None`` (not ``[]``) when the decision is not an answer payload at all, so
    callers can tell "no answers" from "answered nothing".
    """
    if not isinstance(decision, dict):
        return None
    decision_dict: dict[str, Any] = decision  # type: ignore[assignment]
    raw_answers: Any = decision_dict.get("answers")
    if not isinstance(raw_answers, list):
        return None
    answers_src = cast("list[Any]", raw_answers)
    answers: list[AnswerEntry] = []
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
        entry: AnswerEntry = {"selected": selected}
        raw_other: Any = raw_dict.get("other")
        if isinstance(raw_other, str):
            entry["other"] = raw_other
        answers.append(entry)
    return answers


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
    answers = normalise_answer_entries(decision)
    if answers is None:
        return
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
