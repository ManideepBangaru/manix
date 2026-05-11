"use client";

import type { CSSProperties, ReactNode } from "react";

export function AdminShell({ children }: { children: ReactNode }) {
  return (
    <div style={{ flex: 1, overflowY: "auto", background: "var(--bg)" }}>
      <div className="fade-in" style={pageStyle}>{children}</div>
    </div>
  );
}

const pageStyle: CSSProperties = {
  padding: "32px 36px",
  maxWidth: 1080,
  margin: "0 auto",
};

interface PageHeaderProps {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}

export function PageHeader({ title, subtitle, action }: PageHeaderProps) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 24, gap: 16 }}>
      <div>
        <h1 style={{ margin: 0, fontSize: 22, fontWeight: 600, letterSpacing: -0.3 }}>{title}</h1>
        {subtitle ? (
          <p style={{ margin: "4px 0 0", color: "var(--fg-muted)", fontSize: 13.5, maxWidth: 560 }}>{subtitle}</p>
        ) : null}
      </div>
      {action}
    </div>
  );
}
