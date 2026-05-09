"use client";

import { useStream } from "@langchain/langgraph-sdk/react";
import { useEffect, useMemo, useRef } from "react";
import { env } from "@/lib/env";
import { titleThread } from "@/lib/control-plane";
import { Composer } from "./Composer";
import { MessageBubble, type DisplayMessage } from "./MessageBubble";
import { HitlApprovalCard, type ToolApprovalPayload } from "./HitlApprovalCard";

interface Props {
  threadId?: string;
}

export function Chat({ threadId }: Props) {
  const liveThreadIdRef = useRef<string | undefined>(threadId);
  const titledThreadsRef = useRef<Set<string>>(new Set());
  const pendingTitleRef = useRef<string | null>(null);

  const stream = useStream<{ messages: { type: string; content: string }[] }>({
    apiUrl: env.apiUrl,
    assistantId: env.assistantId,
    threadId,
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
  }, [threadId]);

  const messages: DisplayMessage[] = useMemo(
    () => normaliseMessages(stream.messages),
    [stream.messages],
  );

  // The interrupt payload from `langgraph.types.interrupt({...})` is exposed
  // via `stream.interrupt`. Backend wrapper emits `{type: "tool_approval", ...}`.
  const interruptValue = (stream as unknown as { interrupt?: { value?: unknown } }).interrupt?.value;
  const approval = isToolApproval(interruptValue) ? interruptValue : null;

  function send(text: string) {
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

  function resume(decision: unknown) {
    // Pass the decision through as the `Command(resume=…)` payload — the SDK
    // wraps this for us when submit is called with `command`.
    stream.submit(undefined, {
      command: { resume: decision },
    });
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 overflow-y-auto py-4">
        {messages.length === 0 && !stream.isLoading ? <EmptyState /> : null}
        {messages.map((m, i) => (
          <MessageBubble key={m.id ?? i} msg={m} />
        ))}
        {approval ? <HitlApprovalCard payload={approval} onResume={resume} /> : null}
        {stream.isLoading && !approval ? <StreamingDots /> : null}
        {stream.error ? (
          <div className="mx-auto my-2 max-w-3xl rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm">
            {String(stream.error)}
          </div>
        ) : null}
      </div>
      <Composer onSend={send} disabled={stream.isLoading || !!approval} />
    </div>
  );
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

function StreamingDots() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-2">
      <div className="inline-flex items-center gap-1 text-muted">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-muted" />
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-muted [animation-delay:120ms]" />
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-muted [animation-delay:240ms]" />
      </div>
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
