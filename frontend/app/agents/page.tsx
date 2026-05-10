"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import { ghostBtnCls } from "@/components/ui/Field";
import { listAgents, updateAgent, type Agent } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function AgentsPage() {
  const [agents, setAgents] = useState<Agent[] | null>(null);

  async function refresh() {
    setAgents(await listAgents());
  }
  useEffect(() => {
    refresh().catch((e) => toast(String(e), "err"));
  }, []);

  async function toggle(a: Agent) {
    try {
      await updateAgent(a.id, { subagent_enabled: !a.subagent_enabled });
      toast(`${a.name} ${a.subagent_enabled ? "disabled" : "enabled"}`);
      await refresh();
    } catch (e) {
      toast(String(e), "err");
    }
  }

  return (
    <AdminShell>
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-semibold">Agents</h1>
        <Link href="/agents/new" className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-bg">
          + New agent
        </Link>
      </div>

      {agents === null ? (
        <ul className="space-y-2">
          {[0, 1, 2].map((i) => <li key={i} className="skeleton h-14" />)}
        </ul>
      ) : agents.length === 0 ? (
        <p className="text-sm text-muted">No agents yet — create your first.</p>
      ) : (
        <ul className="space-y-2">
          {agents.map((a) => (
            <li
              key={a.id}
              className="flex items-center justify-between rounded-md border border-border bg-bg p-3"
            >
              <div>
                <Link href={`/agents/${a.id}`} className="block text-sm font-medium hover:underline">
                  {a.name}
                </Link>
                <p className="text-xs text-muted">
                  {a.provider} · {a.model} · v{a.version}
                  {a.require_tool_approval ? " · HITL" : ""}
                </p>
                {a.description ? (
                  <p className="mt-1 text-xs text-muted line-clamp-1">{a.description}</p>
                ) : null}
              </div>
              <button onClick={() => toggle(a)} className={ghostBtnCls}>
                {a.subagent_enabled ? "Active" : "Inactive"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </AdminShell>
  );
}
