"use client";

import { useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent } from "react";
import { Icons } from "@/components/icons";

interface Props {
  onSend: (text: string) => void;
  disabled?: boolean;
}

export function Composer({ onSend, disabled }: Props) {
  const [value, setValue] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);

  function grow() {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 220) + "px";
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const text = value.trim();
    if (!text || disabled) return;
    onSend(text);
    setValue("");
    requestAnimationFrame(grow);
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit(e);
    }
  }

  return (
    <form onSubmit={submit} style={S.wrap}>
      <div style={S.composer}>
        <div style={S.top}>
          <textarea
            ref={ref}
            value={value}
            onChange={(e) => { setValue(e.target.value); grow(); }}
            onKeyDown={onKey}
            rows={1}
            placeholder="Ask the supervisor anything…"
            style={S.input}
            disabled={disabled}
          />
        </div>
        <div style={S.bar}>
          <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
            <button type="button" style={S.iconBtn} title="Attach"><Icons.Clip size={15} /></button>
            <button type="button" style={S.iconBtn} title="Slash command"><Icons.Bolt size={15} /></button>
            <div style={S.routeChip}>
              <Icons.Sparkle size={11} />
              <span>auto-route</span>
              <Icons.ChevronD size={11} />
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
              <kbd style={S.kbd}>⏎</kbd> send · <kbd style={S.kbd}>⇧⏎</kbd> newline
            </span>
            <button
              type="submit"
              disabled={disabled || !value.trim()}
              style={{ ...S.primaryBtn, opacity: value.trim() && !disabled ? 1 : 0.5 }}
            >
              <Icons.Send size={14} /> Send
            </button>
          </div>
        </div>
      </div>
    </form>
  );
}

const S: Record<string, CSSProperties> = {
  wrap: {
    position: "sticky", bottom: 0,
    padding: "12px 0 16px",
    background: "linear-gradient(180deg, transparent, var(--bg) 40%)",
  },
  composer: {
    border: "1px solid var(--border)",
    background: "var(--bg-elev)",
    borderRadius: "var(--radius-lg)",
    boxShadow: "0 4px 16px -8px color-mix(in oklab, black 30%, transparent)",
    overflow: "hidden",
  },
  top: { padding: "12px 14px 6px" },
  input: {
    width: "100%", resize: "none", border: 0, outline: 0,
    background: "transparent", color: "var(--fg)",
    fontSize: 14, lineHeight: 1.55, minHeight: 24,
  },
  bar: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    padding: "6px 10px 8px",
    borderTop: "1px solid var(--border-soft)",
  },
  routeChip: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "4px 8px",
    borderRadius: 999,
    color: "var(--accent)", fontSize: 11.5, fontWeight: 500,
    background: "var(--accent-soft)",
  },
  iconBtn: {
    width: 28, height: 28, borderRadius: 7, color: "var(--fg-muted)",
    display: "inline-flex", alignItems: "center", justifyContent: "center",
  },
  primaryBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "7px 14px",
    background: "var(--accent)", color: "var(--accent-fg)",
    borderRadius: "var(--radius)",
    fontSize: 13, fontWeight: 600,
  },
  kbd: {
    display: "inline-block",
    padding: "0px 5px",
    border: "1px solid var(--border-soft)",
    borderRadius: 4,
    background: "var(--bg-sunken)",
    fontSize: 10,
  },
};
