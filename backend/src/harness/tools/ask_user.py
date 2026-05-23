"""``ask_user`` builtin tool — structured clarifying questions via HITL.

When ``agent_configs.ask_user_enabled`` is true (default), every subagent is
given this tool. The LLM calls it to elicit a single, sharp piece of context
from the user via chip-style UI. The graph pauses via ``interrupt(...)``;
the resume payload is rendered to natural language and returned to the model
as the tool result. See ``docs/adr/0007-ask-user-hitl-via-builtin-tool.md``.

Payload contract (frontend ↔ backend):

Interrupt payload (what the backend emits via ``interrupt(...)``):
    {
        "type": "ask_user",
        "request_id": "<hex>",     # deterministic per (call_id, args)
        "agent": "<subagent display name>",
        "agent_id": "<agent_config_id>",
        "question": "<the question>",
        "options": [{"id": "...", "label": "...", "value": "..."}, ...],
        "allow_other": true,
        "multi_select": false,
        "rationale": "<optional one-line context>"
    }

Resume payload (what the frontend sends via ``Command(resume=...)``):
    {"selected": ["<option id>", ...], "other"?: "<text>"}
    or
    {"selected": ["__skip__"]}     # user clicked Skip

Hard cap: a subagent dispatch may invoke ``ask_user`` at most
``ASK_USER_HARD_CAP`` *distinct* times. Distinctness is hashed from the args
so LangGraph's replay-from-checkpoint (which re-executes the function after
``interrupt(...)`` returns) doesn't double-count. Beyond the cap, the tool
short-circuits and returns a directive to answer.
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

# Tuned a notch higher than the LLM-facing recommendation in the instruction
# block so the LLM should never hit this if it follows guidance. If it does,
# we return a directive instead of pausing for another round.
ASK_USER_HARD_CAP = 3

# Reserved option id signalling "user clicked Skip on the chip card".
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
# Replay-safe ask counter
# ---------------------------------------------------------------------------


# Process-memory map: call_id → ordered list of seen request_ids. Cleared
# when the dispatch exits (see ``ask_user_context``). Survives across
# multiple ``_ask`` invocations within a dispatch but NOT across a process
# restart — that's acceptable, the soft prompt-side guidance is the primary
# defence; this is the floor.
_seen_request_ids: dict[str, list[str]] = {}


def _deterministic_request_id(
    question: str,
    options: list[dict[str, str]],
    allow_other: bool,
    multi_select: bool,
) -> str:
    """Hash the question shape so LangGraph replays don't double-count.

    The LLM's tool call args are deterministic across replay (LangGraph's
    checkpointer caches them). Hashing them gives a stable id per unique
    ask, which we use as a set key for the hard-cap counter.
    """
    blob = json.dumps(
        {
            "question": question,
            "options": [o["id"] for o in options],
            "allow_other": allow_other,
            "multi_select": multi_select,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Tool args schema
# ---------------------------------------------------------------------------


class _AskUserArgs(BaseModel):
    question: str = Field(
        ...,
        description=(
            "One sharp question. Maximum 140 characters. Do NOT bundle "
            "multiple questions — ask the single highest-leverage one first."
        ),
    )
    options: list[dict[str, Any]] = Field(
        ...,
        description=(
            "Between 2 and 6 answer options. Each option is an object with "
            "keys 'id' (kebab-case stable identifier), 'label' (display "
            "text, ≤28 chars), and 'value' (the string you'll see if the "
            "user picks this option — usually same as label)."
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
    rationale: str = Field(
        "",
        description=(
            "Optional one-line context rendered under the question. Keep "
            "≤120 chars. Helps the user understand why you need this."
        ),
    )


# ---------------------------------------------------------------------------
# Strategic instructions woven into the subagent's system prompt
# ---------------------------------------------------------------------------


INSTRUCTION_BLOCK = """\
## Asking for clarification

You have an `ask_user` tool that pauses the run and asks the user a single
question via chip-style UI. Use it when missing information would
meaningfully change your answer — never as a safety blanket.

Strict rules:
- **One question at a time.** Never bundle. If two facts matter, ask the
  more important one first and wait for the answer before deciding whether
  to ask the next.
- **NEVER punt to prose.** This is the single most important rule. Do NOT
  end your answer with phrases like "let me know your preferences", "tell
  me your constraints in chat", "share some titles you've enjoyed", or "I'll
  ensure the next steps draw on what's available". If you need information,
  call `ask_user` — that's literally what the tool is for. Asking in prose
  defeats the entire point of the chip card and gives the user the worst
  possible experience: a non-answer + an unstructured prompt for them to
  type into.

  Bad: "I've noted your request to refine recommendations. Let me know if
       there are specific constraints or tastes we should focus on today." ✗
  Good: ask_user("Which genres do you enjoy?", multi_select=true, options=...) ✓

- **Bootstrap case — ALWAYS ask, don't punt.** When the user requests
  output that depends on preferences AND you have no context (first turn,
  empty memory, failed memory tool, no obvious defaults), you MUST call
  ask_user. Producing a vague "let me know what you'd like" prose response
  in this case is forbidden — that's exactly the failure ask_user exists
  to prevent. The user said "recommend me a movie" / "refine my movie
  recs"; they expect a snappy chip card, not a handoff back to them.

