"use client";

import { use, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AdminShell } from "@/components/admin/AdminShell";
import { SkillEditor } from "@/components/skill-form/SkillEditor";
import { ghostBtnCls } from "@/components/ui/Field";
import { deleteSkill, getSkill, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

interface Props {
  params: Promise<{ id: string }>;
}

export default function SkillDetailPage({ params }: Props) {
  const { id } = use(params);
  const router = useRouter();
  const [skill, setSkill] = useState<Skill | null>(null);

  useEffect(() => {
    getSkill(id).then(setSkill).catch((e) => toast(String(e), "err"));
  }, [id]);

  async function onDelete() {
    if (!confirm("Delete this skill? Agents using it will lose the assignment.")) return;
    try {
      await deleteSkill(id);
      toast("Deleted");
      router.replace("/skills");
    } catch (e) { toast(String(e), "err"); }
  }

  return (
    <AdminShell>
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-semibold">
          {skill ? skill.name : <span className="skeleton inline-block h-6 w-40" />}
        </h1>
        {skill ? (
          <button onClick={onDelete} className={ghostBtnCls + " text-red-500"}>Delete</button>
        ) : null}
      </div>
      {skill === null ? (
        <div className="space-y-3">
          <div className="skeleton h-10" />
          <div className="skeleton h-64" />
        </div>
      ) : (
        <SkillEditor initial={skill} />
      )}
    </AdminShell>
  );
}
