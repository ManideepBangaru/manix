"use client";

import type { CSSProperties, ReactNode } from "react";
import { Icons } from "@/components/icons";

export const inputStyle: CSSProperties = {
  width: "100%",
  padding: "8px 11px",
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  fontSize: 13,
  color: "var(--fg)",
  outline: 0,
  fontFamily: "inherit",
};

export const primaryBtnStyle: CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6,
  padding: "8px 14px",
  background: "var(--accent)", color: "var(--accent-fg)",
  borderRadius: "var(--radius)",
  fontSize: 13, fontWeight: 600,
};

export const ghostBtnStyle: CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6,
  padding: "7px 12px",
  border: "1px solid var(--border)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
  color: "var(--fg-muted)",
  fontSize: 13,
};

export const dangerBtnStyle: CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6,
  padding: "7px 12px",
  border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
  color: "var(--err)",
  borderRadius: "var(--radius)",
  fontSize: 12.5, fontWeight: 500,
  background: "transparent",
};

// Legacy class names kept for components not migrated to inline styles.
export const inputCls =
  "w-full rounded-md border border-border bg-bg-elev px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-accent";
export const buttonCls =
  "rounded-md bg-accent px-4 py-2 text-sm font-medium text-accent-fg disabled:opacity-50";
export const ghostBtnCls =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-bg-elev";

interface FieldProps {
  label: string;
  hint?: string;
  children: ReactNode;
}

export function Field({ label, hint, children }: FieldProps) {
  return (
    <label style={{ display: "block", marginBottom: 16 }}>
      <span style={{ fontSize: 12.5, fontWeight: 500, color: "var(--fg)" }}>{label}</span>
      <div style={{ marginTop: 6 }}>{children}</div>
      {hint ? <span style={{ display: "block", marginTop: 5, fontSize: 11.5, color: "var(--fg-subtle)" }}>{hint}</span> : null}
    </label>
  );
}

export function Select({
  value, onChange, children, mono,
}: {
  value?: string;
  onChange?: (v: string) => void;
  children: ReactNode;
  mono?: boolean;
}) {
  return (
    <div style={{ position: "relative" }}>
      <select
        value={value}
        onChange={onChange ? (e) => onChange(e.target.value) : undefined}
        style={{ ...inputStyle, appearance: "none", paddingRight: 30, fontFamily: mono ? "var(--font-mono)" : "inherit" }}
      >
        {children}
      </select>
      <Icons.ChevronD
        size={13}
        style={{
          position: "absolute", right: 10, top: "50%",
          transform: "translateY(-50%)", pointerEvents: "none",
          color: "var(--fg-subtle)",
        }}
      />
    </div>
  );
}

export function Switch({
  label, hint, on, onChange,
}: {
  label: string;
  hint?: string;
  on: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div style={{
      display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16,
      padding: "12px 14px",
      border: "1px solid var(--border-soft)",
      borderRadius: "var(--radius)",
      background: "var(--bg-elev)",
      marginBottom: 16,
    }}>
      <div>
        <div style={{ fontSize: 13, fontWeight: 500 }}>{label}</div>
        {hint ? <div style={{ marginTop: 2, fontSize: 11.5, color: "var(--fg-subtle)" }}>{hint}</div> : null}
      </div>
      <button
        type="button"
        onClick={() => onChange(!on)}
        style={{
          width: 36, height: 20, borderRadius: 12,
          background: on ? "var(--accent)" : "color-mix(in oklab, var(--fg) 18%, transparent)",
          position: "relative", transition: "background .15s",
          flexShrink: 0,
        }}
      >
        <span style={{
          position: "absolute", top: 2, left: on ? 18 : 2,
          width: 16, height: 16, borderRadius: 999,
          background: "white",
          transition: "left .15s",
          boxShadow: "0 1px 3px rgba(0,0,0,.2)",
        }} />
      </button>
    </div>
  );
}

export function PageHeader({
  title, subtitle, action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 24, gap: 16 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 22, fontWeight: 600, letterSpacing: -0.3 }}>{title}</h1>
        {subtitle ? <p style={{ margin: "4px 0 0", color: "var(--fg-muted)", fontSize: 13.5, maxWidth: 560 }}>{subtitle}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function Tag({ children, tone }: { children: ReactNode; tone?: "warn" | "default" }) {
  const colors = tone === "warn"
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
        ...colors,
      }}
    >
      {children}
    </span>
  );
}

export function StatusPill({ on }: { on: boolean }) {
  return (
    <span
      style={{
        display: "inline-flex", alignItems: "center", gap: 6,
        fontSize: 11.5, fontWeight: 500,
        color: on ? "var(--ok)" : "var(--fg-subtle)",
      }}
    >
      <Icons.Dot size={8} color="currentColor" />
      {on ? "Active" : "Inactive"}
    </span>
  );
}

export const pageStyle: CSSProperties = {
  padding: "32px 36px",
  maxWidth: 1080,
  margin: "0 auto",
  width: "100%",
  flex: 1,
  overflowY: "auto",
};

export function Chip({
  children, active, onClick,
}: {
  children: ReactNode;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        display: "inline-flex", alignItems: "center", gap: 6,
        padding: "5px 11px",
        border: "1px solid var(--border-soft)",
        borderRadius: 999,
        fontSize: 12, color: "var(--fg-muted)",
        ...(active ? { background: "var(--bg-elev)", color: "var(--fg)", borderColor: "var(--border)" } : null),
      }}
    >
      {children}
    </button>
  );
}
