"use client";

import type { CSSProperties, ReactNode } from "react";

interface Props {
  label: string;
  hint?: string;
  children: ReactNode;
}

export function Field({ label, hint, children }: Props) {
  return (
    <label style={{ display: "block", marginBottom: 16 }}>
      <span style={{ fontSize: 12.5, fontWeight: 500, color: "var(--fg)" }}>{label}</span>
      <div style={{ marginTop: 6 }}>{children}</div>
      {hint ? (
        <span style={{ display: "block", marginTop: 5, fontSize: 11.5, color: "var(--fg-subtle)" }}>{hint}</span>
      ) : null}
    </label>
  );
}

export const inputStyle: CSSProperties = {
  width: "100%",
  padding: "8px 11px",
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  fontSize: 13,
  color: "var(--fg)",
  outline: 0,
};

export const primaryBtnStyle: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "8px 14px",
  background: "var(--accent)",
  color: "var(--accent-fg)",
  borderRadius: "var(--radius)",
  fontSize: 13,
  fontWeight: 600,
};

export const ghostBtnStyle: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "7px 12px",
  border: "1px solid var(--border)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
  color: "var(--fg-muted)",
  fontSize: 13,
};

export const dangerBtnStyle: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "6px 10px",
  border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
  color: "var(--err)",
  borderRadius: "var(--radius)",
  fontSize: 12.5,
  fontWeight: 500,
  background: "transparent",
};

// Tailwind shims kept for files that still use the className API.
export const inputCls =
  "w-full rounded-[8px] border border-[var(--border-soft)] bg-[var(--bg-elev)] px-3 py-2 text-sm text-[var(--fg)] outline-none focus:border-[var(--accent)]";

export const buttonCls =
  "inline-flex items-center gap-1.5 rounded-[8px] bg-[var(--accent)] px-4 py-2 text-sm font-semibold text-[var(--accent-fg)] disabled:opacity-50";

export const ghostBtnCls =
  "inline-flex items-center gap-1.5 rounded-[8px] border border-[var(--border)] bg-[var(--bg-elev)] px-3 py-1.5 text-sm text-[var(--fg-muted)] hover:bg-[color-mix(in_oklab,var(--fg)_5%,var(--bg-elev))]";
