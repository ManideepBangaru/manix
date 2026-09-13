"use client";

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icons } from "@/components/icons";
import { RouteChip, type RouteOption } from "./RouteChip";

interface Props {
  onSend: (text: string) => void;
  disabled?: boolean;
  /** Cancel the in-flight run. When supplied, the send button becomes Stop. */
  onStop?: () => void;
  /** True while a run is streaming — drives the Stop affordance. */
  running?: boolean;
  /** Routing: bound agent (or null for auto-route) + the menu's options. */
  route?: { id: string; name: string } | null;
  routeOptions?: RouteOption[];
  onRouteChange?: (next: { id: string; name: string } | null) => void;
  routeLocked?: boolean;
}

export function Composer({
  onSend,
  disabled,
  onStop,
  running,
  route = null,
  routeOptions = [],
  onRouteChange,
  routeLocked,
}: Props) {
  const [value, setValue] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);
  const wasDisabled = useRef(false);

  // A disabled <textarea> is blurred by the browser, so the caret was gone the
  // moment a run started and never came back — you had to click the box again
  // to type the next message. Refocus on the disabled -> enabled edge only:
  // focusing on mount would pop the soft keyboard every time the PWA opens.
  useEffect(() => {
    if (wasDisabled.current && !disabled) ref.current?.focus();
    wasDisabled.current = !!disabled;
  }, [disabled]);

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
        placeholder={route ? `Ask ${route.name}…` : "Ask the supervisor anything…"}
        disabled={disabled}
      />
      <div className="rf-composer-bar">
        <div className="left">
          {/* The Attach and slash-command buttons that used to sit here were
              inert — no handler, no feature behind them. Three dead controls in
              one composer teaches people the UI lies, so they are gone until
              they do something. */}
          {onRouteChange ? (
            <RouteChip
              value={route}
              options={routeOptions}
              onChange={onRouteChange}
              locked={routeLocked}
            />
          ) : null}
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
