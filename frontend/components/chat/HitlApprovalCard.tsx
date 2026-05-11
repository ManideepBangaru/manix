"use client";

import { useState, type CSSProperties } from "react";
import { Icons } from "@/components/shell/icons";
import { CS } from "./styles";

export interface ToolApprovalPayload {
  type: "tool_approval";
  agent: string;
  tool: string;
  args: Record<string, unknown>;
  rationale?: string;
  risk?: "low" | "medium" | "high";
}

interface Props {
  payload: ToolApprovalPayload;
  onResume: (decision: unknown) => void;
}

export function HitlApprovalCard({ payload, onResume }: Props) {
  const [editing, setEditing] = useState(false);
  const [argsText, setArgsText] = useState(() => JSON.stringify(payload.args, null, 2));
  const [busy, setBusy] = useState(false);

  function decide(decision: unknown) {
    setBusy(true);
    try { onResume(decision); } finally { setBusy(false); }
  }

  function submitEdit() {
    try {
      const parsed = JSON.parse(argsText);
      decide({ edit: parsed });
    } catch { /* keep editor open */ }
  }

  const risk = payload.risk ?? "low";
  const riskColor =
    risk === "high" ? "var(--err)" : risk === "medium" ? "var(--warn)" : "var(--ok)";

  return (
    <div style={{ padding: "10px 0" }}>
      <div style={card}>
        <div style={head}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div style={iconBox}>
              <Icons.Shield size={14} />
            </div>
            <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.2 }}>
              <strong style={{ fontSize: 13.5 }}>Approval requested</strong>
              <span style={{ fontSize: 12, color: "var(--fg-muted)" }}>
                <span className="mono">{payload.tool}</span> · {payload.agent} · risk{" "}
                <span style={{ color: riskColor, fontWeight: 500 }}>{risk}</span>
              </span>
            </div>
          </div>
          <span
            className="mono"
            style={{
              fontSize: 11,
              color: "var(--fg-subtle)",
              padding: "2px 8px",
              border: "1px solid var(--border-soft)",
              borderRadius: 999,
            }}
          >
            HITL
          </span>
        </div>
        {payload.rationale ? (
          <div style={{ padding: "0 14px 10px", fontSize: 13.5, color: "var(--fg)" }}>{payload.rationale}</div>
        ) : null}
        {editing ? (
          <div style={{ margin: "0 14px 12px" }}>
            <textarea
              value={argsText}
              onChange={(e) => setArgsText(e.target.value)}
              rows={Math.min(12, argsText.split("\n").length + 1)}
              style={{
                width: "100%",
                padding: "10px 12px",
                background: "var(--bg-sunken)",
                border: "1px solid var(--border-soft)",
                borderRadius: "var(--radius)",
                color: "var(--fg)",
                fontFamily: "var(--font-mono)",
                fontSize: 12,
                lineHeight: 1.55,
                resize: "vertical",
                outline: 0,
              }}
            />
          </div>
        ) : (
          <details style={details}>
            <summary style={summary}>arguments</summary>
            <pre style={{ ...CS.toolPre, margin: 0, marginTop: 8 }}>
              {JSON.stringify(payload.args, null, 2)}
            </pre>
          </details>
        )}
        <div style={actions}>
          {editing ? (
            <>
              <button onClick={() => setEditing(false)} disabled={busy} style={CS.ghostBtn}>
                Cancel edit
              </button>
              <button onClick={submitEdit} disabled={busy} style={CS.primaryBtn}>
                <Icons.Check size={14} /> Run with edits
              </button>
            </>
          ) : (
            <>
              <button onClick={() => setEditing(true)} disabled={busy} style={CS.ghostBtn}>
                Edit & approve
              </button>
              <button onClick={() => decide("reject")} disabled={busy} style={CS.dangerBtn}>
                Reject
              </button>
              <button onClick={() => decide("approve")} disabled={busy} style={CS.primaryBtn}>
                <Icons.Check size={14} /> Approve &amp; run
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

const card: CSSProperties = {
  border: "1px solid color-mix(in oklab, var(--accent) 45%, var(--border))",
  background: "linear-gradient(180deg, var(--accent-soft), transparent 40%), var(--bg-elev)",
  borderRadius: "var(--radius-lg)",
  overflow: "hidden",
};
const head: CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  padding: "12px 14px 10px",
};
const iconBox: CSSProperties = {
  width: 28,
  height: 28,
  borderRadius: 8,
  background: "var(--accent)",
  color: "var(--accent-fg)",
  display: "grid",
  placeItems: "center",
};
const details: CSSProperties = {
  margin: "0 14px 12px",
  background: "var(--bg-sunken)",
  border: "1px solid var(--border-soft)",
  borderRadius: "var(--radius)",
  padding: "8px 10px",
};
const summary: CSSProperties = {
  cursor: "pointer",
  fontSize: 11.5,
  color: "var(--fg-subtle)",
  textTransform: "uppercase",
  letterSpacing: 0.5,
  fontWeight: 600,
};
const actions: CSSProperties = {
  display: "flex",
  gap: 6,
  justifyContent: "flex-end",
  padding: "10px 14px",
  borderTop: "1px solid var(--border-soft)",
  background: "color-mix(in oklab, var(--bg-sunken) 70%, transparent)",
};
