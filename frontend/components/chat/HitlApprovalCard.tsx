"use client";

import { useState, type CSSProperties } from "react";
import { Icons } from "@/components/icons";

export interface ToolApprovalPayload {
  type: "tool_approval";
  agent: string;
  tool: string;
  args: Record<string, unknown>;
  rationale?: string;
}

interface Props {
  payload: ToolApprovalPayload;
  onResume: (decision: unknown) => void;
}

export function HitlApprovalCard({ payload, onResume }: Props) {
  const [editing, setEditing] = useState(false);
  const [argsText, setArgsText] = useState(() => JSON.stringify(payload.args, null, 2));
  const [busy, setBusy] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);

  function decide(decision: unknown) {
    setBusy(true);
    try { onResume(decision); } finally { setBusy(false); }
  }

  function submitEdit() {
    try {
      const parsed = JSON.parse(argsText);
      setParseError(null);
      decide({ edit: parsed });
    } catch (e) {
      setParseError(String(e));
    }
  }

  return (
    <div style={S.wrap}>
      <div style={S.card}>
        <div style={S.head}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div style={S.icon}><Icons.Shield size={14} /></div>
            <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.2 }}>
              <strong style={{ fontSize: 13.5 }}>Approval requested</strong>
              <span style={{ fontSize: 12, color: "var(--fg-muted)" }}>
                <span className="mono">{payload.tool}</span> · {payload.agent}
              </span>
            </div>
          </div>
          <span className="mono" style={S.pip}>HITL</span>
        </div>

        {payload.rationale ? (
          <div style={S.summary}>{payload.rationale}</div>
        ) : null}

        <div style={S.details}>
          <div style={S.sumLabel}>arguments</div>
          {editing ? (
            <>
              <textarea
                style={{ ...S.pre, width: "100%", minHeight: 160, border: 0, outline: 0, resize: "vertical", background: "transparent" }}
                value={argsText}
                onChange={(e) => setArgsText(e.target.value)}
              />
              {parseError ? (
                <div style={{ marginTop: 6, fontSize: 11, color: "var(--err)" }}>{parseError}</div>
              ) : null}
            </>
          ) : (
            <pre style={S.pre}>{JSON.stringify(payload.args, null, 2)}</pre>
          )}
        </div>

        <div style={S.actions}>
          {!editing ? (
            <>
              <button onClick={() => setEditing(true)} disabled={busy} style={S.ghostBtn}>Edit args</button>
              <button onClick={() => decide("reject")} disabled={busy} style={S.dangerBtn}>Reject</button>
              <button onClick={() => decide("approve")} disabled={busy} style={S.primaryBtn}>
                <Icons.Check size={14} /> Approve &amp; run
              </button>
            </>
          ) : (
            <>
              <button onClick={() => setEditing(false)} disabled={busy} style={S.ghostBtn}>Cancel edit</button>
              <button onClick={submitEdit} disabled={busy} style={S.primaryBtn}>
                <Icons.Check size={14} /> Run with edits
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const S: Record<string, CSSProperties> = {
  wrap: { padding: "10px 0" },
  card: {
    border: "1px solid color-mix(in oklab, var(--accent) 45%, var(--border))",
    background: "linear-gradient(180deg, var(--accent-soft), transparent 40%), var(--bg-elev)",
    borderRadius: "var(--radius-lg)",
    overflow: "hidden",
  },
  head: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    padding: "12px 14px 10px",
  },
  icon: {
    width: 28, height: 28, borderRadius: 8,
    background: "var(--accent)", color: "var(--accent-fg)",
    display: "grid", placeItems: "center",
  },
  pip: {
    fontSize: 11, color: "var(--fg-subtle)",
    padding: "2px 8px", border: "1px solid var(--border-soft)", borderRadius: 999,
  },
  summary: { padding: "0 14px 10px", fontSize: 13.5, color: "var(--fg)" },
  details: {
    margin: "0 14px 12px",
    background: "var(--bg-sunken)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    padding: "8px 10px",
  },
  sumLabel: {
    fontSize: 10.5, color: "var(--fg-subtle)",
    textTransform: "uppercase", letterSpacing: 0.6, fontWeight: 600, marginBottom: 6,
  },
  pre: { margin: 0, fontSize: 12, color: "var(--fg-muted)", whiteSpace: "pre-wrap", wordBreak: "break-word", lineHeight: 1.55, fontFamily: "var(--font-mono)" },
  actions: {
    display: "flex", gap: 6, justifyContent: "flex-end",
    padding: "10px 14px",
    borderTop: "1px solid var(--border-soft)",
    background: "color-mix(in oklab, var(--bg-sunken) 70%, transparent)",
  },
  ghostBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "6px 10px",
    border: "1px solid var(--border)",
    borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    color: "var(--fg-muted)",
    fontSize: 12.5, fontWeight: 500,
  },
  primaryBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "7px 14px",
    background: "var(--accent)", color: "var(--accent-fg)",
    borderRadius: "var(--radius)",
    fontSize: 13, fontWeight: 600,
  },
  dangerBtn: {
    display: "inline-flex", alignItems: "center", gap: 6,
    padding: "6px 10px",
    border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
    color: "var(--err)",
    borderRadius: "var(--radius)",
    fontSize: 12.5, fontWeight: 500,
    background: "transparent",
  },
};
