# Personal Agent Harness

Self-hosted multi-agent platform. Supervisor delegates to user-created subagents; the chat UI is the primary surface for both running them and watching them work.

## Language

### Chat surface

**Activity Panel**:
The per-assistant-turn container that narrates what the agent is doing while it works. One panel per assistant turn. Has two visual states — *active* (expanded, currently running) and *collapsed* (post-completion pill). Implemented in `frontend/components/chat/ActivityPanel.tsx`.
_Avoid_: "active container", "activity container", "thoughts panel", "live panel".

**Narrative companion**:
The design stance the Activity Panel embodies — the user reads along as the agent thinks, sees rationale, watches delegation happen, follows tool calls as breadcrumbs, and reads streaming thoughts. Not a status indicator, not a debug inspector. The wait IS the experience.
_Avoid_: "live status", "progress bar", "agent debugger".

**Thought Stream**:
The token-by-token streaming block showing a single subagent's accumulating reasoning. One Thought Stream per `SubagentRow` (so one per active sub-delegation). Supervisor reasoning does NOT stream — it gets a one-line static `rationale` instead. Code field: `thoughtStream` (was `livePreview`); component: `ThoughtStream` (was `PreviewBox`); aria-label: `Thought stream` (was `Model thoughts`).
_Avoid_: "live preview", "scratchpad", "model thoughts", "thinking box".

**Ambient liveness**:
The pulse/shimmer/caret animations that signal "the agent is still alive" during dead-air windows (pre-first-event, inter-subagent transitions, mid-subagent LLM stalls). Carries the engagement burden during gaps — replaces fabricated narration. Must be visible across ALL live windows, not only while a SubagentRow's status is `running`.
_Avoid_: "loading state", "spinner", "thinking animation".

## Design rules (Activity Panel)

- **Sticky-expanded for the latest turn** — the most recent assistant turn's Activity Panel stays open while live AND after completion. It only collapses to a pill once a new assistant turn begins. Older turns are always collapsed pills.
- **Ambient liveness across all dead air** — pulse/caret/shimmer must be visible during pre-first-event, inter-subagent, and mid-subagent-stall windows. No fabricated narration copy.
- **Natural Thought Stream growth, cap ~360px** — Thought Stream grows with content; beyond the cap it scrolls internally with sticky-to-bottom (unless the user scrolled up).

## Example dialogue

> **Dev:** The active container isn't expanding.
> **Designer:** You mean the Activity Panel? Is `isLive` true? If `forceActive` is set, the body should grid-animate open.
> **Dev:** Right, the Activity Panel. It stays collapsed even mid-run.
> **Designer:** Then the in-flight timeline lookup is failing — the panel can't tell it's the active turn. The narrative companion experience falls apart the moment that lookup misses.
