import Link from "next/link";
import { AgentForm } from "@/components/agent-form/AgentForm";
import { PageHeader, pageStyle } from "@/components/ui/Field";

export default function NewAgentPage() {
  return (
    <div style={pageStyle}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
        <Link href="/agents" style={{ fontSize: 13, color: "var(--fg-subtle)" }}>Agents</Link>
        <span style={{ color: "var(--fg-subtle)", fontSize: 13 }}>›</span>
        <span style={{ color: "var(--fg)", fontSize: 13 }}>New</span>
      </div>
      <PageHeader
        title="New agent"
        subtitle="Create the basics first; attach skills, MCP servers, and tools after saving."
      />
      <AgentForm />
    </div>
  );
}
