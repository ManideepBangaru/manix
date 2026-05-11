"use client";

import { useEffect, useState, type CSSProperties } from "react";
import { AdminShell } from "@/components/admin/AdminShell";
import {
  Field,
  PageHeader,
  inputStyle,
  pageStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { Icons } from "@/components/icons";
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
      <div style={pageStyle}>
        <PageHeader
          title="Settings"
          subtitle="Supervisor configuration, provider keys, and platform defaults."
        />

        {settings === null ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="skeleton" style={{ height: 200 }} />
            <div className="skeleton" style={{ height: 120 }} />
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <section style={cardStyle}>
              <div style={sectionHeadStyle}>
                <div>
                  <h2 style={h2Style}>Supervisor</h2>
                  <p style={subStyle}>The model that routes every incoming message to the right subagent.</p>
                </div>
                <button onClick={save} disabled={saving} style={primaryBtnStyle}>
                  {saving ? "Saving…" : "Save changes"}
                </button>
              </div>

              <Field label="Supervisor model" hint="Default is Claude Haiku 4.5 — mini-class is the sweet spot for routing.">
                <div style={{ position: "relative" }}>
                  <input
                    style={{ ...inputStyle, fontFamily: "var(--font-mono)", paddingRight: 30 }}
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    list="model-suggestions"
                  />
                  <Icons.ChevronD
                    size={13}
                    style={{
                      position: "absolute", right: 10, top: "50%",
                      transform: "translateY(-50%)", pointerEvents: "none",
                      color: "var(--fg-subtle)",
                    }}
                  />
                  <datalist id="model-suggestions">
                    {providers.flatMap((p) => p.models).map((m) => (
                      <option key={m} value={m} />
                    ))}
                  </datalist>
                </div>
              </Field>

              <Field label="Routing prompt" hint="Markdown supported. Tells the supervisor how to pick a subagent.">
                <textarea
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  rows={12}
                  style={{ ...inputStyle, fontFamily: "var(--font-mono)", lineHeight: 1.6, resize: "vertical" }}
                />
              </Field>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: -8 }}>
                <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
                  {prompt.length} chars · ~{Math.round(prompt.length / 4)} tokens
                </span>
              </div>
            </section>

            <section style={cardStyle}>
              <div style={sectionHeadStyle}>
                <div>
                  <h2 style={h2Style}>Providers</h2>
                  <p style={subStyle}>
                    Keys configured in the backend&apos;s <code style={inlineCodeStyle}>.env</code>. Restart to pick up changes.
                  </p>
                </div>
              </div>
              <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column" }}>
                {providers.map((p) => (
                  <li key={p.id} style={providerRowStyle}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      <span style={providerIconStyle}>{p.name[0]}</span>
                      <div>
                        <div style={{ fontSize: 13.5, fontWeight: 500 }}>{p.name}</div>
                        <div className="mono" style={{ fontSize: 11.5, color: "var(--fg-subtle)" }}>
                          {p.models.length} model{p.models.length === 1 ? "" : "s"} · {p.configured ? "key present" : "no key"}
                        </div>
                      </div>
                    </div>
                    <span style={{
                      display: "inline-flex", alignItems: "center", gap: 6,
                      fontSize: 12, fontWeight: 500,
                      color: p.configured ? "var(--ok)" : "var(--fg-subtle)",
                    }}>
                      <Icons.Dot size={8} color="currentColor" />
                      {p.configured ? "Connected" : "Missing key"}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        )}
      </div>
    </AdminShell>
  );
}

const cardStyle: CSSProperties = {
  padding: "20px 22px",
  background: "var(--bg-elev)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius-lg)",
};

const sectionHeadStyle: CSSProperties = {
  display: "flex", justifyContent: "space-between", alignItems: "flex-start",
  gap: 16, marginBottom: 18,
};

const h2Style: CSSProperties = { margin: 0, fontSize: 15.5, fontWeight: 600 };
const subStyle: CSSProperties = { margin: "3px 0 0", color: "var(--fg-muted)", fontSize: 12.5, maxWidth: 520 };

const inlineCodeStyle: CSSProperties = {
  fontFamily: "var(--font-mono)",
  fontSize: 11.5,
  background: "color-mix(in oklab, var(--fg) 8%, transparent)",
  padding: "1px 5px",
  borderRadius: 4,
};

const providerRowStyle: CSSProperties = {
  display: "flex", justifyContent: "space-between", alignItems: "center",
  padding: "12px 0",
  borderTop: "1px solid var(--border-soft)",
};

const providerIconStyle: CSSProperties = {
  width: 32, height: 32, borderRadius: 8,
  background: "color-mix(in oklab, var(--accent) 14%, var(--bg-sunken))",
  color: "var(--accent)",
  display: "grid", placeItems: "center",
  fontWeight: 700, fontSize: 13,
  border: "1px solid var(--border-soft)",
};
