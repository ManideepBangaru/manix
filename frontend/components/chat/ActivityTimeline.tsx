"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Icons } from "@/components/icons";
import { SubagentCard, type SubagentRun, type LiveSubagentState } from "./SubagentCard";

export type { LiveSubagentState };
export type LiveByCallId = Map<string, LiveSubagentState>;

// ─── Activity event shapes (match backend models.py) ────────────────────────

interface PlannedTask {
  agent_name: string;
  task: string;
  call_id: string;
}

export type ActivityEvent =
  | {
      kind: "router_decided";
      ts: string;
      mode: "chitchat" | "delegate";
      rationale: string;
      stages: PlannedTask[][];
    }
  | { kind: "stage_started"; ts: string; stage_index: number }
  | {
      kind: "subagent_started";
      ts: string;
      stage: number;
      call_id: string;
      agent_name: string;
      agent_id: string;
      task: string;
    }
  | {
      kind: "subagent_finished";
      ts: string;
      stage: number;
      call_id: string;
      agent_name: string;
      agent_id: string;
      content: string;
      transcript: Array<{
        role: string;
        content: string;
        name?: string;
        tool_calls?: Array<{ id?: string; name?: string; args?: unknown }>;
        tool_call_id?: string;
      }>;
      transcript_truncated: boolean;
      duration_ms: number;
    }
  | { kind: "stage_finished"; ts: string; stage_index: number }
  | {
      kind: "final_emitted";
      ts: string;
      message_id: string;
      mode: "delegate";
      source_agents: string[];
    }
  | {
      kind: "chitchat_replied";
      ts: string;
      message_id: string;
      mode: "chitchat";
    };

// ─── Turn grouping ──────────────────────────────────────────────────────────

export interface TurnActivity {
  /** Final assistant message id this turn produced, if any. */
  messageId?: string;
  routerDecided?: Extract<ActivityEvent, { kind: "router_decided" }>;
  runs: SubagentRun[]; // ordered by (stage, dispatch order)
  inProgress: boolean;
  mode?: "chitchat" | "delegate";
}

/**
 * Split a flat activity_log into per-turn groups. A turn starts at
 * `router_decided` and ends at the matching `final_emitted` or
 * `chitchat_replied`. The trailing in-progress turn (if any) has no
 * terminating event and is marked inProgress=true.
 */
export function groupActivityByTurn(log: ActivityEvent[] | undefined): TurnActivity[] {
  if (!log || log.length === 0) return [];
  const turns: TurnActivity[] = [];
  let current: TurnActivity | null = null;
  const runByCallId = new Map<string, SubagentRun>();

  function ensure(): TurnActivity {
    if (!current) {
      current = { runs: [], inProgress: true };
      turns.push(current);
    }
    return current;
  }

  for (const ev of log) {
    switch (ev.kind) {
      case "router_decided": {
        current = { routerDecided: ev, runs: [], inProgress: true, mode: ev.mode };
        turns.push(current);
        break;
      }
      case "subagent_started": {
        const t = ensure();
        const run: SubagentRun = {
          callId: ev.call_id,
          agentName: ev.agent_name,
          agentId: ev.agent_id,
          stage: ev.stage,
          task: ev.task,
          startedAt: ev.ts,
          status: "running",
        };
        runByCallId.set(ev.call_id, run);
        t.runs.push(run);
        break;
      }
      case "subagent_finished": {
        const run = runByCallId.get(ev.call_id);
        if (run) {
          run.status = "done";
          run.content = ev.content;
          run.transcript = ev.transcript;
          run.transcriptTruncated = ev.transcript_truncated;
          run.durationMs = ev.duration_ms;
          run.finishedAt = ev.ts;
        }
        break;
      }
      case "final_emitted":
      case "chitchat_replied": {
        const t = ensure();
        t.messageId = ev.message_id;
        t.inProgress = false;
        t.mode = ev.mode;
        current = null;
        break;
      }
      // stage_started / stage_finished — currently unused for rendering
      default:
        break;
    }
  }
  return turns;
}

/** Index turns by their terminating assistant message id. */
export function indexTurnsByMessageId(
  turns: TurnActivity[],
): Map<string, TurnActivity> {
  const m = new Map<string, TurnActivity>();
  for (const t of turns) {
    if (t.messageId) m.set(t.messageId, t);
  }
  return m;
}

/** The trailing in-progress turn, if any. */
export function inProgressTurn(turns: TurnActivity[]): TurnActivity | null {
  if (turns.length === 0) return null;
  const last = turns[turns.length - 1];
  return last.inProgress ? last : null;
}

// ─── Component ──────────────────────────────────────────────────────────────

interface Props {
  turn: TurnActivity;
  /** When true, opens with the router decision visible and any running cards expanded. */
  defaultOpen?: boolean;
  /** Live per-call streaming state keyed by call_id (token deltas + tool calls). */
  liveByCallId?: LiveByCallId;
}

