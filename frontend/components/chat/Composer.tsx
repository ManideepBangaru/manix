"use client";

import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icons } from "@/components/icons";

interface Props {
  onSend: (text: string) => void;
  disabled?: boolean;
  /** Cancel the in-flight run. When supplied, the send button becomes Stop. */
  onStop?: () => void;
  /** True while a run is streaming — drives the Stop affordance. */
  running?: boolean;
}

export function Composer({ onSend, disabled, onStop, running }: Props) {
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
    <form onSubmit={submit} className="rf-composer">
      <textarea
        ref={ref}
        value={value}
        onChange={(e) => { setValue(e.target.value); grow(); }}
        onKeyDown={onKey}
        rows={1}
        placeholder="Ask the supervisor anything…"
        disabled={disabled}
      />
      <div className="rf-composer-bar">
        <div className="left">
          <button type="button" className="rf-icon-btn" title="Attach"><Icons.Clip size={15} /></button>
          <button type="button" className="rf-icon-btn" title="Slash command"><Icons.Bolt size={15} /></button>
          <span className="rf-route-chip">
            <Icons.Sparkle size={11} />
            auto-route
            <Icons.ChevronD size={11} />
          </span>
        </div>
        <div className="right">
          <span className="rf-kbd-row">
            <kbd>⏎</kbd> send <span style={{ opacity: .5 }}>·</span> <kbd>⇧⏎</kbd> newline
          </span>
          {/* While a run streams, the primary action is Stop, not Send. There
              was previously no way to cancel: the composer simply went dead
              for the duration, so a wedged run could only be escaped by
              reloading. */}
          {running && onStop ? (
            <button
              type="button"
              className="rf-send-btn"
              onClick={onStop}
              title="Stop generating"
            >
              <Icons.Square size={12} /> Stop
            </button>
          ) : (
            <button
              type="submit"
              className="rf-send-btn"
              disabled={disabled || !value.trim()}
              aria-disabled={disabled || !value.trim()}
            >
              <Icons.Send size={14} /> Send
            </button>
          )}
        </div>
      </div>
    </form>
  );
}
