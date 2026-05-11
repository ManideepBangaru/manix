"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import {
  Chip,
  PageHeader,
  StatusPill,
  Tag,
  pageStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { listAgents, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

type Filter = "all" | "enabled" | "hitl" | "anthropic" | "openai";

export default function AgentsPage() {
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    listAgents().then(setAgents).catch((e) => toast(String(e), "err"));
  }, []);

  const filtered = useMemo(() => {
    const list = (agents ?? []).filter((a) =>
      `${a.name} ${a.description} ${a.model}`.toLowerCase().includes(q.toLowerCase()),
    );
    switch (filter) {
      case "enabled": return list.filter((a) => a.subagent_enabled);
      case "hitl": return list.filter((a) => a.require_tool_approval);
      case "anthropic": return list.filter((a) => a.provider === "anthropic");
      case "openai": return list.filter((a) => a.provider === "openai");
      default: return list;
    }
  }, [agents, q, filter]);

  const counts = useMemo(() => ({
    all: agents?.length ?? 0,
    enabled: (agents ?? []).filter((a) => a.subagent_enabled).length,
    hitl: (agents ?? []).filter((a) => a.require_tool_approval).length,
  }), [agents]);

  return (
    <AdminShell>
      <div style={pageStyle}>
        <PageHeader
          title="Agents"
          subtitle="Subagents the supervisor can route to. Toggle to enable in routing."
          action={
            <Link href="/agents/new" style={primaryBtnStyle}>
              <Icons.Plus size={14} /> New agent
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
              placeholder="Search agents…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              style={{ background: "transparent", border: 0, outline: 0, color: "var(--fg)", fontSize: 13, flex: 1 }}
            />
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <Chip active={filter === "all"} onClick={() => setFilter("all")}>
              All <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.all}</span>
            </Chip>
            <Chip active={filter === "enabled"} onClick={() => setFilter("enabled")}>
              Enabled <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.enabled}</span>
            </Chip>
            <Chip active={filter === "hitl"} onClick={() => setFilter("hitl")}>
              HITL <span className="mono" style={{ color: "var(--fg-subtle)" }}>{counts.hitl}</span>
            </Chip>
            <Chip active={filter === "anthropic"} onClick={() => setFilter("anthropic")}>Anthropic</Chip>
            <Chip active={filter === "openai"} onClick={() => setFilter("openai")}>OpenAI</Chip>
          </div>
        </div>

        {agents === null ? (
          <div style={gridStyle}>
            {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton" style={{ height: 124 }} />)}
          </div>
        ) : filtered.length === 0 ? (
          <p style={{ fontSize: 13.5, color: "var(--fg-muted)" }}>
            {q || filter !== "all" ? "No matches." : "No agents yet — create your first."}
          </p>
        ) : (
          <div style={gridStyle}>
            {filtered.map((a) => <AgentCard key={a.id} a={a} />)}
          </div>
        )}
      </div>
    </AdminShell>
  );
}

function AgentCard({ a }: { a: Agent }) {
  const [hover, setHover] = useState(false);
  return (
    <Link
      href={`/agents/${a.id}`}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        ...cardStyle,
        borderColor: hover ? "var(--border)" : "var(--border-soft)",
        transform: hover ? "translateY(-1px)" : "none",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <div style={cardIconStyle}>
          <Icons.Agent size={16} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 600 }}>{a.name}</div>
          <div style={{ fontSize: 12, color: "var(--fg-subtle)", display: "flex", alignItems: "center", gap: 6 }}>
            <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{a.model}</span>
            <span>·</span>
            <span>v{a.version}</span>
          </div>
        </div>
        <StatusPill on={a.subagent_enabled} />
      </div>
      <p style={cardDescStyle}>{a.description || "—"}</p>
      <div style={{ display: "flex", gap: 6 }}>
        <Tag>{a.provider}</Tag>
        {a.require_tool_approval ? <Tag tone="warn">HITL</Tag> : null}
      </div>
    </Link>
  );
}

const gridStyle: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))",
  gap: 12,
};

const cardStyle: CSSProperties = {
  display: "flex", flexDirection: "column", gap: 10,
  padding: 16,
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius-lg)",
  textAlign: "left",
  transition: "transform .12s ease, border-color .12s",
};

const cardIconStyle: CSSProperties = {
  width: 32, height: 32, borderRadius: 8,
  background: "var(--accent-soft)", color: "var(--accent)",
  display: "grid", placeItems: "center",
  border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
};

const cardDescStyle: CSSProperties = {
  margin: 0,
  fontSize: 12.5,
  color: "var(--fg-muted)",
  lineHeight: 1.5,
  display: "-webkit-box",
  WebkitBoxOrient: "vertical",
  WebkitLineClamp: 2,
  overflow: "hidden",
};
