"use client";

import { useEffect, useState } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import { Field, buttonCls, inputCls } from "@/components/ui/Field";
import {
  getSupervisorSettings,
  listProviders,
  updateSupervisorSettings,
  type ProviderInfo,
  type SupervisorSettings,
} from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

export default function SettingsPage() {
  const [settings, setSettings] = useState<SupervisorSettings | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    Promise.all([getSupervisorSettings(), listProviders()])
      .then(([s, p]) => {
        setSettings(s);
        setProviders(p);
        setModel(s.supervisor_model);
        setPrompt(s.routing_prompt);
      })
      .catch((e) => toast(String(e), "err"));
  }, []);

  async function save() {
    setSaving(true);
    try {
      const updated = await updateSupervisorSettings({
        supervisor_model: model,
        routing_prompt: prompt,
      });
      setSettings(updated);
      toast("Saved");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setSaving(false);
    }
  }

  return (
    <AdminShell>
      <h1 className="mb-4 text-xl font-semibold">Settings</h1>

      {settings === null ? (
        <div className="space-y-3">
          <div className="skeleton h-10" />
          <div className="skeleton h-40" />
        </div>
      ) : (
        <div className="space-y-4">
          <Field label="Supervisor model" hint="Default is Claude Haiku 4.5 — mini-class is sweet spot for routing.">
            <input
              className={inputCls + " font-mono"}
              value={model}
              onChange={(e) => setModel(e.target.value)}
              list="model-suggestions"
            />
            <datalist id="model-suggestions">
              {providers.flatMap((p) => p.models).map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </Field>

          <Field label="Routing prompt">
            <textarea
              className={inputCls + " font-mono"}
              rows={14}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </Field>

          <div className="rounded-md border border-border bg-bg p-3">
            <p className="text-sm font-medium">Provider keys</p>
            <ul className="mt-2 space-y-1 text-xs text-muted">
              {providers.map((p) => (
                <li key={p.id}>
                  {p.configured ? "✓" : "✗"} {p.name}
                </li>
              ))}
            </ul>
            <p className="mt-2 text-xs text-muted">
              Set keys in the backend's <span className="font-mono">.env</span>; restart to pick up.
            </p>
          </div>

          <button onClick={save} disabled={saving} className={buttonCls}>
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      )}
    </AdminShell>
  );
}
