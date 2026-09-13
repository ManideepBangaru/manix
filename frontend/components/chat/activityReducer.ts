/**
 * Pure reducer from supervisor `activity_log` + StreamWriter custom events
 * into per-turn `ActivityTimeline` objects the panel can render.
 *
 * Per ADR-0001 the panel narrates *how* (which agents ran, which tools they
 * called, how long they took), never *what* (the agent's answer text). Answer
 * text lives in exactly one place: the supervisor's final AIMessage bubble.
 *
 * Two inputs, two roles:
 *   - `activity_log`: durable supervisor state. Source of truth across reload,
 *     time-travel, branch switch.
 *   - custom events (`subagent_started`, `subagent_tool_call`): transient live
 *     overlay keyed by `call_id`. Enriches `subagent_started` rows during the
 *     run; tool calls also live in `subagent_finished.transcript` so cold-loads
 *     project the same tool chips.
 *
 * A "turn" is one user message + the supervisor work that produces one
 * assistant message. It begins on the first `router_decided` and ends on the
 * first `final_emitted` or `chitchat_replied` whose `message_id` we adopt as
 * the turnId.
 */

// ---------------------------------------------------------------------------
// Backend event shapes (mirror the Python supervisor + subagent_dispatch).
// ---------------------------------------------------------------------------

import type { AskUserAnswer, AskUserQuestion } from "@/lib/control-plane";

export type RouterDecidedEntry = {
  kind: "router_decided";
  ts: string;
  /** "direct" = a direct-to-agent turn, no supervisor in the loop. */
  mode: "chitchat" | "delegate" | "direct";
  rationale: string;
  /** Older backends copied the whole plan in here. Never read — each task is
   *  already carried per-agent in `subagent_started.task`. Optional so
   *  pre-existing checkpoints still type-check. */
  stages?: { agent_name: string; task: string; call_id: string }[][];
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
  /** The subagent's answer text. No longer sent (ADR-0001: the panel narrates
   *  *how*, not *what* — the answer reaches the user via emit_final's
   *  AIMessage). Optional so pre-existing checkpoints still type-check; the
   *  reducer must never read it. */
  content?: string;
  transcript: unknown[];
  transcript_truncated: boolean;
  duration_ms: number;
  /** Present only when the dispatch failed — a timeout, a provider error, or
   *  an agent that vanished between plan and dispatch. Carries the technical
   *  string (`"RuntimeError: ..."`) for the panel and the logs; the
   *  user-facing note lives in the message content, deliberately separate
   *  because a provider error can embed the raw response body.
   *
   *  An ADDITIVE field on this existing kind rather than a new
   *  `subagent_failed` kind: `isActivityLogEntry` is an allowlist with
   *  `default: return false`, and the switch below has no exhaustiveness
   *  check, so an unknown kind would be dropped before the reducer saw it. */
  error?: string;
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
  /** "direct" = a direct-to-agent turn, no supervisor in the loop. */
  mode: "chitchat" | "delegate" | "direct";
  source_agents: string[];
};

/**
 * A resolved ask_user batch, durable in `activity_log`.
 *
 * Written once per batch by `_dispatch_return`, carrying both halves. The live
 * custom events below carry the same exchange but die with the browser
 * session; this is what makes a turn you scroll back to tomorrow still show
 * what was asked and what you picked.
 */
export type SubagentAskedUserEntry = {
  kind: "subagent_asked_user";
  ts: string;
  call_id: string;
  agent_name: string;
  agent_id: string;
  request_id: string;
  questions: AskUserQuestion[];
  /** `null` when the resume payload was not an answer set at all — distinct
   *  from `[]`, which means the person answered nothing. */
  answers: AskUserAnswer[] | null;
};

/**
 * A subagent's extended-thinking blocks for one dispatch, durable in
 * `activity_log` (ADR-0015).
 *
 * Whole thoughts, not deltas: `nostream` gates the model-level callbacks, so
 * nothing streams out of a subagent token by token. What the dispatch captures
 * is the finished message emitted when the node ends. Capped at 4 KB per
 * dispatch backend-side, head-retained with a `…`.
 */
export type SubagentReasoningEntry = {
  kind: "subagent_reasoning";
  ts: string;
  call_id: string;
  agent_name: string;
  agent_id: string;
  blocks: string[];
};