- **Prefer chips over a draft-with-trailing-question.** If you would
  naturally end your answer with a question to the user, the question
  belongs in `ask_user`, not in prose. A clean draft with NO trailing
  question is fine; a draft + "tell me more about X" is not — make X
  an ask_user call.

- **Be intelligent about *when* to ask.** Ask only if the user's request is
  genuinely under-specified along an axis that would materially change the
  output (genre vs. mood for a movie; severity vs. timing for a workout).
  Don't ask things you can reasonably infer from the conversation so far,
  from defaults, or from common sense. But "no context at all" is the
  opposite case — see Bootstrap above.
- **Coherence: options must actually answer the question.** Before sending,
  mentally check: *if a user picked exactly one (or several) of these
  chips, would that answer my question?* If not, you've designed an
  incoherent ask — fix the question or the chips before sending.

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

  ask_user is for *bucket-able* answer spaces with a small set of likely
  picks: genres, languages, runtime ranges, themes, moods, dietary
  preferences, training days. Titles, names, and prose are NOT bucket-able.
- **Design options that cover ~80% of likely answers** so the 'Other' chip
  is a genuine escape hatch, not the default. Keep labels short (≤28 chars).
- **Budget your asks.** A hard limit cuts you off after a few asks per
  turn. If you've already asked once or twice, lean toward producing an
  answer rather than asking again.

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

### Don't force chips on free-text questions

If the natural answer is a name, a title, a description, or anything drawn
from an open-ended set (movies the user has watched, restaurants they
like, books they're reading, things they want to learn), DO NOT use
`ask_user` for *that* question. The chip card is for constrained choices.
For open-text needs, do this:
- **Rephrase to a chip-shaped adjacent question — and call ask_user with
  it.** Instead of "which movies did you love?" (open-ended), ask "what era
  of movies do you enjoy?" with chips like `80s`, `90s`, `2000s`, `recent`.
  Or "which genres do you enjoy?" with the standard genre set. You get
  useful signal without forcing the user to recall titles.

  **Do NOT** "skip the ask" and instead end your reply with a prose
  prompt for titles — that's the punt-to-prose failure mode. If you want
  the info, ask a chip-shaped adjacent question via `ask_user`.

### Choosing `multi_select`

This is one of the most important decisions you make on every ask.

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

### Staged refinement (use earlier answers to shape later asks)

After the user answers, the tool result tells you what they picked
verbatim (e.g. "User selected: Action, Sci-Fi"). Use that to *tailor the
next ask* — don't re-pose a generic question. Each follow-up should narrow
based on what you now know.

Example flow (movie recommender):
  1. ask_user("Which genres do you enjoy?", multi_select=true,
              options=[action, sci-fi, comedy, drama, horror, romance])
     → "User selected: Action, Sci-Fi"
  2. ask_user("Which vibe within Action / Sci-Fi tonight?",
              multi_select=false,
              options=["Mad Max chaos", "Inception-cerebral",
                       "Marvel-team-up", "Blade-Runner-noir"])
     → "User selected: Inception-cerebral"
  3. (Optional, only if still ambiguous) ask_user about runtime, era, etc.

Three asks total in that flow — at the cap. Most flows should use fewer.

When you decide NOT to ask, just answer. When you decide TO ask, call
`ask_user` once with the single highest-leverage question and the right
`multi_select` setting.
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
        question: str,
        options: list[dict[str, Any]],
        allow_other: bool = True,
        multi_select: bool = False,
        rationale: str = "",
    ) -> str:
        # ---- validation -----------------------------------------------------
        err = _validate(question, options)
        if err is not None:
            return err
        normalised = _normalise_options(options)

        # ---- replay-safe hard cap -------------------------------------------
        call_id = _call_id.get()
        agent_name = _agent_name.get()
        agent_id = _agent_id.get()
        request_id = _deterministic_request_id(
            question.strip(), normalised, bool(allow_other), bool(multi_select)
        )
        seen = _seen_request_ids.setdefault(call_id or "<no-call-id>", [])
        if request_id not in seen:
            seen.append(request_id)
            new_ask = True
        else:
            new_ask = False

        if len(seen) > ASK_USER_HARD_CAP:
            log.warning(
                "ask_user.hard_cap_reached",
                agent=agent_name,
                call_id=call_id,
                request_id=request_id,
                count=len(seen),
            )
            return (
                f"ask_user blocked: you've already asked {ASK_USER_HARD_CAP} "
                "clarifying questions this turn. Produce an answer with the "
                "information you have — do not call ask_user again."
            )

        payload: dict[str, Any] = {
            "type": "ask_user",
            "request_id": request_id,
            "agent": agent_name,
            "agent_id": agent_id,
            "question": question.strip(),
            "options": normalised,
            "allow_other": bool(allow_other),
            "multi_select": bool(multi_select),
            "rationale": rationale.strip() if isinstance(rationale, str) else "",
        }

        # ---- live activity-log emission (best-effort) -----------------------
        # Only emit on first-seen request_id to avoid duplicate timeline rows
        # on LangGraph replay after resume.
        if new_ask:
            _emit_asked_event(payload)

        log.info(
            "ask_user.interrupt",
            agent=agent_name,
            call_id=call_id,
            request_id=request_id,
            n_asks=len(seen),
            options=[o["id"] for o in normalised],
            allow_other=bool(allow_other),
            multi_select=bool(multi_select),
        )

        # ---- pause + render decision ----------------------------------------
        decision = interrupt(payload)
        rendered = _render_decision(decision, normalised)

        # Mirror the user's choice to the live stream so the timeline can
        # close the loop visually as soon as resume re-enters.
        _emit_responded_event(call_id, agent_name, agent_id, request_id, decision)
        return rendered

    return StructuredTool.from_function(
        coroutine=_ask,
        name="ask_user",
        description=(
            "Pause and ask the user ONE clarifying question via chip-style UI. "
            "Use only when a missing piece of information would meaningfully "
            "change your answer, AND the answer space is a small constrained "
            "set you can enumerate. Provide 2-6 answer options (labels ≤28 "
            "chars) covering ~80% of likely answers; keep allow_other=true "
            "so the user can type a custom answer. "
            "CRITICAL #1 — coherence: every option, when read as a reply to "
            "the question, must form a coherent answer. If the chips are on "
            "a different axis than the question (e.g. asking 'movies you "
            "loved?' with chips 'Last year/Last month' — time, not titles), "
            "rewrite or skip. Do not use this tool for open-ended answers "
            "like titles, names, or descriptions — produce a draft from "
            "defaults instead, or ask an adjacent chip-shaped question. "
            "CRITICAL #2 — multi_select: set true when the answer is "
            "naturally multi-valued (genres, languages, themes, dietary "
            "preferences, days of week). Set false ONLY when answers are "
            "mutually exclusive (runtime length, single mood, skill level). "
            "Returns the user's choice as text. Never bundle multiple "
            "questions in one call — if you need a second clarification, "
            "ask again only after seeing the first answer, and tailor the "
            "next options to what was picked."
        ),
        args_schema=_AskUserArgs,
    )


