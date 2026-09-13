"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { Icons } from "@/components/icons";

/**
 * Minimal modal overlay. Click-outside + Escape close, body-scroll lock while
 * open. Reuses the `.rf-modal-back` / `.rf-modal` classes (see globals.css),
 * cloned from the command-palette overlay.
 */
export function Modal({
  open,
  onClose,
  title,
  children,
  width = 640,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  width?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);

  // Focus is its own effect, keyed ONLY on `open`. Callers pass an inline
  // arrow for `onClose`, so the listener effect below re-runs on every parent
  // render — and moving focus in that one would yank it back to the dialog
  // from whatever the user had just tabbed to.
  useEffect(() => {
    if (!open) return;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    return () => previouslyFocused?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    // Keep Tab inside the dialog. `aria-modal` tells assistive tech the rest
    // of the page is inert but does nothing to the browser's own focus order —
    // without this, Tab walked straight out into the page behind the overlay,
    // which the user cannot see or click.
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== "Tab" || !ref.current) return;
      const focusable = ref.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || active === ref.current)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="rf-modal-back"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="rf-modal"
        style={{ maxWidth: width }}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        ref={ref}
      >
        <div className="rf-modal-head">
          <h3 style={{ margin: 0, fontSize: 15 }}>{title}</h3>
          <button className="rf-icon-btn" onClick={onClose} aria-label="Close">
            <Icons.X size={15} />
          </button>
        </div>
        <div className="rf-modal-body">{children}</div>
      </div>
    </div>
  );
}
