"use client";

import { useEffect, useState } from "react";
import { Icons } from "@/components/icons";
import {
  getSupervisorSettings,
  listProviders,
  updateSupervisorSettings,
  type ProviderInfo,
  type SupervisorSettings,
} from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import PromptsPanel from "@/components/admin/PromptsPanel";
import { useTweaks } from "@/components/admin/TweaksProvider";
import type { Accent, ChatStyle, Density, FontMono, FontSans, Theme } from "@/components/admin/TweaksProvider";

const PALETTES: Array<{ id: Accent; c: string }> = [
  { id: "indigo",  c: "oklch(0.58 0.18 265)" },
  { id: "purple",  c: "oklch(0.60 0.20 295)" },
  { id: "emerald", c: "oklch(0.62 0.16 162)" },
  { id: "amber",   c: "oklch(0.77 0.16 75)" },
  { id: "rose",    c: "oklch(0.66 0.18 15)" },
];

export default function SettingsPage() {
  const { tweaks, setTweak, reset } = useTweaks();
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
    <div className="rf-settings-scroll"><div className="rf-settings">
      <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", marginBottom: 22 }}>
        <div>
          <h1 style={{ fontSize: 22 }}>Settings</h1>
          <div style={{ color: "var(--fg-muted)", marginTop: 4, fontSize: 13 }}>
            Workspace, appearance, defaults. Stored locally — no account required.
          </div>
        </div>
        <button className="rf-ghost-btn" onClick={reset} title="Reset appearance tweaks to defaults">
          <Icons.Refresh size={13} /> Reset tweaks
        </button>
      </div>

      <section className="rf-settings-section">
        <h3>Appearance</h3>
        <div className="sec-sub">Theme, accent and density apply instantly and persist across reloads.</div>

        <div className="rf-section-grid">
          <div className="label">
            Theme
            <span className="sub">Dark for late nights; light for screenshares.</span>
          </div>
          <div className="rf-seg">
            <button data-on={tweaks.theme === "dark"} onClick={() => setTweak("theme", "dark" satisfies Theme)}>
              <Icons.Moon size={12} />Dark
            </button>
            <button data-on={tweaks.theme === "light"} onClick={() => setTweak("theme", "light" satisfies Theme)}>
              <Icons.Sun size={12} />Light
            </button>
          </div>
        </div>

        <div style={{ height: 18 }} />
        <div className="rf-section-grid">
          <div className="label">
            Accent
            <span className="sub">Used for the user bubble, the live activity ring, primary buttons.</span>
          </div>
          <div className="rf-swatch-row">
            {PALETTES.map((p) => (
              <button
                key={p.id}
                type="button"
                className="rf-swatch"
                data-on={tweaks.accent === p.id}
                onClick={() => setTweak("accent", p.id)}
              >
                <span className="dot" style={{ background: p.c }} />
                <span className="lbl">{p.id}</span>
              </button>
            ))}
          </div>
        </div>

        <div style={{ height: 18 }} />
        <div className="rf-section-grid">
          <div className="label">
            Density
            <span className="sub">Comfortable looks like Linear; spacious looks like Notion.</span>
          </div>
          <div className="rf-seg">
            {(["compact", "comfortable", "spacious"] as Density[]).map((d) => (
              <button key={d} data-on={tweaks.density === d} onClick={() => setTweak("density", d)}>
                {d[0].toUpperCase() + d.slice(1)}
              </button>
            ))}
          </div>
        </div>

        <div style={{ height: 18 }} />
        <div className="rf-section-grid">
          <div className="label">
            Chat style
            <span className="sub">Bubble or flat — bubbles read faster, flat is quieter.</span>
          </div>
          <div className="rf-seg">
            {(["bubbles", "flat"] as ChatStyle[]).map((c) => (
              <button key={c} data-on={tweaks.chat === c} onClick={() => setTweak("chat", c)}>
                {c[0].toUpperCase() + c.slice(1)}
              </button>
            ))}
          </div>
        </div>

        <div style={{ height: 18 }} />
        <div className="rf-section-grid">
          <div className="label">
            Sans font
            <span className="sub">Body type for the whole app.</span>
          </div>
          <div className="rf-seg">
            {(["hanken", "ibm", "dm", "manrope"] as FontSans[]).map((f) => (
              <button key={f} data-on={tweaks.fontSans === f} onClick={() => setTweak("fontSans", f)}>
                {f === "ibm" ? "IBM Plex" : f === "dm" ? "DM Sans" : f[0].toUpperCase() + f.slice(1)}
              </button>
            ))}
          </div>
        </div>

        <div style={{ height: 18 }} />
        <div className="rf-section-grid">
          <div className="label">
            Mono font
            <span className="sub">Inline code, tool args, IDs.</span>
          </div>
          <div className="rf-seg">
            {(["jetbrains", "ibm"] as FontMono[]).map((f) => (
              <button key={f} data-on={tweaks.fontMono === f} onClick={() => setTweak("fontMono", f)}>
                {f === "ibm" ? "IBM Plex Mono" : "JetBrains Mono"}
              </button>
            ))}
          </div>
        </div>
      </section>

      {settings === null ? (
        <section className="rf-settings-section">
          <h3>Supervisor</h3>
          <div className="skeleton" style={{ height: 200 }} />
        </section>
      ) : (
        <>
          <section className="rf-settings-section">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, marginBottom: 14 }}>
              <div>
                <h3>Supervisor</h3>
                <div className="sec-sub" style={{ margin: 0 }}>
                  The model that routes every incoming message to the right subagent.
                </div>
              </div>
              <button onClick={save} disabled={saving} className="rf-primary-btn">
                <Icons.Check size={13} /> {saving ? "Saving…" : "Save changes"}
              </button>
            </div>

            <div className="rf-field" style={{ marginBottom: 14 }}>
              <label>Supervisor model</label>
              <input
                className="rf-input mono"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                list="model-suggestions"
              />
              <datalist id="model-suggestions">
                {providers.flatMap((p) => p.models).map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
              <div className="hint">Default is Claude Haiku 4.5 — mini-class is the sweet spot for routing.</div>
            </div>

            <div className="rf-field">
              <label>Routing prompt</label>
              <textarea
                className="rf-textarea"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                rows={12}
              />
              <div className="hint">
                Markdown supported. {prompt.length} chars · ~{Math.round(prompt.length / 4)} tokens.
              </div>
            </div>
          </section>

          <PromptsPanel />

          <section className="rf-settings-section">
            <h3>Providers</h3>
            <div className="sec-sub">
              Keys configured in the backend&apos;s <code>.env</code>. Restart to pick up changes.
            </div>
            <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column" }}>
              {providers.map((p, i) => (
                <li
                  key={p.id}
                  style={{
                    display: "flex", justifyContent: "space-between", alignItems: "center",
                    padding: "12px 0",
                    borderTop: i === 0 ? "none" : "1px solid var(--line-soft)",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <span style={{
                      width: 32, height: 32, borderRadius: 8,
                      background: "color-mix(in oklab, var(--accent) 14%, var(--bg-sunken))",
                      color: "var(--accent)",
                      display: "grid", placeItems: "center",
                      fontWeight: 700, fontSize: 13,
                      border: "1px solid var(--line-soft)",
                    }}>{p.name[0]}</span>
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
                    color: p.configured ? "var(--ok)" : "var(--fg-faint)",
                  }}>
                    <span className="rf-pip" data-state={p.configured ? "on" : "off"} />
                    {p.configured ? "Connected" : "Missing key"}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div></div>
  );
}
