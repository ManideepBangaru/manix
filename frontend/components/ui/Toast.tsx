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
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2">
      {items.map((t) => (
        <div
          key={t.id}
          className={`pointer-events-auto rounded-md border px-3 py-2 text-sm shadow ${
            t.kind === "ok"
              ? "border-border bg-bg"
              : "border-red-500/40 bg-red-500/10"
          }`}
        >
          {t.msg}
        </div>
      ))}
    </div>
  );
}
