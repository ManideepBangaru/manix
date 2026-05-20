/**
 * Pure reducer from supervisor `activity_log` + StreamWriter custom events
 * into per-turn `ActivityTimeline` objects the panel can render.
 *
 * Two inputs, two roles:
 *   - `activity_log`: durable supervisor state. Source of truth across reload,
 *     time-travel, branch switch.
 *   - custom events (`subagent_chunk`, `subagent_tool_call`): transient live
 *     overlay keyed by `call_id`. Enriches `subagent_started` rows during the
 *     run; their content is also persisted in `subagent_finished.transcript`
 *     so cold-loads degrade gracefully.
 *
 * A "turn" is one user message + the supervisor work that produces one
 * assistant message. It begins on the first `router_decided` and ends on the
 * first `final_emitted` or `chitchat_replied` whose `message_id` we adopt as
 * the turnId.
 */

// ---------------------------------------------------------------------------
// Backend event shapes (mirror the Python supervisor + subagent_dispatch).
// ---------------------------------------------------------------------------

export type RouterDecidedEntry = {
  kind: "router_decided";
  ts: string;
  mode: "chitchat" | "delegate";
  rationale: string;
  stages: { agent_name: string; task: string; call_id: string }[][];
};

export type StageStartedEntry = {
  kind: "stage_started";
  ts: string;
  stage_index: number;
};

export type StageFinishedEntry = {
  kind: "stage_finished";
  ts: string;
  stage_index: number;
};

export type SubagentStartedEntry = {
  kind: "subagent_started";
  ts: string;
  stage: number;
  call_id: string;
  agent_name: string;
  agent_id: string;
  task: string;
};

export type SubagentFinishedEntry = {
  kind: "subagent_finished";
  ts: string;
  stage: number;
  call_id: string;
  agent_name: string;
  agent_id: string;
  content: string;
  transcript: unknown[];
  transcript_truncated: boolean;
  duration_ms: number;
};

export type ChitchatRepliedEntry = {
  kind: "chitchat_replied";
  ts: string;
  message_id: string;
  mode: "chitchat";
};

export type FinalEmittedEntry = {
  kind: "final_emitted";
  ts: string;
  message_id: string;
  mode: "chitchat" | "delegate";
  source_agents: string[];
};

export type ActivityLogEntry =
  | RouterDecidedEntry
  | StageStartedEntry
  | StageFinishedEntry
  | SubagentStartedEntry
  | SubagentFinishedEntry
  | ChitchatRepliedEntry
  | FinalEmittedEntry;

/**
 * Live mirror of the `subagent_started` activity_log entry, emitted via the
 * custom-event channel so the frontend sees it the moment the subagent is
 * dispatched — not when `run_subagent_node` returns (which is after the
 * subagent has already finished). Without this, every `subagent_chunk` for a
 * fresh row would be dropped because the row hadn't been created yet.
 *
 * The durable activity_log still carries the canonical `subagent_started`
 * entry for cold-load / time-travel. The reducer treats whichever signal
 * arrives first as the row creator; the other is a no-op.
 */
export type SubagentStartedEvent = {
  kind: "subagent_started";
  call_id: string;
  agent_name: string;
  agent_id: string;
  task: string;
  stage: number;
  ts: string;
};

export type SubagentChunkEvent = {
  kind: "subagent_chunk";
  call_id: string;
  agent_name: string;
  agent_id: string;
  delta: string;
  node: string | null;
};

export type SubagentToolCallEvent = {
  kind: "subagent_tool_call";
  call_id: string;
  agent_name: string;
  agent_id: string;
  tool_call_id: string | null;
  tool_name: string;
  args: unknown;
};

export type CustomEvent =
  | SubagentStartedEvent
  | SubagentChunkEvent
  | SubagentToolCallEvent;

// ---------------------------------------------------------------------------
// Output shapes (consumed by <ActivityPanel/>).
// ---------------------------------------------------------------------------

export interface ToolChip {
  toolCallId: string | null;
  toolName: string;
  argsPreview: string;
}

export interface SubagentRow {
  callId: string;
  stage: number;
  agentName: string;
  agentId: string;
  task: string;
  status: "running" | "complete" | "error";
  startedAt: number; // ms epoch
  finishedAt: number | null;
  durationMs: number | null;
  /**
   * Full accumulated thinking text from `subagent_chunk` deltas (run-time)
   * or `subagent_finished.content` (cold load). Rendered inside a
   * fixed-height, internally-scrolling box in the panel.
   */
  livePreview: string;
  tools: ToolChip[];
  finalContent: string | null;
}

