"use client";

import type { CSSProperties, ReactNode } from "react";
import { Dot } from "@/components/shell/icons";

export function StatusPill({ on }: { on: boolean }) {
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 6,
        fontSize: 11.5,
        fontWeight: 500,
        color: on ? "var(--ok)" : "var(--fg-subtle)",
      }}
    >
      <Dot size={8} color="currentColor" />
      {on ? "Active" : "Inactive"}
    </span>
  );
}

export function Tag({ children, tone }: { children: ReactNode; tone?: "warn" | "default" }) {
  const palette =
    tone === "warn"
      ? { color: "var(--warn)", background: "color-mix(in oklab, var(--warn) 16%, transparent)" }
      : { color: "var(--fg-muted)", background: "color-mix(in oklab, var(--fg) 7%, transparent)" };
  return (
    <span
      className="mono"
      style={{
        fontSize: 10.5,
        padding: "2px 6px",
        borderRadius: 4,
        letterSpacing: 0.3,
        ...palette,
      }}
    >
      {children}
    </span>
  );
}

export function Chip({ children, active }: { children: ReactNode; active?: boolean }) {
  return (
    <button
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 6,
        padding: "5px 11px",
        border: "1px solid var(--border-soft)",
        borderRadius: 999,
        fontSize: 12,
        color: active ? "var(--fg)" : "var(--fg-muted)",
        background: active ? "var(--bg-elev)" : "transparent",
        borderColor: active ? "var(--border)" : "var(--border-soft)",
      }}
    >
      {children}
    </button>
  );
}

export function Switch({
  label,
  hint,
  on,
  onChange,
}: {
  label: string;
  hint?: string;
  on: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div style={switchRow}>
      <div>
        <div style={{ fontSize: 13, fontWeight: 500 }}>{label}</div>
        {hint ? <div style={{ marginTop: 2, fontSize: 11.5, color: "var(--fg-subtle)" }}>{hint}</div> : null}
      </div>
      <button
        onClick={() => onChange(!on)}
        style={{
          width: 36,
          height: 20,
          borderRadius: 12,
          background: on ? "var(--accent)" : "color-mix(in oklab, var(--fg) 18%, transparent)",
          position: "relative",
          transition: "background .15s",
          flexShrink: 0,
        }}
        aria-pressed={on}
      >
        <span
          style={{
            position: "absolute",
            top: 2,
            left: on ? 18 : 2,
            width: 16,
            height: 16,
            borderRadius: 999,
            background: "white",
            transition: "left .15s",
            boxShadow: "0 1px 3px rgba(0,0,0,.2)",
          }}
        />
      </button>
    </div>
  );
}

const switchRow: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "flex-start",
  gap: 16,
  padding: "12px 14px",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
  marginBottom: 16,
};
