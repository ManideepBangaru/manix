"use client";

import { useEffect, useState } from "react";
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
import { Field, ghostBtnCls, inputCls } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";

interface Props {
  agentId: string;
}

export function Attachments({ agentId }: Props) {
  return (
    <div className="space-y-8">
      <SkillsSection agentId={agentId} />
      <McpsSection agentId={agentId} />
      <ToolsSection agentId={agentId} />
    </div>
  );
}

// ---- Skills --------------------------------------------------------------

function SkillsSection({ agentId }: { agentId: string }) {
  const [attached, setAttached] = useState<
    Array<Skill & { load_mode: "always" | "discoverable" }>
  >([]);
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
      <h3 className="mb-2 text-sm font-semibold">Skills</h3>
      <ul className="mb-3 space-y-1">
        {attached.length === 0 ? (
          <li className="text-xs text-muted">None attached.</li>
        ) : null}
        {attached.map((s) => (
          <li key={s.id} className="flex items-center justify-between rounded-md border border-border px-3 py-1.5 text-sm">
            <span>
              {s.name}{" "}
              <span className="text-xs text-muted">· {s.load_mode}</span>
            </span>
            <button onClick={() => remove(s.id)} className={ghostBtnCls}>Detach</button>
          </li>
        ))}
      </ul>

      <div className="flex items-end gap-2">
        <Field label="Add skill">
          <select className={inputCls} value={pickId} onChange={(e) => setPickId(e.target.value)}>
            <option value="">Select…</option>
            {remaining.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
        </Field>
        <Field label="Load mode">
          <select className={inputCls} value={mode} onChange={(e) => setMode(e.target.value as "always" | "discoverable")}>
            <option value="always">always</option>
            <option value="discoverable">discoverable</option>
          </select>
        </Field>
        <button className={ghostBtnCls} onClick={add} disabled={!pickId}>Attach</button>
      </div>
    </section>
  );
}

// ---- MCPs ----------------------------------------------------------------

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
      <h3 className="mb-2 text-sm font-semibold">MCP servers</h3>
      <ul className="mb-3 space-y-1">
        {list.length === 0 ? <li className="text-xs text-muted">None attached.</li> : null}
        {list.map((m) => (
          <li key={m.id} className="flex items-center justify-between rounded-md border border-border px-3 py-1.5 text-sm">
            <span className="truncate">
              <span className="font-mono">{m.name}</span>{" "}
              <span className="text-xs text-muted">{m.url}</span>
              {m.auth_secret_ref ? <span className="ml-1 text-xs text-muted">· ${m.auth_secret_ref}</span> : null}
            </span>
            <button onClick={() => remove(m.id)} className={ghostBtnCls}>Remove</button>
          </li>
        ))}
      </ul>

      <div className="grid grid-cols-3 gap-2">
        <Field label="Name"><input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="exa" /></Field>
        <Field label="URL"><input className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…/sse" /></Field>
        <Field label="Auth env-var" hint="Name of env var; never the secret itself">
          <input className={inputCls} value={secretRef} onChange={(e) => setSecretRef(e.target.value)} placeholder="EXAMPLE_MCP_TOKEN" />
        </Field>
      </div>
      <div className="mt-2">
        <button className={ghostBtnCls} onClick={add} disabled={!name || !url}>Add server</button>
      </div>
    </section>
  );
}

// ---- Builtin tools -------------------------------------------------------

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
      <h3 className="mb-2 text-sm font-semibold">Builtin tools</h3>
      <ul className="mb-3 space-y-1">
        {attached.length === 0 ? <li className="text-xs text-muted">None attached.</li> : null}
        {attached.map((t) => {
          const c = catalog.find((x) => x.name === t.tool_name);
          return (
            <li key={t.tool_name} className="flex items-center justify-between rounded-md border border-border px-3 py-1.5 text-sm">
              <span>
                <span className="font-mono">{t.tool_name}</span>
                {c ? <span className="ml-2 text-xs text-muted">{c.description}</span> : null}
              </span>
              <button onClick={() => remove(t.tool_name)} className={ghostBtnCls}>Detach</button>
            </li>
          );
        })}
      </ul>
      <div className="flex items-end gap-2">
        <Field label="Add tool">
          <select className={inputCls} value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value="">Select…</option>
            {remaining.map((c) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </select>
        </Field>
        <button className={ghostBtnCls} onClick={add} disabled={!pick}>Attach</button>
      </div>
    </section>
  );
}
