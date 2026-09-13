"use client";

import { useStream } from "@langchain/langgraph-sdk/react";
import type { StreamMode } from "@langchain/langgraph-sdk";
import { useEffect, useMemo, useRef, useState } from "react";
import { env } from "@/lib/env";
import { listAgents, titleThread } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import { Icons } from "@/components/icons";
import { Composer } from "./Composer";
import { MessageBubble, type DisplayMessage, type SiblingNav } from "./MessageBubble";
import { HitlApprovalCard, type ToolApprovalPayload } from "./HitlApprovalCard";
import {
  AskUserCard,
  type AskUserPayload,
  type AskUserPayloadV1,
} from "./AskUserCard";
import { ActivityPanel } from "./ActivityPanel";
import { ConfigDriftBanner } from "./ConfigDriftBanner";
import { useActivityStream } from "./useActivityStream";
import type { ActivityLogEntry, ActivityTimeline } from "./activityReducer";
import { errorText, normaliseMessages } from "./messages";

/**
 * Stream modes requested on every submit.
 *
 * No "messages" here: it is deprecated in favour of "messages-tuple", and the
 * SDK's own dispatcher only matches the tuple form — the "messages/partial"
 * events the old mode emits were dropped on the floor. What actually feeds
 * `stream.messages` is "messages-tuple", which the SDK adds automatically the
 * first time the `messages` getter is read. Asking for the deprecated mode as
 * well just paid for a second copy of every token over the wire.
 */
const STREAM_MODE: StreamMode[] = ["values", "updates", "custom"];

/** Graph id of the direct-to-agent graph, registered in `langgraph.json`. */
const DIRECT_ASSISTANT_ID = "agent";

export interface BoundAgent {
  id: string;
  name: string;
}

interface AgentOption {
  id: string;
  name: string;
  description?: string;
}

interface Props {
  threadId?: string;
}

