"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";
import { listSkills, type Skill } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function SkillsPage() {
  const [skills, setSkills] = useState<Skill[] | null>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    listSkills().then(setSkills).catch((e) => toast(String(e), "err"));
  }, []);

  const list = useMemo(
    () => (skills ?? []).filter((s) =>
      `${s.name} ${s.description}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [skills, q],
  );

  return (
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <h1>Skills</h1>
          <div className="sub">Versioned bundles of files + a prompt. Skills load into an agent&apos;s context when relevant — they&apos;re how knowledge moves between threads.</div>
        </div>
        <div className="right">
          <div className="rf-tabs">
            <button data-active="true">
              All <span className="mono" style={{ color: "var(--fg-faint)", marginLeft: 4 }}>{skills?.length ?? 0}</span>
            </button>
            <button>Mine</button>
            <button>Shared</button>
          </div>
          <Link href="/skills/new" className="rf-primary-btn">
            <Icons.Plus size={13} /> New skill
          </Link>
        </div>
      </div>

      <div style={{ marginBottom: 18, maxWidth: 380 }}>
        <div className="rf-search" style={{ margin: 0 }}>
          <Icons.Search size={13} />
          <input placeholder="Search skills…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>

      {skills === null ? (
        <div className="rf-card-grid">
          {[0, 1, 2, 3].map((i) => <div key={i} className="skeleton" style={{ height: 140 }} />)}
        </div>
      ) : list.length === 0 ? (
        <p style={{ fontSize: 13.5, color: "var(--fg-muted)" }}>
          {q ? "No matches." : "No skills yet — create your first."}
        </p>
      ) : (
        <div className="rf-card-grid">
          {list.map((s) => (
            <Link key={s.id} href={`/skills/${s.id}` as never} className="rf-card">
              <div className="top">
                <div className="rf-card-disc skill"><Icons.Skill size={16} /></div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="skill-name">{s.name}</div>
                  <div className="ver">v{s.version}</div>
                </div>
              </div>
              <div className="desc">{s.description || "—"}</div>
              <div className="foot">
                <span>skill</span>
                <span className="dotsep" />
                <span>v{s.version}</span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
