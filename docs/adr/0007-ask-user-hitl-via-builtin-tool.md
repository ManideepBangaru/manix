# ADR-0007: Ask-the-user clarifications via a builtin `ask_user` tool

**Status:** accepted (v1.6 — 2026-05-23)

> **Amendment (2026-09-13, v1.12) — two Consequences change.**
>
> 1. **"Sub-sub-agents do not get `ask_user`" is no longer universally true.**
>    It holds for every helper the user configures and for the two baseline
>    workers, because each of those specs sets `tools` explicitly and deepagents
>    only falls back to the parent's list when the key is absent. It never held
>    for the `general-purpose` helper deepagents auto-adds, which is constructed
>    with the parent's *entire* tool list — `ask_user` included — under a
>    one-sentence prompt and none of the strategy block. So the rule as written
>    described the intent while the code did the opposite for exactly the helper
>    where an under-specified sub-task lands.
>
>    The harness now supplies its own `general-purpose` spec (which suppresses
>    the auto-add) and appends the strategy block to any helper that inherits
>    tools, keyed on the same `"tools" not in spec` condition deepagents uses so
>    the two cannot drift. A helper shares its parent's `call_id` and therefore
>    its single batch, and its prompt says so. `tests/test_hitl_dispatch.py`
>    drives the two-level pause/resume, since nothing in the ADR-0012 bridge is
>    level-aware and this change makes that path likely rather than merely
>    possible.
>
> 2. **"Cadence relies on the model" now has a concrete switch.** The strategy
>    block and the router prompt used to contradict each other — "prefer not
>    asking" against "do NOT assume defaults on the user's behalf", both
>    unconditional, resolved arbitrarily per turn. Router rule 5 now ends an
>    under-specified task with the marker `MISSING: <axis>, <axis>`, and the
>    block reads it as the ask/don't-ask switch. **The phrasing is a contract
>    between two prompts**; changing it on one side breaks the other silently.
>    An *absent* marker means nobody checked, not that the request is complete —
>    direct-mode turns (ADR-0014) have no router upstream and so never carry one.

## Context

Subagents that needed a clarifying piece of context from the user were
producing it as a wall of free-text questions in their final answer:

> "It seems there's no previous data on your movie preferences. Let me
>  calibrate a bit before curating the perfect list for you. Here are a few
>  questions to help narrow it down:
>   - Name three films or shows you've loved in the last year or two.
>   - Is there a genre, vibe, or trope you usually avoid?
>   - What languages are you comfortable watching in?
>   - …"

Four questions land at once with no UI affordance. The user can either answer
all of them in prose (high friction) or pick one and ignore the rest (bad
signal for the agent). The chat surface has structured-HITL machinery for
`tool_approval` already — same interrupt/resume primitive, just a different
payload. We want to lean on it.

We also want every newly-created subagent to inherit this behaviour by
default, with strong guidance that the LLM should ask **only** when missing
information would meaningfully change its answer — not as a safety blanket.

## Decision

Add a builtin tool `ask_user(question, options, allow_other, multi_select,
rationale)` that every subagent gets by default
(`agent_configs.ask_user_enabled = true`). The tool calls
`langgraph.types.interrupt(...)` with a structured payload; the frontend
renders the payload as chip-style UI; the resume payload is rendered to a
natural-language tool result before the LLM sees it.

Three commitments enforce the "ask sparingly" intent:

1. **Tool description** explicitly states "use only when missing info would
   meaningfully change your answer" and "never bundle multiple questions".
2. **Instruction block** (`INSTRUCTION_BLOCK` in
   `backend/src/harness/tools/ask_user.py`) is appended to the subagent's
   system prompt whenever the tool is enabled. Teaches *when* and *when
   not* to ask, defines the budget, encourages "answer with a draft and
   confirm" over questioning.
3. **Hard cap of 3 distinct asks per dispatch** (`ASK_USER_HARD_CAP`). Past
   the cap, the tool short-circuits with a directive to answer. Distinctness
   is hashed from `(question, option ids, allow_other, multi_select)` so
   LangGraph's checkpoint replay — which re-executes the function after
   `interrupt(...)` returns the resume value — doesn't double-count.

### Interrupt payload contract

```jsonc
{
  "type": "ask_user",
  "request_id": "<hex>",              // deterministic per (call_id, args)
  "agent": "movie-recommender",
  "agent_id": "<uuid>",
  "question": "What vibe are you in the mood for?",
  "options": [
    {"id": "cozy",     "label": "Cozy",          "value": "Cozy"},
    {"id": "edge",     "label": "Edge-of-seat",  "value": "Edge-of-seat"},
    {"id": "art",      "label": "Art-house",     "value": "Art-house"}
  ],
  "allow_other": true,                 // chip expands to free-text input
  "multi_select": false,
  "rationale": "to tune the vibe"
}
```

### Resume payload contract (`Command(resume=...)`)

```jsonc
{"selected": ["cozy"]}                                    // single-select
{"selected": ["cozy", "edge"]}                            // multi-select
{"selected": ["other"], "other": "something dark but not depressing"}
{"selected": ["__skip__"]}                                 // Skip ghost button
```

The tool renders this to `"User selected: Cozy"` / `"User selected: Cozy,
Edge-of-seat"` / `'User selected: Other — "..."'` / `"User declined to answer.
Produce the best response you can without this information."` before
returning to the LLM. The model sees clean text, never the raw JSON.

