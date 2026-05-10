import { AdminShell } from "@/components/admin/AdminShell";
import { SkillEditor } from "@/components/skill-form/SkillEditor";

export default function NewSkillPage() {
  return (
    <AdminShell>
      <h1 className="mb-4 text-xl font-semibold">New skill</h1>
      <SkillEditor />
    </AdminShell>
  );
}
