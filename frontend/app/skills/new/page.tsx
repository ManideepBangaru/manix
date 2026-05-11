import { AdminShell, PageHeader } from "@/components/admin/AdminShell";
import { SkillEditor } from "@/components/skill-form/SkillEditor";

export default function NewSkillPage() {
  return (
    <AdminShell>
      <PageHeader title="New skill" subtitle="Define the SKILL.md frontmatter + body." />
      <SkillEditor />
    </AdminShell>
  );
}
