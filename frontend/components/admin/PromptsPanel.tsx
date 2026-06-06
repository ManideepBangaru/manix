"use client";

import { useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";
import { toast } from "@/components/ui/Toast";
import {
  listPrompts,
  revertPrompt,
  updatePrompt,
  type PromptEntry,
} from "@/lib/control-plane";

const CATEGORY_LABELS: Record<string, string> = {
  supervisor: "Supervisor",
  tool: "Tools",
  schema: "Router schema",
  system: "System",
};

/**
 * Runtime editor for the prompt registry (ADR-0009). Every agent-shaping
 * prompt is a row in Postgres; editing one here saves a per-owner override
 * that takes effect on the next turn with no rebuild. "Revert" drops the
 * override and falls back to the seeded default.
 */
export default function PromptsPanel() {
  const [prompts, setPrompts] = useState<PromptEntry[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    listPrompts()
      .then((p) => {
        setPrompts(p);
        setDrafts(Object.fromEntries(p.map((x) => [x.key, x.body])));
      })
      .catch((e) => toast(String(e), "err"));
  }, []);

  const grouped = useMemo(() => {
    const out: Record<string, PromptEntry[]> = {};
    for (const p of prompts ?? []) (out[p.category] ??= []).push(p);
    return out;
  }, [prompts]);

  async function save(p: PromptEntry) {
    const body = drafts[p.key] ?? "";
    if (!body.trim()) {
      toast("Prompt cannot be empty", "err");
      return;
    }
    setBusy(p.key);
    try {
      await updatePrompt(p.key, body);
      setPrompts((prev) =>
        (prev ?? []).map((x) =>
          x.key === p.key ? { ...x, body, is_override: true } : x,
        ),
      );
      toast("Override saved — applies next turn");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setBusy(null);
    }
  }

  async function revert(p: PromptEntry) {
    setBusy(p.key);
    try {
      await revertPrompt(p.key);
      setPrompts((prev) =>
        (prev ?? []).map((x) =>
          x.key === p.key
            ? { ...x, body: x.default_body, is_override: false }
            : x,
        ),
      );
      setDrafts((d) => ({ ...d, [p.key]: p.default_body }));
      toast("Reverted to default");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setBusy(null);
    }
  }

  if (prompts === null) {
    return (
      <section className="rf-settings-section">
        <h3>Prompts</h3>
        <div className="skeleton" style={{ height: 200 }} />
      </section>
    );
  }

  return (
    <section className="rf-settings-section">
      <h3>Prompts</h3>
      <div className="sec-sub">
        Every agent-shaping prompt lives in the database — nothing is hardcoded.
        Edits save a personal override and take effect on the next turn (no
        rebuild). Revert to drop the override and use the default.
      </div>

      {Object.entries(grouped).map(([cat, items]) => (
        <div key={cat} style={{ marginTop: 16 }}>
          <div
            style={{
              fontSize: 12,
              textTransform: "uppercase",
              letterSpacing: 0.4,
              color: "var(--fg-subtle)",
              marginBottom: 8,
            }}
          >
            {CATEGORY_LABELS[cat] ?? cat}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {items.map((p) => {
              const open = openKey === p.key;
              const dirty = (drafts[p.key] ?? "") !== p.body;
              return (
                <div
                  key={p.key}
                  style={{
                    border: "1px solid var(--line-soft)",
                    borderRadius: 8,
                    overflow: "hidden",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setOpenKey(open ? null : p.key)}
                    style={{
                      width: "100%",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                      padding: "10px 12px",
                      background: "transparent",
                      border: "none",
                      cursor: "pointer",
                      textAlign: "left",
                    }}
                  >
                    <span style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                      <span className="mono" style={{ fontSize: 12.5 }}>
                        {p.key}
                      </span>
                      <span style={{ fontSize: 11.5, color: "var(--fg-subtle)" }}>
                        {p.description}
                      </span>
                    </span>
                    <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      {p.is_override && (
                        <span
                          className="rf-pip"
                          data-state="on"
                          title="Customized (override active)"
                        />
                      )}
                      <Icons.ChevronD
                        size={14}
                        style={{ transform: open ? "rotate(180deg)" : "none" }}
                      />
                    </span>
                  </button>
                  {open && (
                    <div style={{ padding: "0 12px 12px" }}>
                      <textarea
                        className="rf-textarea mono"
                        value={drafts[p.key] ?? ""}
                        onChange={(e) =>
                          setDrafts((d) => ({ ...d, [p.key]: e.target.value }))
                        }
                        rows={Math.min(20, (drafts[p.key] ?? "").split("\n").length + 2)}
                        disabled={!p.editable}
                      />
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "flex-end",
                          gap: 8,
                          marginTop: 8,
                        }}
                      >
                        {p.is_override && (
                          <button
                            className="rf-ghost-btn"
                            onClick={() => revert(p)}
                            disabled={busy === p.key}
                          >
                            <Icons.Refresh size={13} /> Revert to default
                          </button>
                        )}
                        <button
                          className="rf-primary-btn"
                          onClick={() => save(p)}
                          disabled={busy === p.key || !dirty || !p.editable}
                        >
                          <Icons.Check size={13} />{" "}
                          {busy === p.key ? "Saving…" : "Save override"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </section>
  );
}
