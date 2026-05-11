"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { AdminShell, PageHeader } from "@/components/admin/AdminShell";
import { Icons } from "@/components/shell/icons";
import { primaryBtnStyle } from "@/components/ui/Field";
import { listSkills, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function SkillsPage() {
  const [skills, setSkills] = useState<Skill[] | null>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    listSkills().then(setSkills).catch((e) => toast(String(e), "err"));
  }, []);

  const filtered = useMemo(() => {
    if (!skills) return null;
    const ql = q.toLowerCase();
    return skills.filter((s) => `${s.name} ${s.description}`.toLowerCase().includes(ql));
  }, [skills, q]);

  return (
    <AdminShell>
      <PageHeader
        title="Skills"
        subtitle="Tools your agents can call. Versioned, scoped, and optionally gated by approvals."
        action={
          <Link href="/skills/new" style={primaryBtnStyle}>
            <Icons.Plus size={14} /> New skill
          </Link>
        }
      />

      <div style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 16, flexWrap: "wrap" }}>
        <div style={searchWrap}>
          <Icons.Search size={13} />
          <input
            placeholder="Search skills…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={searchInput}
          />
        </div>
      </div>

      {skills === null ? (
        <div className="shimmer" style={{ height: 220 }} />
      ) : filtered && filtered.length === 0 ? (
        <p style={{ color: "var(--fg-subtle)", fontSize: 13 }}>{q ? "No matches." : "No skills yet."}</p>
      ) : (
        <div style={table}>
          <div style={thead}>
            <span>Name</span>
            <span>Description</span>
            <span style={{ textAlign: "right" }}>Version</span>
          </div>
          {filtered!.map((s, idx) => (
            <Link
              key={s.id}
              href={`/skills/${s.id}`}
              style={{ ...row, borderBottom: idx === filtered!.length - 1 ? 0 : "1px solid var(--border-soft)" }}
            >
              <span style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                <span style={skillIcon}>
                  <Icons.Skill size={13} />
                </span>
                <span className="mono" style={{ fontWeight: 500, color: "var(--fg)" }}>{s.name}</span>
              </span>
              <span style={descCell}>{s.description}</span>
              <span className="mono" style={{ color: "var(--fg-muted)", textAlign: "right", fontSize: 12.5 }}>
                v{s.version}
              </span>
            </Link>
          ))}
        </div>
      )}
    </AdminShell>
  );
}

const searchWrap: CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 8,
  padding: "6px 10px",
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  color: "var(--fg-subtle)",
  flex: "1 1 240px",
  minWidth: 220,
  maxWidth: 320,
};
const searchInput: CSSProperties = {
  background: "transparent",
  border: 0,
  outline: 0,
  color: "var(--fg)",
  fontSize: 13,
  flex: 1,
};
const table: CSSProperties = {
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius-lg)",
  overflow: "hidden",
  background: "var(--bg-elev)",
};
const thead: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "1.6fr 2.8fr 0.6fr",
  padding: "10px 16px",
  background: "var(--bg-sunken)",
  borderBottom: "1px solid var(--border-soft)",
  fontSize: 11,
  fontWeight: 600,
  color: "var(--fg-subtle)",
  textTransform: "uppercase",
  letterSpacing: 0.6,
  gap: 12,
};
const row: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "1.6fr 2.8fr 0.6fr",
  alignItems: "center",
  gap: 12,
  padding: "12px 16px",
  textAlign: "left",
  color: "var(--fg-muted)",
  fontSize: 13,
};
const skillIcon: CSSProperties = {
  width: 26,
  height: 26,
  borderRadius: 7,
  background: "var(--accent-soft)",
  color: "var(--accent)",
  display: "grid",
  placeItems: "center",
  flexShrink: 0,
};
const descCell: CSSProperties = {
  fontSize: 12.5,
  color: "var(--fg-muted)",
  overflow: "hidden",
  textOverflow: "ellipsis",
  whiteSpace: "nowrap",
};
