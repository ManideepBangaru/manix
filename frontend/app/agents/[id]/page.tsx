"use client";

import Link from "next/link";
import { useEffect, useState, use, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { AgentForm } from "@/components/agent-form/AgentForm";
import { Attachments } from "@/components/agent-form/Attachments";
import { SubSubagents } from "@/components/agent-form/SubSubagents";
import {
  dangerBtnStyle,
  ghostBtnStyle,
  pageStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { deleteAgent, getAgent, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

interface Props { params: Promise<{ id: string }>; }

type Tab = "config" | "tools" | "sub-agents" | "history";

export default function AgentDetailPage({ params }: Props) {
  const { id } = use(params);
  const router = useRouter();
  const [agent, setAgent] = useState<Agent | null>(null);
  const [tab, setTab] = useState<Tab>("config");

  useEffect(() => {
    getAgent(id).then(setAgent).catch((e) => toast(String(e), "err"));
  }, [id]);

  async function onDelete() {
    if (!confirm("Delete this agent? Its threads remain readable.")) return;
    try {
      await deleteAgent(id);
      toast("Deleted");
      router.replace("/agents");
    } catch (e) { toast(String(e), "err"); }
  }

  return (
      <div style={pageStyle}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
          <Link href="/agents" style={{ fontSize: 13, color: "var(--fg-subtle)" }}>Agents</Link>
          <Icons.Chevron size={12} style={{ color: "var(--fg-subtle)" }} />
          <span style={{ color: "var(--fg)", fontSize: 13 }}>
            {agent ? agent.name : <span className="skeleton" style={{ display: "inline-block", height: 14, width: 120 }} />}
          </span>
        </div>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", margin: "10px 0 22px", gap: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <div style={{
              width: 40, height: 40, borderRadius: 8,
              background: "var(--accent-soft)", color: "var(--accent)",
              display: "grid", placeItems: "center",
              border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
            }}>
              <Icons.Agent size={20} />
            </div>
            <div>
              <h1 style={{ margin: 0, fontSize: 22, fontWeight: 600, letterSpacing: -0.3 }}>
                {agent ? agent.name : "Loading…"}
              </h1>
              {agent ? (
                <div style={{ fontSize: 12, color: "var(--fg-subtle)", display: "flex", alignItems: "center", gap: 6 }}>
                  <span className="mono">{agent.id}</span>
                  <span>·</span>
                  <span>{agent.provider}</span>
                  <span>·</span>
                  <span>v{agent.version}</span>
                </div>
              ) : null}
            </div>
          </div>
          {agent ? (
            <div style={{ display: "flex", gap: 8 }}>
              <Link href="/chat" style={ghostBtnStyle}>Test in chat</Link>
              <button onClick={onDelete} style={dangerBtnStyle}>Delete</button>
            </div>
          ) : null}
        </div>

        <div style={tabsStyle}>
          {(["config", "tools", "sub-agents", "history"] as Tab[]).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              style={{ ...tabStyle, ...(tab === t ? tabActiveStyle : null) }}
            >
              {t === "sub-agents" ? "Sub-agents" : t[0].toUpperCase() + t.slice(1)}
            </button>
          ))}
        </div>

        {agent === null ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton" style={{ height: 44 }} />)}
          </div>
        ) : tab === "config" ? (
          <AgentForm initial={agent} />
        ) : tab === "tools" ? (
          <Attachments agentId={id} />
        ) : tab === "sub-agents" ? (
          <SubSubagents agentId={id} />
        ) : (
          <div style={{ padding: "32px 0", color: "var(--fg-subtle)", fontSize: 13.5, textAlign: "center" }}>
            History is recorded per-run in LangSmith. Open the LangSmith project to inspect traces.
          </div>
        )}
      </div>
  );
}

const tabsStyle: CSSProperties = {
  display: "flex", gap: 2,
  borderBottom: "1px solid var(--border-soft)",
  marginBottom: 22,
};

const tabStyle: CSSProperties = {
  padding: "8px 12px",
  fontSize: 13,
  color: "var(--fg-subtle)",
  borderBottom: "2px solid transparent",
  marginBottom: -1,
};

const tabActiveStyle: CSSProperties = {
  color: "var(--fg)",
  borderBottomColor: "var(--accent)",
};
