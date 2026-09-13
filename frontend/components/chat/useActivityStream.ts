"use client";

import { useMemo, useRef, useState } from "react";
import {
  IN_FLIGHT,
  reduceActivity,
  type ActivityLogEntry,
  type ActivityTimeline,
  type CustomEvent as ActivityCustomEvent,
} from "./activityReducer";
import { coerceAskQuestions, type AskUserAnswer } from "@/lib/control-plane";

/**
 * Bind the supervisor's activity stream into a per-turn timeline map.
 *
 * Inputs:
 *   - `activityLog` — `stream.values.activity_log` from `useStream` (durable).
 *   - `customEvents` — accumulator the hook owns, fed via `useStream`'s
 *     `onCustomEvent` callback by the caller. See `pushCustomEvent`.
 *   - `isLoading` — `stream.isLoading`. When the run completes, the in-flight
 *     buffer is implicitly closed by `final_emitted`; nothing extra to do.
 *
 * Anti-jitter:
 *   - Live custom events are coalesced via a short setTimeout, not per-event
 *     `setState`. The hook exposes a stable `pushCustomEvent(ev)` the caller
 *     wires straight into `onCustomEvent` — the batching is internal.
 *   - The map identity stays stable across re-renders unless events
 *     actually changed: shallow-comparing the previous output map is too
 *     much work, so we use the reducer's input arrays as memo keys.
 */
export interface UseActivityStreamResult {
  /**
   * Map keyed by `final_emitted.message_id` for completed turns, or
   * `IN_FLIGHT` for the currently-running turn. Iterate in insertion order
   * — that's the chronological order of turns in the thread.
   */
  timelines: Map<string, ActivityTimeline>;
  /**
   * Look up the timeline anchored to a specific assistant `AIMessage`.
   * While the supervisor is mid-run, the current turn's timeline lives
   * under `IN_FLIGHT`; once `final_emitted` lands it's re-keyed to the
   * AIMessage's id. The panel binds via this lookup.
   */
  getByMessageId: (id: string | undefined) => ActivityTimeline | undefined;
  /**
   * The currently-running turn's timeline, if any. Use this to render the
   * panel *before* the final AIMessage exists in `stream.messages`.
   */
  inFlight: ActivityTimeline | undefined;
  /**
   * Wire this into `useStream({ onCustomEvent: pushCustomEvent })`.
   * Identity is stable across renders.
   */
  pushCustomEvent: (data: unknown) => void;
}

const FLUSH_INTERVAL_MS = 50; // ~20fps event batching — enough to feel live, cheap enough that React isn't doing per-event reconciliation

export function useActivityStream(
  activityLog: ActivityLogEntry[] | undefined,
  isLoading: boolean,
  threadId?: string,
): UseActivityStreamResult {
  // Custom events accumulate in a ref to avoid a render per event. The
  // batched flush bumps an integer counter — that's the only setState we
  // trigger, and only at FLUSH_INTERVAL_MS cadence while a run is in flight.
  const eventsRef = useRef<ActivityCustomEvent[]>([]);
  const pendingRef = useRef<boolean>(false);
  const [eventsVersion, setEventsVersion] = useState(0);

  // Stable pushCustomEvent (identity preserved across renders).
  const pushCustomEvent = useMemo(() => {
    return (data: unknown) => {
      const ev = coerceCustomEvent(data);
      if (!ev) return;
      eventsRef.current.push(ev);
      if (!pendingRef.current) {
        pendingRef.current = true;
        // Use a short setTimeout rather than rAF: rAF is paused when the
        // tab is hidden, which would stall the panel; setTimeout keeps the
        // batching but doesn't peg under load.
        setTimeout(() => {
          pendingRef.current = false;
          setEventsVersion((v) => v + 1);
        }, FLUSH_INTERVAL_MS);
      }
    };
  }, []);

  // NOTE: we deliberately do NOT clear `eventsRef` on the trailing edge of
  // `isLoading`. Doing so would lose tool-call chips whose `subagent_started`
  // activity_log entry was still in transit at the moment the run completed —
  // the reducer drops tool-call events whose row doesn't yet exist, and relies
  // on later reduces (when the log catches up) to replay the buffered events.
  // Memory cost is bounded for v1 session lengths.
  //
  // Thread switches are a different matter, and that reasoning did not cover
  // them. `Chat` is never remounted when you move between threads (the shell
  // keys every /chat route the same), so without this the buffer accumulated
  // every event of every thread visited this session — a growing array copied
  // and re-reduced on each of the ~20/s flushes. Worse, thread A's events were
  // still live while thread B rendered; only the reducer's `knownCallIds` guard
  // kept them from drawing ghost rows, and that depends on call_ids never
  // colliding rather than on the events being gone.
  const lastThreadRef = useRef<string | undefined>(threadId);
  if (lastThreadRef.current !== threadId) {
    lastThreadRef.current = threadId;
    eventsRef.current = [];
  }

  // Coerce log entries defensively — stream.values.activity_log is typed
  // as unknown[] in practice because the supervisor state schema isn't
  // fully captured by the SDK's typing.
  const safeLog: ActivityLogEntry[] = useMemo(() => {
    if (!Array.isArray(activityLog)) return [];
    return activityLog.filter(isActivityLogEntry);
  }, [activityLog]);

  const timelines = useMemo(
    () => reduceActivity(safeLog, eventsRef.current.slice()),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [safeLog, eventsVersion],
  );

  const inFlight = timelines.get(IN_FLIGHT);

  const getByMessageId = useMemo(() => {
    return (id: string | undefined) => {
      if (!id) return undefined;
      return timelines.get(id);
    };
  }, [timelines]);

  return { timelines, getByMessageId, inFlight, pushCustomEvent };
}

