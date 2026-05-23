"use client";

import { useState, type CSSProperties } from "react";
import { Icons } from "@/components/icons";

/**
 * Interrupt payload emitted by the backend `ask_user` builtin tool. The
 * shape is defined in `backend/src/harness/tools/ask_user.py` — keep in
 * lockstep with `AskUserPayload` there. See ADR-0007.
 */
export interface AskUserOption {
  id: string;
  label: string;
  value: string;
}

export interface AskUserPayload {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  question: string;
  options: AskUserOption[];
  allow_other: boolean;
  multi_select: boolean;
  rationale?: string;
}

/** Resume payload sent back via `Command(resume=...)`. */
export type AskUserResume =
  | { selected: string[]; other?: string };

interface Props {
  payload: AskUserPayload;
  onResume: (decision: AskUserResume) => void;
  /** When true, render in read-only "preview" mode (used by the agent
   * Test panel — there's no chat thread to resume into). */
  preview?: boolean;
}

const SKIP_ID = "__skip__";
const OTHER_ID = "other";

export function AskUserCard({ payload, onResume, preview }: Props) {
  const [selected, setSelected] = useState<string[]>([]);
  const [otherMode, setOtherMode] = useState(false);
  const [otherText, setOtherText] = useState("");
  const [busy, setBusy] = useState(false);

  function toggle(id: string) {
    if (preview) return;
    if (id === OTHER_ID) {
      setOtherMode(true);
      // Other is mutually exclusive with regular options to keep
      // resume payload semantics simple.
      setSelected([OTHER_ID]);
      return;
    }
    if (otherMode) setOtherMode(false);
    if (payload.multi_select) {
      setSelected((s) =>
        s.includes(id) ? s.filter((x) => x !== id) : [...s.filter((x) => x !== OTHER_ID), id],
      );
    } else {
      // Single-select with auto-submit. Multi-select uses an explicit Submit.
      setSelected([id]);
      submit([id], undefined);
    }
  }

  function submit(sel: string[], other: string | undefined) {
    if (preview || busy) return;
    setBusy(true);
    try {
      const payload: AskUserResume =
        other != null ? { selected: sel, other } : { selected: sel };
      onResume(payload);
    } finally {
      setBusy(false);
    }
  }

  function submitOther() {
    const t = otherText.trim();
    if (!t) return;
    submit([OTHER_ID], t);
  }

  function submitMulti() {
    if (selected.length === 0) return;
    submit(selected, undefined);
  }

  function skip() {
    submit([SKIP_ID], undefined);
  }

  const chosen = (id: string) => selected.includes(id);

  return (
    <div style={S.wrap}>
      <div style={S.card}>
        <div style={S.head}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div style={S.icon}><Icons.Sparkle size={14} /></div>
            <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.25 }}>
              <strong style={{ fontSize: 13.5 }}>{payload.question}</strong>
              {payload.rationale ? (
                <span style={{ fontSize: 12, color: "var(--fg-muted)" }}>
                  {payload.rationale}
                </span>
              ) : (
                <span style={{ fontSize: 12, color: "var(--fg-subtle)" }}>
                  {payload.agent} {payload.multi_select ? "· pick any" : "· pick one"}
                </span>
              )}
            </div>
          </div>
          <span className="mono" style={S.pip}>
            {preview ? "PREVIEW" : "ASK"}
          </span>
        </div>

        <div style={S.chipsRow}>
          {payload.options.map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => toggle(opt.id)}
              disabled={busy || preview}
              style={chip(chosen(opt.id), preview)}
              aria-pressed={chosen(opt.id)}
            >
              {opt.label}
            </button>
          ))}

          {payload.allow_other ? (
            otherMode ? (
              <div style={S.otherWrap}>
                <input
                  autoFocus
                  type="text"
                  value={otherText}
                  onChange={(e) => setOtherText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      submitOther();
                    }
                    if (e.key === "Escape") {
                      e.preventDefault();
                      setOtherMode(false);
                      setOtherText("");
                      setSelected([]);
                    }
                  }}
                  placeholder="Type a custom answer…"
                  style={S.otherInput}
                  disabled={busy || preview}
                  maxLength={500}
                />
                <button
                  type="button"
                  onClick={submitOther}
                  disabled={busy || preview || !otherText.trim()}
                  style={S.otherSendBtn}
                  aria-label="Send custom answer"
                >
                  <Icons.Check size={14} />
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => toggle(OTHER_ID)}
                disabled={busy || preview}
                style={chip(false, preview)}
              >
                Other…
              </button>
            )
          ) : null}
        </div>

        <div style={S.actions}>
          <button
            type="button"
            onClick={skip}
            disabled={busy || preview}
            style={S.skipBtn}
            title="Skip — answer without this info"
          >
            Skip
          </button>
          {payload.multi_select ? (
            <button
              type="button"
              onClick={submitMulti}
              disabled={busy || preview || selected.length === 0 || otherMode}
              style={S.primaryBtn}
            >
              <Icons.Check size={14} /> Submit ({selected.length})
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

function chip(active: boolean, preview: boolean | undefined): CSSProperties {
  return {
    padding: "6px 12px",
    borderRadius: 999,
    border: `1px solid ${active ? "var(--accent)" : "var(--border)"}`,
    background: active
      ? "color-mix(in oklab, var(--accent) 18%, transparent)"
      : "var(--bg-elev)",
    color: active ? "var(--fg)" : "var(--fg-muted)",
    fontSize: 13,
    fontWeight: active ? 600 : 500,
    cursor: preview ? "default" : "pointer",
    transition: "border-color 0.15s, background 0.15s",
    lineHeight: 1.2,
  };
}

const S: Record<string, CSSProperties> = {
  wrap: { padding: "10px 0" },
  card: {
    border: "1px solid color-mix(in oklab, var(--accent) 45%, var(--border))",
    background:
      "linear-gradient(180deg, var(--accent-soft), transparent 40%), var(--bg-elev)",
    borderRadius: "var(--radius-lg)",
    overflow: "hidden",
  },
  head: {
    display: "flex",
    alignItems: "flex-start",
    justifyContent: "space-between",
    padding: "12px 14px 8px",
    gap: 10,
  },
  icon: {
    width: 28,
    height: 28,
    borderRadius: 8,
    background: "var(--accent)",
    color: "var(--accent-fg)",
    display: "grid",
    placeItems: "center",
    flexShrink: 0,
  },
  pip: {
    fontSize: 11,
    color: "var(--fg-subtle)",
    padding: "2px 8px",
    border: "1px solid var(--border-soft)",
    borderRadius: 999,
    flexShrink: 0,
  },
  chipsRow: {
    display: "flex",
    flexWrap: "wrap",
    gap: 8,
    padding: "4px 14px 12px",
  },
  otherWrap: {
    display: "inline-flex",
    alignItems: "center",
    gap: 4,
    border: "1px solid var(--accent)",
    borderRadius: 999,
    padding: "2px 4px 2px 12px",
    background: "var(--bg-elev)",
    minWidth: 240,
  },
  otherInput: {
    flex: 1,
    border: 0,
    outline: 0,
    background: "transparent",
    color: "var(--fg)",
    fontSize: 13,
    lineHeight: 1.4,
    padding: "4px 0",
    minWidth: 0,
  },
  otherSendBtn: {
    width: 26,
    height: 26,
    borderRadius: 999,
    background: "var(--accent)",
    color: "var(--accent-fg)",
    border: 0,
    display: "grid",
    placeItems: "center",
    cursor: "pointer",
    flexShrink: 0,
  },
  actions: {
    display: "flex",
    justifyContent: "flex-end",
    gap: 6,
    padding: "8px 14px",
    borderTop: "1px solid var(--border-soft)",
    background: "color-mix(in oklab, var(--bg-sunken) 70%, transparent)",
  },
  skipBtn: {
    display: "inline-flex",
    alignItems: "center",
    gap: 6,
    padding: "6px 10px",
    border: "1px solid var(--border)",
    borderRadius: "var(--radius)",
    background: "transparent",
    color: "var(--fg-muted)",
    fontSize: 12.5,
    fontWeight: 500,
    cursor: "pointer",
  },
  primaryBtn: {
    display: "inline-flex",
    alignItems: "center",
    gap: 6,
    padding: "7px 14px",
    background: "var(--accent)",
    color: "var(--accent-fg)",
    borderRadius: "var(--radius)",
    fontSize: 13,
    fontWeight: 600,
    border: 0,
    cursor: "pointer",
  },
};
