"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";
import { listAgents, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

type Filter = "all" | "enabled" | "off" | "hitl";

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
      case "off": return list.filter((a) => !a.subagent_enabled);
      case "hitl": return list.filter((a) => a.require_tool_approval);
      default: return list;
    }
  }, [agents, q, filter]);

  const counts = useMemo(() => ({
    all: agents?.length ?? 0,
    enabled: (agents ?? []).filter((a) => a.subagent_enabled).length,
    off: (agents ?? []).filter((a) => !a.subagent_enabled).length,
    hitl: (agents ?? []).filter((a) => a.require_tool_approval).length,
  }), [agents]);

  return (
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <h1>Agents</h1>
          <div className="sub">Subagents the supervisor can delegate to. Each one&apos;s prompt, model, tools and HITL policy live here.</div>
        </div>
        <div className="right">
          <div className="rf-tabs">
            <button data-active={filter === "all"} onClick={() => setFilter("all")}>
              All <span className="mono" style={{ color: "var(--fg-faint)", marginLeft: 4 }}>{counts.all}</span>
            </button>
            <button data-active={filter === "enabled"} onClick={() => setFilter("enabled")}>
              Enabled <span className="mono" style={{ color: "var(--fg-faint)", marginLeft: 4 }}>{counts.enabled}</span>
            </button>
            <button data-active={filter === "off"} onClick={() => setFilter("off")}>
              Off
            </button>
            <button data-active={filter === "hitl"} onClick={() => setFilter("hitl")}>
              HITL <span className="mono" style={{ color: "var(--fg-faint)", marginLeft: 4 }}>{counts.hitl}</span>
            </button>
          </div>
          <Link href="/agents/new" className="rf-primary-btn">
            <Icons.Plus size={13} /> New agent
          </Link>
        </div>
      </div>

      <div style={{ marginBottom: 18, maxWidth: 380 }}>
        <div className="rf-search" style={{ margin: 0 }}>
          <Icons.Search size={13} />
          <input placeholder="Search agents…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>

      {agents === null ? (
        <div className="rf-card-grid">
          {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton" style={{ height: 140 }} />)}
        </div>
      ) : filtered.length === 0 ? (
        <p style={{ fontSize: 13.5, color: "var(--fg-muted)" }}>
          {q || filter !== "all" ? "No matches." : "No agents yet — create your first."}
        </p>
      ) : (
        <div className="rf-card-grid">
          {filtered.map((a) => <AgentCard key={a.id} a={a} />)}
        </div>
      )}
    </div>
  );
}

function AgentCard({ a }: { a: Agent }) {
  return (
    <Link href={`/agents/${a.id}` as never} className="rf-card">
      <div className="top">
        <div className="rf-card-disc agent"><Icons.Agent size={16} /></div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="name">{a.name}</div>
          <div className="model">{a.model}</div>
        </div>
        <span className="rf-pip" data-state={a.subagent_enabled ? "on" : "off"} />
      </div>
      <div className="desc">{a.description || "—"}</div>
      <div className="meta">
        {a.require_tool_approval ? <span className="rf-tag hitl"><Icons.Shield size={9} /> HITL</span> : null}
        {a.subagent_enabled ? <span className="rf-tag on">on</span> : <span className="rf-tag">off</span>}
        <span className="rf-tag mono">{a.provider}</span>
        <span className="rf-tag mono">v{a.version}</span>
      </div>
    </Link>
  );
}