### Where in the topology

```
supervisor → run_subagent → invoke_subagent → deepagent.astream
                                                 │
                                                 └─ tool: ask_user
                                                    └─ interrupt(payload)
                                                       (bubbles all the way
                                                        to stream.interrupt
                                                        on the frontend)
```

This is the same path `tool_approval` already takes. The two `interrupt`
variants share the resume mechanism; the frontend dispatches by
`payload.type` (`Chat.tsx`).

### Per-dispatch state via contextvars

The tool needs `call_id`, `agent_name`, `agent_id` for the payload, but the
deepagent graph is cached per `(agent_id, version)` and dispatched many
times with different `call_id`s. We bind them via contextvars in
`subagent_dispatch.invoke_subagent`'s `with ask_user_context(...)` block;
the tool reads them at call time. On `Command(resume=...)`,
`invoke_subagent` re-enters from the top — the contextvars are re-bound,
keeping the tool's view consistent across the pause.

The replay-safe counter (`_seen_request_ids[call_id]`) is process memory.
It gets cleared when the dispatch exits the `ask_user_context` block. A
process restart mid-pause resets it — acceptable, the soft prompt-side
guidance is the primary defence; this is the floor.

## Considered alternatives

- **Supervisor-level clarifier node** (run before any subagent dispatch).
  Rejected: the supervisor is a router, not a worker (per v1.1's
  Router-Plan-Dispatch design). It doesn't carry the domain context to ask
  sharp questions; adding it would either duplicate the subagent's
  reasoning or produce shallow questions. Plus a mandatory extra LLM hop
  on every turn.
- **Supervisor-level post-dispatch interceptor** that parses the
  subagent's free-text answer for question-shaped content and converts to
  chips. Rejected: brittle (regex/LLM on free text), can't enumerate
  options, "Other" handling is guesswork.
- **`HumanInTheLoopMiddleware` from `langchain.agents.middleware`** as the
  HITL primitive (already deferred in DEFERRED.md for `tool_approval`
  migration). Rejected: that primitive is shaped for approve/reject/edit
  decisions, not structured elicitation. We'd be reshaping its payload to
  fit; cheaper to add a sibling.
- **Subagent middleware (`before_model`)** that decides "is this question
  well-specified?" before every LLM turn. Rejected: forces the asking
  decision every turn; worse than letting tool-selection drive when the
  model judges info is missing.
- **A separate node in the supervisor graph for the chip UI.** Rejected:
  same downside as the clarifier — extra LLM hop, no domain context.

## Consequences

**Default behaviour.** Every new agent has `ask_user_enabled = true`. The
question-asking strategy is part of "what an agent is" in this harness;
turning it off is the opt-out, not the opt-in. Existing rows pick up the
column default `TRUE` via migration `003_ask_user.sql`.

**Test panel surfaces the chip card as a preview.** `POST /agents/test`
catches `GraphInterrupt` and returns `{kind: "ask_user", payload, …}`. The
test panel renders the chips in read-only "preview" mode so the user can
see what the card would look like in chat without committing to the
resume machinery.

**Lock-config-per-thread.** `ask_user_enabled` is snapshotted at thread
creation via the existing `agent_versions` metadata path (same as
`require_tool_approval`). Toggling the column on the agent config does
not retroactively change in-flight threads.

**Cadence relies on the model.** The system prompt + tool description tell
the LLM to ask sparingly. The hard cap is the safety net, not a soft
preference — past 3 distinct asks the tool returns an explicit "stop
asking, answer now" tool result. If LangSmith shows the cap firing often,
the prompt tightens.

**Sub-sub-agents do not get `ask_user`.** *[Amended v1.12 — this is true of
every helper the user configures, and false for the auto-added
`general-purpose` one. See the note at the top of this ADR.]* Sub-sub-agents
are background workers; pausing them for a user prompt would be jarring. The
parent deepagent consolidates questions.

**HITL stacking.** A subagent with `require_tool_approval = true` AND
`ask_user_enabled = true` can interrupt for both reasons in the same
dispatch. The frontend dispatches by `payload.type`; the two cards never
appear simultaneously because LangGraph fires one interrupt at a time.

**Re-introducing the wall-of-questions pattern would require a new ADR
superseding this one.** Final answers should not contain a questionnaire;
if elicitation is needed, `ask_user` is the path.

## Schema impact

- `agent_configs.ask_user_enabled BOOLEAN NOT NULL DEFAULT TRUE` —
  migration `003_ask_user.sql`.
- No new tables. No state-channel additions to `SupervisorState`.
- `ActivityEventAskedUser` TypedDict added to `harness/models.py` for the
  shape of the live `subagent_asked_user` / `subagent_user_responded`
  custom events (those events ride the existing custom-event channel, not
  the durable `activity_log`).

## References

- LangGraph `interrupt(...)` / `Command(resume=...)`:
  https://docs.langchain.com/oss/python/langgraph/persistence#interrupt-and-resume
- ADR-0001 (subagent panel narrates *how*, not *what*) — this ADR follows
  the same principle: chips are part of the *how* (a structured
  elicitation), not a competing channel for the *what* (the final answer).
- ADR-0006 (defer Step 5 + per-turn extractor) — sets the precedent for
  per-agent additive columns gated on lock-config-per-thread.
