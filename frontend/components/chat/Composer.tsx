"use client";

import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icons } from "@/components/shell/icons";
import { CS } from "./styles";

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
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const text = value.trim();
    if (!text || disabled) return;
    onSend(text);
    setValue("");
    if (ref.current) ref.current.style.height = "auto";
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit(e);
    }
  }

  return (
    <form onSubmit={submit} style={CS.composerWrap}>
      <div style={CS.composer}>
        <div style={CS.composerTop}>
          <textarea
            ref={ref}
            value={value}
            onChange={(e) => {
              setValue(e.target.value);
              grow();
            }}
            onKeyDown={onKey}
            rows={1}
            placeholder="Ask the supervisor anything…"
            disabled={disabled}
            style={CS.composerInput}
          />
        </div>
        <div style={CS.composerBar}>
          <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
            <button type="button" style={CS.iconBtn} title="Attach" aria-label="Attach">
              <Icons.Clip size={15} />
            </button>
            <button type="button" style={CS.iconBtn} title="Slash command" aria-label="Slash command">
              <Icons.Bolt size={15} />
            </button>
            <div style={CS.routeChip}>
              <Icons.Sparkle size={11} />
              <span>auto-route</span>
              <Icons.ChevronD size={11} />
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
              <kbd style={CS.kbd}>⏎</kbd> send · <kbd style={CS.kbd}>⇧⏎</kbd> newline
            </span>
            <button
              type="submit"
              disabled={disabled || !value.trim()}
              style={{ ...CS.primaryBtn, opacity: value.trim() && !disabled ? 1 : 0.5 }}
            >
              <Icons.Send size={14} /> Send
            </button>
          </div>
        </div>
      </div>
    </form>
  );
}
