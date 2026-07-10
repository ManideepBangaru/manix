# Personal Agent Harness

Self-hosted multi-agent platform. Supervisor delegates to user-created subagents; the chat UI is the primary surface for both running them and watching them work.

## Language

### Chat surface

**Activity Panel**:
The per-assistant-turn container that narrates what the agent is doing while it works. One panel per assistant turn. Has two visual states — *active* (expanded, currently running) and *collapsed* (post-completion pill). Implemented in `frontend/components/chat/ActivityPanel.tsx`.
_Avoid_: "active container", "activity container", "thoughts panel", "live panel".

**Narrative companion**:
The design stance the Activity Panel embodies — the user reads along as the agent works, sees the supervisor's rationale, watches delegation happen, and follows tool calls as breadcrumbs. The agent's *answer* lives in the bubble; the panel narrates the *how*, never the *what*. Not a status indicator, not a debug inspector. The wait IS the experience.
_Avoid_: "live status", "progress bar", "agent debugger".

**Ambient liveness**:
The pulse/shimmer/caret animations that signal "the agent is still alive" during dead-air windows (pre-first-event, inter-subagent transitions, mid-subagent LLM stalls). Carries the engagement burden during gaps — replaces fabricated narration. Must be visible across ALL live windows, not only while a SubagentRow's status is `running`.
_Avoid_: "loading state", "spinner", "thinking animation".

**Ask-User card**:
The inline chip-card a subagent uses to ask the user 1–3 chip-shaped clarifying questions in one card, instead of dumping a wall of free-text questions in its final answer. Each question renders 2–6 chips, an optional "Other" chip that inline-expands to a text input, and a "Skip" ghost button; a global "Submit" commits the whole batch. Backed by `interrupt({type: "ask_user", …})` and `Command(resume=…)` — the same primitive as `HitlApprovalCard`, a different payload type. Implemented in `frontend/components/chat/AskUserCard.tsx`; backend tool at `backend/src/harness/tools/ask_user.py`. See [ADR-0008](docs/adr/0008-ask-user-batched-asks.md) for the batching rules (1–3 questions, all chip-shaped, all independent, all feeding the same decision).
_Avoid_: "questionnaire", "form card", "clarification modal".

### Agent publication

An agent has a draft/published lifecycle. Drafts are editable and testable in
the builder, but only published, enabled agents enter the Supervisor routing
catalog. Any config or attachment edit increments its version, returns it to
draft, and invalidates the worker and Supervisor caches. Publishing validates
the routing profile and promotes the current version.

## Design rules (Activity Panel)

- **Sticky-expanded for the latest turn** — the most recent assistant turn's Activity Panel stays open while live AND after completion. It only collapses to a pill once a new assistant turn begins. Older turns are always collapsed pills.
- **Ambient liveness across all dead air** — pulse/caret/shimmer must be visible during pre-first-event, inter-subagent, and mid-subagent-stall windows. No fabricated narration copy.
- **Panel narrates the *how*, never the *what*** — subagent answer tokens never appear in the panel. They flow only through the supervisor's final bubble (via `emit_final`). Backend enforces this by tagging subagent chat models with `nostream` so LangGraph's `messages` stream mode omits their output (see [LangGraph docs](https://docs.langchain.com/oss/python/langgraph/streaming#omit-messages-from-the-stream)); frontend reducer has no `livePreview` field. Re-introducing answer-text into the panel requires an ADR.

## Design rules (Ask-User card)

- **1–3 questions per batch, one batch per dispatch.** A batch is permitted only when every question is chip-shaped (no open-ended titles/names), all questions are independent (none depends on another's answer), and all feed the same downstream decision. Don't pad — three is the ceiling, not the goal. Enforced softly by the tool description + `INSTRUCTION_BLOCK`; floored by `ASK_USER_BATCH_CAP = 1` batch per dispatch with schema-enforced 1 ≤ len(questions) ≤ 3. Defined in `backend/src/harness/tools/ask_user.py`. See [ADR-0008](docs/adr/0008-ask-user-batched-asks.md).
- **Answer or interrupt; never ask in prose.** If the agent can produce a useful answer from context and reasonable assumptions, it answers without asking. If a user answer is load-bearing, it must call `ask_user`; ordinary assistant messages are not an interactive clarification channel. Open-ended needs become an adjacent chip-shaped question with `allow_other=true`, or an explicit assumption—never a prose question.
- **Final answer must not request clarification.** If elicitation is needed, the subagent calls `ask_user`. Re-introducing prose questions or the wall-of-questions pattern—or expanding batches past 3 questions, or bundling open-ended questions—requires a new ADR superseding [ADR-0007](docs/adr/0007-ask-user-hitl-via-builtin-tool.md) and [ADR-0008](docs/adr/0008-ask-user-batched-asks.md).
- **"Other" is the escape hatch, not the default.** Options should cover ~80% of likely answers; "Other" exists for the long tail.

## Example dialogue

> **Dev:** The active container isn't expanding.
> **Designer:** You mean the Activity Panel? Is `isLive` true? If `forceActive` is set, the body should grid-animate open.
> **Dev:** Right, the Activity Panel. It stays collapsed even mid-run.
> **Designer:** Then the in-flight timeline lookup is failing — the panel can't tell it's the active turn. The narrative companion experience falls apart the moment that lookup misses.
