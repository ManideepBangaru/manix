"use client";

import { memo, useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";
import type {
  ActivityTimeline,
  ChildRow,
  SubagentRow,
  ToolChip,
} from "./activityReducer";

interface Props {
  timeline: ActivityTimeline;
  forceActive?: boolean;
  defaultOpen?: boolean;
}

function ActivityPanelImpl({ timeline, forceActive, defaultOpen }: Props) {
  const isLive = forceActive || timeline.status === "active";
  const [userToggled, setUserToggled] = useState<boolean | null>(null);

  const followsDefault = userToggled === null ? !!defaultOpen : userToggled;
  const expanded = isLive || followsDefault;

  const elapsedMs = useElapsed(timeline.startedAt, isLive ? null : timeline.finishedAt);
  const elapsedLabel = formatElapsed(elapsedMs);

  const headerLabel = isLive ? "Thinking…" : `Thought for ${elapsedLabel}`;

  const meta = useMemo(() => {
    const parts: string[] = [];
    if (timeline.agentCount > 0) parts.push(`${timeline.agentCount} agent${timeline.agentCount === 1 ? "" : "s"}`);
    if (timeline.toolCount > 0) parts.push(`${timeline.toolCount} tool${timeline.toolCount === 1 ? "" : "s"}`);
    if (isLive) parts.push(`${(elapsedMs / 1000).toFixed(1)}s`);
    return parts.join(" · ");
  }, [timeline.agentCount, timeline.toolCount, isLive, elapsedMs]);

  const shouldFadeIn = isLive;

  return (
    <div
      className={`rf-activity${shouldFadeIn ? " fade-in" : ""}`}
      data-status={isLive ? "active" : "collapsed"}
      aria-label="Assistant activity"
    >
      <button
        type="button"
        className="rf-activity-head"
        onClick={() => !isLive && setUserToggled(!expanded)}
        disabled={isLive}
        aria-expanded={expanded}
        aria-controls={`activity-body-${timeline.turnId}`}
        style={{ cursor: isLive ? "default" : "pointer" }}
      >
        <span className="rf-activity-glyph" data-status={isLive ? "running" : "done"}>
          {isLive ? <span className="dot" /> : <Icons.Check size={11} />}
        </span>
        <span style={{ color: "var(--fg)" }}>{headerLabel}</span>
        {meta ? <span className="rf-activity-meta">{meta}</span> : null}
        <span style={{ flex: 1 }} />
        {!isLive ? (
          <span
            style={{
              color: "var(--fg-subtle)",
              transition: "transform 180ms ease",
              transform: expanded ? "rotate(90deg)" : "rotate(0deg)",
              display: "inline-flex",
            }}
            aria-hidden
          >
            <Icons.Chevron size={13} />
          </span>
        ) : null}
      </button>

      <div
        id={`activity-body-${timeline.turnId}`}
        style={{
          display: "grid",
          gridTemplateRows: expanded ? "1fr" : "0fr",
          transition: "grid-template-rows 220ms ease",
        }}
      >
        <div style={{ minHeight: 0, overflow: "hidden" }}>
          <div className="rf-activity-body">
            {timeline.rationale ? (
              <div className="rf-rationale">
                <Icons.Sparkle size={12} />
                <span>{timeline.rationale}</span>
              </div>
            ) : null}
            {timeline.subagents.map((row) => (
              <SubagentRowView key={`sa-${row.callId}`} row={row} live={isLive} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function SubagentRowView({ row, live }: { row: SubagentRow; live: boolean }) {
  const elapsedMs = useElapsed(
    row.startedAt,
    (row.status === "running" || row.status === "awaiting") && live
      ? null
      : row.finishedAt,
  );
  const elapsedLabel = formatElapsed(elapsedMs);

  return (
    <div className="rf-subagent" data-status={row.status}>
      <div className="rf-sa-head">
        <span className="rf-sa-dot" data-status={row.status}>
          {row.status === "complete" ? <Icons.Check size={10} /> : null}
          {row.status === "running" ? <span className="inner" /> : null}
          {row.status === "awaiting" ? <Icons.Sparkle size={10} /> : null}
          {row.status === "error" ? <span style={{ fontSize: 10 }}>✕</span> : null}
        </span>
        <span className="rf-sa-name">{row.agentName}</span>
        {row.status === "awaiting" ? (
          <span className="rf-sa-awaiting">waiting on you</span>
        ) : (
          <span className="rf-sa-stage">stage {row.stage + 1}</span>
        )}
        <span style={{ flex: 1 }} />
        <span className="rf-sa-elapsed">{elapsedLabel}</span>
      </div>
      {row.task ? (
        <div className="rf-sa-task">
          <span className="arrow">›</span>
          <span style={{
            overflow: "hidden",
            display: "-webkit-box",
            WebkitBoxOrient: "vertical",
            WebkitLineClamp: 2,
          }}>{row.task}</span>
        </div>
      ) : null}
      {row.children.length > 0 ? (
        <div className="rf-childstrip">
          {row.children.map((c, i) => (
            <ChildRowView
              key={`ch-${c.toolCallId ?? `${c.name}-${i}`}`}
              child={c}
            />
          ))}
        </div>
      ) : null}
      {row.tools.length > 0 ? (
        <div className="rf-toolstrip">
          {row.tools.map((t, i) => (
            <ToolChipView key={`tc-${t.toolCallId ?? `${t.toolName}-${i}`}`} chip={t} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * One sub-sub-agent, nested under the specialist that delegated to it.
 *
 * deepagents runs several of these genuinely concurrently — its own prompt
 * tells the model to "launch multiple agents concurrently whenever possible",
 * `create_agent` turns each tool call into its own `Send`, and the Pregel runner
 * schedules them as real asyncio tasks. None of that was visible: they rendered
 * as identical `task` chips, so three children in parallel looked like three
 * unremarkable tool calls.
 */
function ChildRowView({ child }: { child: ChildRow }) {
  return (
    <div className="rf-child" data-status={child.status}>
      <span className="rf-child-dot" data-status={child.status}>
        {child.status === "complete" ? <Icons.Check size={9} /> : <span className="inner" />}
      </span>
      <span className="rf-child-name">{child.name}</span>
      {child.task ? <span className="rf-child-task">{child.task}</span> : null}
    </div>
  );
}

function ToolChipView({ chip }: { chip: ToolChip }) {
  return (
    <span className="rf-tool-chip" data-status="done" title={chip.argsPreview || chip.toolName}>
      <Icons.Tool size={10} />
      <span className="tn">{chip.toolName}</span>
      {chip.argsPreview ? <span className="ta">{chip.argsPreview}</span> : null}
    </span>
  );
}

function useElapsed(startedAt: number, finishedAt: number | null): number {
  const [now, setNow] = useState<number>(() => Date.now());
  useEffect(() => {
    if (finishedAt !== null) return;
    const id = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(id);
  }, [finishedAt]);
  const end = finishedAt ?? now;
  return Math.max(0, end - startedAt);
}

function formatElapsed(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  const s = ms / 1000;
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const rs = Math.round(s - m * 60);
  return `${m}m ${rs}s`;
}

/** Memoised — see MessageBubble. The panel drives a 100ms interval while live,
 *  so without this every tick re-rendered every other panel in the thread. */
export const ActivityPanel = memo(ActivityPanelImpl);
