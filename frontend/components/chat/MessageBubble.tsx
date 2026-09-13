"use client";

import { memo, useEffect, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Icons } from "@/components/icons";
import { useIsMobile } from "@/lib/useMediaQuery";
import { tokenize } from "./highlight";

export interface DisplayMessage {
  id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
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
  isFresh?: boolean;
  isStreaming?: boolean;
}

function MessageBubbleImpl({ msg, onEdit, siblings, disableEdit, isFresh, isStreaming }: Props) {
  if (msg.role === "tool" || msg.role === "system") return null;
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
  return <AssistantBubble content={msg.content} isFresh={!!isFresh} isStreaming={!!isStreaming} />;
}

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
  // No hover on touch — reveal the edit/branch actions unconditionally on mobile.
  const isMobile = useIsMobile();
  const showActions = hover || isMobile;
  const taRef = useRef<HTMLTextAreaElement>(null);

  // Focus and place the caret once, when the editor opens.
  //
  // `draft.length` used to be a dependency, so every keystroke that changed the
  // length re-ran this and slammed the caret to the end — editing a word in the
  // middle of a message was impossible. Autosizing still needs to follow the
  // text, so that part keeps its own effect below.
  useEffect(() => {
    if (editing && taRef.current) {
      taRef.current.focus();
      taRef.current.setSelectionRange(draft.length, draft.length);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);

  useEffect(() => {
    if (editing && taRef.current) autosize(taRef.current);
  }, [editing, draft]);

  async function save() {
    if (!onEdit) return;
    const next = draft.trim();
    if (!next || next === content) { setEditing(false); return; }
    setSaving(true);
    try { await onEdit(next); setEditing(false); }
    finally { setSaving(false); }
  }

  return (
    <div
      className="rf-msg-row user"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, maxWidth: "78%" }}>
        {editing ? (
          <div
            style={{
              width: "min(520px, 78vw)",
              padding: "10px 12px",
              border: "1px solid var(--accent)",
              background: "var(--bg-elev)",
              borderRadius: "16px 16px 4px 16px",
              boxShadow: "0 0 0 3px var(--accent-soft)",
            }}
          >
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
              style={{
                width: "100%", border: 0, outline: 0, background: "transparent",
                color: "var(--fg)", resize: "none", fontSize: "var(--t-base)", lineHeight: 1.55,
                minHeight: 22, fontFamily: "inherit",
              }}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginTop: 8 }}>
              <button className="rf-ghost-btn" onClick={() => { setDraft(content); setEditing(false); }} disabled={saving}>Cancel</button>
              <button className="rf-primary-btn" onClick={save} disabled={saving || !draft.trim()}>
                {saving ? "Sending…" : "Send"}
              </button>
            </div>
          </div>
        ) : (
          <div className="rf-bubble-user">{content}</div>
        )}

        <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 8, minHeight: 22 }}>
          {onEdit && !editing ? (
            <div style={{
              display: "flex", gap: 2,
              opacity: showActions ? 1 : 0,
              transform: showActions ? "translateY(0)" : "translateY(-2px)",
              transition: "opacity .15s, transform .15s",
            }}>
              <button
                className="rf-icon-btn"
                onClick={() => { setDraft(content); setEditing(true); }}
                disabled={disabled}
                title="Edit / branch"
                style={{ width: 24, height: 24 }}
              >
                <Icons.Edit size={13} />
              </button>
              <button
                className="rf-icon-btn"
                onClick={() => navigator.clipboard?.writeText(content).catch(() => undefined)}
                title="Copy"
                style={{ width: 24, height: 24 }}
              >
                <Icons.Copy size={13} />
              </button>
            </div>
          ) : null}
          {siblings && siblings.total > 1 && !editing ? <BranchNav b={siblings} /> : null}
        </div>
      </div>
    </div>
  );
}