export type ActivityLogEntry =
  | RouterDecidedEntry
  | StageStartedEntry
  | StageFinishedEntry
  | SubagentStartedEntry
  | SubagentFinishedEntry
  | SubagentAskedUserEntry
  | SubagentReasoningEntry
  | ChitchatRepliedEntry
  | FinalEmittedEntry;

/**
 * Live mirror of the `subagent_started` activity_log entry, emitted via the
 * custom-event channel so the frontend sees it the moment the subagent is
 * dispatched — not when `run_subagent_node` returns (which is after the
 * subagent has already finished). Without this, tool-call chips arriving
 * before the row exists would be dropped.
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

export type SubagentToolCallEvent = {
  kind: "subagent_tool_call";
  call_id: string;
  agent_name: string;
  agent_id: string;
  tool_call_id: string | null;
  tool_name: string;
  args: unknown;
};

/** The subagent paused to ask the user (ADR-0007/0008). */
export type SubagentAskedUserEvent = {
  kind: "subagent_asked_user";
  call_id: string;
  agent_name: string;
  agent_id: string;
  request_id: string;
  /** The questions themselves. The backend has always streamed these; the
   *  panel used to keep only the count, which is why an ask read as an opaque
   *  "waiting on you" badge with no way to see what was actually asked. */
  questions: AskUserQuestion[];
};

/** The user answered; the subagent is resuming. */
export type SubagentUserRespondedEvent = {
  kind: "subagent_user_responded";
  call_id: string;
  agent_name: string;
  agent_id: string;
  request_id: string;
  /** Position-matched to the ask's questions. Absent on an older backend. */
  answers?: AskUserAnswer[];
};

/**
 * Reasoning as it arrives, one event per model call that produced any.
 *
 * Carries the **cumulative** list, not a delta, so it is idempotent and
 * interchangeable with the durable `subagent_reasoning` activity_log entry —
 * both replace, and a replayed event cannot double a thought up.
 */
export type SubagentReasoningEvent = {
  kind: "subagent_reasoning";
  call_id: string;
  agent_name: string;
  agent_id: string;
  blocks: string[];
};

export type CustomEvent =
  | SubagentStartedEvent
  | SubagentToolCallEvent
  | SubagentAskedUserEvent
  | SubagentUserRespondedEvent
  | SubagentReasoningEvent;

// ---------------------------------------------------------------------------
// Output shapes (consumed by <ActivityPanel/>).
// ---------------------------------------------------------------------------

export interface ToolChip {
  toolCallId: string | null;
  toolName: string;
  /** Raw call arguments, shaped for display by `toolArgRows`. Kept as the
   *  original object rather than a pre-stringified preview: the panel renders
   *  one labelled row per parameter, and a JSON blob cannot be split back up. */
  args: unknown;
}

/** One parameter of a tool call, ready to render as a label/value pair. */
export interface ToolArgRow {
  key: string;
  value: string;
  /** Objects and arrays are pretty-printed and want a <pre>, not a <span>. */
  block: boolean;
}

/**
 * A sub-sub-agent this specialist delegated to.
 *
 * deepagents exposes delegation as a tool named `task`, so these arrive on the
 * same channel as every other tool call — they were previously rendered as an
 * opaque `task` chip, which is why a specialist running three children in
 * parallel looked identical to one running none.
 */
export interface ChildRow {
  toolCallId: string | null;
  /** `subagent_type` — which sub-agent was asked. */
  name: string;
  /** `description` — the sub-task it was given. */
  task: string;
  status: "running" | "complete";
}

/**
 * One ask_user batch this specialist raised, and what came back.
 *
 * A list, not a single field: `ASK_USER_BATCH_CAP` is one batch per *dispatch*,
 * and a parallel stage runs several dispatches whose events interleave — so
 * asked/answered are matched on `requestId`, never on arrival order.
 */
export interface AskRow {
  requestId: string;
  questions: AskUserQuestion[];
  /** Position-matched to `questions`. `null` means the answers are not known
   *  here: either still pending, or a cold load — the durable transcript
   *  carries the ask but not the reply (`_project_message` strips content). */
  answers: AskUserAnswer[] | null;
  answered: boolean;
}

