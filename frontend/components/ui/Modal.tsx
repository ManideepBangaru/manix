"use client";

import { useEffect, type ReactNode } from "react";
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
  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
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
      <div className="rf-modal" style={{ maxWidth: width }} role="dialog" aria-modal="true">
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
