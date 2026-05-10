"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  createAgent,
  updateAgent,
  listProviders,
  type Agent,
  type ProviderInfo,
} from "@/lib/control-plane";
import { Field, buttonCls, ghostBtnCls, inputCls } from "@/components/ui/Field";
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

  useEffect(() => { listProviders().then(setProviders).catch(() => undefined); }, []);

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
    <div className="space-y-4">
      <Field label="Name">
        <input
          className={inputCls}
          value={form.name}
          onChange={(e) => set("name", e.target.value)}
          placeholder="movie-recommender"
        />
      </Field>

      <Field label="Description" hint="Used by the supervisor when deciding to delegate.">
        <textarea
          className={inputCls}
          rows={2}
          value={form.description}
          onChange={(e) => set("description", e.target.value)}
        />
      </Field>

      <div className="grid grid-cols-2 gap-3">
        <Field
          label="Provider"
          hint={providerInfo && !providerInfo.configured ? "API key not set" : undefined}
        >
          <select
            className={inputCls}
            value={form.provider}
            onChange={(e) => {
              const p = providers.find((x) => x.id === e.target.value);
              set("provider", e.target.value);
              if (p && p.models[0]) set("model", p.models[0]);
            }}
          >
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}{p.configured ? "" : " (no key)"}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Model">
          <select
            className={inputCls}
            value={form.model}
            onChange={(e) => set("model", e.target.value)}
          >
            {(providerInfo?.models ?? [form.model]).map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </select>
        </Field>
      </div>

      <Field label="System prompt">
        <textarea
          className={inputCls + " font-mono"}
          rows={8}
          value={form.system_prompt}
          onChange={(e) => set("system_prompt", e.target.value)}
        />
      </Field>

      <div className="grid grid-cols-2 gap-3">
        <Field label="Visibility">
          <select
            className={inputCls}
            value={form.visibility}
            onChange={(e) => set("visibility", e.target.value as Form["visibility"])}
          >
            <option value="private">private</option>
            <option value="unlisted">unlisted</option>
            <option value="public">public</option>
          </select>
        </Field>
        <div className="flex flex-col justify-end gap-1.5 text-sm">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.require_tool_approval}
              onChange={(e) => set("require_tool_approval", e.target.checked)}
            />
            Require tool approval (HITL)
          </label>
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.subagent_enabled}
              onChange={(e) => set("subagent_enabled", e.target.checked)}
            />
            Subagent enabled
          </label>
        </div>
      </div>

      <div className="flex items-center gap-2 pt-2">
        <button onClick={save} disabled={saving || !form.name} className={buttonCls}>
          {saving ? "Saving…" : initial ? "Save changes" : "Create"}
        </button>
        <button onClick={() => router.back()} className={ghostBtnCls}>Cancel</button>
      </div>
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
