"use client";

import Link from "next/link";
import { use, useEffect, useState, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { AdminShell } from "@/components/admin/AdminShell";
import { SkillEditor } from "@/components/skill-form/SkillEditor";
import { dangerBtnStyle } from "@/components/ui/Field";
import { Icons } from "@/components/shell/icons";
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
    } catch (e) {
      toast(String(e), "err");
    }
  }

  return (
    <AdminShell>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
        <Link href="/skills" style={{ fontSize: 13, color: "var(--fg-subtle)" }}>Skills</Link>
        <Icons.Chevron size={12} style={{ color: "var(--fg-subtle)" }} />
        <span className="mono" style={{ color: "var(--fg)", fontSize: 13 }}>
          {skill ? skill.name : <span className="shimmer" style={{ display: "inline-block", width: 100, height: 12 }} />}
        </span>
      </div>

      <div style={detailHead}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 0 }}>
          <div style={cardIcon}>
            <Icons.Skill size={20} />
          </div>
          <div>
            <h1 className="mono" style={{ margin: 0, fontSize: 20, fontWeight: 600, letterSpacing: -0.2 }}>
              {skill ? skill.name : ""}
            </h1>
            {skill ? (
              <div style={{ fontSize: 12, color: "var(--fg-subtle)", display: "flex", gap: 6, marginTop: 2 }}>
                <span>v{skill.version}</span>
                <span>·</span>
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 480 }}>
                  {skill.description}
                </span>
              </div>
            ) : null}
          </div>
        </div>
        {skill ? (
          <button onClick={onDelete} style={dangerBtnStyle}>Delete skill</button>
        ) : null}
      </div>

      {skill === null ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="shimmer" style={{ height: 40 }} />
          <div className="shimmer" style={{ height: 280 }} />
        </div>
      ) : (
        <SkillEditor initial={skill} />
      )}
    </AdminShell>
  );
}

const detailHead: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  margin: "10px 0 22px",
  gap: 16,
};
const cardIcon: CSSProperties = {
  width: 40,
  height: 40,
  borderRadius: 8,
  background: "var(--accent-soft)",
  color: "var(--accent)",
  display: "grid",
  placeItems: "center",
  border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
};
