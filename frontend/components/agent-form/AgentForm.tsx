"use client";

import { useEffect, useState, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import {
  createAgent,
  updateAgent,
  listProviders,
  type Agent,
  type ProviderInfo,
} from "@/lib/control-plane";
import { Field, inputStyle, primaryBtnStyle, ghostBtnStyle } from "@/components/ui/Field";
import { Switch } from "@/components/admin/ui";
import { Icons } from "@/components/shell/icons";
import { toast } from "@/components/ui/Toast";

interface Props {
  initial?: Agent;
}

type Form = {
  name: string;
  description: string;
  provider: string;
  model: string;
  system_prompt: string;
  visibility: "private" | "unlisted" | "public";
  require_tool_approval: boolean;
  subagent_enabled: boolean;
};

const blank: Form = {
  name: "",
  description: "",
  provider: "anthropic",
  model: "claude-haiku-4-5-20251001",
  system_prompt: "",
  visibility: "private",
  require_tool_approval: false,
  subagent_enabled: true,
};

export function AgentForm({ initial }: Props) {
  const router = useRouter();
  const [form, setForm] = useState<Form>(initial ? toForm(initial) : blank);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    listProviders().then(setProviders).catch(() => undefined);
  }, []);

  function set<K extends keyof Form>(k: K, v: Form[K]) {
    setForm((f) => ({ ...f, [k]: v }));
  }

  async function save() {
    setSaving(true);
    try {
      if (initial) {
        await updateAgent(initial.id, form);
        toast("Saved");
      } else {
        const created = await createAgent(form);
        toast("Created");
        router.replace(`/agents/${created.id}`);
      }
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setSaving(false);
    }
  }

  const providerInfo = providers.find((p) => p.id === form.provider);

  return (
    <div>
      <Field label="Display name">
        <input
          style={inputStyle}
          value={form.name}
          onChange={(e) => set("name", e.target.value)}
          placeholder="movie-recommender"
        />
      </Field>

      <Field label="Description" hint="Used by the supervisor when deciding to delegate.">
        <textarea
          style={{ ...inputStyle, resize: "vertical", minHeight: 60 }}
          rows={2}
          value={form.description}
          onChange={(e) => set("description", e.target.value)}
        />
      </Field>

      <div style={grid2}>
        <Field
          label="Provider"
          hint={providerInfo && !providerInfo.configured ? "API key not set" : undefined}
        >
          <SelectWrap>
            <select
              style={{ ...inputStyle, appearance: "none", paddingRight: 30 }}
              value={form.provider}
              onChange={(e) => {
                const p = providers.find((x) => x.id === e.target.value);
                set("provider", e.target.value);
                if (p && p.models[0]) set("model", p.models[0]);
              }}
            >
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                  {p.configured ? "" : " (no key)"}
                </option>
              ))}
            </select>
          </SelectWrap>
        </Field>

        <Field label="Model">
          <SelectWrap>
            <select
              style={{ ...inputStyle, appearance: "none", paddingRight: 30, fontFamily: "var(--font-mono)" }}
              value={form.model}
              onChange={(e) => set("model", e.target.value)}
            >
              {(providerInfo?.models ?? [form.model]).map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
          </SelectWrap>
        </Field>
      </div>

      <Field label="System prompt" hint="What this agent does and the policies it must follow.">
        <div style={codeWrap}>
          <div style={codeBar}>
            <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
              system prompt · markdown
            </span>
          </div>
          <textarea
            style={{
              width: "100%",
              padding: "12px 14px",
              background: "var(--bg-sunken)",
              border: 0,
              color: "var(--fg-muted)",
              fontFamily: "var(--font-mono)",
              fontSize: 12.5,
              lineHeight: 1.6,
              resize: "vertical",
              outline: 0,
              minHeight: 160,
            }}
            rows={8}
            value={form.system_prompt}
            onChange={(e) => set("system_prompt", e.target.value)}
          />
        </div>
      </Field>

      <div style={grid2}>
        <Field label="Visibility">
          <SelectWrap>
            <select
              style={{ ...inputStyle, appearance: "none", paddingRight: 30 }}
              value={form.visibility}
              onChange={(e) => set("visibility", e.target.value as Form["visibility"])}
            >
              <option value="private">private</option>
              <option value="unlisted">unlisted</option>
              <option value="public">public</option>
            </select>
          </SelectWrap>
        </Field>
        <div />
      </div>

      <div style={grid2}>
        <Switch
          label="Require tool approval (HITL)"
          hint="Pauses execution before destructive tools so a human can confirm."
          on={form.require_tool_approval}
          onChange={(v) => set("require_tool_approval", v)}
        />
        <Switch
          label="Enabled in routing"
          hint="When off, the supervisor will not route to this agent."
          on={form.subagent_enabled}
          onChange={(v) => set("subagent_enabled", v)}
        />
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 8, paddingTop: 4 }}>
        <button onClick={save} disabled={saving || !form.name} style={{ ...primaryBtnStyle, opacity: saving || !form.name ? 0.5 : 1 }}>
          {saving ? "Saving…" : initial ? "Save changes" : "Create"}
        </button>
        <button onClick={() => router.back()} style={ghostBtnStyle}>Cancel</button>
      </div>
    </div>
  );
}

function SelectWrap({ children }: { children: React.ReactNode }) {
  return (
    <div style={{ position: "relative" }}>
      {children}
      <Icons.ChevronD
        size={13}
        style={{
          position: "absolute",
          right: 10,
          top: "50%",
          transform: "translateY(-50%)",
          pointerEvents: "none",
          color: "var(--fg-subtle)",
        }}
      />
    </div>
  );
}

function toForm(a: Agent): Form {
  return {
    name: a.name,
    description: a.description,
    provider: a.provider,
    model: a.model,
    system_prompt: a.system_prompt,
    visibility: a.visibility,
    require_tool_approval: a.require_tool_approval,
    subagent_enabled: a.subagent_enabled,
  };
}

const grid2: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "1fr 1fr",
  gap: "0 20px",
};
const codeWrap: CSSProperties = {
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  overflow: "hidden",
  background: "var(--bg-sunken)",
};
const codeBar: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  padding: "6px 10px",
  background: "var(--bg-elev)",
  borderBottom: "1px solid var(--border-soft)",
};