export interface SubagentRow {
  callId: string;
  stage: number;
  agentName: string;
  agentId: string;
  task: string;
  /** "awaiting" = paused on an ask_user card, waiting for the person. */
  status: "running" | "awaiting" | "complete" | "error";
  startedAt: number; // ms epoch
  finishedAt: number | null;
  durationMs: number | null;
  tools: ToolChip[];
  /** Sub-sub-agents this row delegated to, in the order they were dispatched.
   *  Several `running` at once is the visible proof of parallel delegation. */
  children: ChildRow[];
  /** ask_user batches raised by this dispatch, in the order they were asked. */
  asks: AskRow[];
  /** Extended-thinking blocks, when the agent has `reasoning_enabled`. Empty
   *  for every agent that has not opted in, which is all of them by default. */
  reasoning: string[];
}

export interface ActivityTimeline {
  turnId: string; // final_emitted/chitchat_replied.message_id, else IN_FLIGHT
  status: "active" | "collapsed"; // collapsing is a transient UI-only state
  mode: "chitchat" | "delegate" | "direct" | "unknown";
  rationale: string;
  startedAt: number; // ms epoch — first router_decided.ts
  finishedAt: number | null; // final_emitted.ts (or chitchat_replied.ts)
  subagents: SubagentRow[];
  toolCount: number;
  /** Specialists currently parked on an ask_user card. Drives the queue
   *  banner's "who else is waiting" copy. */
  awaitingCount: number;
  agentCount: number;
}

