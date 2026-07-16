"use client";

import { useEffect, useMemo, useState } from "react";
import { Modal } from "@/components/ui/Modal";
import { Field, Select, inputStyle, primaryBtnStyle, ghostBtnStyle } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";
import {
  createModel,
  deleteModel,
  listModels,
  listProviderModels,
  testProvider,
  updateModel,
  type ModelEntry,
  type ProbeResult,
} from "@/lib/control-plane";

const PROVIDERS: Array<{ id: string; name: string }> = [
  { id: "anthropic", name: "Anthropic" },
  { id: "openai", name: "OpenAI" },
  { id: "google", name: "Google AI" },
  { id: "ollama", name: "Ollama" },
];

function statusColor(s: ProbeResult["status"]): string {
  return s === "valid" ? "var(--ok)" : s === "rejected" ? "var(--danger, #e5484d)" : "var(--fg-faint)";
}

export function ModelsModal({
  open,
  onClose,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [models, setModels] = useState<ModelEntry[]>([]);
  const [provider, setProvider] = useState("anthropic");

  async function refresh() {
    setModels(await listModels());
    onChanged();
  }
  useEffect(() => {
    if (open) refresh().catch((e) => toast(String(e), "err"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const rows = useMemo(() => models.filter((m) => m.provider === provider), [models, provider]);

  async function toggleEnabled(m: ModelEntry) {
    try { await updateModel(m.id, { enabled: !m.enabled }); await refresh(); }
    catch (e) { toast(String(e), "err"); }
  }
  async function makeDefault(m: ModelEntry) {
    try { await updateModel(m.id, { is_default: true }); toast(`${m.model} is now the default`); await refresh(); }
    catch (e) { toast(String(e), "err"); }
  }
  async function removeModel(m: ModelEntry) {
    try { await deleteModel(m.id); await refresh(); }
    catch (e) { toast(String(e), "err"); }
  }

  return (
    <Modal open={open} onClose={onClose} title="Models & keys">
      {/* Provider tabs */}
      <div style={{ display: "flex", gap: 6, marginBottom: 16, flexWrap: "wrap" }}>
        {PROVIDERS.map((p) => (
          <button
            key={p.id}
            className="rf-ghost-btn"
            data-on={provider === p.id}
            onClick={() => setProvider(p.id)}
            style={provider === p.id ? { borderColor: "var(--accent)", color: "var(--accent)" } : undefined}
          >
            {p.name}
          </button>
        ))}
      </div>

      {/* Existing models for this provider */}
      <div style={{ marginBottom: 16 }}>
        {rows.length === 0 ? (
          <div style={{ fontSize: 12.5, color: "var(--fg-subtle)" }}>No {provider} models yet.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {rows.map((m) => (
              <div key={m.id} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, padding: "6px 0" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                  <span className="mono" style={{ fontSize: 12.5 }}>{m.model}</span>
                  {m.deployment ? <span style={{ fontSize: 10.5, color: "var(--fg-subtle)", border: "1px solid var(--line-soft)", borderRadius: 6, padding: "1px 6px" }}>{m.deployment}</span> : null}
                  {m.is_default ? <span style={{ fontSize: 10.5, color: "var(--accent)", border: "1px solid var(--line-soft)", borderRadius: 6, padding: "1px 6px" }}>default</span> : null}
                  {!m.enabled ? <span style={{ fontSize: 10.5, color: "var(--fg-faint)" }}>disabled</span> : null}
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  {!m.is_default && m.enabled ? <button className="rf-ghost-btn" onClick={() => makeDefault(m)}>Make default</button> : null}
                  <button className="rf-ghost-btn" onClick={() => toggleEnabled(m)}>{m.enabled ? "Disable" : "Enable"}</button>
                  <button className="rf-ghost-btn" onClick={() => removeModel(m)}>Remove</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div style={{ borderTop: "1px solid var(--line-soft)", paddingTop: 14 }}>
        <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 10 }}>Add a {PROVIDERS.find((p) => p.id === provider)?.name} model</div>
        <AddModelForm key={provider} provider={provider} onSaved={() => refresh().catch((e) => toast(String(e), "err"))} />
      </div>
    </Modal>
  );
}

function AddModelForm({ provider, onSaved }: { provider: string; onSaved: () => void }) {
  const isOllama = provider === "ollama";
  const [deployment, setDeployment] = useState<"local" | "cloud">("local");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [available, setAvailable] = useState<string[] | null>(null); // null = not listed yet
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [busy, setBusy] = useState(false);

  // Reset transient state when the mode changes.
  useEffect(() => { setAvailable(null); setProbe(null); }, [deployment]);

  async function listModelsForOllama() {
    setBusy(true);
    try {
      const { models } = await listProviderModels("ollama", {
        deployment,
        base_url: baseUrl || undefined,
        api_key: apiKey || undefined,
      });
      setAvailable(models);
      if (models.length === 0) toast("No models listed — enter the id manually", "err");
      else if (!model && models[0]) setModel(models[0]);
    } catch (e) { toast(String(e), "err"); }
    finally { setBusy(false); }
  }

  async function test() {
    if (!model.trim()) { toast("Enter a model id first", "err"); return; }
    setBusy(true);
    setProbe(null);
    try {
      const r = await testProvider(provider, {
        api_key: apiKey || undefined,
        model: model.trim(),
        ...(isOllama ? { deployment, base_url: baseUrl || undefined } : {}),
      });
      setProbe(r);
    } catch (e) { toast(String(e), "err"); }
    finally { setBusy(false); }
  }

  async function save() {
    if (!model.trim()) return;
    if (probe && probe.status === "rejected") { toast("Fix the rejected key before saving", "err"); return; }
    if (probe && probe.status === "unreachable" && !confirm("Endpoint was unreachable during Test. Save anyway?")) return;
    setBusy(true);
    try {
      await createModel({
        provider,
        model: model.trim(),
        api_key: apiKey.trim() || undefined,
        enabled: true,
        ...(isOllama ? { deployment, base_url: baseUrl.trim() || undefined } : {}),
      });
      toast("Model added");
      setModel(""); setApiKey(""); setProbe(null); setAvailable(null);
      onSaved();
    } catch (e) { toast(String(e), "err"); }
    finally { setBusy(false); }
  }

  const showKey = !isOllama || deployment === "cloud"; // local ollama needs no key

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {isOllama ? (
        <Field label="Deployment" hint="Local = this machine's Ollama. Cloud = a remote Ollama-compatible endpoint.">
          <Select value={deployment} onChange={(v) => setDeployment(v as "local" | "cloud")}>
            <option value="local">local</option>
            <option value="cloud">cloud</option>
          </Select>
        </Field>
      ) : null}

      {isOllama && deployment === "cloud" ? (
        <Field label="Base URL" hint="Leave blank to use Ollama's hosted default.">
          <input style={inputStyle} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://ollama.com" />
        </Field>
      ) : null}

      {showKey ? (
        <Field label="API key" hint={isOllama ? "Optional for a cloud endpoint that needs auth." : "Encrypted at rest; write-only."}>
          <input type="password" style={inputStyle} value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder={isOllama ? "optional" : "sk-…"} />
        </Field>
      ) : null}

      <Field label="Model">
        {isOllama ? (
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            {available && available.length > 0 ? (
              <Select value={model} onChange={setModel} mono>
                {available.map((m) => <option key={m} value={m}>{m}</option>)}
              </Select>
            ) : (
              <input className="mono" style={inputStyle} value={model} onChange={(e) => setModel(e.target.value)} placeholder="llama3.2" />
            )}
            <button className="rf-ghost-btn" disabled={busy} onClick={listModelsForOllama}>List models</button>
          </div>
        ) : (
          <input className="mono" style={inputStyle} value={model} onChange={(e) => setModel(e.target.value)} placeholder="model id" />
        )}
      </Field>

      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <button style={ghostBtnStyle} disabled={busy || !model.trim()} onClick={test}>Test</button>
        <button style={primaryBtnStyle} disabled={busy || !model.trim()} onClick={save}>Save</button>
        {probe ? (
          <span style={{ fontSize: 12, display: "inline-flex", alignItems: "center", gap: 6, color: statusColor(probe.status) }}>
            <span className="rf-pip" data-state={probe.status === "valid" ? "on" : "off"} />
            {probe.status === "valid" ? "verified" : probe.status}
            {probe.detail ? <span style={{ color: "var(--fg-faint)" }}> · {probe.detail}</span> : null}
          </span>
        ) : null}
      </div>
    </div>
  );
}
