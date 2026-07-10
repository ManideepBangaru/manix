"use client";

import Link from "next/link";
import { useEffect, useState, use, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { AgentForm } from "@/components/agent-form/AgentForm";
import { Attachments } from "@/components/agent-form/Attachments";
import { SubSubagents } from "@/components/agent-form/SubSubagents";
import { Icons } from "@/components/icons";
import { deleteAgent, getAgent, publishAgent, unpublishAgent, type Agent } from "@/lib/control-plane";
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

  async function onPublicationChange() {
    if (!agent) return;
    try {
      const updated = agent.publication_state === "published"
        ? await unpublishAgent(id)
        : await publishAgent(id);
      setAgent(updated);
      toast(updated.publication_state === "published" ? "Published" : "Unpublished");
    } catch (e) { toast(String(e), "err"); }
  }

  return (
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <div className="rf-breadcrumb-mini">
            <Link href="/agents">Agents</Link>
            <span className="sep">/</span>
            <span className="leaf mono">{agent ? agent.id : id}</span>
          </div>
          <h1>{agent ? agent.name : "Loading…"}</h1>
          {agent ? (
            <div className="sub" style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span className="mono">{agent.model}</span>
              <span>·</span>
              <span>{agent.provider}</span>
              <span>·</span>
              <span>v{agent.version}</span>
              <span>·</span>
              <span className="rf-tag">{agent.publication_state}</span>
              {agent.require_tool_approval ? <span className="rf-tag hitl" style={{ marginLeft: 6 }}><Icons.Shield size={9} /> HITL</span> : null}
            </div>
          ) : null}
        </div>
        {agent ? (
          <div className="right">
            <Link href="/chat" className="rf-ghost-btn">Test in chat</Link>
            <button onClick={onPublicationChange} className="rf-ghost-btn">
              {agent.publication_state === "published" ? "Unpublish" : "Publish"}
            </button>
            <button onClick={onDelete} className="rf-ghost-btn" style={{ color: "var(--err)", borderColor: "color-mix(in oklab, var(--err) 35%, var(--line))" }}>
              <Icons.Trash size={12} /> Delete
            </button>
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
  borderBottom: "1px solid var(--line-soft)",
  marginBottom: 22,
};

const tabStyle: CSSProperties = {
  padding: "8px 12px",
  fontSize: 13,
  color: "var(--fg-subtle)",
  borderBottom: "2px solid transparent",
  marginBottom: -1,
  cursor: "pointer",
};

const tabActiveStyle: CSSProperties = {
  color: "var(--fg)",
  borderBottomColor: "var(--accent)",
};