// ---------------------------------------------------------------------------
// Defensive coercion — the SDK delivers `onCustomEvent(data)` as `unknown`.
// ---------------------------------------------------------------------------

function coerceCustomEvent(data: unknown): ActivityCustomEvent | null {
  if (!data || typeof data !== "object") return null;
  const o = data as Record<string, unknown>;
  if (o.kind === "subagent_started") {
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      typeof o.task === "string" &&
      typeof o.stage === "number" &&
      typeof o.ts === "string"
    ) {
      return {
        kind: "subagent_started",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        task: o.task,
        stage: o.stage,
        ts: o.ts,
      };
    }
    return null;
  }
  if (o.kind === "subagent_chunk") {
    // ADR-0001: subagent text deltas are no longer emitted by the backend and
    // intentionally not surfaced if a stale stream replays them.
    return null;
  }
  if (o.kind === "subagent_asked_user") {
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      typeof o.request_id === "string"
    ) {
      return {
        kind: "subagent_asked_user",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        request_id: o.request_id,
        questions: coerceAskQuestions(o.questions),
      };
    }
    return null;
  }
  if (o.kind === "subagent_user_responded") {
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      typeof o.request_id === "string"
    ) {
      return {
        kind: "subagent_user_responded",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        request_id: o.request_id,
        answers: Array.isArray(o.answers) ? coerceAnswers(o.answers) : undefined,
      };
    }
    return null;
  }
  if (o.kind === "subagent_reasoning") {
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      Array.isArray(o.blocks)
    ) {
      return {
        kind: "subagent_reasoning",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        blocks: o.blocks.filter((b): b is string => typeof b === "string"),
      };
    }
    return null;
  }
  if (o.kind === "subagent_tool_call") {
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      typeof o.tool_name === "string"
    ) {
      return {
        kind: "subagent_tool_call",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        tool_call_id:
          typeof o.tool_call_id === "string" ? o.tool_call_id : null,
        tool_name: o.tool_name,
        args: o.args,
      };
    }
    return null;
  }
  return null;
}

function isActivityLogEntry(x: unknown): x is ActivityLogEntry {
  if (!x || typeof x !== "object") return false;
  const o = x as { kind?: unknown; ts?: unknown };
  if (typeof o.kind !== "string" || typeof o.ts !== "string") return false;
  switch (o.kind) {
    case "router_decided":
    case "stage_started":
    case "stage_finished":
    case "subagent_started":
    case "subagent_finished":
    case "subagent_asked_user":
    case "subagent_reasoning":
    case "chitchat_replied":
    case "final_emitted":
      return true;
    default:
      return false;
  }
}

/** `answers` off the wire — option ids the person picked, plus free text. */
function coerceAnswers(raw: unknown[]): AskUserAnswer[] {
  const out: AskUserAnswer[] = [];
  for (const a of raw) {
    if (!a || typeof a !== "object") {
      out.push({ selected: [] });
      continue;
    }
    const o = a as Record<string, unknown>;
    out.push({
      selected: Array.isArray(o.selected) ? o.selected.map(String) : [],
      ...(typeof o.other === "string" ? { other: o.other } : {}),
    });
  }
  return out;
}
