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
import { AskUserCard, type AskUserPayload } from "./AskUserCard";
import { ActivityPanel } from "./ActivityPanel";
import { useActivityStream } from "./useActivityStream";
import type { ActivityLogEntry, ActivityTimeline } from "./activityReducer";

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

  // Activity stream — owns its own custom-event accumulator. The hook
  // returns a stable `pushCustomEvent` callback we forward via a ref so the
  // `useStream` constructor only needs to capture a stable shim.
  const pushCustomEventRef = useRef<(data: unknown) => void>(() => {});

  const stream = useStream<{
    messages: { type: string; content: string }[];
    activity_log?: ActivityLogEntry[];
  }>({
    apiUrl: env.apiUrl,
    assistantId: env.assistantId,
    threadId: activeThreadId,
    fetchStateHistory: { limit: 200 },
    defaultHeaders: { "X-Harness-User": env.ownerId },
    onThreadId: (id) => {
      if (!threadId && id && typeof window !== "undefined") {
        window.history.replaceState(null, "", `/chat/${id}`);
        window.dispatchEvent(new CustomEvent("harness:thread-created", { detail: id }));
      }
      liveThreadIdRef.current = id;
      setActiveThreadId(id);
      maybeTitle(id);
    },
    onCustomEvent: (data) => {
      pushCustomEventRef.current(data);
    },
  });

  const activityLog = (stream.values as { activity_log?: ActivityLogEntry[] } | undefined)?.activity_log;
  const activity = useActivityStream(activityLog, stream.isLoading);
  // Write the ref inside an effect so we don't mutate during render — keeps
  // React 19 concurrent rendering / strict-mode double-invoke clean.
  useEffect(() => {
    pushCustomEventRef.current = activity.pushCustomEvent;
  }, [activity.pushCustomEvent]);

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

  const realMessages: DisplayMessage[] = useMemo(
    () => normaliseMessages(stream.messages),
    [stream.messages],
  );

  // Synthesize a pending assistant slot ONLY for delegate-mode in-flight
  // turns. Chitchat streams its reply through ``messages`` mode (astream),
  // so the SDK's own messages array provides the slot naturally. For
  // delegate, ``emit_final`` lands the AIMessage atomically at run-end, so
  // we need a stable DOM anchor that the ActivityPanel can sit above
  // throughout the run — without it, the panel's mount position would
  // shift when the assistant bubble appears, replaying its fade. Keying
  // the pending id off the turn id (not a uuid) ensures the slot is
  // stable across re-renders and re-keyed cleanly when the real message
  // arrives (see slotKeysRef logic below).
  const pendingSlotId = useMemo(() => {
    const inFlight = activity.inFlight;
    if (!inFlight) return null;
    if (inFlight.mode !== "delegate") return null;
    const lastIsAssistant =
      realMessages.length > 0 &&
      realMessages[realMessages.length - 1].role === "assistant";
    if (lastIsAssistant) return null;
    return `__pending_${inFlight.turnId}__`;
  }, [activity.inFlight, realMessages]);

  const messages: DisplayMessage[] = useMemo(() => {
    if (!pendingSlotId) return realMessages;
    return [
      ...realMessages,
      { id: pendingSlotId, role: "assistant", content: "" },
    ];
  }, [realMessages, pendingSlotId]);

  // Stable per-slot React keys for the transcript. The LangGraph SDK may
  // swap a streaming message's id for its persisted id mid- or end-of-run,
  // and the supervisor's normaliseMessages filter can briefly drop a message
  // (empty content, router-JSON shape) before re-including it. Either of
  // those will flip the wrapping <div>'s React key if we naively use
  // `m.id ?? i`, and React then unmounts the entire live subtree —
  // re-fading the Activity Panel, restarting the typewriter, flashing the
  // caret, and jumping layout. We instead assign each message a fixed slot
  // key the first time we ever see it at a given position, and reuse that
  // key for the lifetime of this thread view. Cleared on thread switch.
  const slotKeysRef = useRef<string[]>([]);
  const slotCounterRef = useRef(0);
  const slotThreadRef = useRef<string | null | undefined>(undefined);
  if (slotThreadRef.current !== threadId) {
    slotThreadRef.current = threadId;
    slotKeysRef.current = [];
    slotCounterRef.current = 0;
  }
  while (slotKeysRef.current.length < messages.length) {
    slotKeysRef.current.push(`slot-${slotCounterRef.current++}`);
  }

  // Last-seen timeline per slot. The reducer re-keys the timeline from
  // IN_FLIGHT to `final_emitted.message_id` the instant the run finishes,
  // while the SDK updates `stream.messages[i].id` in a separate render. For
  // one tick `activity.getByMessageId(m.id)` and `activity.inFlight` can both
  // be undefined — the conditional `{timeline ? <ActivityPanel/> : null}`
  // then unmounts the panel and remounts it the next render, replaying
  // fade-in and shifting the bubble. Caching the last observed timeline by
  // slot keeps `timeline` non-null across that gap.
  const lastTimelineBySlotRef = useRef<Map<string, ActivityTimeline>>(new Map());

  useEffect(() => {
    if (messages.length > 0) setHasRendered(true);
  }, [messages.length]);

  // Track which assistant message IDs existed at mount / when the thread was
  // first loaded, so the typewriter only fires on freshly-streamed messages —
  // never when re-opening a thread or switching threads.
  const seenAtLoadRef = useRef<Set<string>>(new Set());
  const lastThreadRef = useRef<string | null>(null);
  useEffect(() => {
    const t = threadId ?? null;
    if (t !== lastThreadRef.current) {
      lastThreadRef.current = t;
      seenAtLoadRef.current = new Set(
        messages.filter((m) => m.role === "assistant" && m.id).map((m) => m.id as string),
      );
      return;
    }
    // Same thread, seed once when messages first arrive (e.g. cold thread load).
    if (seenAtLoadRef.current.size === 0 && messages.length > 0) {
      seenAtLoadRef.current = new Set(
        messages.filter((m) => m.role === "assistant" && m.id).map((m) => m.id as string),
      );
    }
  }, [threadId, messages]);

  const interruptValue = (stream as unknown as { interrupt?: { value?: unknown } }).interrupt?.value;
  const approval = isToolApproval(interruptValue) ? interruptValue : null;
  const askUser = isAskUser(interruptValue) ? interruptValue : null;
  // Either kind of HITL interrupt should disable the composer + bubble edit.
  const interruptPending = !!approval || !!askUser;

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
        streamMode: ["values", "messages", "updates", "custom"],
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
    stream.submit(undefined, {
      command: { resume: decision },
      streamMode: ["values", "messages", "updates", "custom"],
    });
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
        streamMode: ["values", "messages", "updates", "custom"],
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
    !!threadId && !hasRendered && messages.length === 0 && !stream.error && !interruptPending;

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

  const showEmpty = !showInitialSkeleton && messages.length === 0 && !stream.isLoading && !interruptPending;

  // The latest assistant turn's Activity Panel stays sticky-expanded for
  // narrative continuity (see CONTEXT.md "Sticky-expanded for the latest
  // turn"). Older turns collapse to pills. When a new assistant turn lands,
  // the previously-latest panel naturally auto-collapses because its
  // defaultOpen flips false and the user hasn't explicitly toggled it.
  const latestAssistantId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "assistant" && messages[i].id) return messages[i].id;
    }
    return undefined;
  }, [messages]);

  return (
    <div style={S.shell}>
      <div style={S.scroll}>
        {/* Key on the URL-level `threadId` prop, NOT `activeThreadId`. The
            SDK assigns an `activeThreadId` mid-run for brand-new chats, and
            keying on that would re-mount the whole transcript at that moment
            — re-playing fade-in on every message, restarting the typewriter,
            shifting layout. Prop-level keying changes only on actual route
            navigation, which is when we *do* want the fade. */}
        <div key={threadId ?? "new"} className="fade-in" style={S.inner}>
          {threadId ? (
            <ThreadHeader title={resolvedTitle} messageCount={messages.length} />
          ) : null}

          {showInitialSkeleton ? <ThreadLoadingSkeleton /> : null}
          {showEmpty ? <EmptyHero /> : null}

          {messages.map((m, i) => {
            const isUser = m.role === "user";
            const isAssistant = m.role === "assistant";
            const isPending = m.id === pendingSlotId;
            const raw = m.id && !isPending ? rawById.get(m.id) : undefined;
            const siblings = isUser && raw ? buildSiblingNav(raw) : undefined;
            const keyedTimeline = isAssistant && !isPending ? activity.getByMessageId(m.id) : undefined;
            const isFreshAsst =
              isAssistant && !isPending && !!m.id && !seenAtLoadRef.current.has(m.id);
            const isLastAsst = isAssistant && i === messages.length - 1;
            const reactKey = slotKeysRef.current[i] ?? `fallback-${i}`;
            const liveTimeline =
              keyedTimeline ?? (isLastAsst ? activity.inFlight : undefined);
            // For chitchat under astream the streaming bubble carries real
            // content — isStreaming must be true so MessageBubble doesn't
            // typewriter mid-stream. For delegate, ``emit_final`` lands the
            // AIMessage atomically but ``stream.isLoading`` can stay true
            // for a tick or two after the message appears in stream.messages
            // (LangGraph tail teardown). useTypewriter's state initializer
            // runs once on mount; if isStreaming is true that tick, the
            // typewriter is permanently locked into "set immediately" and
            // the post-completion stream-in reveal never fires. Treat
            // delegate replies as non-streaming so isFresh alone drives the
            // typewriter.
            const isDelegateReply = liveTimeline?.mode === "delegate";
            const isStreamingAsst =
              !isDelegateReply && isLastAsst && stream.isLoading && !isPending;
            // Pin the latest non-null timeline by slot, then read back from
            // the cache. Closes the one-render race window where both
            // `keyedTimeline` and `activity.inFlight` are momentarily
            // undefined.
            if (liveTimeline) {
              lastTimelineBySlotRef.current.set(reactKey, liveTimeline);
            }
            const timeline =
              liveTimeline ?? lastTimelineBySlotRef.current.get(reactKey);
            // Activity Panel narrates the multi-agent system. Chitchat is
            // a single supervisor LLM call with nothing to narrate — render
            // panels only for delegate-mode turns.
            const showPanel =
              isAssistant && !!timeline && timeline.mode === "delegate";
            const panelIsLive = !keyedTimeline && isLastAsst && stream.isLoading;
            return (
              <div key={reactKey}>
                {showPanel && timeline ? (
                  <ActivityPanel
                    timeline={timeline}
                    forceActive={panelIsLive}
                    defaultOpen={!isPending && m.id === latestAssistantId}
                  />
                ) : null}
                {isPending ? null : (
                  <MessageBubble
                    msg={m}
                    onEdit={
                      isUser && raw && activeThreadId
                        ? (next) => handleEdit(raw, next)
                        : undefined
                    }
                    siblings={siblings}
                    disableEdit={stream.isLoading || interruptPending}
                    isFresh={isFreshAsst}
                    isStreaming={isStreamingAsst}
                  />
                )}
              </div>
            );
          })}

          {approval ? <HitlApprovalCard payload={approval} onResume={resume} /> : null}
          {askUser ? <AskUserCard payload={askUser} onResume={resume} /> : null}
          {/* Typing dots: shown after every user submit while the supervisor
              is between "received the message" and "has something to render"
              (either an ActivityPanel + pending slot for delegate, or a
              streaming AIMessageChunk for chitchat). Gating on "last message
              role is user" guarantees this fires for every turn, not only
              the first. */}
          {showInitialSkeleton ? null : (
            <TypingIndicatorSlot
              active={
                stream.isLoading &&
                !interruptPending &&
                messages.length > 0 &&
                messages[messages.length - 1].role === "user"
              }
            />
          )}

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
          <Composer onSend={send} disabled={stream.isLoading || interruptPending} />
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

/**
 * Wrapper around AssistantTypingDots. Unmounts the moment `active` flips
 * false — the panel or streaming bubble that replaces the dots already
 * fades itself in, so there's no value in keeping the dots around for an
 * exit transition (it just reads as lag once content has started rendering).
 */
function TypingIndicatorSlot({ active }: { active: boolean }) {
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
function AssistantTypingDots() {
  return (
    <div
      className="fade-in"
      style={ST.row}
      aria-live="polite"
      aria-label="Assistant is responding"
    >
      <div style={ST.chip}>
        <span style={{ ...ST.dot, animationDelay: "0ms" }} />
        <span style={{ ...ST.dot, animationDelay: "150ms" }} />
        <span style={{ ...ST.dot, animationDelay: "300ms" }} />
      </div>
    </div>
  );
}

const ST: Record<string, CSSProperties> = {
  row: {
    display: "flex",
    justifyContent: "flex-start",
    padding: "10px 0",
  },
  chip: {
    display: "inline-flex",
    alignItems: "center",
    gap: 5,
    padding: "10px 14px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "calc(var(--radius-lg) + 4px)",
    borderTopLeftRadius: 6,
  },
  dot: {
    width: 6,
    height: 6,
    borderRadius: 999,
    background: "var(--fg-muted)",
    display: "inline-block",
    animation: "typingDot 1.2s ease-in-out infinite",
  },
};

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

function isAskUser(v: unknown): v is AskUserPayload {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; question?: unknown; options?: unknown };
  return (
    obj.type === "ask_user" &&
    typeof obj.question === "string" &&
    Array.isArray(obj.options)
  );
}

interface RawMessage {
  id?: string;
  type?: string;
  content?: string | unknown[];
}

function normaliseMessages(raw: unknown[] | undefined): DisplayMessage[] {
  if (!raw) return [];
  const out: DisplayMessage[] = [];
  for (const m of raw as RawMessage[]) {
    const role = roleFor(m.type);
    if (role === "tool") continue;
    const content = stringifyContent(m.content);
    if (role === "assistant") {
      if (!content.trim()) continue;
      // Intermediate LLM streams (router structured-output JSON, subagent
      // tool-call args) surface in stream.messages even though they're never
      // persisted to supervisor state. The real outputs always start with
      // markdown text — drop anything that looks like a raw JSON object.
      if (content.trimStart().startsWith("{")) continue;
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