function BranchNav({ b }: { b: SiblingNav }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11.5, color: "var(--fg-subtle)" }}>
      <button
        className="rf-icon-btn"
        style={{ width: 24, height: 24 }}
        onClick={b.onPrev}
        disabled={!b.onPrev}
        aria-label="Previous branch"
      >
        <Icons.Chevron size={12} style={{ transform: "rotate(180deg)" }} />
      </button>
      <span className="mono" style={{ minWidth: 32, textAlign: "center" }}>{b.index} / {b.total}</span>
      <button
        className="rf-icon-btn"
        style={{ width: 24, height: 24 }}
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

function AssistantBubble({
  content,
  isFresh,
  isStreaming,
}: {
  content: string;
  isFresh: boolean;
  isStreaming: boolean;
}) {
  // CSS reveal, not a JS typewriter.
  //
  // The old implementation re-rendered ReactMarkdown over the *whole* document
  // every 16 ms — roughly 60 full markdown re-parses a second, ~1250 of them
  // for a 5k-character answer. It also had to be suppressed whenever the reply
  // was genuinely streaming, which is where the two-mode gate and the
  // `seenAtLoadRef` bookkeeping in Chat came from. Markdown is now parsed once
  // and the reveal is a compositor-only animation.
  const showCaret = isStreaming;
  return (
    <div className="rf-msg-row asst">
      <div className="rf-asst-wrap">
        <div className="rf-asst-head">
          <span className="rf-asst-dot"><Icons.Sparkle size={10} /></span>
          <strong style={{ color: "var(--fg-muted)", fontWeight: 500 }}>Assistant</strong>
          <span style={{ color: "var(--fg-faint)" }}>·</span>
          <span style={{ color: "var(--fg-faint)", fontSize: 11 }}>just now</span>
        </div>
        <div className="rf-bubble-asst">
          <div
            className={showCaret ? "markdown markdown-streaming" : "markdown"}
            data-fresh={isFresh && !isStreaming ? "" : undefined}
          >
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD_COMPONENTS}>
              {content || ""}
            </ReactMarkdown>
          </div>
        </div>
        <div className="rf-asst-actions">
          <button
            className="rf-icon-btn"
            style={{ width: 24, height: 24 }}
            title="Copy"
            onClick={() => navigator.clipboard?.writeText(content).catch(() => undefined)}
          >
            <Icons.Copy size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}

function autosize(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
}

/**
 * Memoised: the transcript re-renders on every throttled stream tick and on the
 * Activity Panel's 100ms elapsed-time interval, and each bubble re-parses its
 * markdown when it does. Nothing here depends on anything but its props, so the
 * default shallow compare is exactly right — the only reference-typed props are
 * `siblings` (now a stable Map lookup in Chat) and the `onEdit` closure.
 */
/**
 * Markdown element overrides.
 *
 * Links come from model output, i.e. from whatever the web handed a research
 * sub-agent, so they leave this origin: `target="_blank"` keeps the
 * conversation, and `rel="noopener noreferrer"` is what stops the opened page
 * reaching back through `window.opener` and reading or navigating this one.
 * Modern browsers imply `noopener` for `target="_blank"`, but the referrer half
 * is not implied and older engines do not imply either.
 *
 * Fenced blocks are highlighted by `./highlight`, which is ~120 lines and no
 * dependency — see the note there on why not `highlight.js`. Tokens become
 * React elements, never an HTML string, so a tokeniser bug is cosmetic and
 * can never be an injection. Inline code is left alone: colouring a
 * three-character `foo` mid-sentence is noise.
 */
const MD_COMPONENTS = {
  a: ({ href, children }: { href?: string; children?: ReactNode }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  code: ({ className, children }: { className?: string; children?: ReactNode }) => {
    const lang = /language-([\w+#-]+)/.exec(className ?? "")?.[1];
    // No language fence, or content that isn't a plain string (shouldn't
    // happen, but `children` is typed loosely): render unchanged.
    if (!lang || typeof children !== "string") {
      return <code className={className}>{children}</code>;
    }
    return (
      <code className={className} data-lang={lang}>
        {tokenize(children, lang).map((t, i) =>
          t.kind === "plain" ? (
            t.text
          ) : (
            <span key={i} data-tok={t.kind}>
              {t.text}
            </span>
          ),
        )}
      </code>
    );
  },
};

export const MessageBubble = memo(MessageBubbleImpl);
