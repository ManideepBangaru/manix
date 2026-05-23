import Link from "next/link";
import { AgentForm } from "@/components/agent-form/AgentForm";

export default function NewAgentPage() {
  return (
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <div className="rf-breadcrumb-mini">
            <Link href="/agents">Agents</Link>
            <span className="sep">/</span>
            <span className="leaf">New agent</span>
          </div>
          <h1>New agent</h1>
          <div className="sub">Create the basics first; attach skills, MCP servers, and tools after saving.</div>
        </div>
      </div>
      <AgentForm />
    </div>
  );
}
