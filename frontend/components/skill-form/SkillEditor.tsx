"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import dynamic from "next/dynamic";
import { z } from "zod";
import {
  createSkill,
  updateSkill,
  type Skill,
} from "@/lib/control-plane";
import { Field, buttonCls, ghostBtnCls, inputCls } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";

// Monaco is browser-only — disable SSR. Tiny placeholder keeps the layout
// stable instead of jumping when the editor mounts.
const MonacoEditor = dynamic(
  () => import("@monaco-editor/react").then((m) => m.default),
  {
    ssr: false,
    loading: () => (
      <div className="min-h-[500px] rounded-md border border-border bg-bg/50 p-3">
        <div className="space-y-2">
          <div className="skeleton h-3 w-[40%]" />
          <div className="skeleton h-3 w-[70%]" />
          <div className="skeleton h-3 w-[55%]" />
        </div>
      </div>
    ),
  },
);

/**
 * SKILL.md frontmatter shape — the backend stitches these three fields into
 * the YAML frontmatter when the file is written to disk. Validating here
 * keeps the editor honest before a round-trip is wasted.
 *
 *   name        kebab-case identifier (matches the folder slug)
 *   description one-line hook used by the supervisor for routing decisions
 *   version     semver string
 */
const FrontmatterSchema = z.object({
  name: z
    .string()
    .min(1, "name is required")
    .regex(/^[a-z0-9][a-z0-9-]*$/, "use lowercase, digits, and hyphens"),
  description: z.string().min(1, "description is required"),
  version: z
    .string()
    .regex(/^\d+\.\d+\.\d+([.-].+)?$/, "use semver, e.g. 1.0.0"),
  body: z.string().min(1, "body cannot be empty"),
});

type FieldErrors = Partial<Record<"name" | "description" | "version" | "body", string>>;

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
  const [errors, setErrors] = useState<FieldErrors>({});

  // Lazy-load body when arriving via /skills/[id]
  useEffect(() => {
    if (initial?.body !== undefined) setBody(initial.body);
  }, [initial?.body]);

  const previewFrontmatter = useMemo(
    () => `---\nname: ${name}\ndescription: ${description}\nversion: ${version}\n---`,
    [name, description, version],
  );

  function validate(): { ok: true } | { ok: false; errs: FieldErrors } {
    const result = FrontmatterSchema.safeParse({ name, description, version, body });
    if (result.success) return { ok: true };
    const errs: FieldErrors = {};
    for (const issue of result.error.issues) {
      const k = issue.path[0] as keyof FieldErrors;
      if (k && !errs[k]) errs[k] = issue.message;
    }
    return { ok: false, errs };
  }

  async function save() {
    const v = validate();
    if (!v.ok) {
      setErrors(v.errs);
      toast("Fix validation errors before saving", "err");
      return;
    }
    setErrors({});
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
        <Field label="Name" hint={errors.name}>
          <input
            className={inputClsFor(errors.name)}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="movie-recommender"
          />
        </Field>
        <Field label="Description" hint={errors.description}>
          <input
            className={inputClsFor(errors.description)}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="One-line hook the supervisor reads to decide when to load this skill."
          />
        </Field>
        <Field label="Version" hint={errors.version}>
          <input
            className={inputClsFor(errors.version)}
            value={version}
            onChange={(e) => setVersion(e.target.value)}
            placeholder="1.0.0"
          />
        </Field>
      </div>

      <div>
        <div className="mb-1 text-xs uppercase tracking-wide text-muted">Frontmatter preview</div>
        <pre className="rounded-md border border-border bg-bg/40 p-2 text-xs font-mono text-muted">
          {previewFrontmatter}
        </pre>
      </div>

      {/*
        Monaco must NOT be wrapped in a <label> — the label intercepts clicks
        and forwards focus to its first form control, stealing keystrokes from
        Monaco's hidden textarea. Use a plain div that mimics Field's layout.
      */}
      <div className="block">
        <span className="text-sm font-medium">SKILL.md body</span>
        <div className="mt-1">
          <div className={`overflow-hidden rounded-md border ${errors.body ? "border-red-500/60" : "border-border"}`}>
            <MonacoEditor
              height="500px"
              defaultLanguage="markdown"
              value={body}
              onChange={(v) => setBody(v ?? "")}
              theme="vs-dark"
              options={{
                minimap: { enabled: false },
                wordWrap: "on",
                fontSize: 13,
                lineNumbers: "on",
                scrollBeyondLastLine: false,
                renderWhitespace: "selection",
                tabSize: 2,
              }}
            />
          </div>
        </div>
        <span className="mt-1 block text-xs text-muted">
          {errors.body ?? "Write the markdown body — the frontmatter above is composed from the fields."}
        </span>
      </div>

      <div className="flex items-center gap-2">
        <button onClick={save} disabled={saving || !name} className={buttonCls}>
          {saving ? "Saving…" : initial ? "Save" : "Create"}
        </button>
        <button onClick={() => router.back()} className={ghostBtnCls}>Cancel</button>
      </div>
    </div>
  );
}

function inputClsFor(err: string | undefined): string {
  return err ? `${inputCls} border-red-500/60 focus:ring-red-500/40` : inputCls;
}
