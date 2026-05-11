"use client";

import { useEffect, useState, type CSSProperties } from "react";
import {
  addAgentMcp,
  attachSkill,
  attachTool,
  detachSkill,
  detachTool,
  listAgentMcps,
  listAgentSkills,
  listAgentTools,
  listBuiltinTools,
  listSkills,
  removeAgentMcp,
  type AgentMcp,
  type Skill,
} from "@/lib/control-plane";
import { Field, inputStyle, ghostBtnStyle } from "@/components/ui/Field";
import { Icons } from "@/components/shell/icons";
import { toast } from "@/components/ui/Toast";

interface Props {
  agentId: string;
}

export function Attachments({ agentId }: Props) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 28 }}>
      <SkillsSection agentId={agentId} />
      <McpsSection agentId={agentId} />
      <ToolsSection agentId={agentId} />
    </div>
  );
}

function SectionHeader({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div style={{ marginBottom: 10 }}>
      <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>{title}</h3>
      {subtitle ? (
        <p style={{ margin: "2px 0 0", fontSize: 12, color: "var(--fg-subtle)" }}>{subtitle}</p>
      ) : null}
    </div>
  );
}

function SkillsSection({ agentId }: { agentId: string }) {
  const [attached, setAttached] = useState<Array<Skill & { load_mode: "always" | "discoverable" }>>([]);
  const [available, setAvailable] = useState<Skill[]>([]);
  const [pickId, setPickId] = useState("");
  const [mode, setMode] = useState<"always" | "discoverable">("always");

  async function refresh() {
    const [a, all] = await Promise.all([listAgentSkills(agentId), listSkills()]);
    setAttached(a as Array<Skill & { load_mode: "always" | "discoverable" }>);
    setAvailable(all);
  }
  useEffect(() => { refresh().catch((e) => toast(String(e), "err")); }, [agentId]);

  async function add() {
    if (!pickId) return;
    try {
      await attachSkill(agentId, { agent_id: agentId, skill_id: pickId, load_mode: mode });
      toast("Skill attached");
      setPickId("");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }
  async function remove(sid: string) {
    try {
      await detachSkill(agentId, sid);
      toast("Detached");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }

  const remaining = available.filter((s) => !attached.find((a) => a.id === s.id));

  return (
    <section>
      <SectionHeader title="Skills" subtitle="Attached skills are loaded into this agent's runtime." />
      <div style={chipRow}>
        {attached.length === 0 ? (
          <span style={{ fontSize: 12, color: "var(--fg-subtle)" }}>None attached.</span>
        ) : null}
        {attached.map((s) => (
          <span key={s.id} style={skillChip}>
            <Icons.Skill size={11} />
            <span className="mono">{s.name}</span>
            <span style={{ color: "var(--fg-subtle)", fontSize: 11 }}>· {s.load_mode}</span>
            <button onClick={() => remove(s.id)} style={{ color: "var(--fg-subtle)" }} aria-label={`Detach ${s.name}`}>
              <Icons.X size={11} />
            </button>
          </span>
        ))}
      </div>

      <div style={{ display: "flex", gap: 10, alignItems: "flex-end", marginTop: 12, flexWrap: "wrap" }}>
        <div style={{ minWidth: 200, flex: 1 }}>
          <Field label="Add skill">
            <select style={inputStyle} value={pickId} onChange={(e) => setPickId(e.target.value)}>
              <option value="">Select…</option>
              {remaining.map((s) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </Field>
        </div>
        <div style={{ minWidth: 160 }}>
          <Field label="Load mode">
            <select
              style={inputStyle}
              value={mode}
              onChange={(e) => setMode(e.target.value as "always" | "discoverable")}
            >
              <option value="always">always</option>
              <option value="discoverable">discoverable</option>
            </select>
          </Field>
        </div>
        <button style={{ ...ghostBtnStyle, marginBottom: 16 }} onClick={add} disabled={!pickId}>
          <Icons.Plus size={12} /> Attach
        </button>
      </div>
    </section>
  );
}

function McpsSection({ agentId }: { agentId: string }) {
  const [list, setList] = useState<AgentMcp[]>([]);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secretRef, setSecretRef] = useState("");

  async function refresh() {
    setList(await listAgentMcps(agentId));
  }
  useEffect(() => { refresh().catch((e) => toast(String(e), "err")); }, [agentId]);

  async function add() {
    if (!name || !url) return;
    try {
      await addAgentMcp(agentId, { name, url, auth_secret_ref: secretRef || null, enabled: true });
      toast("MCP server added");
      setName(""); setUrl(""); setSecretRef("");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }
  async function remove(id: string) {
    try {
      await removeAgentMcp(agentId, id);
      toast("Removed");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }

  return (
    <section>
      <SectionHeader
        title="MCP servers"
        subtitle="Per-agent MCP endpoints. Auth is stored as env-var refs only — never raw secrets."
      />
      <ul style={listReset}>
        {list.length === 0 ? (
          <li style={{ fontSize: 12, color: "var(--fg-subtle)" }}>None attached.</li>
        ) : null}
        {list.map((m) => (
          <li key={m.id} style={mcpRow}>
            <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              <span className="mono" style={{ color: "var(--fg)" }}>{m.name}</span>{" "}
              <span style={{ fontSize: 12, color: "var(--fg-subtle)" }}>{m.url}</span>
              {m.auth_secret_ref ? (
                <span style={{ marginLeft: 6, fontSize: 12, color: "var(--fg-subtle)" }}>· ${m.auth_secret_ref}</span>
              ) : null}
            </span>
            <button onClick={() => remove(m.id)} style={ghostBtnStyle}>Remove</button>
          </li>
        ))}
      </ul>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12, marginTop: 12 }}>
        <Field label="Name">
          <input style={inputStyle} value={name} onChange={(e) => setName(e.target.value)} placeholder="exa" />
        </Field>
        <Field label="URL">
          <input style={inputStyle} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…/sse" />
        </Field>
        <Field label="Auth env-var" hint="Name of env var; never the secret itself">
          <input
            style={inputStyle}
            value={secretRef}
            onChange={(e) => setSecretRef(e.target.value)}
            placeholder="EXAMPLE_MCP_TOKEN"
          />
        </Field>
      </div>
      <button style={ghostBtnStyle} onClick={add} disabled={!name || !url}>
        <Icons.Plus size={12} /> Add server
      </button>
    </section>
  );
}

function ToolsSection({ agentId }: { agentId: string }) {
  const [attached, setAttached] = useState<Array<{ tool_name: string }>>([]);
  const [catalog, setCatalog] = useState<Array<{ name: string; description: string }>>([]);
  const [pick, setPick] = useState("");

  async function refresh() {
    const [a, c] = await Promise.all([listAgentTools(agentId), listBuiltinTools()]);
    setAttached(a);
    setCatalog(c);
  }
  useEffect(() => { refresh().catch((e) => toast(String(e), "err")); }, [agentId]);

  const remaining = catalog.filter((c) => !attached.find((a) => a.tool_name === c.name));

  async function add() {
    if (!pick) return;
    try {
      await attachTool(agentId, { tool_name: pick });
      toast("Tool attached");
      setPick("");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }
  async function remove(name: string) {
    try {
      await detachTool(agentId, name);
      toast("Detached");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }

  return (
    <section>
      <SectionHeader title="Builtin tools" />
      <ul style={listReset}>
        {attached.length === 0 ? (
          <li style={{ fontSize: 12, color: "var(--fg-subtle)" }}>None attached.</li>
        ) : null}
        {attached.map((t) => {
          const c = catalog.find((x) => x.name === t.tool_name);
          return (
            <li key={t.tool_name} style={mcpRow}>
              <span>
                <span className="mono" style={{ color: "var(--fg)" }}>{t.tool_name}</span>
                {c ? (
                  <span style={{ marginLeft: 8, fontSize: 12, color: "var(--fg-subtle)" }}>{c.description}</span>
                ) : null}
              </span>
              <button onClick={() => remove(t.tool_name)} style={ghostBtnStyle}>Detach</button>
            </li>
          );
        })}
      </ul>
      <div style={{ display: "flex", gap: 10, alignItems: "flex-end", marginTop: 12 }}>
        <div style={{ minWidth: 240, flex: 1 }}>
          <Field label="Add tool">
            <select style={inputStyle} value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="">Select…</option>
              {remaining.map((c) => (
                <option key={c.name} value={c.name}>{c.name}</option>
              ))}
            </select>
          </Field>
        </div>
        <button style={{ ...ghostBtnStyle, marginBottom: 16 }} onClick={add} disabled={!pick}>
          <Icons.Plus size={12} /> Attach
        </button>
      </div>
    </section>
  );
}

const chipRow: CSSProperties = { display: "flex", flexWrap: "wrap", gap: 6 };
const skillChip: CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  padding: "4px 8px",
  border: "1px solid var(--border-soft)",
  background: "var(--bg-elev)",
  borderRadius: 999,
  fontSize: 12,
  color: "var(--fg-muted)",
};
const listReset: CSSProperties = {
  margin: 0,
  padding: 0,
  listStyle: "none",
  display: "flex",
  flexDirection: "column",
  gap: 6,
};
const mcpRow: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  padding: "8px 12px",
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  fontSize: 13,
};
