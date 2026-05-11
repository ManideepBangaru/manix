"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Icons } from "@/components/icons";

export interface DisplayMessage {
  id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  toolName?: string;
  toolArgs?: unknown;
  toolCallId?: string;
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
  if (msg.role === "tool") {
    return <ToolResultRow content={msg.content} toolName={msg.toolName} />;
  }
  if (msg.toolName && msg.role === "assistant") {
    return <ToolCallRow toolName={msg.toolName} args={msg.toolArgs} />;
  }
  const isUser = msg.role === "user";
  if (isUser) {
    return (
      <UserBubble
        content={msg.content}
        onEdit={onEdit}
        siblings={siblings}
        disabled={!!disableEdit}
      />
    );
  }
  return <AssistantBubble content={msg.content} />;
}

// ── user bubble (right-aligned) ──────────────────────────────────────────────

function UserBubble({
  content, onEdit, siblings, disabled,
}: {
  content: string;
  onEdit?: (next: string) => Promise<void> | void;
  siblings?: SiblingNav;
  disabled: boolean;
}) {
  const [hover, setHover] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(content);
  const [saving, setSaving] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (editing && taRef.current) {
      taRef.current.focus();
      taRef.current.setSelectionRange(draft.length, draft.length);
      autosize(taRef.current);
    }
  }, [editing, draft.length]);

  async function save() {
    if (!onEdit) return;
    const next = draft.trim();
    if (!next || next === content) { setEditing(false); return; }
    setSaving(true);
    try { await onEdit(next); setEditing(false); }
    finally { setSaving(false); }
  }

  return (
    <article
      style={S.rowUser}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, maxWidth: "78%" }}>
        {editing ? (
          <div style={S.editCard}>
            <textarea
              ref={taRef}
              value={draft}
              onChange={(e) => { setDraft(e.target.value); autosize(e.currentTarget); }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); }
                else if (e.key === "Escape") { e.preventDefault(); setDraft(content); setEditing(false); }
              }}
              disabled={saving}
              rows={1}
              style={S.editInput}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginTop: 8 }}>
              <button onClick={() => { setDraft(content); setEditing(false); }} disabled={saving} style={S.ghostBtn}>Cancel</button>
              <button onClick={save} disabled={saving || !draft.trim()} style={S.primaryBtn}>
                {saving ? "Sending…" : "Send"}
              </button>
            </div>
          </div>
        ) : (
          <div style={S.userBubble}>{content}</div>
        )}

        <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 8, minHeight: 22 }}>
          {onEdit && !editing ? (
            <div style={{
              display: "flex", gap: 2,
              opacity: hover ? 1 : 0,
              transform: hover ? "translateY(0)" : "translateY(-2px)",
              transition: "opacity .15s, transform .15s",
            }}>
              <button
                onClick={() => { setDraft(content); setEditing(true); }}
                disabled={disabled}
                style={S.iconBtnXS}
                title="Edit"
              >
                <Icons.Edit size={13} />
              </button>
              <button
                onClick={() => navigator.clipboard?.writeText(content).catch(() => undefined)}
                style={S.iconBtnXS}
                title="Copy"
              >
                <Icons.Copy size={13} />
              </button>
            </div>
          ) : null}
          {siblings && siblings.total > 1 && !editing ? (
            <BranchNav b={siblings} />
          ) : null}
        </div>
      </div>
    </article>
  );
}

function BranchNav({ b }: { b: SiblingNav }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11.5, color: "var(--fg-subtle)" }}>
      <button
        style={S.iconBtnXS}
        onClick={b.onPrev}
        disabled={!b.onPrev}
        aria-label="Previous branch"
      >
        <Icons.Chevron size={12} style={{ transform: "rotate(180deg)" }} />
      </button>
      <span className="mono" style={{ minWidth: 32, textAlign: "center" }}>{b.index} / {b.total}</span>
      <button
        style={S.iconBtnXS}
        onClick={b.onNext}
        disabled={!b.onNext}
        aria-label="Next branch"
      >
        <Icons.Chevron size={12} />
      </button>
      <span style={{ marginLeft: 4 }}>branch</span>
    </div>
  );
}

// ── assistant bubble (left-aligned) ──────────────────────────────────────────

