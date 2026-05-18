"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Icons } from "@/components/icons";

export interface LiveToolCall {
  id?: string;
  name: string;
  args?: unknown;
}

export interface LiveSubagentState {
  callId: string;
  agentName: string;
  thoughts: string;
  toolCalls: LiveToolCall[];
}

export interface TranscriptMessage {
  role: string;
  content: string;
  name?: string;
  tool_calls?: Array<{ id?: string; name?: string; args?: unknown }>;
  tool_call_id?: string;
}

export interface SubagentRun {
  callId: string;
  agentName: string;
  agentId: string;
  stage: number;
  task: string;
  startedAt: string;
  status: "running" | "done";
  content?: string;
  transcript?: TranscriptMessage[];
  transcriptTruncated?: boolean;
  durationMs?: number;
  finishedAt?: string;
}

interface Props {
  run: SubagentRun;
  defaultOpen?: boolean;
  /** Live streaming state — present while subagent is mid-flight. */
  live?: LiveSubagentState;
}

export function SubagentCard({ run, defaultOpen, live }: Props) {
  const [open, setOpen] = useState<boolean>(!!defaultOpen);
  const isRunning = run.status === "running";
  const hasLive = !!live && (live.thoughts.length > 0 || live.toolCalls.length > 0);

  // Auto-scroll the live thoughts to the bottom as new tokens stream in so
  // the user always sees the latest reasoning. Disabled once the run completes.
  const liveScrollRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!isRunning || !liveScrollRef.current) return;
    const el = liveScrollRef.current;
    el.scrollTop = el.scrollHeight;
  }, [isRunning, live?.thoughts, live?.toolCalls.length]);

  return (
    <div style={S.card}>
      <button onClick={() => setOpen((v) => !v)} style={S.head} aria-expanded={open}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0, flex: 1 }}>
          <StatusDot running={isRunning} />
          <Icons.Agent size={13} style={{ color: "var(--fg-subtle)" }} />
          <span className="mono" style={S.agentName}>{run.agentName}</span>
          <span style={S.statusLabel}>
            {isRunning ? "thinking…" : `done · ${formatDuration(run.durationMs)}`}
          </span>
        </span>
        <span
          style={{
            transform: open ? "rotate(90deg)" : "none",
            transition: "transform .15s",
            color: "var(--fg-subtle)",
          }}
        >
          <Icons.Chevron size={12} />
        </span>
      </button>

      {open ? (
        <div style={S.body} className="fade-in">
          <div style={S.section}>
            <div style={S.sectionLabel}>task</div>
            <div style={S.taskText}>{run.task}</div>
          </div>

          {isRunning ? (
            <div style={S.section}>
              <div style={S.sectionLabel}>{hasLive ? "thinking" : "working…"}</div>
              {hasLive ? (
                <div ref={liveScrollRef} style={S.liveBox}>
                  {live!.toolCalls.map((tc, i) => (
                    <div key={tc.id ?? `${tc.name}-${i}`} style={S.liveToolCall}>
                      <Icons.Tool size={11} style={{ color: "var(--warn)" }} />
                      <span className="mono" style={{ fontSize: 11.5, color: "var(--fg)" }}>
                        {tc.name}
                      </span>
                      <span style={{ color: "var(--fg-subtle)", fontSize: 11 }}>
                        tool call
                      </span>
                    </div>
                  ))}
                  {live!.thoughts ? (
                    <div style={S.liveThoughts}>
                      {live!.thoughts}
                      <span style={S.caret} aria-hidden />
                    </div>
                  ) : null}
                </div>
              ) : (
                <div style={S.shimmerRows}>
                  <div className="shimmer" style={{ height: 8, width: "60%", marginBottom: 6 }} />
                  <div className="shimmer" style={{ height: 8, width: "45%", marginBottom: 6 }} />
                  <div className="shimmer" style={{ height: 8, width: "35%" }} />
                </div>
              )}
            </div>
          ) : null}

          {!isRunning && run.transcript && run.transcript.length > 0 ? (
            <div style={S.section}>
              <div style={S.sectionLabel}>transcript</div>
              <div style={S.transcript}>
                {run.transcript.map((m, i) => (
                  <TranscriptRow key={i} m={m} />
                ))}
                {run.transcriptTruncated ? (
                  <div style={S.truncated}>
                    …(truncated — full record in LangSmith)
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function TranscriptRow({ m }: { m: TranscriptMessage }) {
  if (m.role === "ai" && m.tool_calls && m.tool_calls.length > 0) {
    return (
      <>
        {m.tool_calls.map((tc, i) => (
          <div key={i} style={S.trToolCall}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <Icons.Tool size={11} style={{ color: "var(--warn)" }} />
              <span className="mono" style={{ fontSize: 11.5, color: "var(--fg)" }}>
                {tc.name ?? "(unnamed)"}
              </span>
              <span style={{ color: "var(--fg-subtle)", fontSize: 11 }}>tool call</span>
            </span>
            {tc.args ? (
              <pre style={S.trToolArgs}>{safeJson(tc.args)}</pre>
            ) : null}
          </div>
        ))}
        {m.content ? <div style={S.trAi}>{m.content}</div> : null}
      </>
    );
  }
  if (m.role === "tool") {
    return (
      <div style={S.trTool}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <Icons.Tool size={11} style={{ color: "var(--ok)" }} />
          <span className="mono" style={{ fontSize: 11.5, color: "var(--fg)" }}>
            {m.name ?? "tool"}
          </span>
          <span style={{ color: "var(--fg-subtle)", fontSize: 11 }}>result</span>
        </span>
        <pre style={S.trToolResult}>{m.content}</pre>
      </div>
    );
  }
  if (m.role === "human") {
    return <div style={S.trHuman}>{m.content}</div>;
  }
  return <div style={S.trAi}>{m.content}</div>;
}

function StatusDot({ running }: { running: boolean }) {
  return (
    <span
      style={{
        width: 8,
        height: 8,
        borderRadius: "50%",
        background: running ? "var(--accent)" : "var(--ok)",
        animation: running ? "pulse 1.2s ease-in-out infinite" : "none",
        flexShrink: 0,
      }}
    />
  );
}

function formatDuration(ms?: number): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function safeJson(v: unknown): string {
  try {
    return JSON.stringify(v, null, 2);
  } catch {
    return String(v);
  }
}

const S: Record<string, CSSProperties> = {
  card: {
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    overflow: "hidden",
  },
  head: {
    width: "100%",
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "8px 12px",
    background: "transparent",
    color: "var(--fg-muted)",
    textAlign: "left",
  },
  agentName: {
    fontSize: 12.5,
    color: "var(--fg)",
    fontWeight: 500,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  statusLabel: { color: "var(--fg-subtle)", fontSize: 12 },
  body: {
    padding: "8px 12px 12px",
    display: "flex",
    flexDirection: "column",
    gap: 10,
    borderTop: "1px solid var(--border-soft)",
    background: "var(--bg-sunken)",
  },
  section: { display: "flex", flexDirection: "column", gap: 6 },
  sectionLabel: {
    fontSize: 10.5,
    textTransform: "uppercase",
    letterSpacing: 0.6,
    color: "var(--fg-subtle)",
    fontWeight: 600,
  },
  taskText: {
    fontSize: 12.5,
    color: "var(--fg-muted)",
    lineHeight: 1.5,
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
  },
  shimmerRows: { padding: "4px 0" },
  liveBox: {
    display: "flex",
    flexDirection: "column",
    gap: 6,
    maxHeight: 220,
    overflowY: "auto",
    padding: "6px 10px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
  },
  liveToolCall: {
    display: "inline-flex",
    alignItems: "center",
    gap: 6,
    fontSize: 11.5,
    color: "var(--fg-muted)",
  },
  liveThoughts: {
    fontSize: 12.5,
    color: "var(--fg)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    lineHeight: 1.55,
  },
  caret: {
    display: "inline-block",
    width: 6,
    height: 12,
    marginLeft: 2,
    verticalAlign: "text-bottom",
    background: "var(--accent)",
    opacity: 0.7,
    animation: "pulse 1.1s ease-in-out infinite",
  },
  transcript: { display: "flex", flexDirection: "column", gap: 8 },
  trAi: {
    padding: "8px 10px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    fontSize: 12.5,
    color: "var(--fg)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    lineHeight: 1.55,
  },
  trHuman: {
    padding: "8px 10px",
    background: "color-mix(in oklab, var(--accent) 8%, var(--bg-elev))",
    border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--border-soft))",
    borderRadius: "var(--radius)",
    fontSize: 12.5,
    color: "var(--fg)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
  },
  trToolCall: {
    padding: "6px 10px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    display: "flex",
    flexDirection: "column",
    gap: 4,
  },
  trToolArgs: {
    margin: 0,
    fontSize: 11.5,
    color: "var(--fg-muted)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    lineHeight: 1.45,
  },
  trTool: {
    padding: "6px 10px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    display: "flex",
    flexDirection: "column",
    gap: 4,
  },
  trToolResult: {
    margin: 0,
    fontSize: 11.5,
    color: "var(--fg-muted)",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    lineHeight: 1.45,
    maxHeight: 220,
    overflow: "auto",
  },
  truncated: {
    fontSize: 11.5,
    color: "var(--fg-subtle)",
    fontStyle: "italic",
    padding: "4px 2px",
  },
};
