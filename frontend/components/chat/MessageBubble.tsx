"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Icons } from "@/components/shell/icons";
import { CS } from "./styles";

export interface DisplayMessage {
  id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  toolName?: string;
  toolArgs?: unknown;
  toolCallId?: string;
  agent?: string;
}

export interface SiblingNav {
  index: number;
  total: number;
  onPrev?: () => void;
  onNext?: () => void;
}

interface Props {
  msg: DisplayMessage;
  onEdit?: (newContent: string) => Promise<void> | void;
  siblings?: SiblingNav;
  disableEdit?: boolean;
}

export function MessageBubble({ msg, onEdit, siblings, disableEdit }: Props) {
  if (msg.role === "user") {
    if (onEdit) {
      return <UserEditableBubble content={msg.content} onEdit={onEdit} siblings={siblings} disabled={!!disableEdit} />;
    }
    return <UserBubble content={msg.content} siblings={siblings} />;
  }

  return <AssistantBubble content={msg.content} agent={msg.agent} />;
}

function UserBubble({ content, siblings }: { content: string; siblings?: SiblingNav }) {
  return (
    <article style={{ ...CS.row, justifyContent: "flex-end" }}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, maxWidth: "78%" }}>
        <div style={CS.userBubble}>{content}</div>
        {siblings && siblings.total > 1 ? <BranchNav b={siblings} /> : null}
      </div>
    </article>
  );
}

function AssistantBubble({ content, agent }: { content: string; agent?: string }) {
  return (
    <article style={CS.row}>
      <div style={{ display: "flex", flexDirection: "column", gap: 6, maxWidth: "82%" }}>
        <AgentLabel name={agent ?? "Assistant"} />
        <div style={CS.asstBubble}>
          <div className="md-prose">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                code: ({ children, ...props }) => (
                  <code style={CS.inlineCode} {...props}>{children}</code>
                ),
                p: ({ children }) => <p style={{ margin: "0 0 10px" }}>{children}</p>,
              }}
            >
              {content || ""}
            </ReactMarkdown>
          </div>
        </div>
      </div>
    </article>
  );
}

function AgentLabel({ name }: { name: string }) {
  return (
    <div style={CS.agentLabel}>
      <div style={CS.agentDot}>
        <Icons.Sparkle size={10} />
      </div>
      <strong style={{ color: "var(--fg-muted)", fontWeight: 500 }}>{name}</strong>
      <span>subagent</span>
    </div>
  );
}

function BranchNav({ b }: { b: SiblingNav }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11.5, color: "var(--fg-subtle)" }}>
      <button
        onClick={b.onPrev}
        disabled={!b.onPrev}
        style={{ ...CS.iconBtnXS, opacity: b.onPrev ? 1 : 0.3 }}
        aria-label="Previous branch"
      >
        <Icons.Chevron size={12} style={{ transform: "rotate(180deg)" }} />
      </button>
      <span className="mono" style={{ minWidth: 32, textAlign: "center" }}>
        {b.index} / {b.total}
      </span>
      <button
        onClick={b.onNext}
        disabled={!b.onNext}
        style={{ ...CS.iconBtnXS, opacity: b.onNext ? 1 : 0.3 }}
        aria-label="Next branch"
      >
        <Icons.Chevron size={12} />
      </button>
      <span style={{ marginLeft: 4 }}>branch</span>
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
  const [hover, setHover] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (editing && taRef.current) {
      taRef.current.focus();
      taRef.current.setSelectionRange(draft.length, draft.length);
      autosize(taRef.current);
    }
  }, [editing]); // eslint-disable-line react-hooks/exhaustive-deps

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
    <article
      style={{ ...CS.row, justifyContent: "flex-end" }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, maxWidth: "78%" }}>
        {editing ? (
          <div style={editorBox}>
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
              rows={1}
              disabled={saving}
              style={editorTextarea}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginTop: 8 }}>
              <button onClick={cancel} disabled={saving} style={CS.ghostBtn}>Cancel</button>
              <button onClick={save} disabled={saving || !draft.trim()} style={CS.primaryBtn}>
                {saving ? "Sending…" : "Send"}
              </button>
            </div>
          </div>
        ) : (
          <div style={CS.userBubble}>{content}</div>
        )}

        {!editing ? (
          <div
            style={{
              display: "flex",
              gap: 2,
              opacity: hover ? 1 : 0,
              transform: hover ? "translateY(0)" : "translateY(-2px)",
              transition: "opacity .15s, transform .15s",
            }}
          >
            <button
              onClick={startEdit}
              disabled={disabled}
              style={{ ...CS.iconBtnXS, opacity: disabled ? 0.3 : 1 }}
              title="Edit"
              aria-label="Edit message"
            >
              <Icons.Edit size={13} />
            </button>
            <button
              onClick={() => navigator.clipboard?.writeText(content)}
              style={CS.iconBtnXS}
              title="Copy"
              aria-label="Copy message"
            >
              <Icons.Copy size={13} />
            </button>
          </div>
        ) : null}

        {siblings && siblings.total > 1 && !editing ? <BranchNav b={siblings} /> : null}
      </div>
    </article>
  );
}

function autosize(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
}

const editorBox: CSSProperties = {
  padding: "10px 14px",
  background: "var(--bg-elev)",
  border: "1px solid var(--accent)",
  borderRadius: "calc(var(--radius-lg) + 4px)",
  borderTopRightRadius: 6,
  minWidth: 320,
};
const editorTextarea: CSSProperties = {
  width: "100%",
  resize: "none",
  border: 0,
  outline: 0,
  background: "transparent",
  color: "var(--fg)",
  fontSize: 14,
  lineHeight: 1.55,
};
