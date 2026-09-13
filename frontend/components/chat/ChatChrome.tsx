"use client";

/**
 * The presentational pieces of the chat surface — empty state, queue banner,
 * typing indicator, loading skeleton, and the notice for an ask payload this
 * bundle is too new to render.
 *
 * Split out of `Chat.tsx`, which was 900 lines of container logic with six
 * components and a set of type guards buried at the bottom. Nothing here holds
 * state or touches the stream; everything takes props.
 */

import { Icons } from "@/components/icons";
import type { AskUserPayloadV1 } from "@/lib/control-plane";
import type { BoundAgent } from "./Chat";

/** Cycled so a list of agents still reads as four distinct cards, not a column
 *  of the same glyph. Purely decorative — an agent has no icon of its own. */
const SUGGEST_ICONS = [Icons.Tool, Icons.Stack, Icons.Sparkle, Icons.Paper];

export function EmptyHero({
  agent,
  agents,
  agentsLoaded,
  onPick,
}: {
  agent: BoundAgent | null;
  /** The owner's actual enabled agents, from `/agents`. */
  agents: { id: string; name: string; description?: string }[];
  /** False until `/agents` has answered — an empty list before that means
   *  "not fetched yet", not "you have none". */
  agentsLoaded: boolean;
  /** Bind the composer to an agent. Omitted when the thread is already bound. */
  onPick?: (next: { id: string; name: string }) => void;
}) {
  // When the thread is already bound, the only relevant agent is that one.
  const shown = agent ? agents.filter((a) => a.id === agent.id) : agents;
  const pickable = !agent && !!onPick;

  return (
    <div className="rf-empty">
      <div className="rf-empty-hero">
        <div className="rf-empty-icon">
          <Icons.Sparkle size={26} />
        </div>
        <h1>{agent ? `What should ${agent.name} work on?` : "What should we work on?"}</h1>
        <p className="sub">
          {agent
            ? `Talking to ${agent.name} directly — no routing, no supervisor in between. You stay in the loop and approve anything risky.`
            : "The supervisor will pick a subagent and brief them. You stay in the loop and approve anything risky."}
        </p>
      </div>
      {shown.length > 0 ? (
        <div className="rf-suggest-grid">
          {shown.map((a, i) => {
            const Icon = SUGGEST_ICONS[i % SUGGEST_ICONS.length];
            const body = (
              <>
                <span className="rf-suggest-icon"><Icon size={14} /></span>
                <span>
                  <span className="title">{a.name}</span>
                  <div className="sub">
                    {a.description?.trim() || "No description yet."}
                  </div>
                </span>
              </>
            );
            // The card has always had `cursor: pointer` and a hover lift while
            // being an inert <div> — the same promise-nothing affordance
            // ADR-0014 found on the route chip. Clicking now does the obvious
            // thing: bind the thread to that agent.
            return pickable ? (
              <button
                key={a.id}
                type="button"
                className="rf-suggest"
                onClick={() => onPick?.({ id: a.id, name: a.name })}
                title={`Talk to ${a.name} directly`}
              >
                {body}
              </button>
            ) : (
              <div key={a.id} className="rf-suggest" style={{ cursor: "default" }}>
                {body}
              </div>
            );
          })}
        </div>
      ) : agentsLoaded ? (
        // First boot, or every agent disabled. The old copy advertised four
        // agents that did not exist — an Engineer, an Analyst, a Researcher and
        // a Writer — which is a worse first run than saying there are none.
        <div className="rf-suggest-grid" style={{ gridTemplateColumns: "1fr" }}>
          <a href="/agents" className="rf-suggest">
            <span className="rf-suggest-icon"><Icons.Plus size={14} /></span>
            <span>
              <span className="title">No agents yet</span>
              <div className="sub">
                Create one to get started — the supervisor has nobody to route to
                until then.
              </div>
            </span>
          </a>
        </div>
      ) : null}
      <div className="rf-empty-foot">
        <span>
          {agent
            ? `Direct to ${agent.name}`
            : shown.length > 0
              ? `Manix routes to ${shown.length} subagent${shown.length === 1 ? "" : "s"}`
              : "Manix routes to your subagents"}
        </span>
        <span className="dotsep" />
        <span><kbd>⌘K</kbd> for everything</span>
      </div>
    </div>
  );
}

