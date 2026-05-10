"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import { listSkills, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function SkillsPage() {
  const [skills, setSkills] = useState<Skill[] | null>(null);

  useEffect(() => {
    listSkills().then(setSkills).catch((e) => toast(String(e), "err"));
  }, []);

  return (
    <AdminShell>
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-xl font-semibold">Skills</h1>
        <Link href="/skills/new" className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-bg">
          + New skill
        </Link>
      </div>

      {skills === null ? (
        <ul className="space-y-2">
          {[0, 1, 2].map((i) => <li key={i} className="skeleton h-12" />)}
        </ul>
      ) : skills.length === 0 ? (
        <p className="text-sm text-muted">No skills yet.</p>
      ) : (
        <ul className="space-y-2">
          {skills.map((s) => (
            <li key={s.id} className="rounded-md border border-border bg-bg p-3">
              <Link href={`/skills/${s.id}`} className="block text-sm font-medium hover:underline">
                {s.name}
              </Link>
              <p className="text-xs text-muted">v{s.version} · {s.description}</p>
            </li>
          ))}
        </ul>
      )}
    </AdminShell>
  );
}