export interface ActivityTimeline {
  turnId: string; // final_emitted/chitchat_replied.message_id, else IN_FLIGHT
  status: "active" | "collapsed"; // collapsing is a transient UI-only state
  mode: "chitchat" | "delegate" | "unknown";
  rationale: string;
  startedAt: number; // ms epoch — first router_decided.ts
  finishedAt: number | null; // final_emitted.ts (or chitchat_replied.ts)
  subagents: SubagentRow[];
  toolCount: number;
  agentCount: number;
}

export const IN_FLIGHT = "__in_flight__";

const ARGS_PREVIEW_MAX = 80;

// ---------------------------------------------------------------------------
// Reducer
// ---------------------------------------------------------------------------

interface DraftTurn {
  turnId: string;
  status: ActivityTimeline["status"];
  mode: ActivityTimeline["mode"];
  rationale: string;
  startedAt: number;
  finishedAt: number | null;
  subagentsByCallId: Map<string, SubagentRow>;
  subagentOrder: string[]; // preserves dispatch order
  /** Buffered live-preview text per call_id (full string, not truncated). */
  liveBuffers: Map<string, string>;
}

/**
 * Build the per-turn timeline map.
 *
 * @param log Durable supervisor activity_log (ordered).
 * @param events Live custom events received during the *current* run. Empty
 *               when the panel is re-rendered from history (cold load).
 * @returns Map keyed by turnId. The in-flight turn (if any) is keyed
 *          `IN_FLIGHT` until its `final_emitted` lands and is then re-keyed
 *          to that message_id by the caller / hook on next reduce.
 */