/**
 * Shown above the active card when more than one subagent is paused at once
 * (ADR-0013). Answering the visible card resumes only that branch; the next
 * question arrives on the following stream update, so the user is told a queue
 * exists rather than being surprised by a second card appearing.
 */
export function InterruptQueueBanner({
  depth,
  waitingNames,
}: {
  depth: number;
  waitingNames: string[];
}) {
  const others = depth - 1;
  // Naming them matters: with a parallel stage you cannot otherwise tell
  // whether the queue is one specialist asking twice or three asking once.
  const who =
    waitingNames.length > 0 ? ` Still waiting: ${waitingNames.join(", ")}.` : "";
  return (
    <div className="rf-drift-banner" role="status">
      <span style={{ flex: 1, wordBreak: "break-word" }}>
        {`${depth} specialists need your input. Answering this one keeps the rest running — ${
          others === 1 ? "1 more question" : `${others} more questions`
        } after this.${who}`}
      </span>
    </div>
  );
}

/**
 * Shown when the paused interrupt carries the pre-batch (ADR-0007) ask_user
 * shape — i.e. the backend is older than this bundle. Its resume contract
 * differs from the batched one, so answering here would corrupt the run.
 * The card occupies the AskUser slot (composer stays gated via
 * interruptPending) and tells the user how to recover.
 */
export function AskUserStaleShapeCard({ payload }: { payload: AskUserPayloadV1 }) {
  return (
    <div className="rf-askuser slide-up">
      <div className="rf-askuser-head">
        <span className="rf-askuser-glyph"><Icons.Sparkle size={15} /></span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="rf-askuser-title">
            {payload.agent} asked: “{payload.question}”
          </div>
          <div className="rf-askuser-sub">
            This question was produced by an older backend build and can’t be
            answered from this page. Restart the backend (or redeploy it to
            match this UI), then refresh — the question will render as an
            answerable card.
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Wrapper around AssistantTypingDots. Unmounts the moment `active` flips
 * false — the panel or streaming bubble that replaces the dots already
 * fades itself in, so there's no value in keeping the dots around for an
 * exit transition (it just reads as lag once content has started rendering).
 */
export function TypingIndicatorSlot({ active }: { active: boolean }) {
  if (!active) return null;
  return <AssistantTypingDots />;
}

/**
 * Lightweight "assistant is typing" indicator: three staggered pulsing dots
 * in a chip the same shape as a real assistant bubble. Fires on every turn
 * (not just the first) while the supervisor is between user submit and
 * either router_decided (delegate path → ActivityPanel takes over) or the
 * first AIMessageChunk landing (chitchat path → streaming bubble takes over).
 */
export function AssistantTypingDots() {
  return (
    <div
      className="rf-msg-row asst fade-in"
      aria-live="polite"
      aria-label="Assistant is responding"
    >
      <div className="rf-typing">
        <span className="d" style={{ animationDelay: "0ms" }} />
        <span className="d" style={{ animationDelay: "150ms" }} />
        <span className="d" style={{ animationDelay: "300ms" }} />
      </div>
    </div>
  );
}

export function ThreadLoadingSkeleton() {
  const rows: Array<{ side: "right" | "left"; widths: string[] }> = [
    { side: "right", widths: ["55%"] },
    { side: "left", widths: ["80%", "65%", "45%"] },
    { side: "right", widths: ["38%"] },
    { side: "left", widths: ["75%", "60%"] },
    { side: "left", widths: ["55%", "40%", "30%"] },
  ];
  return (
    <div aria-busy="true" aria-label="Loading thread">
      {rows.map((row, i) => (
        <div key={i} className="rf-msg-row" style={{ justifyContent: row.side === "right" ? "flex-end" : "flex-start" }}>
          <div
            style={{
              width: "78%",
              padding: "12px 14px",
              borderRadius: row.side === "right" ? "16px 16px 4px 16px" : "4px 16px 16px 16px",
              background: row.side === "right" ? "color-mix(in oklab, var(--accent) 20%, var(--bg-elev))" : "var(--bg-elev)",
              border: "1px solid var(--line-soft)",
            }}
          >
            {row.widths.map((w, j) => (
              <div key={j} className="shimmer" style={{ height: 10, width: w, marginBottom: 8 }} />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
