"use client";

import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import dynamic from "next/dynamic";
import { z } from "zod";
import {
  createSkill,
  updateSkill,
  generateSkill,
  type Skill,
} from "@/lib/control-plane";
import {
  Field,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { toast } from "@/components/ui/Toast";

const MonacoEditor = dynamic(
  () => import("@monaco-editor/react").then((m) => m.default),
  {
    ssr: false,
    loading: () => (
      <div className="skeleton" style={{ height: 460 }} />
    ),
  },
);

const FrontmatterSchema = z.object({
  name: z.string().min(1, "name is required").regex(/^[a-z0-9][a-z0-9-]*$/, "use lowercase, digits, and hyphens"),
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
  const [generating, setGenerating] = useState(false);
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

  // Draft name + description + SKILL.md body from the rough description using
  // the default model, and fill all three fields.
  async function generate() {
    if (!description.trim()) {
      toast("Write a short description first", "err");
      return;
    }
    setGenerating(true);
    try {
      const r = await generateSkill({ description });
      setName(r.name);
      setDescription(r.description);
      setBody(r.body);
      setErrors({});
      toast("Generated");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setGenerating(false);
    }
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
    <div>
      <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 10 }}>
        <button
          type="button"
          onClick={generate}
          disabled={generating || !description.trim()}
          title="Draft the name, description and SKILL.md body from your description using the default model"
          style={{ ...ghostBtnStyle, fontSize: 12, padding: "6px 11px", opacity: generating || !description.trim() ? 0.6 : 1 }}
        >
          <Icons.Sparkle size={13} />
          {generating ? "Generating…" : "Generate from description"}
        </button>
      </div>
      <div className="rf-skill-meta-grid">
        <Field label="Name" hint={errors.name}>
          <input
            style={errorOr(inputStyle, errors.name)}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="movie-recommender"
          />
        </Field>
        <Field label="Description" hint={errors.description}>
          <input
            style={errorOr(inputStyle, errors.description)}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="One-line hook the supervisor reads to decide when to load this skill."
          />
        </Field>
        <Field label="Version" hint={errors.version}>
          <input
            style={errorOr(inputStyle, errors.version)}
            value={version}
            onChange={(e) => setVersion(e.target.value)}
            placeholder="1.0.0"
          />
        </Field>
      </div>

      <div style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 10.5, color: "var(--fg-subtle)", textTransform: "uppercase", letterSpacing: 0.6, fontWeight: 600, marginBottom: 6 }}>
          Frontmatter preview
        </div>
        <pre style={{
          margin: 0,
          padding: "10px 12px",
          background: "var(--bg-sunken)",
          border: "1px solid var(--line-soft)",
          borderRadius: "var(--radius)",
          fontSize: 12, color: "var(--fg-muted)",
          whiteSpace: "pre-wrap",
        }}>{previewFrontmatter}</pre>
      </div>

      <div className="rf-editor-shell">
        <div style={editorMain}>
          <div style={editorHead}>
            <div style={{ display: "flex", gap: 4 }}>
              <span style={{ ...fileTab, ...fileTabActive }}>
                <Icons.Paper size={12} /> SKILL.md
              </span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--fg-subtle)", fontSize: 11.5 }}>
              <Icons.Dot size={7} color="var(--ok)" /> {initial ? "loaded" : "draft"}
            </div>
          </div>
          <div style={{ flex: 1, minHeight: 0 }}>
            <MonacoEditor
              height="460px"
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
                // Recompute size when the layout reflows (e.g. the aside
                // stacks below the editor on mobile).
                automaticLayout: true,
              }}
            />
          </div>
        </div>

        <aside style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={sideSection}>
            <div style={sideLabel}>Tips</div>
            <ul style={sideList}>
              <li>Start with a one-line description — it shows up in routing prompts.</li>
              <li>Use semver. v1.0.0 → v1.0.1 for fixes, v1.1.0 for additive changes.</li>
              <li>Reference assets via the virtual filesystem at runtime.</li>
            </ul>
          </div>
          <div style={sideSection}>
            <div style={sideLabel}>Frontmatter</div>
            <ul style={sideList}>
              <li><span className="mono">name</span> · kebab-case slug</li>
              <li><span className="mono">description</span> · ≤120 char hook</li>
              <li><span className="mono">version</span> · semver</li>
            </ul>
          </div>
        </aside>
      </div>

      {errors.body ? (
        <p style={{ marginTop: 8, fontSize: 12, color: "var(--err)" }}>{errors.body}</p>
      ) : null}

      <div style={{ display: "flex", gap: 8, paddingTop: 16 }}>
        <button onClick={save} disabled={saving || !name} style={primaryBtnStyle}>
          {saving ? "Saving…" : initial ? "Save" : "Create"}
        </button>
        <button onClick={() => router.back()} style={ghostBtnStyle}>Cancel</button>
      </div>
    </div>
  );
}

function errorOr(base: CSSProperties, err?: string): CSSProperties {
  return err
    ? { ...base, borderColor: "color-mix(in oklab, var(--err) 60%, var(--line))" }
    : base;
}

const editorMain: CSSProperties = {
  border: "1px solid var(--line-soft)",
  borderRadius: "var(--radius-lg)",
  overflow: "hidden",
  background: "var(--bg-sunken)",
  display: "flex",
  flexDirection: "column",
};

const editorHead: CSSProperties = {
  display: "flex", justifyContent: "space-between", alignItems: "center",
  padding: "6px 8px",
  background: "var(--bg-elev)",
  borderBottom: "1px solid var(--line-soft)",
};

const fileTab: CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6,
  padding: "5px 10px",
  borderRadius: "var(--radius)",
  fontSize: 12, color: "var(--fg-subtle)",
  fontFamily: "var(--font-mono)",
};

const fileTabActive: CSSProperties = {
  background: "var(--bg-sunken)",
  color: "var(--fg)",
  boxShadow: "inset 0 0 0 1px var(--line-soft)",
};

const sideSection: CSSProperties = {
  padding: "12px 14px",
  border: "1px solid var(--line-soft)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
};

const sideLabel: CSSProperties = {
  fontSize: 10.5, color: "var(--fg-subtle)",
  textTransform: "uppercase", letterSpacing: 0.6,
  fontWeight: 600, marginBottom: 8,
};

const sideList: CSSProperties = {
  margin: 0, padding: 0, listStyle: "none",
  display: "flex", flexDirection: "column", gap: 6,
  fontSize: 12.5, color: "var(--fg-muted)",
};
