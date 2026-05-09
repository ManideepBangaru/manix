"use client";

import { useState } from "react";
import { ghostBtnCls } from "@/components/ui/Field";

/**
 * Inline HITL approval card.
 *
 * Backend interrupt payload (from subagent_factory._wrap_tool):
 *   { type: "tool_approval", agent, tool, args, rationale }
 *
 * Frontend → backend resume contract:
 *   "approve"            → run as-is
 *   "reject"             → return refusal string, tool not executed
 *   { edit: { ...args }} → run with edited args
 */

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

  function decide(decision: unknown) {
    setBusy(true);
    try {
      onResume(decision);
    } finally {
      setBusy(false);
    }
  }

  function submitEdit() {
    try {
      const parsed = JSON.parse(argsText);
      decide({ edit: parsed });
    } catch {
      // leave the editor open — invalid JSON
    }
  }

  return (
    <div className="mx-auto my-2 max-w-3xl px-4">
      <div className="rounded-lg border-2 border-accent/60 bg-bg p-3">
        <div className="text-xs uppercase tracking-wide text-accent">Awaiting approval</div>
        <div className="mt-1 text-sm">
          <span className="font-medium">{payload.agent}</span>{" "}
          <span className="text-muted">wants to call</span>{" "}
          <span className="font-mono">{payload.tool}</span>
        </div>
        {payload.rationale ? (
          <p className="mt-1 text-xs text-muted line-clamp-2">{payload.rationale}</p>
        ) : null}

        {editing ? (
          <textarea
            className="mt-2 w-full rounded-md border border-border bg-bg p-2 text-xs font-mono"
            rows={6}
            value={argsText}
            onChange={(e) => setArgsText(e.target.value)}
          />
        ) : (
          <pre className="mt-2 max-h-40 overflow-auto rounded-md border border-border bg-bg/40 p-2 text-xs">
            {JSON.stringify(payload.args, null, 2)}
          </pre>
        )}

        <div className="mt-2 flex flex-wrap gap-2">
          {!editing ? (
            <>
              <button
                onClick={() => decide("approve")}
                disabled={busy}
                className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-bg disabled:opacity-50"
              >
                Approve
              </button>
              <button onClick={() => decide("reject")} disabled={busy} className={ghostBtnCls}>
                Reject
              </button>
              <button onClick={() => setEditing(true)} disabled={busy} className={ghostBtnCls}>
                Edit args
              </button>
            </>
          ) : (
            <>
              <button onClick={submitEdit} disabled={busy} className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-bg disabled:opacity-50">
                Run with edits
              </button>
              <button onClick={() => setEditing(false)} disabled={busy} className={ghostBtnCls}>
                Cancel edit
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
