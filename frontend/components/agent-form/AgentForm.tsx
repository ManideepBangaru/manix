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
import {
  Field,
  Select,
  Switch,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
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
  clarification_mode: "off" | "when_needed" | "calibration_first" | "always_confirm";
  subagent_enabled: boolean;
  routing_profile: {
    use_when: string;
    avoid_when: string;
    examples: string[];
  };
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
  clarification_mode: "when_needed",
  subagent_enabled: true,
  routing_profile: { use_when: "", avoid_when: "", examples: [] },
};

export function AgentForm({ initial, hideActions }: Props) {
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
        <Field label="Model" hint="Suggested: claude-sonnet-4-5 for engineering tasks.">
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

      <Field
        label="Routing profile"
        hint="Describe when this agent owns a request and when it should not be selected."
      >
        <textarea
          style={{ ...inputStyle, resize: "vertical" }}
          rows={3}
          value={form.routing_profile.use_when}
          onChange={(e) =>
            set("routing_profile", { ...form.routing_profile, use_when: e.target.value })
          }
          placeholder="Use for movie recommendations, taste calibration, and watchlists."
        />
        <textarea
          style={{ ...inputStyle, resize: "vertical", marginTop: 8 }}
          rows={2}
          value={form.routing_profile.avoid_when}
          onChange={(e) =>
            set("routing_profile", { ...form.routing_profile, avoid_when: e.target.value })
          }
          placeholder="Avoid for film production research or general entertainment news."
        />
      </Field>

      <Field label="System prompt" hint="What this agent does and the policies it must follow.">
        <textarea
          style={{ ...inputStyle, fontFamily: "var(--font-mono)", lineHeight: 1.6, resize: "vertical" }}
          rows={10}
          value={form.system_prompt}
          onChange={(e) => set("system_prompt", e.target.value)}
        />
      </Field>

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
        <Field label="Clarification behavior" hint="Controls how readily this agent uses the Ask-User card.">
          <Select
            value={form.clarification_mode}
            onChange={(v) => set("clarification_mode", v as Form["clarification_mode"])}
          >
            <option value="when_needed">When needed (default)</option>
            <option value="calibration_first">Calibration first</option>
            <option value="always_confirm">Always confirm</option>
            <option value="off">Off</option>
          </Select>
        </Field>
      </div>

      {!hideActions ? (
        <div style={{ display: "flex", gap: 8, paddingTop: 8 }}>
          <button onClick={save} disabled={saving || !form.name} style={primaryBtnStyle}>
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
    clarification_mode: a.clarification_mode ?? "when_needed",
    subagent_enabled: a.subagent_enabled,
    routing_profile: {
      use_when: a.routing_profile?.use_when ?? "",
      avoid_when: a.routing_profile?.avoid_when ?? "",
      examples: a.routing_profile?.examples ?? [],
    },
  };
}
