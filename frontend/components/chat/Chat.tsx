"use client";

import { useStream } from "@langchain/langgraph-sdk/react";
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { env } from "@/lib/env";
import { listThreads, titleThread } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import { Icons } from "@/components/icons";
import { Composer } from "./Composer";
import { MessageBubble, type DisplayMessage, type SiblingNav } from "./MessageBubble";
import { HitlApprovalCard, type ToolApprovalPayload } from "./HitlApprovalCard";
import {
  ActivityTimeline,
  groupActivityByTurn,
  indexTurnsByMessageId,
  inProgressTurn,
  type ActivityEvent,
  type LiveByCallId,
  type LiveSubagentState,
  type TurnActivity,
} from "./ActivityTimeline";

// Custom-event shapes emitted by backend/src/harness/subagent_dispatch.py.
type LiveEvent =
  | {
      kind: "subagent_chunk";
      call_id: string;
      agent_name: string;
      agent_id?: string;
      delta: string;
      node?: string;
    }
  | {
      kind: "subagent_tool_call";
      call_id: string;
      agent_name: string;
      agent_id?: string;
      tool_call_id?: string;
      tool_name: string;
      args?: unknown;
    };

interface Props {
  threadId?: string;
  /** When provided, rendered as the thread title above the transcript. */
  threadTitle?: string;
}

