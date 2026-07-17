"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  createAgent,
  updateAgent,
  generateAgentPrompt,
  listProviders,
  type Agent,
  type ProviderInfo,
} from "@/lib/control-plane";
import {
  Field,
  Select,
  Switch,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
import { toast } from "@/components/ui/Toast";
import { TestPanel } from "@/components/agent-form/TestPanel";

interface Props {
  initial?: Agent;
  hideActions?: boolean;
}

type Form = {
  name: string;
  description: string;
  provider: string;
  model: string;
  system_prompt: string;
  visibility: "private" | "unlisted" | "public";
  require_tool_approval: boolean;
  ask_user_enabled: boolean;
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
  ask_user_enabled: true,
  subagent_enabled: true,
};

export function AgentForm({ initial, hideActions }: Props) {
  const router = useRouter();
  const [form, setForm] = useState<Form>(initial ? toForm(initial) : blank);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [saving, setSaving] = useState(false);
  const [generating, setGenerating] = useState(false);

  useEffect(() => {
    listProviders()
      .then((ps) => {
        setProviders(ps);
        // New-agent form: default provider/model follow the user's
        // install-time choice (is_default from /providers) — but only while
        // the fields are untouched, so we never clobber user input.
        const def = ps.find((p) => p.is_default);
        if (def && !initial) {
          setForm((f) =>
            f.provider === blank.provider && f.model === blank.model
              ? { ...f, provider: def.id, model: def.default_model ?? def.models[0] ?? f.model }
              : f,
          );
        }
      })
      .catch(() => undefined);
  }, [initial]);

  function set<K extends keyof Form>(k: K, v: Form[K]) {
    setForm((f) => ({ ...f, [k]: v }));
  }

  // Turn the rough description into a polished description + system prompt via
  // the default model. Replaces both fields (per the user flow).
  async function generate() {
    if (!form.description.trim()) {
      toast("Write a short description first", "err");
      return;
    }
    setGenerating(true);
    try {
      const r = await generateAgentPrompt({ name: form.name, description: form.description });
      setForm((f) => ({ ...f, description: r.description, system_prompt: r.system_prompt }));
      toast("Generated");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setGenerating(false);
    }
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
      <div style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: "0 20px" }}>
        <Field label="Display name">
          <input
            style={inputStyle}
            value={form.name}
            onChange={(e) => set("name", e.target.value)}
            placeholder="movie-recommender"
          />
        </Field>
        <Field label="Visibility">
          <Select
            value={form.visibility}
            onChange={(v) => set("visibility", v as Form["visibility"])}
          >
            <option value="private">private</option>
            <option value="unlisted">unlisted</option>
            <option value="public">public</option>
          </Select>
        </Field>
        <Field
          label="Provider"
          hint={providerInfo && !providerInfo.configured ? "API key not set" : undefined}
        >
          <Select
            value={form.provider}
            onChange={(v) => {
              const p = providers.find((x) => x.id === v);
              set("provider", v);
              if (p && p.models[0]) set("model", p.models[0]);
            }}
          >
            {providers.length === 0 ? <option value={form.provider}>{form.provider}</option> : null}
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}{p.configured ? "" : " (no key)"}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Model" hint="Only enabled catalog models can be used.">
          <Select value={form.model} onChange={(v) => set("model", v)} mono>
            {(providerInfo?.models ?? [form.model]).map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </Select>
        </Field>
      </div>

      <Field label="Description" hint="Used by the supervisor when deciding to delegate.">
        <textarea
          style={{ ...inputStyle, resize: "vertical" }}
          rows={2}
          value={form.description}
          onChange={(e) => set("description", e.target.value)}
        />
      </Field>

      <div style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 12.5, fontWeight: 500, color: "var(--fg)" }}>System prompt</span>
          <button
            type="button"
            onClick={generate}
            disabled={generating || !form.description.trim() || providers.length === 0}
            title="Draft the description and system prompt from your description using the default model"
            style={{ ...ghostBtnStyle, fontSize: 12, padding: "5px 10px", opacity: generating || !form.description.trim() ? 0.6 : 1 }}
          >
            <Icons.Sparkle size={13} />
            {generating ? "Generating…" : "Generate from description"}
          </button>
        </div>
        <textarea
          style={{ ...inputStyle, marginTop: 6, fontFamily: "var(--font-mono)", lineHeight: 1.6, resize: "vertical" }}
          rows={10}
          value={form.system_prompt}
          onChange={(e) => set("system_prompt", e.target.value)}
        />
        <span style={{ display: "block", marginTop: 5, fontSize: 11.5, color: "var(--fg-subtle)" }}>
          What this agent does and the policies it must follow. Generate rewrites both this and the description.
        </span>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: "0 20px" }}>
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
        <Switch
          label="Allow clarifying questions"
          hint="Lets this agent pause and ask the user a chip-style question when info is missing. The agent decides when to ask."
          on={form.ask_user_enabled}
          onChange={(v) => set("ask_user_enabled", v)}
        />
      </div>

      {providers.length === 0 ? (
        <div style={{ marginTop: 12, fontSize: 12.5, color: "var(--fg-subtle)" }}>
          No enabled models yet — add one in <strong>Settings → Models &amp; keys</strong>, then pick it here.
        </div>
      ) : null}

      {!hideActions ? (
        <div style={{ display: "flex", gap: 8, paddingTop: 8 }}>
          <button onClick={save} disabled={saving || !form.name || providers.length === 0} style={primaryBtnStyle}>
            {saving ? "Saving…" : initial ? "Save changes" : "Create"}
          </button>
          <button onClick={() => router.back()} style={ghostBtnStyle}>Cancel</button>
        </div>
      ) : null}

      <TestPanel
        agentId={initial?.id}
        provider={form.provider}
        model={form.model}
        systemPrompt={form.system_prompt}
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
    ask_user_enabled: a.ask_user_enabled ?? true,
    subagent_enabled: a.subagent_enabled,
  };
}
