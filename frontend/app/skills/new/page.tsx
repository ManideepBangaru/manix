import Link from "next/link";
import { AdminShell } from "@/components/admin/AdminShell";
import { SkillEditor } from "@/components/skill-form/SkillEditor";
import { PageHeader, pageStyle } from "@/components/ui/Field";

export default function NewSkillPage() {
  return (
    <AdminShell>
      <div style={pageStyle}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
          <Link href="/skills" style={{ fontSize: 13, color: "var(--fg-subtle)" }}>Skills</Link>
          <span style={{ color: "var(--fg-subtle)", fontSize: 13 }}>›</span>
          <span style={{ color: "var(--fg)", fontSize: 13 }}>New</span>
        </div>
        <PageHeader
          title="New skill"
          subtitle="A SKILL.md folder the supervisor can load on demand. Define the frontmatter and body, then save."
        />
        <SkillEditor />
      </div>
    </AdminShell>
  );
}
