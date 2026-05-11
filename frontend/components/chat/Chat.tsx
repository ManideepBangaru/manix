"use client";

import { useStream } from "@langchain/langgraph-sdk/react";
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { env } from "@/lib/env";
import { titleThread } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import { Composer } from "./Composer";
import { MessageBubble, type DisplayMessage, type SiblingNav } from "./MessageBubble";
import { HitlApprovalCard, type ToolApprovalPayload } from "./HitlApprovalCard";
import { ToolCallRow } from "./ToolCallRow";
import { CS } from "./styles";
import { Icons } from "@/components/shell/icons";

interface Props {
  threadId?: string;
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

export function Chat({ threadId }: Props) {
  const liveThreadIdRef = useRef<string | undefined>(threadId);
  const titledThreadsRef = useRef<Set<string>>(new Set());
  const pendingTitleRef = useRef<string | null>(null);
  const lastSentRef = useRef<string | null>(null);
  const [hasRendered, setHasRendered] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(threadId);

  const stream = useStream<{ messages: { type: string; content: string }[] }>({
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

  const showInitialSkeleton =
    !!threadId && !hasRendered && messages.length === 0 && !stream.error && !approval;

  const rawById = useMemo(() => {
    const m = new Map<string, unknown>();
    for (const r of (stream.messages ?? []) as Array<{ id?: string }>) {
      if (r.id) m.set(r.id, r);
    }
    return m;
  }, [stream.messages]);

  // Pair tool calls (assistant w/ toolName) with their tool results (role: tool, same toolCallId).
  const toolResults = useMemo(() => {
    const map = new Map<string, DisplayMessage>();
    for (const m of messages) {
      if (m.role === "tool" && m.toolCallId) map.set(m.toolCallId, m);
    }
    return map;
  }, [messages]);

  const threadTitle = useMemo(() => {
    const firstUser = messages.find((m) => m.role === "user");
    return firstUser?.content.slice(0, 80) ?? "New thread";
  }, [messages]);

  return (
    <div style={CS.transcript}>
      <div style={CS.scrollArea}>
        <div style={CS.transcriptInner}>
        {!showInitialSkeleton && messages.length > 0 ? (
          <ThreadHeader title={threadTitle} threadId={activeThreadId} count={messages.length} />
        ) : null}

        {showInitialSkeleton ? <ThreadLoadingSkeleton /> : null}
        {!showInitialSkeleton && messages.length === 0 && !stream.isLoading && !approval ? <EmptyState /> : null}

        {messages.map((m, i) => {
          if (m.role === "tool") return null; // rendered alongside its tool-call
          if (m.role === "assistant" && m.toolName && m.toolCallId) {
            const result = toolResults.get(m.toolCallId);
            return (
              <ToolCallRow
                key={m.id ?? `tc-${i}`}
                toolName={m.toolName}
                args={m.toolArgs}
                result={result?.content}
                status={result ? "ok" : "running"}
                agent={m.agent}
              />
            );
          }
          const isUser = m.role === "user";
          const raw = m.id ? rawById.get(m.id) : undefined;
          const siblings = isUser && raw ? buildSiblingNav(raw) : undefined;
          return (
            <MessageBubble
              key={m.id ?? i}
              msg={m}
              onEdit={isUser && raw && activeThreadId ? (next) => handleEdit(raw, next) : undefined}
              siblings={siblings}
              disableEdit={stream.isLoading || !!approval}
            />
          );
        })}

        {approval ? <HitlApprovalCard payload={approval} onResume={resume} /> : null}
        {stream.isLoading && !approval && !showInitialSkeleton ? <AssistantTyping /> : null}

        {stream.error ? (
          <div style={errorBox}>
            <span style={{ wordBreak: "break-word" }}>{String(stream.error)}</span>
            {lastSentRef.current ? (
              <button onClick={retry} style={{ ...CS.ghostBtn, color: "var(--err)" }}>
                Retry
              </button>
            ) : null}
          </div>
        ) : null}

        </div>
      </div>
      <div style={CS.composerDock}>
        <div style={CS.composerDockInner}>
          <Composer onSend={send} disabled={stream.isLoading || !!approval} />
        </div>
      </div>
    </div>
  );
}

function ThreadHeader({ title, threadId, count }: { title: string; threadId?: string; count: number }) {
  return (
    <div style={CS.threadHead}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
        <h1 style={{ ...CS.threadTitle, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {title}
        </h1>
        <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 12, color: "var(--fg-subtle)" }}>
          {threadId ? <span className="mono">{threadId}</span> : null}
          {threadId ? <span>·</span> : null}
          <span>{count} message{count === 1 ? "" : "s"}</span>
        </div>
      </div>
      <div style={{ display: "flex", gap: 6 }}>
        <button style={CS.ghostBtn} title="Fork this thread (use the edit affordance on a user message)">
          <Icons.Branch size={13} /> Fork
        </button>
      </div>
    </div>
  );
}

function EmptyState() {
  return (
    <div style={{ padding: "60px 0", textAlign: "center" }}>
      <div
        style={{
          width: 48,
          height: 48,
          borderRadius: 12,
          background: "var(--accent-soft)",
          color: "var(--accent)",
          display: "inline-grid",
          placeItems: "center",
          margin: "0 auto 14px",
          border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
        }}
      >
        <Icons.Sparkle size={24} />
      </div>
      <h2 style={{ margin: 0, fontSize: 22, fontWeight: 600, letterSpacing: -0.4 }}>
        Talk to your supervisor
      </h2>
      <p style={{ margin: "8px 0 0", color: "var(--fg-muted)", fontSize: 14 }}>
        It'll route to the right subagent. Create more from{" "}
        <a href="/agents" style={{ color: "var(--accent)" }}>/agents</a>.
      </p>
    </div>
  );
}

function AssistantTyping() {
  return (
    <article style={CS.row} aria-live="polite" aria-label="Assistant is responding">
      <div style={{ ...CS.asstBubble, maxWidth: "82%" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div className="shimmer" style={{ height: 10, width: "70%" }} />
          <div className="shimmer" style={{ height: 10, width: "55%" }} />
          <div className="shimmer" style={{ height: 10, width: "40%" }} />
        </div>
      </div>
    </article>
  );
}

function ThreadLoadingSkeleton() {
  const rows: { side: "right" | "left"; widths: string[] }[] = [
    { side: "right", widths: ["55%"] },
    { side: "left", widths: ["80%", "65%", "45%"] },
    { side: "right", widths: ["38%"] },
    { side: "left", widths: ["75%", "60%"] },
  ];
  return (
    <div aria-busy="true" aria-label="Loading thread">
      {rows.map((row, i) => (
        <div
          key={i}
          style={{
            display: "flex",
            justifyContent: row.side === "right" ? "flex-end" : "flex-start",
            padding: "10px 0",
          }}
        >
          <div
            style={{
              width: "78%",
              padding: "12px 14px",
              borderRadius: "var(--radius-lg)",
              background:
                row.side === "right"
                  ? "color-mix(in oklab, var(--accent) 20%, var(--bg-elev))"
                  : "var(--bg-elev)",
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

const errorBox: CSSProperties = {
  margin: "8px 0",
  padding: "10px 12px",
  borderRadius: "var(--radius)",
  border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
  background: "color-mix(in oklab, var(--err) 8%, transparent)",
  color: "var(--err)",
  fontSize: 13,
  display: "flex",
  justifyContent: "space-between",
  alignItems: "flex-start",
  gap: 12,
};

function isToolApproval(v: unknown): v is ToolApprovalPayload {
  return (
    typeof v === "object" &&
    v !== null &&
    (v as { type?: unknown }).type === "tool_approval"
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
