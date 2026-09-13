"use client";

import { useEffect, useRef, useState } from "react";
import { Icons } from "@/components/icons";

export interface RouteOption {
  id: string;
  name: string;
  description?: string;
}

interface Props {
  /** Currently bound agent, or null for auto-route. */
  value: { id: string; name: string } | null;
  options: RouteOption[];
  onChange: (next: { id: string; name: string } | null) => void;
  /** Locked once the thread has a message — see the note in Chat. */
  locked?: boolean;
}

/**
 * The composer's routing control.
 *
 * The chip already existed as a styled but completely inert `<span>` — sparkle,
 * the word "auto-route", and a chevron implying a menu that was never there,
 * alongside two other dead buttons. This makes it real without changing the
 * visual language, which was already decided.
 */
export function RouteChip({ value, options, onChange, locked }: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onDocClick(e: MouseEvent) {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const label = value ? value.name : "auto-route";
  const title = locked
    ? "A thread stays with the agent it started on — start a new chat to switch"
    : "Choose who answers";

  return (
    <div className="rf-route-wrap" ref={rootRef}>
      <button
        type="button"
        className="rf-route-chip"
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={locked}
        title={title}
        onClick={() => setOpen((v) => !v)}
      >
        <Icons.Sparkle size={11} />
        {label}
        {locked ? null : <Icons.ChevronD size={11} />}
      </button>

      {/* Always mounted, toggled by `data-open`, so the menu can animate in BOTH
          directions off one CSS transition. Conditional rendering gives you an
          entry animation and an instant, jarring close, or a second piece of
          state to hold the exit open. `visibility` carries the closed state, so
          the items stay out of the tab order and the accessibility tree
          without `inert`. */}
      <div className="rf-route-menu" role="listbox" data-open={open ? "" : undefined}>
          <button
            type="button"
            role="option"
            aria-selected={value === null}
            className="rf-route-item"
            data-active={value === null ? "" : undefined}
            onClick={() => {
              onChange(null);
              setOpen(false);
            }}
          >
            <span className="name">
              <Icons.Sparkle size={11} /> Auto-route
            </span>
            <span className="sub">The supervisor picks and can run several in parallel</span>
          </button>

          {options.length === 0 ? (
            <div className="rf-route-empty">No agents yet — create one first.</div>
          ) : null}

          {options.map((o) => (
            <button
              key={o.id}
              type="button"
              role="option"
              aria-selected={value?.id === o.id}
              className="rf-route-item"
              data-active={value?.id === o.id ? "" : undefined}
              onClick={() => {
                onChange({ id: o.id, name: o.name });
                setOpen(false);
              }}
            >
              <span className="name">{o.name}</span>
              {o.description ? <span className="sub">{o.description}</span> : null}
            </button>
          ))}
      </div>
    </div>
  );
}