export function ActivityTimeline({ turn, defaultOpen, liveByCallId }: Props) {
  const [open, setOpen] = useState<boolean>(!!defaultOpen);
  const userTouchedRef = useRef(false);
  // Follow defaultOpen until the user manually toggles. Lets the parent open
  // the timeline while the model is "thinking" and collapse it once the
  // final answer starts streaming, without fighting user intent.
  useEffect(() => {
    if (!userTouchedRef.current) setOpen(!!defaultOpen);
  }, [defaultOpen]);
  const router = turn.routerDecided;
  const isEmpty = !router && turn.runs.length === 0;

  const mode = turn.mode ?? router?.mode ?? "chitchat";
  const taskCount = router?.stages.reduce((acc, s) => acc + s.length, 0) ?? turn.runs.length;
  const stageCount = router?.stages.length ?? 0;

  const summary = isEmpty
    ? "Thinking…"
    : mode === "chitchat"
      ? "Answered directly"
      : `Delegated · ${stageCount} stage${stageCount === 1 ? "" : "s"} · ${taskCount} agent${taskCount === 1 ? "" : "s"}`;

  return (
    <div style={S.wrapper}>
      <button onClick={() => { userTouchedRef.current = true; setOpen((v) => !v); }} style={S.header} aria-expanded={open}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <Icons.Sparkle size={12} style={{ color: "var(--accent)" }} />
          <span style={{ fontSize: 12, fontWeight: 500, color: "var(--fg-muted)" }}>
            Activity
          </span>
          <span style={{ color: "var(--fg-subtle)", fontSize: 12 }}>· {summary}</span>
          {turn.inProgress ? (
            <span style={S.runningPill}>
              <span style={S.runningDot} /> running
            </span>
          ) : null}
        </span>
        <span
          style={{
            transform: open ? "rotate(90deg)" : "none",
            transition: "transform .15s",
            color: "var(--fg-subtle)",
          }}
        >
          <Icons.Chevron size={12} />
        </span>
      </button>

      {open ? (
        <div style={S.body} className="fade-in">
          {router && router.rationale ? (
            <div style={S.rationale}>
              <span style={S.rationaleLabel}>router</span>
              <span style={{ color: "var(--fg-muted)" }}>{router.rationale}</span>
            </div>
          ) : null}

          {turn.runs.length > 0 ? (
            <div style={S.stagesList}>
              {groupRunsByStage(turn.runs).map((stageRuns, idx) => (
                <div key={idx} style={S.stageBlock}>
                  {stageRuns.length > 1 ? (
                    <div style={S.stageHeader}>
                      Stage {idx + 1} · {stageRuns.length} agents in parallel
                    </div>
                  ) : null}
                  {stageRuns.map((run) => (
                    <SubagentCard
                      key={run.callId}
                      run={run}
                      defaultOpen={run.status === "running"}
                      live={liveByCallId?.get(run.callId)}
                    />
                  ))}
                </div>
              ))}
            </div>
          ) : null}

          {isEmpty ? (
            <div style={{ fontSize: 12, color: "var(--fg-subtle)", padding: "2px 4px" }}>
              Working out how to handle this…
            </div>
          ) : mode === "chitchat" && turn.runs.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--fg-subtle)", padding: "2px 4px" }}>
              No specialist needed for this turn.
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function groupRunsByStage(runs: SubagentRun[]): SubagentRun[][] {
  const stages = new Map<number, SubagentRun[]>();
  for (const r of runs) {
    const arr = stages.get(r.stage) ?? [];
    arr.push(r);
    stages.set(r.stage, arr);
  }
  return Array.from(stages.keys())
    .sort((a, b) => a - b)
    .map((k) => stages.get(k)!);
}

const S: Record<string, CSSProperties> = {
  wrapper: {
    marginTop: 8,
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    background: "var(--bg-sunken)",
    overflow: "hidden",
  },
  header: {
    width: "100%",
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "8px 12px",
    background: "transparent",
    color: "var(--fg-muted)",
    textAlign: "left",
  },
  body: {
    padding: "4px 12px 12px",
    display: "flex",
    flexDirection: "column",
    gap: 10,
    borderTop: "1px solid var(--border-soft)",
  },
  rationale: {
    display: "flex",
    alignItems: "center",
    gap: 8,
    padding: "8px 0 2px",
    fontSize: 12,
  },
  rationaleLabel: {
    fontSize: 10.5,
    textTransform: "uppercase",
    letterSpacing: 0.6,
    color: "var(--fg-subtle)",
    fontWeight: 600,
  },
  stagesList: { display: "flex", flexDirection: "column", gap: 10 },
  stageBlock: { display: "flex", flexDirection: "column", gap: 6 },
  stageHeader: {
    fontSize: 10.5,
    textTransform: "uppercase",
    letterSpacing: 0.6,
    color: "var(--fg-subtle)",
    fontWeight: 600,
    padding: "2px 0",
  },
  runningPill: {
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    marginLeft: 8,
    padding: "1px 7px",
    background: "color-mix(in oklab, var(--accent) 18%, transparent)",
    color: "var(--accent)",
    borderRadius: 999,
    fontSize: 11,
    fontWeight: 500,
  },
  runningDot: {
    width: 6,
    height: 6,
    borderRadius: "50%",
    background: "var(--accent)",
    animation: "pulse 1.2s ease-in-out infinite",
  },
};
