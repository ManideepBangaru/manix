"use client";

import { useState, type CSSProperties } from "react";
import {
  previewRouting,
  testAgent,
  type RoutingPreviewResponse,
  type TestAgentResponse,
} from "@/lib/control-plane";
import {
  Field,
  ghostBtnStyle,
  inputStyle,
  primaryBtnStyle,
} from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";
import { AskUserCard } from "@/components/chat/AskUserCard";

interface Props {
  agentId?: string;
  provider: string;
  model: string;
  systemPrompt: string;
  modelParams?: Record<string, unknown>;
}

export function TestPanel({
  agentId,
  provider,
  model,
  systemPrompt,
  modelParams,
}: Props) {
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState("");
  const [running, setRunning] = useState(false);
  const [response, setResponse] = useState<TestAgentResponse | null>(null);
  const [routing, setRouting] = useState<RoutingPreviewResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);

  async function run() {
    if (!message.trim() || running) return;
    setRunning(true);
    setResponse(null);
    try {
      const r = await testAgent({
        agent_id: agentId,
        provider,
        model,
        system_prompt: systemPrompt,
        model_params: modelParams ?? {},
        message,
      });
      setResponse(r);
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setRunning(false);
    }
  }

  async function runRoutingPreview() {
    if (!message.trim() || previewing) return;
    setPreviewing(true);
    setRouting(null);
    try {
      setRouting(await previewRouting(message, agentId));
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setPreviewing(false);
    }
  }

  if (!open) {
    return (
      <div style={wrapperStyle}>
        <button onClick={() => setOpen(true)} style={ghostBtnStyle}>
          Test this configuration
        </button>
        <span style={{ marginLeft: 10, fontSize: 11.5, color: "var(--fg-subtle)" }}>
          Run one message against the current (unsaved) prompt without saving.
        </span>
      </div>
    );
  }

  return (
    <div style={wrapperStyle}>
      <div style={headerStyle}>
        <div>
          <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Test prompt</h3>
          <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--fg-subtle)" }}>
            {agentId
              ? "Uses this agent's saved skills, MCPs, and tools. HITL is bypassed."
              : "No skills, MCPs, or tools (unsaved agent). HITL is bypassed."}
          </p>
        </div>
        <button onClick={() => setOpen(false)} style={ghostBtnStyle}>
          Hide
        </button>
      </div>

      <Field label="Message">
        <textarea
          style={{ ...inputStyle, resize: "vertical" }}
          rows={3}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="What would you like to test?"
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              run();
            }
          }}
        />
      </Field>
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <button
          onClick={run}
          disabled={running || !message.trim() || !systemPrompt.trim()}
          style={primaryBtnStyle}
        >
          {running ? "Running…" : "Run"}
        </button>
        <button
          onClick={runRoutingPreview}
          disabled={previewing || !message.trim() || !agentId}
          style={ghostBtnStyle}
        >
          {previewing ? "Previewing…" : "Preview routing"}
        </button>
        <span style={{ fontSize: 11.5, color: "var(--fg-subtle)" }}>
          ⌘/Ctrl+Enter to run
        </span>
      </div>

      {response ? (
        <div style={responseStyle}>
          <div style={responseHeaderStyle}>
            <span>
              {response.kind === "ask_user"
                ? "Would ask user (preview)"
                : response.kind === "interrupt"
                  ? "Run paused (interrupt)"
                  : "Response"}
            </span>
            <span className="mono">{response.elapsed_ms} ms</span>
          </div>
          {response.kind === "content" ? (
            <pre style={responseBodyStyle}>{response.content || "(empty)"}</pre>
          ) : response.kind === "ask_user" ? (
            <AskUserCard
              payload={response.payload}
              onResume={() => undefined}
              preview
            />
          ) : (
            <pre style={responseBodyStyle}>
              {JSON.stringify(response.payload, null, 2)}
            </pre>
          )}
        </div>
      ) : running ? (
        <div style={{ ...responseStyle, color: "var(--fg-subtle)", fontSize: 13 }}>
          Compiling and running…
        </div>
      ) : null}

      {routing ? (
        <div style={responseStyle}>
          <div style={responseHeaderStyle}>
            <span>Supervisor routing preview</span>
            <span className="mono">{routing.plan.mode}</span>
          </div>
          <pre style={responseBodyStyle}>
            {JSON.stringify(routing.plan, null, 2)}
          </pre>
          {routing.unknown_agents.length > 0 ? (
            <p style={{ color: "var(--danger)", fontSize: 12 }}>
              Unknown agents: {routing.unknown_agents.join(", ")}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

const wrapperStyle: CSSProperties = {
  marginTop: 24,
  paddingTop: 16,
  borderTop: "1px solid var(--line-soft)",
};

const headerStyle: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "flex-start",
  marginBottom: 12,
  gap: 16,
};

const responseStyle: CSSProperties = {
  marginTop: 14,
  padding: 12,
  border: "1px solid var(--line-soft)",
  borderRadius: "var(--radius)",
  background: "var(--bg-elev)",
};

const responseHeaderStyle: CSSProperties = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  marginBottom: 8,
  fontSize: 11.5,
  color: "var(--fg-subtle)",
};

const responseBodyStyle: CSSProperties = {
  margin: 0,
  fontSize: 13,
  lineHeight: 1.55,
  whiteSpace: "pre-wrap",
  fontFamily: "inherit",
};
