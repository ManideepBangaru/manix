"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

export interface DisplayMessage {
  id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  toolName?: string;
  toolArgs?: unknown;
  toolCallId?: string;
}

export function MessageBubble({ msg }: { msg: DisplayMessage }) {
  if (msg.role === "tool") {
    return (
      <div className="mx-auto max-w-3xl px-4 py-2">
        <details className="rounded-md border border-border bg-bg/50 p-2 text-xs">
          <summary className="cursor-pointer text-muted">
            tool result · {msg.toolName ?? "(unnamed)"}
          </summary>
          <pre className="mt-2 whitespace-pre-wrap break-words text-xs">{msg.content}</pre>
        </details>
      </div>
    );
  }

  if (msg.toolName && msg.role === "assistant") {
    return (
      <div className="mx-auto max-w-3xl px-4 py-2">
        <div className="rounded-md border border-border bg-bg/30 p-2 text-xs">
          <div className="text-muted">
            → calling <span className="font-mono">{msg.toolName}</span>
          </div>
          <pre className="mt-1 whitespace-pre-wrap break-words text-xs">
            {JSON.stringify(msg.toolArgs ?? {}, null, 2)}
          </pre>
        </div>
      </div>
    );
  }

  const isUser = msg.role === "user";
  return (
    <div className={`mx-auto max-w-3xl px-4 py-3 ${isUser ? "text-right" : ""}`}>
      <div
        className={`inline-block max-w-full rounded-lg px-3 py-2 text-sm ${
          isUser
            ? "bg-accent text-bg"
            : "bg-bg border border-border"
        }`}
      >
        <div className="prose prose-sm max-w-none break-words">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content || ""}</ReactMarkdown>
        </div>
      </div>
    </div>
  );
}
