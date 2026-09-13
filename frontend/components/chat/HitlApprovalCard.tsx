"use client";

import { useEffect, useState } from "react";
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
  onResume: (decision: unknown) => void | Promise<void>;
  /** True once the stream reports an error — see `decide`. */
  resumeFailed?: boolean;
}

export function HitlApprovalCard({ payload, onResume, resumeFailed }: Props) {
  const [editing, setEditing] = useState(false);
  const [argsText, setArgsText] = useState(() => JSON.stringify(payload.args, null, 2));
  const [busy, setBusy] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);

  // Release the card when the resume fails.
  //
  // `stream.submit` resolves even on failure — the SDK catches everything into
  // its own `error` state — so neither awaiting it nor a try/catch can tell us
  // the run died. Without this the card stayed disabled forever on a 5xx or a
  // dropped connection, and because the composer is disabled while an interrupt
  // is pending, reloading the page was the only way out.
  useEffect(() => {
    if (resumeFailed) setBusy(false);
  }, [resumeFailed]);

  async function decide(decision: unknown) {
    if (busy) return;
    setBusy(true);
    try {
      await onResume(decision);
    } catch (e) {
      // Latch `busy` until the card unmounts or the resume fails. Clearing it
      // in a `finally` put it back in the same tick, so React batched
      // true→false and the busy state never rendered — the card stayed fully
      // interactive for the whole resume round-trip and read as frozen.
      setBusy(false);
      throw e;
    }
  }

  function submitEdit() {
    try {
      const parsed = JSON.parse(argsText);
      setParseError(null);
      void decide({ edit: parsed });
    } catch (e) {
      setParseError(String(e));
    }
  }

  // Try to extract a single primary "command" arg for the highlighted row;
  // fall back to full JSON below regardless.
  const cmd = typeof payload.args.cmd === "string" ? (payload.args.cmd as string) : undefined;
  const timeout = typeof payload.args.timeout_s === "number" ? (payload.args.timeout_s as number) : undefined;

  return (
    <div className="rf-hitl slide-up">
      <div className="rf-hitl-head">
        <span className="rf-hitl-glyph"><Icons.Shield size={15} /></span>
        <div>
          <div className="rf-hitl-title">
            Approve tool call · <span className="mono" style={{ color: "var(--fg)" }}>{payload.tool}</span>
          </div>
          <div className="rf-hitl-sub">
            {payload.agent} wants to run this. Decision is logged and reusable for this thread.
          </div>
        </div>
        <span style={{ flex: 1 }} />
        <span className="rf-risk-pill"><Icons.AlertTri size={11} /> review</span>
      </div>

      <div className="rf-hitl-body">
        {payload.rationale ? (
          <div className="rf-hitl-grid">
            <div className="k">Purpose</div>
            <div className="v">{payload.rationale}</div>
          </div>
        ) : null}

        {cmd && !editing ? (
          <div className="rf-hitl-grid">
            <div className="k">Command</div>
            <div className="v mono">{cmd}</div>
            {timeout !== undefined ? (
              <>
                <div className="k">Timeout</div>
                <div className="v mono">{timeout}s</div>
              </>
            ) : null}
          </div>
        ) : null}

        <div>
          <div style={{ fontSize: 10.5, color: "var(--fg-faint)", textTransform: "uppercase", letterSpacing: 0.05, fontWeight: 600, marginBottom: 6 }}>
            {editing ? "Edit arguments" : "Arguments"}
          </div>
          {editing ? (
            <>
              <textarea
                className="rf-textarea"
                style={{ width: "100%", minHeight: 160 }}
                value={argsText}
                onChange={(e) => setArgsText(e.target.value)}
              />
              {parseError ? (
                <div style={{ marginTop: 6, fontSize: 11, color: "var(--err)" }}>{parseError}</div>
              ) : null}
            </>
          ) : (
            <pre className="rf-hitl-grid" style={{
              display: "block",
              background: "var(--bg-sunken)",
              border: "1px solid var(--line-soft)",
              borderRadius: 7,
              padding: "10px 12px",
              fontFamily: "var(--font-mono)",
              fontSize: 12,
              lineHeight: 1.55,
              color: "var(--fg)",
              margin: 0,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              maxHeight: 240,
              overflow: "auto",
            }}>{JSON.stringify(payload.args, null, 2)}</pre>
          )}
        </div>
      </div>

      <div className="rf-hitl-actions">
        {busy ? (
          <span className="hint" aria-live="polite">
            Sending your decision — {payload.agent} is picking up where it left
            off…
          </span>
        ) : null}
        {!editing ? (
          <>
            <button className="rf-ghost-btn" onClick={() => setEditing(true)} disabled={busy}>Edit args</button>
            <span style={{ flex: 1 }} />
            <button className="rf-ghost-btn" onClick={() => decide("reject")} disabled={busy} style={{ color: "var(--err)" }}>
              Deny
            </button>
            <button className="rf-primary-btn" onClick={() => decide("approve")} disabled={busy}>
              <Icons.Check size={13} /> {busy ? "Sending…" : "Approve & run"}
            </button>
          </>
        ) : (
          <>
            <button className="rf-ghost-btn" onClick={() => setEditing(false)} disabled={busy}>Cancel edit</button>
            <span style={{ flex: 1 }} />
            <button className="rf-primary-btn" onClick={submitEdit} disabled={busy}>
              <Icons.Check size={13} /> {busy ? "Sending…" : "Run with edits"}
            </button>
          </>
        )}
      </div>
    </div>
  );
}
