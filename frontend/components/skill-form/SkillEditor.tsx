"use client";

import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import dynamic from "next/dynamic";
import { z } from "zod";
import {
  createSkill,
  updateSkill,
  type Skill,
} from "@/lib/control-plane";
import { Field, inputStyle, primaryBtnStyle, ghostBtnStyle } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";
import { Icons } from "@/components/shell/icons";

const MonacoEditor = dynamic(
  () => import("@monaco-editor/react").then((m) => m.default),
  {
    ssr: false,
    loading: () => (
      <div style={{ minHeight: 500, padding: 12 }}>
        <div className="shimmer" style={{ height: 12, width: "40%", marginBottom: 6 }} />
        <div className="shimmer" style={{ height: 12, width: "70%", marginBottom: 6 }} />
        <div className="shimmer" style={{ height: 12, width: "55%" }} />
      </div>
    ),
  },
);

const FrontmatterSchema = z.object({
  name: z
    .string()
    .min(1, "name is required")
    .regex(/^[a-z0-9][a-z0-9-]*$/, "use lowercase, digits, and hyphens"),
  description: z.string().min(1, "description is required"),
  version: z.string().regex(/^\d+\.\d+\.\d+([.-].+)?$/, "use semver, e.g. 1.0.0"),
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

  function errStyle(err: string | undefined): CSSProperties {
    return err
      ? { ...inputStyle, borderColor: "color-mix(in oklab, var(--err) 60%, var(--border))" }
      : inputStyle;
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr 1fr", gap: 16 }}>
        <Field label="Name" hint={errors.name}>
          <input
            style={errStyle(errors.name)}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="movie-recommender"
          />
        </Field>
        <Field label="Description" hint={errors.description}>
          <input
            style={errStyle(errors.description)}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="One-line hook the supervisor reads to decide when to load this skill."
          />
        </Field>
        <Field label="Version" hint={errors.version}>
          <input
            style={errStyle(errors.version)}
            value={version}
            onChange={(e) => setVersion(e.target.value)}
            placeholder="1.0.0"
          />
        </Field>
      </div>

      <div style={{ marginBottom: 12 }}>
        <div style={{ fontSize: 10.5, color: "var(--fg-subtle)", textTransform: "uppercase", letterSpacing: 0.6, fontWeight: 600, marginBottom: 6 }}>
          Frontmatter preview
        </div>
        <pre style={{
          margin: 0,
          padding: "10px 12px",
          background: "var(--bg-sunken)",
          border: "1px solid var(--border-soft)",
          borderRadius: "var(--radius)",
          color: "var(--fg-muted)",
          fontFamily: "var(--font-mono)",
          fontSize: 12,
          lineHeight: 1.55,
          whiteSpace: "pre-wrap",
        }}>
          {previewFrontmatter}
        </pre>
      </div>

      <div>
        <div style={{ fontSize: 12.5, fontWeight: 500, color: "var(--fg)", marginBottom: 6 }}>SKILL.md body</div>
        <div style={editorWrap(!!errors.body)}>
          <div style={editorBar}>
            <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)", display: "inline-flex", alignItems: "center", gap: 6 }}>
              <Icons.Paper size={12} /> SKILL.md
            </span>
          </div>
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
        <span style={{ display: "block", marginTop: 5, fontSize: 11.5, color: errors.body ? "var(--err)" : "var(--fg-subtle)" }}>
          {errors.body ?? "Write the markdown body — the frontmatter above is composed from the fields."}
        </span>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 16 }}>
        <button onClick={save} disabled={saving || !name} style={{ ...primaryBtnStyle, opacity: saving || !name ? 0.5 : 1 }}>
          {saving ? "Saving…" : initial ? "Save" : "Create"}
        </button>
        <button onClick={() => router.back()} style={ghostBtnStyle}>Cancel</button>
      </div>
    </div>
  );
}

function editorWrap(hasError: boolean): CSSProperties {
  return {
    border: `1px solid ${hasError ? "color-mix(in oklab, var(--err) 60%, var(--border))" : "var(--border-soft)"}`,
    borderRadius: "var(--radius-lg)",
    overflow: "hidden",
    background: "var(--bg-sunken)",
  };
}
const editorBar: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  padding: "6px 10px",
  background: "var(--bg-elev)",
  borderBottom: "1px solid var(--border-soft)",
};
