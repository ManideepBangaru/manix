"use client";

import { useEffect, useState } from "react";

type Kind = "ok" | "err";

let pushExternal: ((msg: string, kind?: Kind) => void) | null = null;
// Anything raised before the host mounts — a failed fetch in a page's first
// effect is the common case, and those fired into `?.()` and vanished. The
// user saw nothing at all, which is worse than a late toast.
const pending: { msg: string; kind: Kind }[] = [];

export function toast(msg: string, kind: Kind = "ok") {
  if (pushExternal) pushExternal(msg, kind);
  else pending.push({ msg, kind });
}

export function ToastHost() {
  const [items, setItems] = useState<{ id: number; msg: string; kind: Kind }[]>([]);
  useEffect(() => {
    pushExternal = (msg, kind = "ok") => {
      const id = Date.now() + Math.random();
      setItems((prev) => [...prev, { id, msg, kind }]);
      setTimeout(() => setItems((prev) => prev.filter((t) => t.id !== id)), 3500);
    };
    while (pending.length) {
      const queued = pending.shift();
      if (queued) pushExternal(queued.msg, queued.kind);
    }
    return () => { pushExternal = null; };
  }, []);
  return (
    <div
      style={{
        position: "fixed", bottom: 16, right: 16, zIndex: 50,
        display: "flex", flexDirection: "column", gap: 8,
        pointerEvents: "none",
      }}
    >
      {items.map((t) => (
        <div
          key={t.id}
          style={{
            pointerEvents: "auto",
            padding: "9px 14px",
            borderRadius: "var(--radius)",
            fontSize: 13,
            border: t.kind === "ok"
              ? "1px solid var(--line)"
              : "1px solid color-mix(in oklab, var(--err) 40%, var(--line))",
            background: t.kind === "ok"
              ? "var(--bg-elev)"
              : "color-mix(in oklab, var(--err) 12%, var(--bg-elev))",
            color: t.kind === "ok" ? "var(--fg)" : "var(--err)",
            boxShadow: "0 8px 24px -10px color-mix(in oklab, black 30%, transparent)",
          }}
        >
          {t.msg}
        </div>
      ))}
    </div>
  );
}
