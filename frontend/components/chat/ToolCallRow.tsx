"use client";

import { useState } from "react";
import { Icons, Dot } from "@/components/shell/icons";
import { CS } from "./styles";

interface Props {
  toolName: string;
  args: unknown;
  result?: string;
  status?: "ok" | "err" | "running";
  agent?: string;
}

export function ToolCallRow({ toolName, args, result, status, agent }: Props) {
  const [open, setOpen] = useState(false);
  const effective = status ?? (result ? "ok" : "running");
  const color =
    effective === "ok" ? "var(--ok)" : effective === "err" ? "var(--err)" : "var(--warn)";
  const label = effective;

  return (
    <div style={CS.toolWrap}>
      <button onClick={() => setOpen((o) => !o)} style={CS.toolRow}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <Dot size={7} color={color} />
          <Icons.Tool size={13} style={{ color: "var(--fg-subtle)" }} />
          <span
            className="mono"
            style={{
              fontSize: 12.5,
              color: "var(--fg)",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {toolName}
          </span>
          {agent ? (
            <span style={{ color: "var(--fg-subtle)", fontSize: 12 }}>· {agent}</span>
          ) : null}
        </span>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
          <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>{label}</span>
          <span
            style={{
              transform: open ? "rotate(90deg)" : "none",
              transition: "transform .15s",
              color: "var(--fg-subtle)",
              display: "inline-flex",
            }}
          >
            <Icons.Chevron size={13} />
          </span>
        </span>
      </button>
      {open ? (
        <div style={CS.toolBody} className="fade-in">
          <div style={CS.toolSection}>
            <div style={CS.toolSectionLabel}>arguments</div>
            <pre style={CS.toolPre}>{safeJson(args)}</pre>
          </div>
          {result !== undefined ? (
            <div style={{ ...CS.toolSection, borderBottom: 0 }}>
              <div style={CS.toolSectionLabel}>result</div>
              <pre style={CS.toolPre}>{result}</pre>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function safeJson(v: unknown): string {
  try {
    return JSON.stringify(v ?? {}, null, 2);
  } catch {
    return String(v);
  }
}
