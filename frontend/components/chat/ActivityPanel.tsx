"use client";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Icons } from "@/components/icons";
import type { ActivityTimeline, SubagentRow, ToolChip } from "./activityReducer";

interface Props {
  timeline: ActivityTimeline;
  /** Forces the panel into the "active" state regardless of the timeline. */
  forceActive?: boolean;
  /**
   * When true, the panel mounts expanded (body open) without entering the
   * "active" running visuals. Used to keep the *latest* completed turn open
   * for narrative continuity — see CONTEXT.md "Sticky-expanded for the latest
   * turn". User can still collapse via the chevron; once they do, their
   * choice is respected. When defaultOpen flips false (a new turn started),
   * the panel auto-collapses unless the user explicitly opened it.
   */
  defaultOpen?: boolean;
}

/**
 * Per-turn activity panel. Renders one of two shapes:
 *
 *   - **Active**: expanded body with rationale, subagent rows, live preview.
 *     Status header shows a pulsing dot + "Thinking…".
 *
 *   - **Collapsed**: a single header row used as a pill. Click to re-expand
 *     into the active layout (post-completion review).
 *
 * The collapse animation uses `grid-template-rows: 1fr → 0fr` (modern,
 * height-agnostic, no measured FLIP) and the panel root has
 * `contain: layout style` so its internal reflows don't propagate up the
 * transcript. Every list child carries a stable `(call_id, kind)` key.
 */
