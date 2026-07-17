"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SkillEditor } from "@/components/skill-form/SkillEditor";
import { Icons } from "@/components/icons";
import { deleteSkill, getSkill, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

interface Props { params: Promise<{ id: string }>; }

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
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <div className="rf-breadcrumb-mini">
            <Link href="/skills">Skills</Link>
            <span className="sep">/</span>
            <span className="leaf mono">{skill ? skill.name : id}</span>
            {skill ? <span className="rf-tag mono" style={{ marginLeft: 8 }}>v{skill.version}</span> : null}
          </div>
          <h1 className="mono" style={{ fontWeight: 500 }}>{skill ? skill.name : "Loading…"}</h1>
          {skill ? (
            <div className="sub">{skill.description}</div>
          ) : null}
        </div>
        {skill ? (
          <div className="right">
            <button onClick={onDelete} className="rf-ghost-btn" style={{ color: "var(--err)", borderColor: "color-mix(in oklab, var(--err) 35%, var(--line))" }}>
              <Icons.Trash size={12} /> Delete
            </button>
          </div>
        ) : null}
      </div>

      {skill === null ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="skeleton" style={{ height: 44 }} />
          <div className="skeleton" style={{ height: 460 }} />
        </div>
      ) : (
        <SkillEditor initial={skill} />
      )}
    </div>
  );
}
