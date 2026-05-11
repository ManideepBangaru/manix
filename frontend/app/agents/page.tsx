"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { AdminShell, PageHeader } from "@/components/admin/AdminShell";
import { Chip, StatusPill, Tag } from "@/components/admin/ui";
import { Icons } from "@/components/shell/icons";
import { primaryBtnStyle } from "@/components/ui/Field";
import { listAgents, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

type Filter = "all" | "enabled" | "hitl";

export default function AgentsPage() {
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    listAgents().then(setAgents).catch((e) => toast(String(e), "err"));
  }, []);

  const filtered = useMemo(() => {
    if (!agents) return null;
    const ql = q.toLowerCase();
    return agents.filter((a) => {
      if (ql && !`${a.name} ${a.description}`.toLowerCase().includes(ql)) return false;
      if (filter === "enabled" && !a.subagent_enabled) return false;
      if (filter === "hitl" && !a.require_tool_approval) return false;
      return true;
    });
  }, [agents, q, filter]);

  const counts = useMemo(() => {
    if (!agents) return { all: 0, enabled: 0, hitl: 0 };
    return {
      all: agents.length,
      enabled: agents.filter((a) => a.subagent_enabled).length,
      hitl: agents.filter((a) => a.require_tool_approval).length,
    };
  }, [agents]);

  return (
    <AdminShell>
      <PageHeader
        title="Agents"
        subtitle="Subagents the supervisor can route to. Toggle to enable in routing."
        action={
          <Link href="/agents/new" style={primaryBtnStyle}>
            <Icons.Plus size={14} /> New agent
          </Link>
        }
      />

      <div style={toolbar}>
        <div style={searchWrap}>
          <Icons.Search size={13} />
          <input
            placeholder="Search agents…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={searchInput}
          />
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <span onClick={() => setFilter("all")}>
            <Chip active={filter === "all"}>
              All <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.all}</span>
            </Chip>
          </span>
          <span onClick={() => setFilter("enabled")}>
            <Chip active={filter === "enabled"}>
              Enabled <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.enabled}</span>
            </Chip>
          </span>
          <span onClick={() => setFilter("hitl")}>
            <Chip active={filter === "hitl"}>
              HITL <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.hitl}</span>
            </Chip>
          </span>
        </div>
      </div>

      {agents === null ? (
        <div style={grid}>
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <div key={i} className="shimmer" style={{ height: 130 }} />
          ))}
        </div>
      ) : filtered && filtered.length === 0 ? (
        <p style={{ color: "var(--fg-subtle)", fontSize: 13 }}>
          {q || filter !== "all" ? "No matches." : "No agents yet — create your first."}
        </p>
      ) : (
        <div style={grid}>
          {filtered!.map((a) => (
            <Link key={a.id} href={`/agents/${a.id}`} style={card}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <div style={cardIcon}>
                  <Icons.Agent size={16} />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14, fontWeight: 600 }}>{a.name}</div>
                  <div style={cardMeta}>
                    <span className="mono">{a.model}</span>
                    <span style={{ color: "var(--fg-subtle)" }}>·</span>
                    <span>v{a.version}</span>
                  </div>
                </div>
                <StatusPill on={a.subagent_enabled} />
              </div>
              <p style={cardDesc}>{a.description || "—"}</p>
              <div style={{ display: "flex", gap: 6 }}>
                <Tag>{a.provider}</Tag>
                {a.require_tool_approval ? <Tag tone="warn">HITL</Tag> : null}
              </div>
            </Link>
          ))}
        </div>
      )}
    </AdminShell>
  );
}

const toolbar: CSSProperties = {
  display: "flex",
  gap: 10,
  alignItems: "center",
  marginBottom: 16,
  flexWrap: "wrap",
};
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
const grid: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))",
  gap: 12,
};
const card: CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 10,
  padding: 16,
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius-lg)",
  textAlign: "left",
};
const cardIcon: CSSProperties = {
  width: 32,
  height: 32,
  borderRadius: 8,
  background: "var(--accent-soft)",
  color: "var(--accent)",
  display: "grid",
  placeItems: "center",
  border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
};
const cardMeta: CSSProperties = {
  fontSize: 12,
  color: "var(--fg-subtle)",
  display: "flex",
  alignItems: "center",
  gap: 6,
};
const cardDesc: CSSProperties = {
  margin: 0,
  fontSize: 12.5,
  color: "var(--fg-muted)",
  lineHeight: 1.5,
  display: "-webkit-box",
  WebkitBoxOrient: "vertical",
  WebkitLineClamp: 2,
  overflow: "hidden",
};