export function ActivityPanel({ timeline, forceActive, defaultOpen }: Props) {
  // Local UI state: while the run is live OR forceActive, panel is open and
  // user can't override (avoids mid-stream collapse jitter). Post-completion,
  // the expansion follows `defaultOpen` unless the user has explicitly
  // toggled — once they click the chevron, their choice wins.
  const isLive = forceActive || timeline.status === "active";
  // null = "user hasn't toggled yet; follow defaultOpen". Boolean = "user
  // toggled; respect their choice". This way, defaultOpen flipping false
  // (new turn arrives → this panel is no longer latest) collapses the panel
  // for users who never interacted, while preserving an explicit open/close.
  const [userToggled, setUserToggled] = useState<boolean | null>(null);

  // Collapse-on-mount priming. When the panel mounts already in `collapsed`
  // state and the timeline finished within the last ~1.2s, we briefly hold
  // it open on first paint then flip closed — so the CSS grid-rows
  // transition has a previous state to animate FROM. Without this, mounting
  // straight into `0fr` produces no animation (the in-flight instance was a
  // different React node that just unmounted). Once the animation completes,
  // `primed` stops mattering.
  const [primed, setPrimed] = useState<boolean>(() => {
    if (isLive) return false;
    const age = Date.now() - (timeline.finishedAt ?? 0);
    return age >= 0 && age < 1200;
  });
  useEffect(() => {
    if (!primed) return;
    // Flip on the next paint frame so the browser observes the 1fr → 0fr
    // transition. requestAnimationFrame fires before the next paint, so we
    // need a double-rAF to guarantee a paint of the expanded state first.
    let raf2 = 0;
    const raf1 = window.requestAnimationFrame(() => {
      raf2 = window.requestAnimationFrame(() => setPrimed(false));
    });
    return () => {
      window.cancelAnimationFrame(raf1);
      if (raf2) window.cancelAnimationFrame(raf2);
    };
  }, [primed]);

  const followsDefault = userToggled === null ? !!defaultOpen : userToggled;
  const expanded = isLive || primed || followsDefault;

  // Live elapsed timer — ticks only while live, paused once collapsed.
  const elapsedMs = useElapsed(timeline.startedAt, isLive ? null : timeline.finishedAt);
  const elapsedLabel = formatElapsed(elapsedMs);

  // Header label adapts to phase.
  const headerLabel = isLive
    ? timeline.mode === "chitchat"
      ? "Responding…"
      : "Thinking…"
    : timeline.mode === "chitchat"
      ? `Responded in ${elapsedLabel}`
      : `Thought for ${elapsedLabel}`;

  const meta = useMemo(() => {
    const parts: string[] = [];
    if (timeline.agentCount > 0) {
      parts.push(`${timeline.agentCount} agent${timeline.agentCount === 1 ? "" : "s"}`);
    }
    if (timeline.toolCount > 0) {
      parts.push(`${timeline.toolCount} tool${timeline.toolCount === 1 ? "" : "s"}`);
    }
    return parts.join(" · ");
  }, [timeline.agentCount, timeline.toolCount]);

  return (
    <div
      className="fade-in"
      style={S.root}
      data-status={isLive ? "active" : "collapsed"}
      aria-label="Assistant activity"
    >
      <button
        type="button"
        onClick={() => !isLive && setUserToggled(!expanded)}
        disabled={isLive}
        aria-expanded={expanded}
        aria-controls={`activity-body-${timeline.turnId}`}
        style={{
          ...S.header,
          cursor: isLive ? "default" : "pointer",
        }}
      >
        <StatusGlyph live={isLive} />
        <span style={S.label}>{headerLabel}</span>
        {meta ? <span style={S.meta}>{meta}</span> : null}
        <span style={{ flex: 1 }} />
        {!isLive ? (
          <span
            style={{
              ...S.chevron,
              transform: expanded ? "rotate(90deg)" : "rotate(0deg)",
            }}
            aria-hidden
          >
            <Icons.Chevron size={13} />
          </span>
        ) : null}
      </button>

      {/* Collapse mechanism: grid 1fr → 0fr, child has min-height:0 + overflow:hidden */}
      <div
        id={`activity-body-${timeline.turnId}`}
        style={{
          ...S.bodyWrap,
          gridTemplateRows: expanded ? "1fr" : "0fr",
        }}
      >
        <div style={S.bodyClip}>
          <div style={S.body}>
            {timeline.rationale ? (
              <div style={S.rationale}>
                <Icons.Sparkle size={12} />
                <span>{timeline.rationale}</span>
              </div>
            ) : null}
            {timeline.subagents.length === 0 && timeline.mode === "chitchat" ? (
              <div style={S.chitchatNote}>Answering directly without delegating.</div>
            ) : null}
            {timeline.subagents.map((row) => (
              <SubagentRowView
                key={`sa-${row.callId}`}
                row={row}
                live={isLive}
              />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Subagent row
// ---------------------------------------------------------------------------

function SubagentRowView({ row, live }: { row: SubagentRow; live: boolean }) {
  const elapsedMs = useElapsed(
    row.startedAt,
    row.status === "running" && live ? null : row.finishedAt,
  );
  const elapsedLabel = formatElapsed(elapsedMs);
  const isRunning = row.status === "running" && live;

  return (
    <div style={S.subagent} data-status={row.status}>
      <div style={S.subagentHead}>
        <StatusDot status={row.status} live={live} />
        <span style={S.agentName}>{row.agentName}</span>
        <span style={S.stagePill}>stage {row.stage + 1}</span>
        <span style={{ flex: 1 }} />
        <span style={S.elapsed}>{isRunning ? `${elapsedLabel} ·` : elapsedLabel}</span>
      </div>
      {row.task ? (
        <div style={S.taskLine}>
          <span style={S.taskArrow}>›</span>
          <span style={S.taskText}>{row.task}</span>
        </div>
      ) : null}
      {row.tools.length > 0 ? (
        <div style={S.toolStrip}>
          {row.tools.map((t, i) => (
            <ToolChipView key={`tc-${t.toolCallId ?? `${t.toolName}-${i}`}`} chip={t} />
          ))}
        </div>
      ) : null}
      {row.livePreview ? (
        <PreviewBox text={row.livePreview} isRunning={isRunning} />
      ) : null}
    </div>
  );
}

/**
 * Fixed-height, internally-scrolling text viewer for the subagent's
 * accumulated thinking. While the subagent is actively running we keep the
 * scroll pinned to the bottom so new tokens stay visible — unless the user
 * has manually scrolled up, in which case we respect their position.
 */
function PreviewBox({ text, isRunning }: { text: string; isRunning: boolean }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const stickyRef = useRef<boolean>(true);

  // Track whether the user has scrolled away from the bottom. If they have,
  // stop auto-scrolling so we don't fight them.
  function handleScroll() {
    const el = ref.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.clientHeight - el.scrollTop;
    stickyRef.current = distanceFromBottom < 24;
  }

  // After each content update, if we're sticky, scroll to bottom.
  useEffect(() => {
    if (!isRunning) return;
    if (!stickyRef.current) return;
    const el = ref.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [text, isRunning]);

  return (
    <div
      ref={ref}
      onScroll={handleScroll}
      style={S.preview}
      aria-label="Model thoughts"
      role="log"
      aria-live="polite"
    >
      <pre style={S.previewPre}>
        {text}
        {isRunning ? <span style={S.caret}>▍</span> : null}
      </pre>
    </div>
  );
}

function ToolChipView({ chip }: { chip: ToolChip }) {
  return (
    <span style={S.toolChip} title={chip.argsPreview || chip.toolName}>
      <Icons.Tool size={11} />
      <span style={S.toolName}>{chip.toolName}</span>
      {chip.argsPreview ? <span style={S.toolArgs}>{chip.argsPreview}</span> : null}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Status glyphs
// ---------------------------------------------------------------------------

function StatusGlyph({ live }: { live: boolean }) {
  if (live) {
    return (
      <span style={S.liveDot} aria-hidden>
        <span style={S.liveDotInner} />
      </span>
    );
  }
  return (
    <span style={S.doneDot} aria-hidden>
      <Icons.Check size={11} />
    </span>
  );
}

function StatusDot({ status, live }: { status: SubagentRow["status"]; live: boolean }) {
  if (status === "complete") {
    return (
      <span style={{ ...S.dot, background: "color-mix(in oklab, var(--ok) 18%, transparent)", color: "var(--ok)" }} aria-hidden>
        <Icons.Check size={10} />
      </span>
    );
  }
  if (status === "error") {
    return (
      <span style={{ ...S.dot, background: "color-mix(in oklab, var(--err) 18%, transparent)", color: "var(--err)" }} aria-hidden>
        ✕
      </span>
    );
  }
  // running
  return (
    <span style={{ ...S.dot, background: "var(--accent-soft)", color: "var(--accent)" }} aria-hidden>
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: 999,
          background: "var(--accent)",
          animation: live ? "pulse 1.2s ease-in-out infinite" : undefined,
        }}
      />
    </span>
  );
}

// ---------------------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------------------

/** Tick every 100ms while running; freeze on completion. Returns elapsed ms. */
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

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const S: Record<string, CSSProperties> = {
  root: {
    margin: "8px 0 12px",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius-lg)",
    background:
      "linear-gradient(180deg, color-mix(in oklab, var(--accent) 4%, var(--bg-elev)) 0%, var(--bg-elev) 60%)",
    overflow: "hidden",
    contain: "layout style",
    minHeight: 44,
  },
  header: {
    display: "flex",
    alignItems: "center",
    gap: 10,
    padding: "10px 14px",
    width: "100%",
    background: "transparent",
    border: "none",
    textAlign: "left",
    color: "var(--fg)",
    fontFamily: "inherit",
    fontSize: 13,
    fontWeight: 500,
    letterSpacing: -0.1,
  },
  label: {
    color: "var(--fg)",
  },
  meta: {
    color: "var(--fg-subtle)",
    fontSize: 12,
    fontWeight: 400,
    padding: "2px 8px",
    borderRadius: 999,
    background: "color-mix(in oklab, var(--border-soft) 60%, transparent)",
  },
  chevron: {
    color: "var(--fg-subtle)",
    transition: "transform 180ms ease",
    display: "inline-flex",
  },
  bodyWrap: {
    display: "grid",
    transition: "grid-template-rows 220ms ease",
  },
  bodyClip: {
    minHeight: 0,
    overflow: "hidden",
  },
  body: {
    display: "flex",
    flexDirection: "column",
    gap: 10,
    padding: "0 14px 14px",
    borderTop: "1px solid var(--border-soft)",
    paddingTop: 12,
  },
  rationale: {
    display: "flex",
    alignItems: "flex-start",
    gap: 8,
    color: "var(--fg-muted)",
    fontSize: 12.5,
    lineHeight: 1.45,
    fontStyle: "italic",
  },
  chitchatNote: {
    color: "var(--fg-subtle)",
    fontSize: 12.5,
  },
  subagent: {
    display: "flex",
    flexDirection: "column",
    gap: 6,
    padding: "10px 12px",
    background: "var(--bg)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
  },
  subagentHead: {
    display: "flex",
    alignItems: "center",
    gap: 8,
    minHeight: 22,
  },
  agentName: {
    fontWeight: 600,
    fontSize: 13,
    color: "var(--fg)",
    letterSpacing: -0.1,
  },
  stagePill: {
    fontSize: 10.5,
    fontWeight: 500,
    color: "var(--fg-subtle)",
    padding: "1px 7px",
    borderRadius: 999,
    background: "color-mix(in oklab, var(--border-soft) 70%, transparent)",
    textTransform: "uppercase",
    letterSpacing: 0.4,
  },
  elapsed: {
    fontSize: 11.5,
    color: "var(--fg-subtle)",
    fontFamily: "var(--font-mono)",
    fontVariantNumeric: "tabular-nums",
  },
  taskLine: {
    display: "flex",
    alignItems: "flex-start",
    gap: 6,
    color: "var(--fg-muted)",
    fontSize: 12.5,
    lineHeight: 1.4,
  },
  taskArrow: {
    color: "var(--fg-subtle)",
    fontFamily: "var(--font-mono)",
  },
  taskText: {
    flex: 1,
    overflow: "hidden",
    display: "-webkit-box",
    WebkitBoxOrient: "vertical",
    WebkitLineClamp: 2,
  },
  toolStrip: {
    display: "flex",
    flexWrap: "wrap",
    gap: 6,
    paddingTop: 2,
  },
  toolChip: {
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    padding: "2px 8px 2px 6px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: 999,
    fontSize: 11,
    color: "var(--fg-muted)",
    maxWidth: 280,
    minWidth: 0,
  },
  toolName: {
    fontWeight: 500,
    color: "var(--fg)",
  },
  toolArgs: {
    fontFamily: "var(--font-mono)",
    color: "var(--fg-subtle)",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis",
    minWidth: 0,
  },
  preview: {
    marginTop: 2,
    padding: "8px 10px",
    background: "var(--bg-sunken)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    maxHeight: 200,
    minHeight: 0,
    overflowY: "auto",
    overflowX: "hidden",
    position: "relative",
    scrollbarWidth: "thin",
    scrollbarColor: "var(--border) transparent",
    transition: "max-height 180ms ease",
  },
  previewPre: {
    margin: 0,
    fontFamily: "var(--font-mono)",
    fontSize: 11.5,
    lineHeight: 1.5,
    color: "var(--fg-muted)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
  },
  caret: {
    display: "inline-block",
    marginLeft: 2,
    color: "var(--accent)",
    animation: "pulse 1.1s ease-in-out infinite",
  },
  dot: {
    width: 18,
    height: 18,
    borderRadius: 999,
    display: "inline-grid",
    placeItems: "center",
    flexShrink: 0,
    fontSize: 10,
  },
  liveDot: {
    width: 18,
    height: 18,
    borderRadius: 999,
    display: "inline-grid",
    placeItems: "center",
    flexShrink: 0,
    background: "var(--accent-soft)",
    border: "1px solid color-mix(in oklab, var(--accent) 40%, transparent)",
  },
  liveDotInner: {
    width: 7,
    height: 7,
    borderRadius: 999,
    background: "var(--accent)",
    animation: "pulse 1.2s ease-in-out infinite",
    boxShadow: "0 0 0 0 color-mix(in oklab, var(--accent) 40%, transparent)",
  },
  doneDot: {
    width: 18,
    height: 18,
    borderRadius: 999,
    display: "inline-grid",
    placeItems: "center",
    flexShrink: 0,
    background: "color-mix(in oklab, var(--ok) 18%, transparent)",
    color: "var(--ok)",
  },
};
