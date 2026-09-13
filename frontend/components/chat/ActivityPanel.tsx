"use client";

import { memo, useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";
import {
  askAnswerLabel,
  type AskUserAnswer,
  type AskUserQuestion,
} from "@/lib/control-plane";
import {
  toolArgRows,
  type AskRow,
  type ActivityTimeline,
  type ChildRow,
  type SubagentRow,
  type ToolChip,
} from "./activityReducer";

interface Props {
  timeline: ActivityTimeline;
  /** The user message this turn answered. Used only to suppress a brief that
   *  is a verbatim echo of it. */
  requestText?: string;
  forceActive?: boolean;
  defaultOpen?: boolean;
}

function ActivityPanelImpl({ timeline, forceActive, defaultOpen, requestText }: Props) {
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
              <SubagentRowView
                key={`sa-${row.callId}`}
                row={row}
                live={isLive}
                requestText={requestText}
              />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function SubagentRowView({
  row,
  live,
  requestText,
}: {
  row: SubagentRow;
  live: boolean;
  requestText?: string;
}) {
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
      {row.task && !isEchoOfRequest(row.task, requestText) ? (
        // The BRIEF — the task the router handed this specialist. Labelled,
        // because unlabelled prose in a card headed "Thought for 8s" reads as
        // the model's reasoning, which it is not. (That is ADR-0015, and it is
        // not built.) On a simple single-specialist request the router often
        // passes the request through nearly verbatim; `isEchoOfRequest` drops
        // it in that case rather than quoting the user back at themselves.
        //
        // Clamped to two lines closed, full text open — one <summary> either
        // way, so the text exists once.
        <details className="rf-sa-thought">
          <summary>
            <span className="arrow" aria-hidden>›</span>
            <span className="body">
              <span className="label">Brief</span>
              {row.task}
            </span>
          </summary>
        </details>
      ) : null}
      {row.reasoning.length > 0 ? <ReasoningView blocks={row.reasoning} /> : null}
      {row.asks.map((ask) => (
        <AskRowView key={`ask-${ask.requestId}`} ask={ask} />
      ))}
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
            <ToolRowView key={`tc-${t.toolCallId ?? `${t.toolName}-${i}`}`} chip={t} />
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

/**
 * Is this brief just the user's own request handed straight back?
 *
 * The router writes the task for each specialist, and for a single-agent turn
 * with nothing to clarify it frequently passes the message through unchanged.
 * Rendering that under "Thought for 8.4s" shows the user their own sentence and
 * calls it thinking. Compared on letters and digits only, so punctuation,
 * casing and whitespace differences do not keep an echo on screen.
 *
 * Deliberately equality, not containment: a brief that *includes* the request
 * plus routing detail is genuinely more than the request, and stays.
 */
export function isEchoOfRequest(task: string, requestText?: string): boolean {
  if (!requestText) return false;
  const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "");
  const t = norm(task);
  return t.length > 0 && t === norm(requestText);
}

/**
 * The model's own reasoning, collapsed.
 *
 * The one sanctioned exception to ADR-0001's rule that the panel narrates the
 * *how* and never the *what*: reasoning is a different content-block type from
 * the answer, is never in the `emit_final` bubble, and so duplicates nothing.
 * Collapsed by default all the same — it is long, and it is not the answer.
 *
 * Whole thoughts rather than a live ticker: nothing streams out of a subagent
 * token by token (`nostream`), so these arrive already finished.
 */
function ReasoningView({ blocks }: { blocks: string[] }) {
  const words = useMemo(
    () => blocks.reduce((n, b) => n + b.split(/\s+/).filter(Boolean).length, 0),
    [blocks],
  );
  return (
    <details className="rf-reasoning">
      <summary>
        <span className="arrow" aria-hidden>›</span>
        <Icons.Sparkle size={10} />
        <span className="label">Reasoning</span>
        <span className="count">{words} words</span>
      </summary>
      <div className="rf-reasoning-body">
        {blocks.map((b, i) => (
          <p key={i}>{b}</p>
        ))}
      </div>
    </details>
  );
}

/**
 * One ask_user batch: what the specialist asked, and what you answered.
 *
 * This is the half of the turn the panel used to hide entirely — an ask showed
 * as a "waiting on you" badge and an opaque `ask_user` chip, so once the card
 * was gone there was no record of the exchange that shaped the answer.
 *
 * Answers are the option labels *you* picked, not agent output, so surfacing
 * them here is not the panel narrating the *what* (ADR-0001).
 */
function AskRowView({ ask }: { ask: AskRow }) {
  return (
    <div className="rf-ask" data-answered={ask.answered ? "yes" : "no"}>
      <div className="rf-ask-head">
        <Icons.Sparkle size={10} />
        <span>{ask.answered ? "Asked you" : "Asking you"}</span>
      </div>
      {ask.questions.map((q, i) => (
        <div className="rf-ask-q" key={`${ask.requestId}-${i}`}>
          <span className="q">{q.question}</span>
          <span className="a" data-pending={ask.answered ? undefined : "yes"}>
            {answerText(q, ask.answers?.[i], ask.answered)}
          </span>
        </div>
      ))}
    </div>
  );
}

/**
 * What to print on the answer side of one question.
 *
 * Three states, and the third is the one that matters: after a reload the
 * answers are genuinely not available (the transcript carries the ask but not
 * the reply), so it says "answered" rather than rendering an empty value that
 * would read as a bug.
 */
export function answerText(
  q: AskUserQuestion,
  answer: AskUserAnswer | undefined,
  answered: boolean,
): string {
  if (!answered) return "waiting…";
  if (!answer) return "answered";
  return askAnswerLabel(q, answer.selected ?? [], answer.other);
}

/**
 * One tool call, expandable.
 *
 * Modelled on the AI Elements `Tool` / `ToolHeader` / `ToolInput` anatomy:
 * the collapsed row is the tool *name* — never its arguments — and the
 * parameters appear as labelled rows on expand. Native <details> so the
 * disclosure is keyboard-accessible and needs no state.
 *
 * Inputs only. Tool *outputs* are answer text by another name and stay out of
 * the panel — ADR-0001.
 */
function ToolRowView({ chip }: { chip: ToolChip }) {
  const rows = useMemo(() => toolArgRows(chip.args), [chip.args]);

  return (
    <details className="rf-tool">
      <summary>
        <Icons.Tool size={10} />
        <span className="tn">{chip.toolName}</span>
        <span style={{ flex: 1 }} />
        {rows.length > 0 ? (
          <span className="tc">
            {rows.length} param{rows.length === 1 ? "" : "s"}
          </span>
        ) : null}
        <span className="tw" aria-hidden>
          <Icons.Chevron size={12} />
        </span>
      </summary>
      {rows.length > 0 ? (
        <dl className="rf-tool-args">
          {rows.map((r) => (
            <div key={r.key}>
              <dt>{r.key}</dt>
              <dd>{r.block ? <pre>{r.value}</pre> : r.value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="rf-tool-empty">No parameters</p>
      )}
    </details>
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