export function reduceActivity(
  log: ActivityLogEntry[],
  events: CustomEvent[],
): Map<string, ActivityTimeline> {
  const turns: DraftTurn[] = [];
  let current: DraftTurn | null = null;

  for (const entry of log) {
    if (entry.kind === "router_decided") {
      // Start a new turn. If the previous turn never got a final_emitted, it
      // stays open as in-flight from the prior run — but on a fresh
      // router_decided that's stale, close it implicitly.
      if (current && current.status === "active") {
        current.status = "collapsed";
        current.finishedAt = current.finishedAt ?? parseTs(entry.ts);
      }
      current = {
        turnId: IN_FLIGHT,
        status: "active",
        mode: entry.mode,
        rationale: entry.rationale,
        startedAt: parseTs(entry.ts),
        finishedAt: null,
        subagentsByCallId: new Map(),
        subagentOrder: [],
        liveBuffers: new Map(),
      };
      turns.push(current);
      continue;
    }

    if (!current) {
      // Defensive: shouldn't happen — every turn must start with router_decided.
      continue;
    }

    switch (entry.kind) {
      case "subagent_started": {
        const row: SubagentRow = {
          callId: entry.call_id,
          stage: entry.stage,
          agentName: entry.agent_name,
          agentId: entry.agent_id,
          task: entry.task,
          status: "running",
          startedAt: parseTs(entry.ts),
          finishedAt: null,
          durationMs: null,
          livePreview: "",
          tools: [],
          finalContent: null,
        };
        if (!current.subagentsByCallId.has(entry.call_id)) {
          current.subagentOrder.push(entry.call_id);
        }
        current.subagentsByCallId.set(entry.call_id, row);
        break;
      }
      case "subagent_finished": {
        const existing = current.subagentsByCallId.get(entry.call_id);
        if (existing) {
          existing.status = "complete";
          existing.finishedAt = parseTs(entry.ts);
          existing.durationMs = entry.duration_ms;
          existing.finalContent = entry.content;
          // On cold load, hydrate live preview from persisted content so
          // re-renders match the run-time experience.
          if (!existing.livePreview && entry.content) {
            existing.livePreview = entry.content;
          }
          // Persisted transcript carries tool calls too — project them in if
          // the live overlay didn't catch them (cold load case).
          if (existing.tools.length === 0) {
            existing.tools = extractToolsFromTranscript(entry.transcript);
          }
        }
        break;
      }
      case "chitchat_replied":
      case "final_emitted": {
        current.turnId = entry.message_id;
        current.status = "collapsed";
        current.finishedAt = parseTs(entry.ts);
        if (entry.kind === "final_emitted") {
          current.mode = entry.mode;
        } else {
          current.mode = "chitchat";
        }
        // Lock the turn — any subsequent log entries that arrive are part of
        // a different turn (or stale duplicates we ignore).
        current = null;
        break;
      }
      case "stage_started":
      case "stage_finished":
        // No-op for v1 timeline shape — the stage delineation is implicit in
        // each subagent row's `stage` field.
        break;
    }
  }

  // Apply live custom events to the in-flight turn (if any). Custom events
  // only matter while the turn is active; after collapse they're already
  // mirrored into subagent_finished.transcript.
  const liveTurn = turns.find((t) => t.status === "active");
  if (liveTurn) {
    for (const ev of events) {
      if (ev.kind === "subagent_started") {
        // The live mirror of the activity_log entry. If the durable log has
        // already created this row (cold-load or late reduce), skip. Otherwise
        // create the row so subsequent `subagent_chunk` events have somewhere
        // to land — without this, the supervisor's node-return barrier means
        // the row only exists after the subagent has finished.
        if (liveTurn.subagentsByCallId.has(ev.call_id)) continue;
        const row: SubagentRow = {
          callId: ev.call_id,
          stage: ev.stage,
          agentName: ev.agent_name,
          agentId: ev.agent_id,
          task: ev.task,
          status: "running",
          startedAt: parseTs(ev.ts),
          finishedAt: null,
          durationMs: null,
          livePreview: "",
          tools: [],
          finalContent: null,
        };
        liveTurn.subagentOrder.push(ev.call_id);
        liveTurn.subagentsByCallId.set(ev.call_id, row);
        continue;
      }
      if (ev.kind === "subagent_chunk") {
        if (!liveTurn.subagentsByCallId.has(ev.call_id)) continue;
        const prev = liveTurn.liveBuffers.get(ev.call_id) ?? "";
        const next = prev + ev.delta;
        liveTurn.liveBuffers.set(ev.call_id, next);
        const row = liveTurn.subagentsByCallId.get(ev.call_id)!;
        // Only refresh live preview while the row is still running. Once the
        // subagent_finished entry has set finalContent, we prefer the
        // canonical content.
        if (row.status === "running") {
          row.livePreview = next;
        }
      } else if (ev.kind === "subagent_tool_call") {
        const row = liveTurn.subagentsByCallId.get(ev.call_id);
        if (!row) continue;
        // Dedupe by tool_call_id (when present) — backend already dedupes,
        // this is belt-and-braces in case events replay.
        if (
          ev.tool_call_id &&
          row.tools.some((t) => t.toolCallId === ev.tool_call_id)
        ) {
          continue;
        }
        row.tools.push({
          toolCallId: ev.tool_call_id,
          toolName: ev.tool_name,
          argsPreview: previewArgs(ev.args),
        });
      }
    }
  }

  // Project drafts → public ActivityTimeline objects keyed by turnId.
  const out = new Map<string, ActivityTimeline>();
  for (const draft of turns) {
    const subagents = draft.subagentOrder
      .map((id) => draft.subagentsByCallId.get(id))
      .filter((r): r is SubagentRow => !!r);
    out.set(draft.turnId, {
      turnId: draft.turnId,
      status: draft.status,
      mode: draft.mode,
      rationale: draft.rationale,
      startedAt: draft.startedAt,
      finishedAt: draft.finishedAt,
      subagents,
      toolCount: subagents.reduce((n, r) => n + r.tools.length, 0),
      agentCount: subagents.length,
    });
  }
  return out;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function parseTs(ts: string): number {
  // Backend emits ISO 8601 with timezone (UTC). Date.parse handles it.
  const n = Date.parse(ts);
  return Number.isFinite(n) ? n : Date.now();
}

function previewArgs(args: unknown): string {
  if (args == null) return "";
  let s: string;
  try {
    s = typeof args === "string" ? args : JSON.stringify(args);
  } catch {
    return "";
  }
  if (s.length <= ARGS_PREVIEW_MAX) return s;
  return s.slice(0, ARGS_PREVIEW_MAX - 1) + "…";
}

interface TranscriptMessage {
  type?: string;
  tool_calls?: Array<{ id?: string; name?: string; args?: unknown }>;
}

function extractToolsFromTranscript(transcript: unknown[]): ToolChip[] {
  const chips: ToolChip[] = [];
  const seen = new Set<string>();
  for (const raw of transcript) {
    if (!raw || typeof raw !== "object") continue;
    const m = raw as TranscriptMessage;
    if (m.type !== "ai" && m.type !== "AIMessage") continue;
    const calls = Array.isArray(m.tool_calls) ? m.tool_calls : [];
    for (const c of calls) {
      const id = typeof c?.id === "string" ? c.id : null;
      const name = typeof c?.name === "string" ? c.name : "";
      if (!name) continue;
      const key = id ?? `${name}:${chips.length}`;
      if (seen.has(key)) continue;
      seen.add(key);
      chips.push({
        toolCallId: id,
        toolName: name,
        argsPreview: previewArgs(c?.args),
      });
    }
  }
  return chips;
}
