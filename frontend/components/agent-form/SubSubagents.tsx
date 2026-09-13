"use client";

import { useEffect, useState, type CSSProperties } from "react";
import {
  createSubSubagent,
  deleteSubSubagent,
  listBuiltinTools,
  listSubSubagents,
  updateSubSubagent,
  type SubSubagent,
} from "@/lib/control-plane";
import {
  Field,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { toast } from "@/components/ui/Toast";

interface Props {
  agentId: string;
}

export function SubSubagents({ agentId }: Props) {
  const [list, setList] = useState<SubSubagent[]>([]);
  const [catalog, setCatalog] = useState<Array<{ name: string; description: string }>>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<SubSubagent>(blank);
  const [adding, setAdding] = useState(false);

  async function refresh() {
    const [l, c] = await Promise.all([listSubSubagents(agentId), listBuiltinTools()]);
    setList(l);
    setCatalog(c);
  }
  useEffect(() => {
    refresh().catch((e) => toast(String(e), "err"));
  }, [agentId]);

  function toggleTool(name: string) {
    setDraft((d) =>
      d.tools.includes(name)
        ? { ...d, tools: d.tools.filter((t) => t !== name) }
        : { ...d, tools: [...d.tools, name] },
    );
  }

  function startAdd() {
    setDraft(blank);
    setEditing(null);
    setAdding(true);
  }
  function startEdit(s: SubSubagent) {
    setDraft({ ...s });
    setEditing(s.name);
    setAdding(true);
  }
  function cancel() {
    setAdding(false);
    setEditing(null);
    setDraft(blank);
  }

  async function save() {
    if (!draft.name.trim() || !draft.description.trim() || !draft.system_prompt.trim()) {
      toast("Name, description, and prompt are required", "err");
      return;
    }
    try {
      if (editing) {
        await updateSubSubagent(agentId, editing, {
          description: draft.description,
          system_prompt: draft.system_prompt,
          tools: draft.tools,
        });
        toast("Saved");
      } else {
        await createSubSubagent(agentId, draft);
        toast("Sub-agent added");
      }
      cancel();
      await refresh();
    } catch (e) {
      toast(String(e), "err");
    }
  }

  async function remove(name: string) {
    if (!confirm(`Remove sub-agent "${name}"?`)) return;
    try {
      await deleteSubSubagent(agentId, name);
      toast("Removed");
      await refresh();
    } catch (e) {
      toast(String(e), "err");
    }
  }

  return (
    <section style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <header>
        <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Sub-agents</h3>
        <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--fg-subtle)" }}>
          Domain-specific helpers this agent can delegate to via the <span className="mono">task()</span> tool.
          They run alongside the built-in defaults (<span className="mono">general-purpose</span>, <span className="mono">research-agent</span>, <span className="mono">summarizer</span>).
          Tool picks are limited to builtins for v1.5.
        </p>
      </header>

      {list.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--fg-subtle)" }}>None configured.</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {list.map((s) => (
            <div key={s.name} style={cardStyle}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span className="mono" style={{ fontSize: 13, fontWeight: 600 }}>{s.name}</span>
                    {s.tools.length > 0 ? (
                      <span style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
                        · {s.tools.join(", ")}
                      </span>
                    ) : (
                      <span style={{ fontSize: 11, color: "var(--fg-subtle)" }}>· no tools</span>
                    )}
                  </div>
                  <p style={{ margin: "4px 0 0", fontSize: 12, color: "var(--fg-muted)" }}>{s.description}</p>
                </div>
                <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                  <button onClick={() => startEdit(s)} style={ghostBtnStyle}>Edit</button>
                  <button onClick={() => remove(s.name)} style={ghostBtnStyle} title="Remove">
                    <Icons.X size={12} />
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {!adding ? (
        <div>
          <button onClick={startAdd} style={primaryBtnStyle}>Add sub-agent</button>
        </div>
      ) : (
        <div style={editorStyle}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
            <h4 style={{ margin: 0, fontSize: 13, fontWeight: 600 }}>
              {editing ? `Edit ${editing}` : "New sub-agent"}
            </h4>
          </div>
          <Field label="Name" hint="Used by the parent agent in task(name=…)">
            <input
              style={inputStyle}
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              placeholder="letterboxd-helper"
              disabled={!!editing}
            />
          </Field>
          <Field label="Description" hint="What this helper does. The parent uses this to decide when to call it.">
            <input
              style={inputStyle}
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </Field>
          <Field label="System prompt">
            <textarea
              style={{ ...inputStyle, fontFamily: "var(--font-mono)", lineHeight: 1.55, resize: "vertical" }}
              rows={6}
              value={draft.system_prompt}
              onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
            />
          </Field>
          <Field label="Tools" hint="Exactly what this helper gets — built-in tools only, and nothing is inherited from the parent (no MCP tools, no skills).">
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {catalog.length === 0 ? (
                <span style={{ fontSize: 12, color: "var(--fg-subtle)" }}>No builtin tools available.</span>
              ) : (
                catalog.map((c) => {
                  const on = draft.tools.includes(c.name);
                  return (
                    <button
                      key={c.name}
                      onClick={() => toggleTool(c.name)}
                      style={{
                        ...toolPillStyle,
                        ...(on ? toolPillActiveStyle : null),
                      }}
                      title={c.description}
                    >
                      {on ? <Icons.Check size={11} /> : null}
                      <span className="mono">{c.name}</span>
                    </button>
                  );
                })
              )}
            </div>
          </Field>
          <div style={{ display: "flex", gap: 8 }}>
            <button onClick={save} style={primaryBtnStyle}>
              {editing ? "Save changes" : "Add"}
            </button>
            <button onClick={cancel} style={ghostBtnStyle}>Cancel</button>
          </div>
        </div>
      )}
    </section>
  );
}

const blank: SubSubagent = {
  name: "",
  description: "",
  system_prompt: "",
  tools: [],
};

const cardStyle: CSSProperties = {
  padding: "12px 14px",
  border: "1px solid var(--line-soft)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
};

const editorStyle: CSSProperties = {
  padding: 14,
  border: "1px dashed var(--line-soft)",
  borderRadius: "var(--radius)",
  background: "color-mix(in oklab, var(--bg-elev) 50%, transparent)",
};

const toolPillStyle: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "5px 10px",
  border: "1px solid var(--line-soft)",
  borderRadius: 999,
  fontSize: 12,
  color: "var(--fg-muted)",
  background: "var(--bg-elev)",
};

const toolPillActiveStyle: CSSProperties = {
  borderColor: "var(--accent)",
  color: "var(--accent)",
  background: "var(--accent-soft)",
};
