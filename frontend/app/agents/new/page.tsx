import { AdminShell } from "@/components/admin/AdminShell";
import { AgentForm } from "@/components/agent-form/AgentForm";

export default function NewAgentPage() {
  return (
    <AdminShell>
      <h1 className="mb-4 text-xl font-semibold">New agent</h1>
      <p className="mb-4 text-sm text-muted">
        Create the basics first; attach skills, MCP servers, and tools after saving.
      </p>
      <AgentForm />
    </AdminShell>
  );
}