export const IN_FLIGHT = "__in_flight__";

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
          tools: [],
          children: [],
          asks: [],
          reasoning: [],
        };
        if (!current.subagentsByCallId.has(entry.call_id)) {
          current.subagentOrder.push(entry.call_id);
        }
        current.subagentsByCallId.set(entry.call_id, row);
        break;
      }
      case "subagent_asked_user": {
        // The durable record of one resolved ask. Written between start and
        // finish, so the row already exists. Deduped on `request_id` against
        // the live overlay, which carries the same exchange during the run.
        const row = current.subagentsByCallId.get(entry.call_id);
        if (row && !row.asks.some((a) => a.requestId === entry.request_id)) {
          row.asks.push({
            requestId: entry.request_id,
            questions: entry.questions ?? [],
            answers: entry.answers ?? null,
            answered: true,
          });
        }
        break;
      }
      case "subagent_reasoning": {
        const row = current.subagentsByCallId.get(entry.call_id);
        // Replace rather than append: the entry is written once per dispatch
        // and already holds every block, so a re-reduce must not double it.
        if (row) row.reasoning = entry.blocks ?? [];
        break;
      }
      case "subagent_finished": {
        const existing = current.subagentsByCallId.get(entry.call_id);
        if (existing) {
          // `error` is present only when the dispatch failed — a timeout, a
          // provider error, or an agent that vanished between plan and
          // dispatch. It carries the technical string for the panel; the
          // user-facing note is in the message itself.
          existing.status = entry.error ? "error" : "complete";
          existing.finishedAt = parseTs(entry.ts);
          existing.durationMs = entry.duration_ms;
          // Persisted transcript carries tool calls — project them in if the
          // live overlay didn't catch them (cold-load case). Symmetric with
          // the live experience by design (ADR-0001).
          if (existing.tools.length === 0) {
            existing.tools = extractToolsFromTranscript(entry.transcript);
          }
          // Asks are deliberately NOT recovered from the transcript. The
          // questions live in the ask_user tool call's `args`, and
          // `_cap_args` truncates those to 200 characters — an ask_user
          // payload never fits, so what came back was always an ask with zero
          // questions, rendered as an empty bordered box. Live events are the
          // only source; durability is a backend question, not a frontend one.
          if (existing.children.length === 0) {
            existing.children = extractChildrenFromTranscript(entry.transcript);
          } else {
            // Live rows were created as "running"; the parent finishing means
            // every child it spawned has finished too.
            for (const c of existing.children) c.status = "complete";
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
  //
  // The events buffer is never cleared by `useActivityStream` (deliberate —
  // see comment there about losing in-flight tool chips). That means events
  // from a PRIOR turn — whose call_ids are already partitioned into a
  // collapsed turn's draft above — are still in `events` when a new turn
  // becomes live. Without a global check, we'd create ghost subagent rows
  // in the new turn for those stale events. Build a set of call_ids known
  // to ANY draft so we can skip them.
  const knownCallIds = new Set<string>();
  for (const t of turns) {
    for (const id of t.subagentOrder) knownCallIds.add(id);
  }
  const liveTurn = turns.find((t) => t.status === "active");
  if (liveTurn) {
    for (const ev of events) {
      if (ev.kind === "subagent_started") {
        // Skip if this call_id is already a row in any turn — the durable
        // log has caught up (cold-load or late reduce) or the event is a
        // stale residue from a prior turn. Either way the live overlay has
        // nothing to add. Without this guard, prior-turn `subagent_started`
        // events would create a ghost row in the new live turn that
        // disappears on the next reduce.
        if (knownCallIds.has(ev.call_id)) continue;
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
          tools: [],
          children: [],
          asks: [],
          reasoning: [],
        };
        liveTurn.subagentOrder.push(ev.call_id);
        liveTurn.subagentsByCallId.set(ev.call_id, row);
        knownCallIds.add(ev.call_id);
        continue;
      }
      if (ev.kind === "subagent_reasoning") {
        // Replace, not append: the event is cumulative, so this is idempotent
        // and agrees with the durable entry when both are present.
        const row = liveTurn.subagentsByCallId.get(ev.call_id);
        if (row) row.reasoning = ev.blocks ?? [];
        continue;
      }
      if (ev.kind === "subagent_tool_call") {
        const row = liveTurn.subagentsByCallId.get(ev.call_id);
        if (!row) continue;

        // A delegation, not a plain tool call. Rendering it as a `task` chip
        // made a specialist running three children in parallel look exactly
        // like one running none — which is the whole reason the concurrency
        // deepagents already does was invisible.
        if (ev.tool_name === ASK_USER_TOOL) continue;
        if (ev.tool_name === DELEGATION_TOOL) {
          if (
            ev.tool_call_id &&
            row.children.some((c) => c.toolCallId === ev.tool_call_id)
          ) {
            continue;
          }
          const { name, task } = asChild(ev.tool_call_id, ev.args);
          row.children.push({
            toolCallId: ev.tool_call_id,
            name,
            task,
            // Live events are applied AFTER the durable log, so an event that
            // arrives late — or replays on a later reduce — can land on a row
            // that has already finished. A child cannot outlive its parent, so
            // it inherits the parent's terminal state rather than spinning.
            status: row.status === "running" || row.status === "awaiting"
              ? "running"
              : "complete",
          });
          continue;
        }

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
          args: ev.args ?? null,
        });
      }
    }
  }

  // ---------------------------------------------------------------------
  // Ask/answer overlay — applied across EVERY turn, not just the live one.
  //
  // The rest of the live overlay is deliberately scoped to the active turn.
  // Asks cannot be: the answers exist only in these events (the durable
  // transcript carries the ask but not the reply), so scoping them to the
  // active turn meant the real answer showed during the run and silently
  // downgraded to a bare "answered" the instant `final_emitted` closed the
  // turn. `call_id` is unique per dispatch, so a cross-turn lookup is
  // unambiguous.
  // ---------------------------------------------------------------------
  const findRow = (callId: string): SubagentRow | undefined => {
    for (const t of turns) {
      const r = t.subagentsByCallId.get(callId);
      if (r) return r;
    }
    return undefined;
  };
  for (const ev of events) {
    if (ev.kind === "subagent_asked_user") {
      const row = findRow(ev.call_id);
      if (!row) continue;
      // Only a row still in flight is "parked on a question" — a replayed
      // event must not resurrect a finished one.
      if (row.status === "running") row.status = "awaiting";
      if (!row.asks.some((a) => a.requestId === ev.request_id)) {
        row.asks.push({
          requestId: ev.request_id,
          questions: ev.questions ?? [],
          answers: null,
          answered: false,
        });
      }
      continue;
    }
    if (ev.kind === "subagent_user_responded") {
      // Answered — back to work. This is what makes the panel move again the
      // instant you submit, instead of staying frozen for the whole resume
      // round-trip (which includes the subagent's next model call).
      const row = findRow(ev.call_id);
      if (!row) continue;
      if (row.status === "awaiting") row.status = "running";
      // Matched on request_id: a parallel stage interleaves several rows'
      // asks, so arrival order proves nothing about which ask this answers.
      const ask = row.asks.find((a) => a.requestId === ev.request_id);
      if (ask) {
        ask.answered = true;
        ask.answers = ev.answers ?? null;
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
      awaitingCount: subagents.filter((r) => r.status === "awaiting").length,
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

/**
 * Flatten a tool call's arguments into labelled rows.
 *
 * The panel used to render `JSON.stringify(args)` truncated to 80 characters
 * inside a pill — unreadable, and the interesting half was usually the half
 * that got cut. Following the AI Elements `Tool` anatomy instead: collapsed
 * shows the tool name, expanded shows one labelled row per parameter.
 *
 * Scalars render inline; objects and arrays are pretty-printed and marked
 * `block` so the view puts them in a <pre>. Non-object args (a bare string,
 * which some tools do send) become a single "input" row rather than being
 * dropped.
 */
export function toolArgRows(args: unknown): ToolArgRow[] {
  if (args == null || args === "") return [];
  if (typeof args !== "object" || Array.isArray(args)) {
    return [{ key: "input", value: stringifyArg(args), block: false }];
  }
  const out: ToolArgRow[] = [];
  for (const [key, value] of Object.entries(args as Record<string, unknown>)) {
    if (value === undefined) continue;
    const block = value !== null && typeof value === "object";
    out.push({ key, value: stringifyArg(value), block });
  }
  return out;
}

function stringifyArg(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

/**
 * One projected message from `subagent_finished.transcript`.
 *
 * The backend (`subagent_dispatch._project_message`) emits the message kind
 * under **`role`** — `{"role": "ai", "content": ..., "tool_calls": [...]}`.
 * `type` is accepted too so a raw LangChain-shaped message still projects.
 */
interface TranscriptMessage {
  role?: string;
  type?: string;
  tool_calls?: Array<{ id?: string; name?: string; args?: unknown }>;
}

/** deepagents names its delegation tool `task`. */
const DELEGATION_TOOL = "task";

/** Rendered as a Q&A block, not as a tool row — showing both would print the
 *  same questions twice, once as prose and once as a parameters dump. */
const ASK_USER_TOOL = "ask_user";

function asChild(
  toolCallId: string | null,
  args: unknown,
): { name: string; task: string } {
  // `args` may arrive as an object or, when the backend capped an oversized
  // payload, as a truncated JSON string — `_cap_args` degrades that way.
  const o =
    args && typeof args === "object" ? (args as Record<string, unknown>) : {};
  const name =
    typeof o.subagent_type === "string" && o.subagent_type
      ? o.subagent_type
      : "sub-agent";
  const task = typeof o.description === "string" ? o.description : "";
  void toolCallId;
  return { name, task };
}

function extractChildrenFromTranscript(transcript: unknown[]): ChildRow[] {
  const rows: ChildRow[] = [];
  const seen = new Set<string>();
  for (const raw of transcript) {
    if (!raw || typeof raw !== "object") continue;
    const m = raw as TranscriptMessage;
    const kind = m.role ?? m.type;
    if (kind !== "ai" && kind !== "AIMessage") continue;
    for (const c of Array.isArray(m.tool_calls) ? m.tool_calls : []) {
      if (c?.name !== DELEGATION_TOOL) continue;
      const id = typeof c?.id === "string" ? c.id : null;
      const key = id ?? `child:${rows.length}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const { name, task } = asChild(id, c?.args);
      // Read from a completed transcript, so the parent is done and every
      // child with it.
      rows.push({ toolCallId: id, name, task, status: "complete" });
    }
  }
  return rows;
}

function extractToolsFromTranscript(transcript: unknown[]): ToolChip[] {
  const chips: ToolChip[] = [];
  const seen = new Set<string>();
  for (const raw of transcript) {
    if (!raw || typeof raw !== "object") continue;
    const m = raw as TranscriptMessage;
    const kind = m.role ?? m.type;
    if (kind !== "ai" && kind !== "AIMessage") continue;
    const calls = Array.isArray(m.tool_calls) ? m.tool_calls : [];
    for (const c of calls) {
      const id = typeof c?.id === "string" ? c.id : null;
      const name = typeof c?.name === "string" ? c.name : "";
      if (!name) continue;
      // Delegations render as nested rows, not chips — see ChildRow.
      if (name === DELEGATION_TOOL) continue;
      // Asks render as a Q&A block from live events, never as a chip: the
      // capped args here are a truncated JSON string, not readable questions.
      if (name === ASK_USER_TOOL) continue;
      const key = id ?? `${name}:${chips.length}`;
      if (seen.has(key)) continue;
      seen.add(key);
      chips.push({
        toolCallId: id,
        toolName: name,
        args: c?.args ?? null,
      });
    }
  }
  return chips;
}
