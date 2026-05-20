"use client";

import { useMemo, useRef, useState } from "react";
import {
  IN_FLIGHT,
  reduceActivity,
  type ActivityLogEntry,
  type ActivityTimeline,
  type CustomEvent as ActivityCustomEvent,
} from "./activityReducer";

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
 *   - Live `subagent_chunk` deltas are coalesced via rAF, not per-event
 *     `setState`. The hook exposes a stable `pushCustomEvent(ev)` the caller
 *     wires straight into `onCustomEvent` — the rAF batching is internal.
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

const FLUSH_INTERVAL_MS = 50; // ~20fps for chunk batching — enough to feel live, cheap enough that React isn't doing per-token reconciliation

export function useActivityStream(
  activityLog: ActivityLogEntry[] | undefined,
  isLoading: boolean,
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
  // `isLoading`. Doing so loses chunks that arrived for a `call_id` whose
  // `subagent_started` activity_log entry was still in transit at the moment
  // the run completed — the reducer drops chunks whose row doesn't yet exist,
  // and relies on later reduces (when the log catches up) to replay the
  // buffered events. Premature clearing leaves `livePreview` empty whenever
  // `subagent_finished.content` is also missing or delayed, which produces
  // the "panel expands but no thoughts stream" failure mode.
  //
  // Memory cost: bounded by realistic session length (each chunk is a few
  // dozen bytes; even a chatty multi-turn session is a few MB). Acceptable
  // for v1. If long-lived sessions become an issue, prune events whose
  // `call_id` appears in a completed `subagent_finished` entry with a
  // non-empty `content` — but only then, not on `isLoading` flip.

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
    if (
      typeof o.call_id === "string" &&
      typeof o.agent_name === "string" &&
      typeof o.agent_id === "string" &&
      typeof o.delta === "string"
    ) {
      return {
        kind: "subagent_chunk",
        call_id: o.call_id,
        agent_name: o.agent_name,
        agent_id: o.agent_id,
        delta: o.delta,
        node: typeof o.node === "string" ? o.node : null,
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
    case "chitchat_replied":
    case "final_emitted":
      return true;
    default:
      return false;
  }
}
