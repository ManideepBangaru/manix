"use client";

import { useEffect, useState, use } from "react";
import { useRouter } from "next/navigation";
import { AdminShell } from "@/components/admin/AdminShell";
import { AgentForm } from "@/components/agent-form/AgentForm";
import { Attachments } from "@/components/agent-form/Attachments";
import { ghostBtnCls } from "@/components/ui/Field";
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
    } catch (e) { toast(String(e), "err"); }
  }

  return (
    <AdminShell>
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-semibold">
          {agent ? agent.name : <span className="skeleton inline-block h-6 w-40" />}
        </h1>
        {agent ? (
          <button onClick={onDelete} className={ghostBtnCls + " text-red-500"}>
            Delete
          </button>
        ) : null}
      </div>

      {agent === null ? (
        <div className="space-y-3">
          {[0, 1, 2, 3, 4].map((i) => <div key={i} className="skeleton h-10" />)}
        </div>
      ) : (
        <>
          <AgentForm initial={agent} />
          <hr className="my-8 border-border" />
          <Attachments agentId={id} />
        </>
      )}
    </AdminShell>
  );
}