export function Chat({ threadId }: Props) {
  const liveThreadIdRef = useRef<string | undefined>(threadId);
  const titledThreadsRef = useRef<Set<string>>(new Set());
  const pendingTitleRef = useRef<string | null>(null);
  const lastSentRef = useRef<string | null>(null);
  const [hasRendered, setHasRendered] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(threadId);
  // Deferred skeleton: only show after a short delay so fast thread switches
  // don't flicker through a placeholder.
  const [showDelayedSkeleton, setShowDelayedSkeleton] = useState(false);
  // True between submitting an answer and the run reporting back.
  //
  // `interruptPending` stays true for that whole window (the interrupt only
  // clears when new state arrives), and every liveness cue was gated on
  // `!interruptPending` — so the moment you answered, the typing indicator
  // vanished and nothing moved until the subagent's next model call returned.
  // That dead air is the thing that reads as "the chat froze". Answering is
  // not the same state as being asked, so it gets its own flag.
  const [resuming, setResuming] = useState(false);

  // Which agent this thread talks to. `null` = auto-route through the
  // supervisor, which is the historical behaviour and stays the default.
  //
  // Per THREAD, not per message: the two modes run different graphs with
  // different state shapes, so a thread that switched mid-conversation would
  // have a half-routed transcript and inconsistent checkpoint namespaces. The
  // picker locks as soon as the thread has a message.
  const [boundAgent, setBoundAgent] = useState<BoundAgent | null>(null);
  const [agents, setAgents] = useState<AgentOption[]>([]);

  // Activity stream — owns its own custom-event accumulator. The hook
  // returns a stable `pushCustomEvent` callback we forward via a ref so the
  // `useStream` constructor only needs to capture a stable shim.
  const pushCustomEventRef = useRef<(data: unknown) => void>(() => {});

  const stream = useStream<{
    messages: { type: string; content: string }[];
    activity_log?: ActivityLogEntry[];
  }>({
    apiUrl: env.apiUrl,
    // The graph itself changes with the mode: "supervisor" routes and fans
    // out, "agent" dispatches one specialist with no router call at all.
    assistantId: boundAgent ? DIRECT_ASSISTANT_ID : env.assistantId,
    threadId: activeThreadId,
    // 25, not 200. The only consumer of history is `getMessagesMetadata` for
    // branch navigation, and that walk is O(messages x states) — at 200 it was
    // the dominant render cost on a long thread. Any numeric limit keeps
    // `includeImplicitBranch` on, so editing and branch switching still work.
    fetchStateHistory: { limit: 25 },
    defaultHeaders: { "X-Harness-User": env.ownerId },
    // Reattach to an in-flight run after a reload or a navigation away.
    // Without it the run kept going server-side while the UI showed a dead
    // error box with no way back to it.
    reconnectOnMount: true,
    onThreadId: (id) => {
      if (!threadId && id && typeof window !== "undefined") {
        window.history.replaceState(null, "", `/chat/${id}`);
        window.dispatchEvent(new CustomEvent("harness:thread-created", { detail: id }));
      }
      liveThreadIdRef.current = id;
      setActiveThreadId(id);
    },
    // Titling moved off `onThreadId` (which fires the instant the run starts)
    // onto `onFinish`. Both the title write and the dispatch's per-thread
    // version snapshot do read-merge-write on thread metadata, and
    // `threads.update` replaces that column wholesale — interleaved, one of
    // them lost. Declared with no parameters on purpose: the SDK skips an
    // extra `getHistory` round-trip when the callback doesn't ask for state.
    onFinish: () => {
      maybeTitle(liveThreadIdRef.current);
    },
    onCustomEvent: (data) => {
      pushCustomEventRef.current(data);
    },
  });

  const activityLog = (stream.values as { activity_log?: ActivityLogEntry[] } | undefined)?.activity_log;
  const activity = useActivityStream(activityLog, stream.isLoading, activeThreadId);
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
    // A new thread starts unbound; an existing one has its binding restored
    // below. Clearing here stops the previous thread's agent leaking into the
    // next one, since Chat is never remounted on thread navigation.
    setBoundAgent(null);
  }, [threadId]);

  // Agents offered by the picker. Enabled-only: a disabled agent is not
  // dispatchable, and `build_chat_model` would reject it at run time anyway.
  useEffect(() => {
    let cancelled = false;
    listAgents()
      .then((rows) => {
        if (cancelled) return;
        const opts = rows
          .filter((a) => a.subagent_enabled !== false)
          .map((a) => ({ id: a.id, name: a.name, description: a.description }));
        setAgents(opts);
        // `/chat?agent=<id>` — the "Chat with this agent" entry point. Only
        // honoured on a thread that does not exist yet; an existing thread's
        // binding is whatever it was started with.
        if (threadId || typeof window === "undefined") return;
        const wanted = new URLSearchParams(window.location.search).get("agent");
        if (!wanted) return;
        const match = opts.find((o) => o.id === wanted);
        if (match) setBoundAgent({ id: match.id, name: match.name });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId]);

  // Restore the binding when an existing thread is opened.
  //
  // Read from thread metadata rather than local state: the binding has to
  // survive a reload and follow the thread across devices. The SDK client is
  // the native way in — there is no single-thread control-plane route, and
  // adding one just for this would duplicate what the server already exposes.
  useEffect(() => {
    if (!threadId) return;
    let cancelled = false;
    const client = (stream as unknown as { client?: { threads?: { get: (id: string) => Promise<{ metadata?: Record<string, unknown> }> } } }).client;
    if (!client?.threads?.get) return;
    client.threads
      .get(threadId)
      .then((t) => {
        if (cancelled) return;
        const meta = t?.metadata ?? {};
        const id = typeof meta.agent_id === "string" ? meta.agent_id : null;
        if (!id) return;
        const name =
          typeof meta.agent_name === "string" ? meta.agent_name : "agent";
        setBoundAgent({ id, name });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId]);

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
    if (inFlight.mode !== "delegate" && inFlight.mode !== "direct") return null;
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

  // Parallel-stage HITL (ADR-0013): more than one subagent can be paused at
  // once, so read the whole pending list rather than `stream.interrupt` — the
  // SDK documents that as a convenience alias for `interrupts[0]`.
  //
  // LangGraph's pending list IS the queue; we don't keep one. Render its head,
  // answer keyed by `Interrupt.id`, and resuming that one leaves the others
  // pending — the next head arrives on the following stream update.
  // Fall back to the singular `interrupt` if `interrupts` is ever absent at
  // runtime. The access is behind a cast, so a hook that doesn't populate the
  // plural field would silently yield an empty queue and render NO card at all
  // — including the single-agent case that works today. `interrupt` is
  // documented as an alias for `interrupts[0]`, so this degrades to exactly the
  // pre-ADR-0013 behaviour instead of losing HITL entirely.
  const s = stream as unknown as {
    interrupts?: { id?: string; value?: unknown }[];
    interrupt?: { id?: string; value?: unknown };
  };
  const pendingInterrupts = s.interrupts?.length
    ? s.interrupts
    : s.interrupt
      ? [s.interrupt]
      : [];
  const headInterrupt = pendingInterrupts[0];
  const interruptValue = headInterrupt?.value;
  const queueDepth = pendingInterrupts.length;
  const approval = isToolApproval(interruptValue) ? interruptValue : null;
  const askUser = isAskUser(interruptValue) ? interruptValue : null;
  const askUserLegacy =
    !askUser && isAskUserLegacy(interruptValue) ? interruptValue : null;
  // Gate on the QUEUE, not on whether we recognised the head's shape. A payload
  // we can't render still holds the run paused; treating it as "not pending"
  // would re-enable the composer and — now that answers drain a queue — hide
  // every question behind it forever.
  const interruptPending = pendingInterrupts.length > 0;

  // Clear the resume flag once the run reports back — either it finished, or
  // the queue advanced to a different question.
  const headInterruptId = headInterrupt?.id;
  useEffect(() => {
    if (!stream.isLoading) setResuming(false);
  }, [stream.isLoading]);
  useEffect(() => {
    setResuming(false);
  }, [headInterruptId]);

  // Specialists still parked on a question, minus the one on screen. Read from
  // the live timeline rather than the interrupt list because only the timeline
  // knows the agent names — the interrupt payloads carry them, but the head is
  // the only one we render.
  const waitingNames = useMemo(() => {
    const rows = activity.inFlight?.subagents ?? [];
    const shownCallId =
      (interruptValue as { call_id?: string } | undefined)?.call_id;
    return rows
      .filter((r) => r.status === "awaiting" && r.callId !== shownCallId)
      .map((r) => r.agentName);
  }, [activity.inFlight, interruptValue]);

  // `agent_id` rides in run config for the graph to read, and in metadata so
  // it lands on the thread — that is what makes the binding survive a reload.
  const runConfigurable: Record<string, unknown> = boundAgent
    ? { owner_id: env.ownerId, agent_id: boundAgent.id }
    : { owner_id: env.ownerId };
  const runMetadata: Record<string, unknown> = boundAgent
    ? { owner_id: env.ownerId, agent_id: boundAgent.id, agent_name: boundAgent.name }
    : { owner_id: env.ownerId };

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
        config: { configurable: runConfigurable },
        metadata: runMetadata,
        streamMode: STREAM_MODE,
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

  /**
   * Answer the interrupt currently on screen.
   *
   * Keyed by `Interrupt.id` so the answer reaches the branch that asked it —
   * required once fan-out can pause several subagents at once, and harmless
   * with one. Falls back to a bare value if the runtime gave us no id (older
   * backends, static breakpoints), which is the pre-ADR-0013 contract.
   */
  function resume(decision: unknown): Promise<void> {
    const id = headInterrupt?.id;
    setResuming(true);
    return stream.submit(undefined, {
      command: { resume: id ? { [id]: decision } : decision },
      config: { configurable: runConfigurable },
      streamMode: STREAM_MODE,
    }) as unknown as Promise<void>;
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
        config: { configurable: runConfigurable },
        metadata: runMetadata,
        streamMode: STREAM_MODE,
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

  /**
   * Branch navigation for every message, computed once per stream update.
   *
   * This used to be a function called from inside the render loop, once per
   * user message. `getMessagesMetadata` is an uncached getter that walks the
   * whole checkpoint history and re-maps every message of every state, so the
   * cost was O(messages x history) *per render* — and this component re-renders
   * on every throttled stream tick plus every 100 ms while an Activity Panel is
   * live. With the old `fetchStateHistory: { limit: 200 }` that was the single
   * most expensive thing the chat did.
   */
  const siblingNavById = useMemo(() => {
    const sdk = stream as unknown as {
      getMessagesMetadata: (m: unknown) => MessageMetadata | undefined;
      setBranch: (branchId: string) => void;
      history?: unknown;
    };
    const out = new Map<string, SiblingNav>();
    for (const raw of (stream.messages ?? []) as Array<{ id?: string }>) {
      if (!raw.id) continue;
      const meta = sdk.getMessagesMetadata(raw);
      const opts = meta?.branchOptions ?? [];
      if (opts.length < 2) continue;
      const idx = Math.max(0, opts.indexOf(meta?.branch ?? ""));
      out.set(raw.id, {
        index: idx + 1,
        total: opts.length,
        onPrev: idx > 0 ? () => sdk.setBranch(opts[idx - 1]) : undefined,
        onNext:
          idx < opts.length - 1 ? () => sdk.setBranch(opts[idx + 1]) : undefined,
      });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stream.messages, (stream as unknown as { history?: unknown }).history]);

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
    <div className="rf-chat">
      <div className="rf-chat-scroll">
        {/* Key on the URL-level `threadId` prop, NOT `activeThreadId`. The
            SDK assigns an `activeThreadId` mid-run for brand-new chats, and
            keying on that would re-mount the whole transcript at that moment
            — re-playing fade-in on every message, restarting the typewriter,
            shifting layout. Prop-level keying changes only on actual route
            navigation, which is when we *do* want the fade. */}
        <div key={threadId ?? "new"} className="fade-in rf-chat-inner">
          <ConfigDriftBanner threadId={threadId} />
          {showInitialSkeleton ? <ThreadLoadingSkeleton /> : null}
          {showEmpty ? <EmptyHero agent={boundAgent} /> : null}

          {messages.map((m, i) => {
            const isUser = m.role === "user";
            const isAssistant = m.role === "assistant";
            const isPending = m.id === pendingSlotId;
            const raw = m.id && !isPending ? rawById.get(m.id) : undefined;
            const siblings = isUser && m.id ? siblingNavById.get(m.id) : undefined;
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
            const isDelegateReply =
              liveTimeline?.mode === "delegate" || liveTimeline?.mode === "direct";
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
            // Chitchat is a single supervisor LLM call with nothing to
            // narrate. Delegate and direct both dispatch a real specialist, so
            // both get a panel.
            const showPanel =
              isAssistant &&
              !!timeline &&
              (timeline.mode === "delegate" || timeline.mode === "direct");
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

          {interruptPending && queueDepth > 1 ? (
            <InterruptQueueBanner depth={queueDepth} waitingNames={waitingNames} />
          ) : null}
          {/* Keyed by the interrupt's own id. The queue drains one card at a
              time and React would otherwise reuse the instance for the next
              question — carrying the previous answers' state into a payload
              with a different question count, which submits a wrong-length
              `answers` array or throws on a missing index. The key also resets
              the busy latch for free. */}
          {approval ? (
            <HitlApprovalCard
              key={headInterrupt?.id ?? "approval"}
              payload={approval}
              onResume={resume}
              resumeFailed={!!stream.error}
            />
          ) : null}
          {askUser ? (
            <AskUserCard
              key={headInterrupt?.id ?? "ask"}
              payload={askUser}
              onResume={resume}
              resumeFailed={!!stream.error}
            />
          ) : null}
          {askUserLegacy ? <AskUserStaleShapeCard payload={askUserLegacy} /> : null}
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
                (!interruptPending || resuming) &&
                messages.length > 0 &&
                messages[messages.length - 1].role === "user"
              }
            />
          )}

          {stream.error ? (
            <div className="rf-error-box">
              <span style={{ flex: 1, wordBreak: "break-word" }}>
                {errorText(stream.error)}
              </span>
              {/* Retry re-sends the last user text. Hidden while an interrupt
                  is pending: the failure there came from a *resume*, so
                  retrying would append a duplicate human message to a thread
                  that is paused mid-question. Answer the card again instead. */}
              {lastSentRef.current && !interruptPending ? (
                <button onClick={retry} className="rf-ghost-btn" style={{ color: "var(--err)", borderColor: "color-mix(in oklab, var(--err) 40%, var(--line))" }}>Retry</button>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      <div className="rf-composer-dock">
        <div className="rf-composer-inner">
          <Composer
            onSend={send}
            disabled={stream.isLoading || interruptPending}
            running={stream.isLoading && !interruptPending}
            onStop={() => stream.stop()}
            route={boundAgent}
            routeOptions={agents}
            onRouteChange={setBoundAgent}
            // Locked once the thread has a message: the two modes are
            // different graphs with different state, so switching mid-thread
            // would leave a half-routed transcript behind.
            routeLocked={messages.length > 0}
          />
        </div>
      </div>
    </div>
  );
}

function EmptyHero({ agent }: { agent: BoundAgent | null }) {
  const suggestions = [
    { icon: Icons.Tool, title: "Trace a backend regression", sub: "Engineer reads the repo, follows the call graph, proposes a patch." },
    { icon: Icons.Stack, title: "Query the warehouse", sub: "Analyst opens a read-only session, writes SQL, charts the result." },
    { icon: Icons.Sparkle, title: "Research a topic with citations", sub: "Researcher does the deep web reads. You get a summary with footnotes." },
    { icon: Icons.Paper, title: "Draft an internal doc", sub: "Writer turns your notes into a structured first draft with sections." },
  ];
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
      <div className="rf-suggest-grid">
        {suggestions.map((s) => (
          <div key={s.title} className="rf-suggest">
            <span className="rf-suggest-icon"><s.icon size={14} /></span>
            <span>
              <span className="title">{s.title}</span>
              <div className="sub">{s.sub}</div>
            </span>
          </div>
        ))}
      </div>
      <div className="rf-empty-foot">
        <span>{agent ? `Direct to ${agent.name}` : "Manix routes to your subagents"}</span>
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
function InterruptQueueBanner({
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
function AskUserStaleShapeCard({ payload }: { payload: AskUserPayloadV1 }) {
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

/** Batched shape (ADR-0008): top-level `questions[]`. */
function isAskUser(v: unknown): v is AskUserPayload {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; questions?: unknown };
  return obj.type === "ask_user" && Array.isArray(obj.questions);
}

/** Pre-batch shape (ADR-0007): top-level `question` string. Only reachable
 * when the backend predates the batched contract — its resume payload
 * differs, so we surface a restart notice instead of an interactive card. */
function isAskUserLegacy(v: unknown): v is AskUserPayloadV1 {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; question?: unknown; options?: unknown };
  return (
    obj.type === "ask_user" &&
    typeof obj.question === "string" &&
    Array.isArray(obj.options)
  );
}
