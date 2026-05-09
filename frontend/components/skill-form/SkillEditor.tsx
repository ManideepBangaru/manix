"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  createSkill,
  updateSkill,
  type Skill,
} from "@/lib/control-plane";
import { Field, buttonCls, ghostBtnCls, inputCls } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";

interface Props {
  initial?: Skill;
}

export function SkillEditor({ initial }: Props) {
  const router = useRouter();
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [version, setVersion] = useState(initial?.version ?? "1.0.0");
  const [body, setBody] = useState(initial?.body ?? "");
  const [saving, setSaving] = useState(false);

  // Lazy-load body when arriving via /skills/[id]
  useEffect(() => {
    if (initial?.body !== undefined) setBody(initial.body);
  }, [initial?.body]);

  async function save() {
    setSaving(true);
    try {
      if (initial) {
        await updateSkill(initial.id, { name, description, version, body });
        toast("Saved");
      } else {
        const s = await createSkill({ name, description, version, body });
        toast("Created");
        router.replace(`/skills/${s.id}`);
      }
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-3">
        <Field label="Name">
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Description">
          <input className={inputCls} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Version">
          <input className={inputCls} value={version} onChange={(e) => setVersion(e.target.value)} />
        </Field>
      </div>

      <Field label="SKILL.md body" hint="Frontmatter is generated from the fields above; write only the body.">
        <textarea
          className={`${inputCls} min-h-[500px] font-mono text-sm leading-relaxed`}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          spellCheck={false}
          placeholder={"# When to use this skill\n\nDescribe the trigger conditions, then provide the playbook the agent should follow."}
        />
      </Field>

      <div className="flex items-center gap-2">
        <button onClick={save} disabled={saving || !name} className={buttonCls}>
          {saving ? "Saving…" : initial ? "Save" : "Create"}
        </button>
        <button onClick={() => router.back()} className={ghostBtnCls}>Cancel</button>
      </div>
    </div>
  );
}
