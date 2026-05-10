"use client";

import { useEffect, useRef, useState } from "react";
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

export interface SiblingNav {
  index: number; // 1-based for display
  total: number;
  onPrev?: () => void;
  onNext?: () => void;
}

interface Props {
  msg: DisplayMessage;
  /** When provided on a user message, enables the inline edit affordance. */
  onEdit?: (newContent: string) => Promise<void> | void;
  /** When provided, shows `‹ k/N ›` arrows beneath the bubble. */
  siblings?: SiblingNav;
  /** Disables editing while a stream is in flight. */
  disableEdit?: boolean;
}

export function MessageBubble({ msg, onEdit, siblings, disableEdit }: Props) {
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
  const canEdit = isUser && !!onEdit;

  if (canEdit) {
    return (
      <UserEditableBubble
        content={msg.content}
        onEdit={onEdit!}
        siblings={siblings}
        disabled={!!disableEdit}
      />
    );
  }

  return (
    <div className={`mx-auto max-w-3xl px-4 py-3 ${isUser ? "text-right" : ""}`}>
      <div
        className={`inline-block max-w-full rounded-lg px-3 py-2 text-sm ${
          isUser ? "bg-accent text-bg" : "bg-bg border border-border"
        }`}
      >
        <div className="prose prose-sm max-w-none break-words">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content || ""}</ReactMarkdown>
        </div>
      </div>
    </div>
  );
}

function UserEditableBubble({
  content,
  onEdit,
  siblings,
  disabled,
}: {
  content: string;
  onEdit: (next: string) => Promise<void> | void;
  siblings?: SiblingNav;
  disabled: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(content);
  const [saving, setSaving] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (editing && taRef.current) {
      taRef.current.focus();
      // Place cursor at end + auto-grow.
      taRef.current.setSelectionRange(draft.length, draft.length);
      autosize(taRef.current);
    }
  }, [editing]);

  function startEdit() {
    setDraft(content);
    setEditing(true);
  }

  async function save() {
    const next = draft.trim();
    if (!next || next === content) {
      setEditing(false);
      return;
    }
    setSaving(true);
    try {
      await onEdit(next);
      setEditing(false);
    } finally {
      setSaving(false);
    }
  }

  function cancel() {
    setDraft(content);
    setEditing(false);
  }

  return (
    <div className="mx-auto max-w-3xl px-4 py-3 text-right">
      <div className="group relative inline-block max-w-full">
        {editing ? (
          <div className="rounded-lg border border-accent bg-bg px-3 py-2 text-left text-sm">
            <textarea
              ref={taRef}
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value);
                autosize(e.currentTarget);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  save();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  cancel();
                }
              }}
              className="w-full resize-none bg-transparent text-sm text-fg outline-none"
              rows={1}
              disabled={saving}
            />
            <div className="mt-2 flex items-center justify-end gap-2 text-xs">
              <button
                onClick={cancel}
                disabled={saving}
                className="rounded-md border border-border px-2 py-1 hover:bg-border/30"
              >
                Cancel
              </button>
              <button
                onClick={save}
                disabled={saving || !draft.trim()}
                className="rounded-md bg-accent px-3 py-1 font-medium text-bg disabled:opacity-50"
              >
                {saving ? "Sending…" : "Send"}
              </button>
            </div>
          </div>
        ) : (
          <>
            <button
              type="button"
              aria-label="Edit message"
              title="Edit message"
              onClick={startEdit}
              disabled={disabled}
              className="absolute -left-8 top-1/2 -translate-y-1/2 rounded-md p-1 text-muted opacity-0 transition-opacity hover:bg-border/40 hover:text-fg focus:opacity-100 group-hover:opacity-100 disabled:cursor-not-allowed disabled:opacity-0"
            >
              <PencilIcon />
            </button>
            <div className="inline-block rounded-lg bg-accent px-3 py-2 text-sm text-bg">
              <div className="prose prose-sm max-w-none break-words">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{content || ""}</ReactMarkdown>
              </div>
            </div>
          </>
        )}

        {siblings && siblings.total > 1 && !editing ? (
          <div className="mt-1 flex items-center justify-end gap-1 text-xs text-muted">
            <button
              onClick={siblings.onPrev}
              disabled={!siblings.onPrev}
              aria-label="Previous branch"
              className="rounded p-0.5 hover:bg-border/40 disabled:opacity-30"
            >
              ‹
            </button>
            <span className="tabular-nums">
              {siblings.index} / {siblings.total}
            </span>
            <button
              onClick={siblings.onNext}
              disabled={!siblings.onNext}
              aria-label="Next branch"
              className="rounded p-0.5 hover:bg-border/40 disabled:opacity-30"
            >
              ›
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function autosize(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
}

function PencilIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.121 2.121 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z" />
    </svg>
  );
}
