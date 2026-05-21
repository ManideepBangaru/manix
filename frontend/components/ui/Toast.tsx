"use client";

import { useEffect, useState } from "react";

let pushExternal: ((msg: string, kind?: "ok" | "err") => void) | null = null;

export function toast(msg: string, kind: "ok" | "err" = "ok") {
  pushExternal?.(msg, kind);
}

export function ToastHost() {
  const [items, setItems] = useState<{ id: number; msg: string; kind: "ok" | "err" }[]>([]);
  useEffect(() => {
    pushExternal = (msg, kind = "ok") => {
      const id = Date.now() + Math.random();
      setItems((prev) => [...prev, { id, msg, kind }]);
      setTimeout(() => setItems((prev) => prev.filter((t) => t.id !== id)), 3500);
    };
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
              ? "1px solid var(--border)"
              : "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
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