export function Chat({ threadId, threadTitle }: Props) {
  const liveThreadIdRef = useRef<string | undefined>(threadId);
  const titledThreadsRef = useRef<Set<string>>(new Set());
  const pendingTitleRef = useRef<string | null>(null);
  const lastSentRef = useRef<string | null>(null);
  const [hasRendered, setHasRendered] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(threadId);
  // Deferred skeleton: only show after a short delay so fast thread switches
  // don't flicker through a placeholder.
  const [showDelayedSkeleton, setShowDelayedSkeleton] = useState(false);
  // Resolved thread title (from thread metadata). Renders into the header with a fade.
  const [resolvedTitle, setResolvedTitle] = useState<string | null>(threadTitle ?? null);

  // Live per-subagent state driven by custom stream events. Ephemeral: not
  // persisted in checkpoints, so it resets on page refresh — the durable
  // record is `subagent_finished.transcript`.
  const [liveByCallId, setLiveByCallId] = useState<LiveByCallId>(new Map());
  // Buffer + rAF flush so high-rate token deltas don't trigger a re-render
  // per chunk.
  const liveBufferRef = useRef<Map<string, LiveSubagentState>>(new Map());
  const liveFlushScheduledRef = useRef(false);

  function scheduleLiveFlush() {
    if (liveFlushScheduledRef.current) return;
    liveFlushScheduledRef.current = true;
    requestAnimationFrame(() => {
      liveFlushScheduledRef.current = false;
      setLiveByCallId(new Map(liveBufferRef.current));
    });
  }

  function applyLiveEvent(ev: LiveEvent) {
    const prev = liveBufferRef.current.get(ev.call_id) ?? {
      callId: ev.call_id,
      agentName: ev.agent_name,
      thoughts: "",
      toolCalls: [],
    };
    if (ev.kind === "subagent_chunk") {
      const next: LiveSubagentState = {
        ...prev,
        agentName: ev.agent_name,
        thoughts: prev.thoughts + (ev.delta ?? ""),
      };
      liveBufferRef.current.set(ev.call_id, next);
    } else if (ev.kind === "subagent_tool_call") {
      // Dedupe by tool_call_id — backend already guards but be defensive.
      const existing = prev.toolCalls.find((t) => t.id && t.id === ev.tool_call_id);
      if (existing) return;
      const next: LiveSubagentState = {
        ...prev,
        agentName: ev.agent_name,
        toolCalls: [
          ...prev.toolCalls,
          { id: ev.tool_call_id, name: ev.tool_name, args: ev.args },
        ],
      };
      liveBufferRef.current.set(ev.call_id, next);
    }
    scheduleLiveFlush();
  }

  const stream = useStream<{
    messages: { type: string; content: string }[];
    activity_log?: ActivityEvent[];
  }>({
    apiUrl: env.apiUrl,
    assistantId: env.assistantId,
    threadId: activeThreadId,
    fetchStateHistory: { limit: 200 },
    defaultHeaders: { "X-Harness-User": env.ownerId },
    onCustomEvent: (data) => {
      const ev = data as LiveEvent | undefined;
      if (!ev || typeof ev !== "object" || !("kind" in ev)) return;
      if (ev.kind === "subagent_chunk" || ev.kind === "subagent_tool_call") {
        applyLiveEvent(ev);
      }
    },
    onThreadId: (id) => {
      if (!threadId && id && typeof window !== "undefined") {
        window.history.replaceState(null, "", `/chat/${id}`);
        window.dispatchEvent(new CustomEvent("harness:thread-created", { detail: id }));
      }
      liveThreadIdRef.current = id;
      setActiveThreadId(id);
      maybeTitle(id);
    },
  });

  function maybeTitle(id: string | undefined) {
    if (!id) return;
    const text = pendingTitleRef.current;
    if (!text) return;
    if (titledThreadsRef.current.has(id)) return;
    titledThreadsRef.current.add(id);
    pendingTitleRef.current = null;
    titleThread(id, text)
      .then(() => {
        window.dispatchEvent(new CustomEvent("harness:thread-created", { detail: id }));
      })
      .catch(() => {
        titledThreadsRef.current.delete(id);
      });
  }

  useEffect(() => {
    liveThreadIdRef.current = threadId;
    setActiveThreadId(threadId);
    setHasRendered(false);
    setResolvedTitle(threadTitle ?? null);
  }, [threadId, threadTitle]);

  // Resolve the thread's title from backend metadata. If not yet titled (e.g.
  // a fresh thread), this stays null and the header shows a shimmer until
  // titleThread() returns and fires harness:thread-created.
  useEffect(() => {
    if (!threadId) return;
    if (threadTitle) return;
    let cancelled = false;
    const fetchTitle = () => {
      listThreads()
        .then((all) => {
          if (cancelled) return;
          const t = all.find((x) => x.thread_id === threadId);
          const meta = (t?.metadata as { title?: string } | null) ?? {};
          if (meta.title) setResolvedTitle(meta.title);
        })
        .catch(() => { /* swallow — header will keep its shimmer */ });
    };
    fetchTitle();
    const onTitled = (e: Event) => {
      const id = (e as CustomEvent<string>).detail;
      if (id === threadId) fetchTitle();
    };
    window.addEventListener("harness:thread-created", onTitled);
    return () => {
      cancelled = true;
      window.removeEventListener("harness:thread-created", onTitled);
    };
  }, [threadId, threadTitle]);

  const messages: DisplayMessage[] = useMemo(
    () => normaliseMessages(stream.messages),
    [stream.messages],
  );

  const activityLog = (stream.values as { activity_log?: ActivityEvent[] } | undefined)
    ?.activity_log;
  const turns = useMemo(() => groupActivityByTurn(activityLog), [activityLog]);
  const turnByMessageId = useMemo(() => indexTurnsByMessageId(turns), [turns]);
  const realPendingTurn = inProgressTurn(turns);
  // Show a placeholder "Thinking…" timeline the moment the request is in
  // flight, even before the first activity event arrives, so the user sees
  // model thoughts in place of a bare loading spinner.
  const pendingTurn = realPendingTurn
    ?? (stream.isLoading ? ({ runs: [], inProgress: true } as TurnActivity) : null);

  useEffect(() => {
    if (messages.length > 0) setHasRendered(true);
  }, [messages.length]);

  const interruptValue = (stream as unknown as { interrupt?: { value?: unknown } }).interrupt?.value;
  const approval = isToolApproval(interruptValue) ? interruptValue : null;

  function send(text: string) {
    lastSentRef.current = text;
    const isFirstMessage = (stream.messages?.length ?? 0) === 0;
    if (isFirstMessage) {
      pendingTitleRef.current = text;
      if (liveThreadIdRef.current) maybeTitle(liveThreadIdRef.current);
    }
    stream.submit(
      { messages: [{ type: "human", content: text }] },
      {
        config: { configurable: { owner_id: env.ownerId } },
        metadata: { owner_id: env.ownerId },
        optimisticValues: (prev) => ({
          ...prev,
          messages: [...(prev.messages ?? []), { type: "human", content: text }],
        }),
      },
    );
  }

  function retry() {
    const text = lastSentRef.current;
    if (text) send(text);
  }

  function resume(decision: unknown) {
    stream.submit(undefined, { command: { resume: decision } });
  }

  function handleEdit(rawMsg: unknown, newContent: string) {
    const metadata = (stream as unknown as {
      getMessagesMetadata: (m: unknown) => MessageMetadata | undefined;
    }).getMessagesMetadata(rawMsg);
    const checkpoint = metadata?.firstSeenState?.parent_checkpoint;
    if (!checkpoint) {
      toast("Couldn't locate fork point", "err");
      return;
    }
    const orig = rawMsg as { id?: string; type?: string };
    stream.submit(
      { messages: [{ type: orig.type ?? "human", content: newContent }] },
      {
        checkpoint,
        config: { configurable: { owner_id: env.ownerId } },
        metadata: { owner_id: env.ownerId },
        optimisticValues: (prev) => {
          const list = (prev?.messages ?? []) as Array<{ id?: string; type: string; content: string }>;
          if (!orig.id) return prev;
          const idx = list.findIndex((m) => m.id === orig.id);
          if (idx === -1) return prev;
          return {
            ...prev,
            messages: [...list.slice(0, idx), { ...list[idx], content: newContent }],
          };
        },
      },
    );
  }

  function buildSiblingNav(rawMsg: unknown): SiblingNav | undefined {
    const sdk = stream as unknown as {
      getMessagesMetadata: (m: unknown) => MessageMetadata | undefined;
      setBranch: (branchId: string) => void;
    };
    const meta = sdk.getMessagesMetadata(rawMsg);
    const opts = meta?.branchOptions ?? [];
    if (opts.length < 2) return undefined;
    const idx = Math.max(0, opts.indexOf(meta?.branch ?? ""));
    return {
      index: idx + 1,
      total: opts.length,
      onPrev: idx > 0 ? () => sdk.setBranch(opts[idx - 1]) : undefined,
      onNext: idx < opts.length - 1 ? () => sdk.setBranch(opts[idx + 1]) : undefined,
    };
  }

  const skeletonEligible =
    !!threadId && !hasRendered && messages.length === 0 && !stream.error && !approval;

  // Defer the loading skeleton by ~220ms. Fast thread loads never render it
  // (avoiding flicker when switching threads quickly); only genuinely slow
  // loads ever surface the placeholder.
  useEffect(() => {
    if (!skeletonEligible) {
      setShowDelayedSkeleton(false);
      return;
    }
    const id = setTimeout(() => setShowDelayedSkeleton(true), 220);
    return () => clearTimeout(id);
  }, [skeletonEligible, threadId]);

  const showInitialSkeleton = skeletonEligible && showDelayedSkeleton;

  const rawById = useMemo(() => {
    const m = new Map<string, unknown>();
    for (const r of (stream.messages ?? []) as Array<{ id?: string }>) {
      if (r.id) m.set(r.id, r);
    }
    return m;
  }, [stream.messages]);

  const showEmpty = !showInitialSkeleton && messages.length === 0 && !stream.isLoading && !approval;

  // Index where the in-progress turn timeline should be anchored. We pin it
  // above the last assistant message so it stays in place when that message's
  // id eventually binds to the turn (otherwise the timeline visibly jumps).
  let attachPendingAtIdx = -1;
  if (pendingTurn && !approval) {
    const pendingAlreadyBound =
      !!pendingTurn.messageId && turnByMessageId.has(pendingTurn.messageId);
    if (!pendingAlreadyBound) {
      for (let i = messages.length - 1; i >= 0; i--) {
        if (messages[i].role !== "user") { attachPendingAtIdx = i; break; }
      }
    }
  }

  return (
    <div style={S.shell}>
      <div style={S.scroll}>
        <div key={activeThreadId ?? "new"} className="fade-in" style={S.inner}>
          {threadId ? (
            <ThreadHeader title={resolvedTitle} messageCount={messages.length} />
          ) : null}

          {showInitialSkeleton ? <ThreadLoadingSkeleton /> : null}
          {showEmpty ? <EmptyHero /> : null}

          {messages.map((m, i) => {
            const isUser = m.role === "user";
            const raw = m.id ? rawById.get(m.id) : undefined;
            const siblings = isUser && raw ? buildSiblingNav(raw) : undefined;
            const turnActivity = !isUser && m.id ? turnByMessageId.get(m.id) : undefined;
            // Anchor the in-progress turn above the last assistant message so
            // it doesn't "jump" upward once the message id finalises.
            const attachedPending =
              i === attachPendingAtIdx && !turnActivity ? pendingTurn : null;
            // Collapse the activity timeline as soon as the assistant message
            // it sits above has begun streaming text — that's the "ready to
            // output" signal the user wants.
            const pendingShouldExpand = attachedPending ? m.content.length === 0 : false;
            return (
              <div key={m.id ?? i}>
                {turnActivity ? <ActivityTimeline turn={turnActivity} liveByCallId={liveByCallId} /> : null}
                {attachedPending ? <ActivityTimeline turn={attachedPending} defaultOpen={pendingShouldExpand} liveByCallId={liveByCallId} /> : null}
                <MessageBubble
                  msg={m}
                  onEdit={
                    isUser && raw && activeThreadId
                      ? (next) => handleEdit(raw, next)
                      : undefined
                  }
                  siblings={siblings}
                  disableEdit={stream.isLoading || !!approval}
                />
              </div>
            );
          })}

          {approval ? <HitlApprovalCard payload={approval} onResume={resume} /> : null}
          {pendingTurn && !approval && attachPendingAtIdx === -1 ? (
            <ActivityTimeline turn={pendingTurn} defaultOpen liveByCallId={liveByCallId} />
          ) : null}
          {stream.isLoading && !approval && !showInitialSkeleton && !pendingTurn ? <AssistantTypingSkeleton /> : null}

          {stream.error ? (
            <div style={S.errorBox}>
              <span style={{ flex: 1, wordBreak: "break-word" }}>{String(stream.error)}</span>
              {lastSentRef.current ? (
                <button onClick={retry} style={S.errorBtn}>Retry</button>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      <div style={S.composerDock}>
        <div style={S.composerInner}>
          <Composer onSend={send} disabled={stream.isLoading || !!approval} />
        </div>
      </div>
    </div>
  );
}

function ThreadHeader({ title, messageCount }: { title: string | null; messageCount: number }) {
  return (
    <div style={S.threadHead}>
      <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0 }}>
        {title ? (
          <h1 key={title} className="fade-in" style={S.threadTitle}>{title}</h1>
        ) : (
          <div className="shimmer" style={{ height: 18, width: 220, borderRadius: 6 }} aria-label="Loading thread title" />
        )}
        <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 12, color: "var(--fg-subtle)" }}>
          <span>{messageCount} message{messageCount === 1 ? "" : "s"}</span>
        </div>
      </div>
      <div style={{ display: "flex", gap: 6 }}>
        <button style={S.ghostBtn} title="Fork this thread (coming soon)"><Icons.Branch size={13} /> Fork</button>
        <button style={S.iconBtn} title="More"><Icons.Dots size={14} /></button>
      </div>
    </div>
  );
}