function AssistantBubble({ content }: { content: string }) {
  return (
    <article style={S.rowAsst}>
      <div style={{ display: "flex", flexDirection: "column", gap: 6, maxWidth: "82%" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--fg-subtle)" }}>
          <div style={S.agentDot}><Icons.Sparkle size={10} /></div>
          <strong style={{ color: "var(--fg-muted)", fontWeight: 500 }}>Assistant</strong>
        </div>
        <div style={S.asstBubble}>
          <div className="markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{content || ""}</ReactMarkdown>
          </div>
        </div>
      </div>
    </article>
  );
}

// ── tool rows ───────────────────────────────────────────────────────────────

function ToolCallRow({ toolName, args }: { toolName: string; args: unknown }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ padding: "4px 0", maxWidth: 880, margin: "0 auto", width: "100%" }}>
      <button onClick={() => setOpen(!open)} style={S.toolRow}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <Icons.Dot size={7} color="var(--warn)" />
          <Icons.Tool size={13} style={{ color: "var(--fg-subtle)" }} />
          <span className="mono" style={{ fontSize: 12.5, color: "var(--fg)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{toolName}</span>
          <span style={{ color: "var(--fg-subtle)", fontSize: 12 }}>· calling</span>
        </span>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
          <span style={{ transform: open ? "rotate(90deg)" : "none", transition: "transform .15s", color: "var(--fg-subtle)" }}>
            <Icons.Chevron size={13} />
          </span>
        </span>
      </button>
      {open ? (
        <div style={S.toolBody} className="fade-in">
          <div style={S.toolSection}>
            <div style={S.toolSectionLabel}>arguments</div>
            <pre style={S.toolPre}>{JSON.stringify(args ?? {}, null, 2)}</pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ToolResultRow({ content, toolName }: { content: string; toolName?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ padding: "4px 0", maxWidth: 880, margin: "0 auto", width: "100%" }}>
      <button onClick={() => setOpen(!open)} style={S.toolRow}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <Icons.Dot size={7} color="var(--ok)" />
          <Icons.Tool size={13} style={{ color: "var(--fg-subtle)" }} />
          <span className="mono" style={{ fontSize: 12.5, color: "var(--fg)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{toolName ?? "(unnamed)"}</span>
          <span style={{ color: "var(--fg-subtle)", fontSize: 12 }}>· result</span>
        </span>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
          <span style={{ transform: open ? "rotate(90deg)" : "none", transition: "transform .15s", color: "var(--fg-subtle)" }}>
            <Icons.Chevron size={13} />
          </span>
        </span>
      </button>
      {open ? (
        <div style={S.toolBody} className="fade-in">
          <div style={S.toolSection}>
            <div style={S.toolSectionLabel}>result</div>
            <pre style={S.toolPre}>{content}</pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function autosize(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
}

const S: Record<string, CSSProperties> = {
  rowUser: { display: "flex", gap: 10, padding: "10px 0", alignItems: "flex-start", justifyContent: "flex-end" },
  rowAsst: { display: "flex", gap: 10, padding: "10px 0", alignItems: "flex-start", justifyContent: "flex-start" },
  userBubble: {
    padding: "10px 14px",
    background: "var(--accent)", color: "var(--accent-fg)",
    borderRadius: "calc(var(--radius-lg) + 4px)",
    borderTopRightRadius: 6,
    fontSize: 14, lineHeight: 1.55,
    boxShadow: "0 1px 0 color-mix(in oklab, black 10%, transparent)",
    whiteSpace: "pre-wrap", wordBreak: "break-word",
  },
  asstBubble: {
    padding: "12px 16px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "calc(var(--radius-lg) + 4px)",
    borderTopLeftRadius: 6,
    fontSize: 14, lineHeight: 1.6,
    color: "var(--fg)",
  },
  agentDot: {
    width: 16, height: 16, borderRadius: 5,
    background: "var(--accent-soft)", color: "var(--accent)",
    display: "grid", placeItems: "center",
  },
  iconBtnXS: {
    width: 24, height: 24, borderRadius: 6, color: "var(--fg-subtle)",
    display: "inline-flex", alignItems: "center", justifyContent: "center",
  },
  editCard: {
    width: "min(520px, 78vw)",
    padding: "10px 12px",
    border: "1px solid var(--accent)",
    background: "var(--bg-elev)",
    borderRadius: "calc(var(--radius-lg) + 4px)",
    textAlign: "left",
  },
  editInput: {
    width: "100%", border: 0, outline: 0, background: "transparent",
    color: "var(--fg)", resize: "none", fontSize: 14, lineHeight: 1.55, minHeight: 24,
  },
  ghostBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "6px 10px",
    border: "1px solid var(--border)",
    borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    color: "var(--fg-muted)",
    fontSize: 12.5, fontWeight: 500,
  },
  primaryBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "6px 12px",
    background: "var(--accent)", color: "var(--accent-fg)",
    borderRadius: "var(--radius)",
    fontSize: 12.5, fontWeight: 600,
  },
  toolRow: {
    width: "100%",
    display: "flex", alignItems: "center", justifyContent: "space-between",
    padding: "8px 12px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    color: "var(--fg-muted)",
    textAlign: "left",
  },
  toolBody: {
    marginTop: 4,
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    background: "var(--bg-sunken)",
    overflow: "hidden",
  },
  toolSection: { padding: "10px 12px" },
  toolSectionLabel: {
    fontSize: 10.5, textTransform: "uppercase", letterSpacing: 0.6,
    color: "var(--fg-subtle)", marginBottom: 6, fontWeight: 600,
  },
  toolPre: {
    margin: 0,
    fontSize: 12, color: "var(--fg-muted)",
    whiteSpace: "pre-wrap", wordBreak: "break-word",
    lineHeight: 1.55,
  },
};
