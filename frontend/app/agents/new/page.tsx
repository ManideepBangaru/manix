import { AdminShell, PageHeader } from "@/components/admin/AdminShell";
import { AgentForm } from "@/components/agent-form/AgentForm";

export default function NewAgentPage() {
  return (
    <AdminShell>
      <PageHeader
        title="New agent"
        subtitle="Create the basics first; attach skills, MCP servers, and tools after saving."
      />
      <AgentForm />
    </AdminShell>
  );
}