function EmptyHero() {
  const suggestions = [
    { icon: Icons.Tool, title: "Investigate a bug", sub: "Engineer reads the repo + traces the issue" },
    { icon: Icons.Skill, title: "Run a SQL analysis", sub: "Analyst reads the warehouse with approval-gated writes" },
    { icon: Icons.Sparkle, title: "Research a topic", sub: "Researcher does deep web reads w/ citations" },
    { icon: Icons.Paper, title: "Draft an internal doc", sub: "Writer produces a structured first draft" },
  ];
  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "center", padding: "60px 0 24px" }}>
      <div style={{ textAlign: "center", marginBottom: 36 }}>
        <div
          style={{
            width: 48, height: 48, borderRadius: 12,
            background: "var(--accent-soft)", color: "var(--accent)",
            display: "inline-grid", placeItems: "center", margin: "0 auto 14px",
            border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
          }}
        >
          <Icons.Sparkle size={24} />
        </div>
        <h1 style={{ margin: 0, fontSize: 24, fontWeight: 600, letterSpacing: -0.4 }}>Talk to your supervisor</h1>
        <p style={{ margin: "8px 0 0", color: "var(--fg-muted)", fontSize: 14 }}>
          It&apos;ll route to the right subagent. Create more from{" "}
          <a href="/agents" style={{ color: "var(--accent)" }}>/agents</a>.
        </p>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, maxWidth: 760, width: "100%", margin: "0 auto" }}>
        {suggestions.map((s) => (
          <div key={s.title} style={S.suggest}>
            <span style={S.suggestIcon}><s.icon size={14} /></span>
            <span style={{ display: "flex", flexDirection: "column", textAlign: "left", lineHeight: 1.35 }}>
              <strong style={{ fontSize: 13.5, fontWeight: 500 }}>{s.title}</strong>
              <span style={{ fontSize: 12, color: "var(--fg-subtle)" }}>{s.sub}</span>
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function AssistantTypingSkeleton() {
  return (
    <div style={{ padding: "10px 0" }} aria-live="polite" aria-label="Assistant is responding">
      <div style={{
        maxWidth: "82%",
        padding: "14px 16px",
        background: "var(--bg-elev)",
        border: "1px solid var(--border-soft)",
        borderRadius: "calc(var(--radius-lg) + 4px)",
        borderTopLeftRadius: 6,
      }}>
        <div className="shimmer" style={{ height: 10, width: "70%", marginBottom: 8 }} />
        <div className="shimmer" style={{ height: 10, width: "55%", marginBottom: 8 }} />
        <div className="shimmer" style={{ height: 10, width: "40%" }} />
      </div>
    </div>
  );
}

function ThreadLoadingSkeleton() {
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
        <div key={i} style={{ display: "flex", justifyContent: row.side === "right" ? "flex-end" : "flex-start", padding: "10px 0" }}>
          <div
            style={{
              width: "78%",
              padding: "12px 14px",
              borderRadius: "var(--radius-lg)",
              background: row.side === "right" ? "color-mix(in oklab, var(--accent) 20%, var(--bg-elev))" : "var(--bg-elev)",
              border: "1px solid var(--border-soft)",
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

const S: Record<string, CSSProperties> = {
  shell: { flex: 1, minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", background: "var(--bg)" },
  scroll: { flex: 1, minHeight: 0, overflowY: "auto", display: "flex", flexDirection: "column" },
  inner: {
    width: "100%", maxWidth: 880, margin: "0 auto",
    padding: "28px 28px 12px",
    display: "flex", flexDirection: "column", gap: 6,
    flex: 1,
  },
  composerDock: {
    flexShrink: 0,
    borderTop: "1px solid var(--border-soft)",
    background: "var(--bg)",
  },
  composerInner: {
    width: "100%", maxWidth: 880, margin: "0 auto",
    padding: "12px 28px 16px",
  },
  threadHead: {
    display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12,
    padding: "0 0 18px",
    borderBottom: "1px solid var(--border-soft)",
    marginBottom: 18,
  },
  threadTitle: { margin: 0, fontSize: 18, fontWeight: 600, letterSpacing: -0.2 },
  ghostBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "6px 10px",
    border: "1px solid var(--border)",
    borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    color: "var(--fg-muted)",
    fontSize: 12.5, fontWeight: 500,
  },
  iconBtn: {
    width: 28, height: 28, borderRadius: 7, color: "var(--fg-muted)",
    display: "inline-flex", alignItems: "center", justifyContent: "center",
  },
  suggest: {
    display: "flex", gap: 10, alignItems: "flex-start",
    padding: "12px 14px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    textAlign: "left",
  },
  suggestIcon: {
    width: 26, height: 26, borderRadius: 7,
    background: "var(--accent-soft)", color: "var(--accent)",
    display: "grid", placeItems: "center", flexShrink: 0,
  },
  errorBox: {
    display: "flex", alignItems: "center", gap: 10,
    margin: "12px 0",
    padding: "10px 12px",
    border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
    background: "color-mix(in oklab, var(--err) 8%, transparent)",
    color: "var(--err)",
    borderRadius: "var(--radius)",
    fontSize: 13,
  },
  errorBtn: {
    padding: "4px 10px",
    border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
    borderRadius: "var(--radius)",
    color: "var(--err)",
    fontSize: 12, fontWeight: 500,
  },
};

interface MessageMetadata {
  branch?: string;
  branchOptions?: string[];
  firstSeenState?: {
    parent_checkpoint?: {
      thread_id?: string;
      checkpoint_id: string;
      checkpoint_ns: string;
      checkpoint_map: Record<string, unknown>;
    } | null;
  };
}

function isToolApproval(v: unknown): v is ToolApprovalPayload {
  return (
    typeof v === "object" &&
    v !== null &&
    (v as { type?: unknown }).type === "tool_approval"
  );
}

interface RawMessage {
  id?: string;
  type?: string;
  content?: string | unknown[];
  name?: string;
  tool_calls?: Array<{ id?: string; name?: string; args?: unknown }>;
  tool_call_id?: string;
}

function normaliseMessages(raw: unknown[] | undefined): DisplayMessage[] {
  if (!raw) return [];
  const out: DisplayMessage[] = [];
  for (const m of raw as RawMessage[]) {
    const role = roleFor(m.type);
    const content = stringifyContent(m.content);

    if (role === "assistant" && m.tool_calls && m.tool_calls.length > 0) {
      for (const tc of m.tool_calls) {
        out.push({
          id: tc.id,
          role: "assistant",
          content: "",
          toolName: tc.name,
          toolArgs: tc.args,
          toolCallId: tc.id,
        });
      }
      if (content.trim()) out.push({ id: m.id, role, content });
      continue;
    }

    if (role === "tool") {
      out.push({ id: m.id, role: "tool", content, toolName: m.name, toolCallId: m.tool_call_id });
      continue;
    }

    out.push({ id: m.id, role, content });
  }
  return out;
}

function roleFor(type: string | undefined): DisplayMessage["role"] {
  switch (type) {
    case "human": return "user";
    case "ai": return "assistant";
    case "tool": return "tool";
    case "system": return "system";
    default: return "assistant";
  }
}

function stringifyContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object" && "text" in part) {
          return (part as { text?: string }).text ?? "";
        }
        return "";
      })
      .join("");
  }
  return "";
}
