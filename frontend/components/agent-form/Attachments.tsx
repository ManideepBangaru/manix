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
import {
  Field,
  Select,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { toast } from "@/components/ui/Toast";

interface Props {
  agentId: string;
}

export function Attachments({ agentId }: Props) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      <SkillsSection agentId={agentId} />
      <McpsSection agentId={agentId} />
      <ToolsSection agentId={agentId} />
    </div>
  );
}

function SectionHead({ title, sub }: { title: string; sub?: string }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>{title}</h3>
      {sub ? <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--fg-subtle)" }}>{sub}</p> : null}
    </div>
  );
}

// ── Skills ──────────────────────────────────────────────────────────────────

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
      <SectionHead title="Skills" sub="Tools the agent can call. `always` skills are baked into instructions; `discoverable` ones load on demand." />
      {attached.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--fg-subtle)", marginBottom: 10 }}>None attached.</div>
      ) : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
          {attached.map((s) => (
            <span key={s.id} style={chipStyle}>
              <Icons.Skill size={11} />
              <span className="mono">{s.name}</span>
              <span style={{ color: "var(--fg-subtle)", fontSize: 10.5 }}>· {s.load_mode}</span>
              <button onClick={() => remove(s.id)} style={{ color: "var(--fg-subtle)", marginLeft: 2 }} title="Detach">
                <Icons.X size={11} />
              </button>
            </span>
          ))}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: 10, alignItems: "end" }}>
        <Field label="Add skill">
          <Select value={pickId} onChange={setPickId}>
            <option value="">Select…</option>
            {remaining.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </Select>
        </Field>
        <Field label="Load mode">
          <Select value={mode} onChange={(v) => setMode(v as "always" | "discoverable")}>
            <option value="always">always</option>
            <option value="discoverable">discoverable</option>
          </Select>
        </Field>
        <button onClick={add} disabled={!pickId} style={{ ...primaryBtnStyle, marginBottom: 16 }}>Attach</button>
      </div>
    </section>
  );
}

// ── MCPs ────────────────────────────────────────────────────────────────────

function McpsSection({ agentId }: { agentId: string }) {
  const [list, setList] = useState<AgentMcp[]>([]);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [authToken, setAuthToken] = useState("");

  async function refresh() { setList(await listAgentMcps(agentId)); }
  useEffect(() => { refresh().catch((e) => toast(String(e), "err")); }, [agentId]);

  async function add() {
    if (!name || !url) return;
    try {
      await addAgentMcp(agentId, { name, url, auth_token: authToken || null, enabled: true });
      toast("MCP server added");
      setName(""); setUrl(""); setAuthToken("");
      await refresh();
    } catch (e) { toast(String(e), "err"); }
  }
  async function remove(id: string) {
    try { await removeAgentMcp(agentId, id); toast("Removed"); await refresh(); }
    catch (e) { toast(String(e), "err"); }
  }

  return (
    <section>
      <SectionHead title="MCP servers" sub="Per-agent MCP servers loaded as tools at run time. Auth tokens are encrypted at rest — you enter the value once and it's never shown again." />
      {list.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--fg-subtle)", marginBottom: 10 }}>None attached.</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 12 }}>
          {list.map((m) => (
            <div key={m.id} style={rowStyle}>
              <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                <span className="mono" style={{ fontSize: 13 }}>{m.name}</span>
                <span style={{ fontSize: 11.5, color: "var(--fg-subtle)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {m.url}
                  {m.has_auth_token ? <> · <span className="mono">token set</span></> : null}
                </span>
              </div>
              <button onClick={() => remove(m.id)} style={ghostBtnStyle}>Remove</button>
            </div>
          ))}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.6fr 1fr", gap: 10 }}>
        <Field label="Name">
          <input style={inputStyle} value={name} onChange={(e) => setName(e.target.value)} placeholder="exa" />
        </Field>
        <Field label="URL">
          <input style={inputStyle} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…/sse" />
        </Field>
        <Field label="Auth token" hint="Bearer token; encrypted at rest, write-only.">
          <input type="password" style={inputStyle} value={authToken} onChange={(e) => setAuthToken(e.target.value)} placeholder="secret token (optional)" />
        </Field>
      </div>
      <div>
        <button onClick={add} disabled={!name || !url} style={primaryBtnStyle}>Add server</button>
      </div>
    </section>
  );
}

// ── Builtin tools ───────────────────────────────────────────────────────────

function ToolsSection({ agentId }: { agentId: string }) {
  const [attached, setAttached] = useState<Array<{ tool_name: string }>>([]);
  const [catalog, setCatalog] = useState<Array<{ name: string; description: string }>>([]);
  const [pick, setPick] = useState("");

  async function refresh() {
    const [a, c] = await Promise.all([listAgentTools(agentId), listBuiltinTools()]);
    setAttached(a); setCatalog(c);
  }
  useEffect(() => { refresh().catch((e) => toast(String(e), "err")); }, [agentId]);

  const remaining = catalog.filter((c) => !attached.find((a) => a.tool_name === c.name));

  async function add() {
    if (!pick) return;
    try {
      await attachTool(agentId, { tool_name: pick });
      toast("Tool attached"); setPick(""); await refresh();
    } catch (e) { toast(String(e), "err"); }
  }
  async function remove(n: string) {
    try { await detachTool(agentId, n); toast("Detached"); await refresh(); }
    catch (e) { toast(String(e), "err"); }
  }

  return (
    <section>
      <SectionHead title="Builtin tools" />
      {attached.length === 0 ? (
        <div style={{ fontSize: 12, color: "var(--fg-subtle)", marginBottom: 10 }}>None attached.</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 12 }}>
          {attached.map((t) => {
            const c = catalog.find((x) => x.name === t.tool_name);
            return (
              <div key={t.tool_name} style={rowStyle}>
                <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                  <span className="mono" style={{ fontSize: 13 }}>{t.tool_name}</span>
                  {c ? <span style={{ fontSize: 11.5, color: "var(--fg-subtle)" }}>{c.description}</span> : null}
                </div>
                <button onClick={() => remove(t.tool_name)} style={ghostBtnStyle}>Detach</button>
              </div>
            );
          })}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "1fr auto", gap: 10, alignItems: "end" }}>
        <Field label="Add tool">
          <Select value={pick} onChange={setPick}>
            <option value="">Select…</option>
            {remaining.map((c) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </Select>
        </Field>
        <button onClick={add} disabled={!pick} style={{ ...primaryBtnStyle, marginBottom: 16 }}>Attach</button>
      </div>
    </section>
  );
}

const chipStyle: CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6,
  padding: "4px 8px",
  border: "1px solid var(--line-soft)",
  background: "var(--bg-elev)",
  borderRadius: 999,
  fontSize: 12,
  color: "var(--fg-muted)",
};

const rowStyle: CSSProperties = {
  display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12,
  padding: "10px 12px",
  border: "1px solid var(--line-soft)",
  background: "var(--bg-elev)",
  borderRadius: "var(--radius)",
};
