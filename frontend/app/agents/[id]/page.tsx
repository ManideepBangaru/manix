"use client";

import Link from "next/link";
import { useEffect, useState, use, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { AdminShell } from "@/components/admin/AdminShell";
import { AgentForm } from "@/components/agent-form/AgentForm";
import { Attachments } from "@/components/agent-form/Attachments";
import { dangerBtnStyle } from "@/components/ui/Field";
import { Icons } from "@/components/shell/icons";
import { deleteAgent, getAgent, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

interface Props {
  params: Promise<{ id: string }>;
}

export default function AgentDetailPage({ params }: Props) {
  const { id } = use(params);
  const router = useRouter();
  const [agent, setAgent] = useState<Agent | null>(null);

  useEffect(() => {
    getAgent(id).then(setAgent).catch((e) => toast(String(e), "err"));
  }, [id]);

  async function onDelete() {
    if (!confirm("Delete this agent? Its threads remain readable.")) return;
    try {
      await deleteAgent(id);
      toast("Deleted");
      router.replace("/agents");
    } catch (e) {
      toast(String(e), "err");
    }
  }

  return (
    <AdminShell>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
        <Link href="/agents" style={crumb}>Agents</Link>
        <Icons.Chevron size={12} style={{ color: "var(--fg-subtle)" }} />
        <span style={{ color: "var(--fg)", fontSize: 13 }}>
          {agent ? agent.name : <span className="shimmer" style={{ display: "inline-block", width: 100, height: 12 }} />}
        </span>
      </div>

      <div style={detailHead}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 0 }}>
          <div style={cardIcon}>
            <Icons.Agent size={20} />
          </div>
          <div style={{ minWidth: 0 }}>
            <h1 style={h1}>
              {agent ? agent.name : <span className="shimmer" style={{ display: "inline-block", width: 200, height: 22 }} />}
            </h1>
            {agent ? (
              <div style={meta}>
                <span className="mono">{agent.id}</span>
                <span style={{ color: "var(--fg-subtle)" }}>·</span>
                <span>{agent.provider}</span>
                <span style={{ color: "var(--fg-subtle)" }}>·</span>
                <span>v{agent.version}</span>
              </div>
            ) : null}
          </div>
        </div>
        {agent ? (
          <button onClick={onDelete} style={dangerBtnStyle}>Delete agent</button>
        ) : null}
      </div>

      {agent === null ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {[0, 1, 2, 3, 4].map((i) => <div key={i} className="shimmer" style={{ height: 40 }} />)}
        </div>
      ) : (
        <>
          <AgentForm initial={agent} />
          <hr style={{ margin: "32px 0", border: 0, borderTop: "1px solid var(--border-soft)" }} />
          <Attachments agentId={id} />
        </>
      )}
    </AdminShell>
  );
}

const crumb: CSSProperties = { fontSize: 13, color: "var(--fg-subtle)" };
const detailHead: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  margin: "10px 0 22px",
  gap: 16,
};
const cardIcon: CSSProperties = {
  width: 40,
  height: 40,
  borderRadius: 8,
  background: "var(--accent-soft)",
  color: "var(--accent)",
  display: "grid",
  placeItems: "center",
  border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
  flexShrink: 0,
};
const h1: CSSProperties = { margin: 0, fontSize: 22, fontWeight: 600, letterSpacing: -0.3 };
const meta: CSSProperties = {
  fontSize: 12,
  color: "var(--fg-subtle)",
  display: "flex",
  alignItems: "center",
  gap: 6,
  flexWrap: "wrap",
};