# ---------------------------------------------------------------------------
# Validation + normalisation
# ---------------------------------------------------------------------------


def _validate(question: str, options: list[dict[str, Any]]) -> str | None:
    if not isinstance(question, str) or not question.strip():
        return "ask_user error: question must be a non-empty string."
    if len(question) > 140:
        return "ask_user error: question too long (max 140 chars)."
    if not isinstance(options, list) or not (2 <= len(options) <= 6):
        return "ask_user error: provide between 2 and 6 options."
    return None


def _normalise_options(options: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in options:
        if not isinstance(raw, dict):
            continue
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
    decision: Any, options: list[dict[str, str]]
) -> str:
    """Translate the frontend's resume payload to a natural-language string.

    The LLM never sees the raw JSON — it sees a tool result like "User
    selected: Cozy" so the next reasoning step is fed clean text.
    """
    if not isinstance(decision, dict):
        return "User did not respond."
    decision_dict: dict[str, Any] = decision  # type: ignore[assignment]
    raw_selected: Any = decision_dict.get("selected") or []
    raw_other: Any = decision_dict.get("other")
    if not isinstance(raw_selected, list):
        return "User did not respond."
    selected: list[str] = [str(x) for x in raw_selected]  # type: ignore[arg-type]

    if selected == [SKIP_ID]:
        return (
            "User declined to answer. Produce the best response you can "
            "without this information."
        )

    by_id: dict[str, str] = {o["id"]: o["value"] for o in options}
    values: list[str] = []
    for sid in selected:
        if sid == OTHER_ID:
            if isinstance(raw_other, str) and raw_other.strip():
                values.append(f'Other — "{raw_other.strip()}"')
        elif sid in by_id:
            values.append(by_id[sid])

    if not values:
        return "User did not respond."
    if len(values) == 1:
        return f"User selected: {values[0]}"
    return "User selected: " + ", ".join(values)


# ---------------------------------------------------------------------------
# Custom-event emission (best-effort — only present inside a streaming node)
# ---------------------------------------------------------------------------


def _emit_asked_event(payload: dict[str, Any]) -> None:
    """Emit a live ``subagent_asked_user`` custom event."""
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
                "question": payload["question"],
                "options": payload["options"],
                "allow_other": payload["allow_other"],
                "multi_select": payload["multi_select"],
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
    raw_selected: Any = decision_dict.get("selected")
    if not isinstance(raw_selected, list):
        return
    selected: list[str] = [str(x) for x in raw_selected]  # type: ignore[arg-type]
    raw_other: Any = decision_dict.get("other")
    other_text: str | None = raw_other if isinstance(raw_other, str) else None
    try:
        writer(
            {
                "kind": "subagent_user_responded",
                "ts": _now_iso(),
                "call_id": call_id,
                "agent_name": agent_name,
                "agent_id": agent_id,
                "request_id": request_id,
                "selected": selected,
                "other_text": other_text,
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
