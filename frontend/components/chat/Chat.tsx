"use client";

import { useStream } from "@langchain/langgraph-sdk/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { env } from "@/lib/env";
import { titleThread } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import { Composer } from "./Composer";
import { MessageBubble, type DisplayMessage, type SiblingNav } from "./MessageBubble";
import { HitlApprovalCard, type ToolApprovalPayload } from "./HitlApprovalCard";

interface Props {
  threadId?: string;
}

export function Chat({ threadId }: Props) {
  const liveThreadIdRef = useRef<string | undefined>(threadId);
  const titledThreadsRef = useRef<Set<string>>(new Set());
  const pendingTitleRef = useRef<string | null>(null);
  const lastSentRef = useRef<string | null>(null);
  const [hasRendered, setHasRendered] = useState(false);
  // Live thread id fed back into useStream so subsequent submits target the
  // same thread that was created on the first send. The URL-prop `threadId`
  // stays undefined after `window.history.replaceState`, so we cannot rely
  // on it as the stream's bound id.
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(threadId);

  const stream = useStream<{ messages: { type: string; content: string }[] }>({
    apiUrl: env.apiUrl,
    assistantId: env.assistantId,
    threadId: activeThreadId,
    // Required for branching/time-travel: loads checkpoint history so
    // `getMessagesMetadata(msg)` can return per-message branchOptions.
    // The SDK defaults `fetchStateHistory: true` to a limit of 10 states,
    // which is too small once a thread has any depth + a fork — the fork
    // point falls off the window and `branchByCheckpoint` never sees two
    // children sharing a parent, so the ‹ N/M › nav never appears.
    // 200 covers any realistic conversation; bump higher if needed.
    // Ref: https://docs.langchain.com/oss/javascript/langchain/frontend/branching-chat
    fetchStateHistory: { limit: 200 },
    defaultHeaders: { "X-Harness-User": env.ownerId },
    onThreadId: (id) => {
      // Update the URL in place without remounting this route segment —
      // a Next.js `router.replace` would unmount <Chat>, drop the in-flight
      // stream + optimistic message, and force a refetch from the server.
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
  }, [threadId]);

  const messages: DisplayMessage[] = useMemo(
    () => normaliseMessages(stream.messages),
    [stream.messages],
  );

  // Mark rendered once we've actually received any messages — used to
  // distinguish "first paint of an existing thread" (show skeleton) from
  // "empty new thread" (show empty state).
  useEffect(() => {
    if (messages.length > 0) setHasRendered(true);
  }, [messages.length]);

  // The interrupt payload from `langgraph.types.interrupt({...})` is exposed
  // via `stream.interrupt`. Backend wrapper emits `{type: "tool_approval", ...}`.
  const interruptValue = (stream as unknown as { interrupt?: { value?: unknown } }).interrupt?.value;
  const approval = isToolApproval(interruptValue) ? interruptValue : null;

  function send(text: string) {
    lastSentRef.current = text;
    const isFirstMessage = (stream.messages?.length ?? 0) === 0;
    if (isFirstMessage) {
      pendingTitleRef.current = text;
      // If we already have a thread id (page loaded with /chat/[id]), title now;
      // otherwise wait for `onThreadId` to fire after thread creation.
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
    // Pass the decision through as the `Command(resume=…)` payload — the SDK
    // wraps this for us when submit is called with `command`.
    stream.submit(undefined, {
      command: { resume: decision },
    });
  }

  /**
   * Edit a previous user message — canonical LangGraph branching pattern.
   *
   * Per https://docs.langchain.com/oss/javascript/langchain/frontend/branching-chat:
   *   1. Read `parent_checkpoint` from the message's metadata
   *      (via `stream.getMessagesMetadata(msg)`).
   *   2. `stream.submit({ messages: [{...orig, content: new}] }, { checkpoint })`.
   *   3. The backend forks at that checkpoint INSIDE THE SAME THREAD.
   *      No new thread is created. The original branch is preserved as a
   *      sibling in `branchOptions`. View auto-switches to the new branch.
   */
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
    // IMPORTANT: do NOT reuse `orig.id`. The SDK's `getMessagesMetadata` uses
    // `findLast` over the full state history to locate `firstSeenState` by
    // message id; if the edited message keeps the same id as the original,
    // the lookup returns a checkpoint in the *original* branch, which isn't
    // present in the current branch's `branchByCheckpoint` map — so
    // `branchOptions` ends up empty and the ‹ N/M › arrows never render.
    // Submitting without an id forces the server to mint a fresh id for the
    // new branch, keeping each branch's message id disjoint.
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

  // Per-message branch nav from SDK metadata (no custom backend endpoint).
  // `branchOptions` are checkpoint branch IDs at this message position;
  // `setBranch` swaps the view client-side.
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

  // Initial-load skeleton: opening /chat/[id] re-mounts <Chat> with no
  // messages yet; show a list of message-shaped placeholders until useStream
  // rehydrates the thread state.
  const showInitialSkeleton =
    !!threadId && !hasRendered && messages.length === 0 && !stream.error && !approval;

  // Raw messages from the SDK, indexed by id, so we can pass the raw object
  // (not our normalised DisplayMessage) to getMessagesMetadata + handleEdit.
  // The SDK indexes metadata against the raw message reference.
  const rawById = useMemo(() => {
    const m = new Map<string, unknown>();
    for (const r of (stream.messages ?? []) as Array<{ id?: string }>) {
      if (r.id) m.set(r.id, r);
    }
    return m;
  }, [stream.messages]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 overflow-y-auto py-4">
        {showInitialSkeleton ? <ThreadLoadingSkeleton /> : null}
        {!showInitialSkeleton && messages.length === 0 && !stream.isLoading ? <EmptyState /> : null}
        {messages.map((m, i) => {
          const isUser = m.role === "user";
          const raw = m.id ? rawById.get(m.id) : undefined;
          const siblings = isUser && raw ? buildSiblingNav(raw) : undefined;
          return (
            <MessageBubble
              key={m.id ?? i}
              msg={m}
              onEdit={
                isUser && raw && activeThreadId
                  ? (next) => handleEdit(raw, next)
                  : undefined
              }
              siblings={siblings}
              disableEdit={stream.isLoading || !!approval}
            />
          );
        })}
        {approval ? <HitlApprovalCard payload={approval} onResume={resume} /> : null}
        {stream.isLoading && !approval && !showInitialSkeleton ? <AssistantTypingSkeleton /> : null}
        {stream.error ? (
          <div className="mx-auto my-2 max-w-3xl rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm">
            <div className="flex items-start justify-between gap-3">
              <span className="break-words">{String(stream.error)}</span>
              {lastSentRef.current ? (
                <button
                  onClick={retry}
                  className="shrink-0 rounded-md border border-red-500/40 bg-red-500/10 px-2 py-1 text-xs font-medium hover:bg-red-500/20"
                >
                  Retry
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
      <Composer onSend={send} disabled={stream.isLoading || !!approval} />
    </div>
  );
}

// SDK metadata shape from getMessagesMetadata(msg). Inlined to avoid pulling
// types from @langchain/langgraph-sdk that may move between versions.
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

function EmptyState() {
  return (
    <div className="mx-auto max-w-2xl px-4 py-16 text-center text-muted">
      <h2 className="text-lg font-medium text-fg">Talk to your supervisor</h2>
      <p className="mt-2 text-sm">
        It will route to the right subagent. Create new agents from{" "}
        <a href="/agents" className="underline">/agents</a>.
      </p>
    </div>
  );
}

function AssistantTypingSkeleton() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-3" aria-live="polite" aria-label="Assistant is responding">
      <div className="inline-block w-full max-w-[85%] rounded-lg border border-border bg-bg px-3 py-2">
        <div className="space-y-2">
          <div className="skeleton h-3 w-[70%]" />
          <div className="skeleton h-3 w-[55%]" />
          <div className="skeleton h-3 w-[40%]" />
        </div>
      </div>
    </div>
  );
}

function ThreadLoadingSkeleton() {
  const rows: Array<{ side: "user" | "assistant"; widths: string[] }> = [
    { side: "user", widths: ["55%"] },
    { side: "assistant", widths: ["80%", "65%", "45%"] },
    { side: "user", widths: ["35%"] },
    { side: "assistant", widths: ["75%", "60%"] },
  ];
  return (
    <div aria-busy="true" aria-label="Loading thread">
      {rows.map((row, i) => (
        <div
          key={i}
          className={`mx-auto max-w-3xl px-4 py-3 ${row.side === "user" ? "text-right" : ""}`}
        >
          <div
            className={`inline-block w-full max-w-[85%] rounded-lg px-3 py-2 ${
              row.side === "user" ? "bg-accent/30" : "border border-border bg-bg"
            }`}
          >
            <div className="space-y-2">
              {row.widths.map((w, j) => (
                <div key={j} className="skeleton h-3" style={{ width: w }} />
              ))}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------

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
