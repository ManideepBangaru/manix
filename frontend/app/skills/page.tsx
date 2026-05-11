"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import {
  PageHeader,
  pageStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { listSkills, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function SkillsPage() {
  const [skills, setSkills] = useState<Skill[] | null>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    listSkills().then(setSkills).catch((e) => toast(String(e), "err"));
  }, []);

  const list = useMemo(
    () => (skills ?? []).filter((s) =>
      `${s.name} ${s.description}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [skills, q],
  );

  return (
    <AdminShell>
      <div style={pageStyle}>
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
          <div style={{
            display: "flex", alignItems: "center", gap: 8,
            padding: "6px 10px",
            background: "var(--bg-elev)",
            border: "1px solid var(--border-soft)",
            borderRadius: "var(--radius)",
            color: "var(--fg-subtle)",
            flex: "1 1 240px", minWidth: 220, maxWidth: 320,
          }}>
            <Icons.Search size={13} />
            <input
              placeholder="Search skills…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              style={{ background: "transparent", border: 0, outline: 0, color: "var(--fg)", fontSize: 13, flex: 1 }}
            />
          </div>
        </div>

        <div style={tableStyle}>
          <div style={theadStyle}>
            <span>Name</span>
            <span>Description</span>
            <span style={{ textAlign: "right" }}>Version</span>
          </div>
          {skills === null ? (
            [0, 1, 2].map((i) => (
              <div key={i} style={{ padding: "12px 16px" }}>
                <div className="skeleton" style={{ height: 18 }} />
              </div>
            ))
          ) : list.length === 0 ? (
            <div style={{ padding: 16, fontSize: 13, color: "var(--fg-muted)" }}>
              {q ? "No matches." : "No skills yet."}
            </div>
          ) : (
            list.map((s) => (
              <Link key={s.id} href={`/skills/${s.id}`} style={rowStyle}>
                <span style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                  <span style={skillIconStyle}><Icons.Skill size={13} /></span>
                  <span className="mono" style={{ fontWeight: 500, color: "var(--fg)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.name}</span>
                </span>
                <span style={{ fontSize: 12.5, color: "var(--fg-muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {s.description}
                </span>
                <span className="mono" style={{ color: "var(--fg-muted)", textAlign: "right", fontSize: 12.5 }}>
                  v{s.version}
                </span>
              </Link>
            ))
          )}
        </div>
      </div>
    </AdminShell>
  );
}

const tableStyle: CSSProperties = {
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius-lg)",
  overflow: "hidden",
  background: "var(--bg-elev)",
};

const theadStyle: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "1.4fr 3fr 0.6fr",
  padding: "10px 16px",
  background: "var(--bg-sunken)",
  borderBottom: "1px solid var(--border-soft)",
  fontSize: 11, fontWeight: 600,
  color: "var(--fg-subtle)",
  textTransform: "uppercase", letterSpacing: 0.6,
};

const rowStyle: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "1.4fr 3fr 0.6fr",
  alignItems: "center",
  gap: 12,
  padding: "12px 16px",
  borderBottom: "1px solid var(--border-soft)",
  textAlign: "left",
  color: "var(--fg-muted)",
  fontSize: 13,
};

const skillIconStyle: CSSProperties = {
  width: 26, height: 26, borderRadius: 7,
  background: "var(--accent-soft)", color: "var(--accent)",
  display: "grid", placeItems: "center",
  flexShrink: 0,
};
