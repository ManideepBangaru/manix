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

**Naming — three layers, two of which you create**:
The system has three layers, but you only author the middle and bottom ones, which is why the
codebase and the UI disagree on what to call them.

| Layer | You see it as | Code / DB calls it | Where it comes from |
|---|---|---|---|
| 1. Supervisor | "auto-route" | `supervisor` | Built-in, one per user |
| 2. Your agents | **agent** | `subagent`, `agent_configs` | You create them in /agents |
| 3. Their helpers | **sub-agent** | `sub-sub-agent`, `agent_sub_subagents` | The "Sub-agents" tab, plus three defaults |

Both code names are *relative to the supervisor*; both UI names are relative to you. Neither is
wrong, and renaming either now would churn a DB table and every doc. **Rule: in UI copy say "agent"
and "sub-agent"; in code and ADRs say "subagent" and "sub-sub-agent".** When a sentence could be
read either way, say which layer you mean.
_Avoid_: "sub-agent" in backend code, "sub-sub-agent" in anything the user reads.

**Sub-agent row**:
A nested row inside a SubagentRow, one per layer-3 helper the agent delegated to. deepagents
exposes delegation as a tool call named `task`, so these arrive on the same channel as ordinary tool
calls — the panel promotes them to rows instead of rendering them as opaque `task` chips. Several
showing `running` at once is the visible proof of parallel delegation. Implemented in
`activityReducer.ts` (`ChildRow`) and `ActivityPanel.tsx` (`ChildRowView`).
_Avoid_: "child agent card", "nested tool chip".

**Two levels of parallelism**:
Manix runs work concurrently in two independent places, and they are easy to confuse.
*Stage fan-out* is the supervisor dispatching several of **your agents** at once — one `Send` per
task in a plan stage (v1.1). *Delegation fan-out* is one agent dispatching several of its own
**sub-agents** at once — several `task` tool calls in a single assistant message, which
`create_agent` turns into one `Send` each. Both were already real; only the first was visible until
sub-agent rows landed. The second is bounded per agent by `max_concurrency` on the child config.
_Avoid_: calling either one "the fan-out" without saying which.

## Design rules (Activity Panel)

- **Sticky-expanded for the latest turn** — the most recent assistant turn's Activity Panel stays open while live AND after completion. It only collapses to a pill once a new assistant turn begins. Older turns are always collapsed pills.
- **Ambient liveness across all dead air** — pulse/caret/shimmer must be visible during pre-first-event, inter-subagent, and mid-subagent-stall windows. No fabricated narration copy.
- **Panel narrates the *how*, never the *what*** — subagent answer tokens never appear in the panel. They flow only through the supervisor's final bubble (via `emit_final`). Backend enforces this by tagging subagent chat models with `nostream` so LangGraph's `messages` stream mode omits their output (see [LangGraph docs](https://docs.langchain.com/oss/python/langgraph/streaming#omit-messages-from-the-stream)); frontend reducer has no `livePreview` field. Re-introducing answer-text into the panel requires an ADR.

## Sub-agent tools (layer 3)

A sub-agent **never inherits its parent agent's tools**. `deepagents.graph` reads `spec.get("tools")`
whenever the key is present and only falls back to the parent's list when it is absent — and the
harness sets it for every helper but one (`tools/defaults.py` for `research-agent` and
`summarizer`, `_merge_sub_subagents` for user-configured ones). So a sub-agent has exactly the
builtin tools named in its own config and nothing else: no MCP tools, no skills, no `ask_user`.

**`general-purpose` is the one exception**, and the omission is deliberate. Its spec in
`tools/defaults.py` carries no `tools` key, so it inherits the parent's entire list — MCP tools,
skills and `ask_user` included. That is what deepagents' own auto-added `general-purpose` did
anyway; the harness supplies its own (which suppresses the auto-add) so the inheriting helper also
receives the ask_user strategy block, via `_with_ask_user_guidance`. Adding a `tools` key to that
spec silently strips it back to nothing.

## Design rules (Ask-User card)

- **1–3 questions per batch, one batch per *task*.** The budget is scoped to a dispatch, which is one plan task — a three-specialist turn has three independent budgets. The prompts said "per turn" until v1.12, naming a scope the code never enforced. A batch is permitted only when every question is chip-shaped (no open-ended titles/names), all questions are independent (none depends on another's answer), and all feed the same downstream decision. Don't pad — three is the ceiling, not the goal. Enforced softly by the tool description + `INSTRUCTION_BLOCK`; floored by `ASK_USER_BATCH_CAP = 1` batch per dispatch with schema-enforced 1 ≤ len(questions) ≤ 3. Defined in `backend/src/harness/tools/ask_user.py`. See [ADR-0008](docs/adr/0008-ask-user-batched-asks.md).
- **The `MISSING:` marker is the ask/don't-ask switch.** When the user leaves out a load-bearing axis, the router ends the task string with `MISSING: <axis>, <axis>` (rule 5 in `router_prompt.py`) and the specialist reads it as an instruction to ask about exactly those axes. With no marker the agent uses its own judgement, leaning towards answering with assumptions stated — an absent marker means nobody looked, not that the request is complete. That distinction is load-bearing: in direct mode there is no router upstream, so the marker never appears no matter how under-specified the request is. This replaced a straight contradiction — the block said "prefer not asking" while the router said "do NOT assume defaults" — so the phrasing is a contract between the two prompts, not a style choice. Changing it on one side breaks the other silently.
- **Chitchat asks in prose, never with a card.** `chitchat_node` calls a bare model with no tools at all, so the card is not available to it and giving it one would mean giving the supervisor a tool-calling loop. Small talk gets one plain-language follow-up. The chip card belongs to the specialists.
- **Final answer must not contain a questionnaire.** If elicitation is needed, the subagent calls `ask_user`. Re-introducing the wall-of-questions pattern — or expanding batches past 3 questions, or bundling open-ended questions — requires a new ADR superseding [ADR-0007](docs/adr/0007-ask-user-hitl-via-builtin-tool.md) and [ADR-0008](docs/adr/0008-ask-user-batched-asks.md).
- **"Other" is the escape hatch, not the default.** Options should cover ~80% of likely answers; "Other" exists for the long tail.

## Example dialogue

> **Dev:** The active container isn't expanding.
> **Designer:** You mean the Activity Panel? Is `isLive` true? If `forceActive` is set, the body should grid-animate open.
> **Dev:** Right, the Activity Panel. It stays collapsed even mid-run.
> **Designer:** Then the in-flight timeline lookup is failing — the panel can't tell it's the active turn. The narrative companion experience falls apart the moment that lookup misses.
