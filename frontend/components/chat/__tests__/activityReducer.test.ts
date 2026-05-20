import { describe, expect, it } from "vitest";
import {
  reduceActivity,
  IN_FLIGHT,
  type ActivityLogEntry,
  type CustomEvent,
} from "../activityReducer";

const ts = (n: number) => new Date(1_700_000_000_000 + n).toISOString();

describe("reduceActivity", () => {
  it("projects a single-subagent delegate turn from durable log only (cold load)", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "research question",
        stages: [
          [{ agent_name: "research-agent", task: "find latest X", call_id: "c1" }],
        ],
      },
      { kind: "stage_started", ts: ts(10), stage_index: 0 },
      {
        kind: "subagent_started",
        ts: ts(20),
        stage: 0,
        call_id: "c1",
        agent_name: "research-agent",
        agent_id: "agent-id-1",
        task: "find latest X",
      },
      {
        kind: "subagent_finished",
        ts: ts(5000),
        stage: 0,
        call_id: "c1",
        agent_name: "research-agent",
        agent_id: "agent-id-1",
        content: "Here is the answer about X.",
        transcript: [
          {
            type: "ai",
            tool_calls: [{ id: "tc-1", name: "web_search", args: { q: "latest X" } }],
          },
        ],
        transcript_truncated: false,
        duration_ms: 4980,
      },
      { kind: "stage_finished", ts: ts(5005), stage_index: 0 },
      {
        kind: "final_emitted",
        ts: ts(5050),
        message_id: "msg-1",
        mode: "delegate",
        source_agents: ["research-agent"],
      },
    ];
    const timelines = reduceActivity(log, []);
    expect(timelines.size).toBe(1);
    const t = timelines.get("msg-1");
    expect(t).toBeDefined();
    expect(t!.status).toBe("collapsed");
    expect(t!.mode).toBe("delegate");
    expect(t!.agentCount).toBe(1);
    expect(t!.toolCount).toBe(1);
    // ADR-0001: panel narrates *how*, not *what* — no answer text on the row.
    // Cold-load symmetry: tool chips project from the persisted transcript.
    expect(t!.subagents[0].status).toBe("complete");
    expect(t!.subagents[0].durationMs).toBe(4980);
    expect(t!.subagents[0].tools[0].toolName).toBe("web_search");
  });

  it("keeps the in-flight turn under IN_FLIGHT until final_emitted lands", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "...",
        stages: [[{ agent_name: "a", task: "t", call_id: "c1" }]],
      },
      {
        kind: "subagent_started",
        ts: ts(10),
        stage: 0,
        call_id: "c1",
        agent_name: "a",
        agent_id: "a-id",
        task: "t",
      },
    ];
    const timelines = reduceActivity(log, []);
    expect(timelines.has(IN_FLIGHT)).toBe(true);
    expect(timelines.get(IN_FLIGHT)!.status).toBe("active");
    expect(timelines.get(IN_FLIGHT)!.subagents[0].status).toBe("running");
  });

  it("merges live tool-call events into the in-flight subagent row and dedupes", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "...",
        stages: [[{ agent_name: "a", task: "t", call_id: "c1" }]],
      },
      {
        kind: "subagent_started",
        ts: ts(10),
        stage: 0,
        call_id: "c1",
        agent_name: "a",
        agent_id: "a-id",
        task: "t",
      },
    ];
    const events: CustomEvent[] = [
      { kind: "subagent_tool_call", call_id: "c1", agent_name: "a", agent_id: "a-id", tool_call_id: "tc-1", tool_name: "web_search", args: { q: "hi" } },
      // Duplicate tool_call_id should be deduped.
      { kind: "subagent_tool_call", call_id: "c1", agent_name: "a", agent_id: "a-id", tool_call_id: "tc-1", tool_name: "web_search", args: { q: "hi" } },
    ];
    const timelines = reduceActivity(log, events);
    const row = timelines.get(IN_FLIGHT)!.subagents[0];
    expect(row.tools).toHaveLength(1);
    expect(row.tools[0].argsPreview).toContain("hi");
  });

  // NOTE: chitchat timelines are produced by the reducer but **not rendered**
  // by <ActivityPanel/> — Chat.tsx gates panel rendering on `mode === "delegate"`.
  // This test verifies the reducer's data shape remains correct so cold-load
  // semantics and downstream consumers (LangSmith export, debug tooling) keep
  // working uniformly across modes.
  it("produces a chitchat-mode timeline with no subagents", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "chitchat",
        rationale: "small-talk",
        stages: [],
      },
      { kind: "chitchat_replied", ts: ts(800), message_id: "msg-cc", mode: "chitchat" },
    ];
    const t = reduceActivity(log, []).get("msg-cc")!;
    expect(t.mode).toBe("chitchat");
    expect(t.agentCount).toBe(0);
    expect(t.toolCount).toBe(0);
    expect(t.status).toBe("collapsed");
  });

  it("preserves dispatch order across parallel stages with mixed completion order", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "fan-out",
        stages: [
          [
            { agent_name: "alpha", task: "A", call_id: "ca" },
            { agent_name: "beta", task: "B", call_id: "cb" },
          ],
          [{ agent_name: "gamma", task: "G", call_id: "cg" }],
        ],
      },
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "ca", agent_name: "alpha", agent_id: "a-id", task: "A" },
      { kind: "subagent_started", ts: ts(11), stage: 0, call_id: "cb", agent_name: "beta", agent_id: "b-id", task: "B" },
      // beta finishes before alpha
      { kind: "subagent_finished", ts: ts(200), stage: 0, call_id: "cb", agent_name: "beta", agent_id: "b-id", content: "Bres", transcript: [], transcript_truncated: false, duration_ms: 189 },
      { kind: "subagent_finished", ts: ts(300), stage: 0, call_id: "ca", agent_name: "alpha", agent_id: "a-id", content: "Ares", transcript: [], transcript_truncated: false, duration_ms: 290 },
      { kind: "subagent_started", ts: ts(310), stage: 1, call_id: "cg", agent_name: "gamma", agent_id: "g-id", task: "G" },
      { kind: "subagent_finished", ts: ts(500), stage: 1, call_id: "cg", agent_name: "gamma", agent_id: "g-id", content: "Gres", transcript: [], transcript_truncated: false, duration_ms: 190 },
      { kind: "final_emitted", ts: ts(550), message_id: "msg-x", mode: "delegate", source_agents: ["alpha", "beta", "gamma"] },
    ];
    const t = reduceActivity(log, []).get("msg-x")!;
    // Order should match dispatch (alpha, beta, gamma), not completion order.
    expect(t.subagents.map((r) => r.agentName)).toEqual(["alpha", "beta", "gamma"]);
    expect(t.subagents[0].stage).toBe(0);
    expect(t.subagents[1].stage).toBe(0);
    expect(t.subagents[2].stage).toBe(1);
    expect(t.agentCount).toBe(3);
  });

  it("ignores custom events for unknown call_ids defensively", () => {
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "...",
        stages: [[{ agent_name: "a", task: "t", call_id: "c1" }]],
      },
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "c1", agent_name: "a", agent_id: "a-id", task: "t" },
    ];
    const events: CustomEvent[] = [
      { kind: "subagent_tool_call", call_id: "ghost", agent_name: "x", agent_id: "x", tool_call_id: "ignored", tool_name: "noop", args: null },
    ];
    const row = reduceActivity(log, events).get(IN_FLIGHT)!.subagents[0];
    expect(row.tools).toHaveLength(0);
  });
});
