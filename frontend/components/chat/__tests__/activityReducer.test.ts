import { describe, expect, it } from "vitest";
import {
  reduceActivity,
  toolArgRows,
  IN_FLIGHT,
  type ActivityLogEntry,
  type CustomEvent,
} from "../activityReducer";

const q = (question: string) => ({
  question,
  options: [
    { id: "a", label: "Comedy", value: "comedy" },
    { id: "b", label: "Drama", value: "drama" },
  ],
  allow_other: false,
  multi_select: false,
});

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
            // Real backend shape — `subagent_dispatch._project_message` emits
            // the message kind under `role` (not `type`) and carries NO
            // message body: the panel only ever reads role + tool_calls.
            role: "ai",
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
    expect(toolArgRows(row.tools[0].args)).toEqual([
      { key: "q", value: "hi", block: false },
    ]);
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

  it("does not ghost a prior-turn subagent into the new turn from residual custom events", () => {
    // Repro for the "previous thought briefly appears then disappears" bug:
    // useActivityStream's event buffer is never cleared (it preserves
    // in-flight tool chips that arrive before their subagent_started row).
    // When a new turn becomes the live one, the buffer still holds the
    // prior turn's subagent_started event. Without a global call_id guard,
    // the reducer creates a row in the new turn's draft for that prior
    // call_id, then the next reduce (after the durable log catches up)
    // partitions it back to the prior turn — visually a ghost row.
    const log: ActivityLogEntry[] = [
      // ---- prior turn (fully resolved) ----
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "first ask",
        stages: [[{ agent_name: "movie-recommender-agent", task: "T1", call_id: "prev-call" }]],
      },
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "prev-call", agent_name: "movie-recommender-agent", agent_id: "mra", task: "T1" },
      { kind: "subagent_finished", ts: ts(900), stage: 0, call_id: "prev-call", agent_name: "movie-recommender-agent", agent_id: "mra", content: "three movies", transcript: [], transcript_truncated: false, duration_ms: 890 },
      { kind: "final_emitted", ts: ts(950), message_id: "msg-prev", mode: "delegate", source_agents: ["movie-recommender-agent"] },
      // ---- new turn (just started) ----
      {
        kind: "router_decided",
        ts: ts(2000),
        mode: "delegate",
        rationale: "follow-up",
        stages: [[{ agent_name: "movie-recommender-agent", task: "T2", call_id: "new-call" }]],
      },
    ];
    // Residual event from the prior turn that's still in the unflushed buffer.
    const events: CustomEvent[] = [
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "prev-call", agent_name: "movie-recommender-agent", agent_id: "mra", task: "T1" },
    ];
    const timelines = reduceActivity(log, events);
    const prev = timelines.get("msg-prev")!;
    const inflight = timelines.get(IN_FLIGHT)!;
    // Prior turn intact, exactly one subagent (no duplication).
    expect(prev.subagents.map((r) => r.callId)).toEqual(["prev-call"]);
    // New turn must NOT have picked up the prior call_id as a ghost row.
    expect(inflight.subagents).toHaveLength(0);
  });

  it("still creates the in-flight subagent row from a brand-new custom event the log hasn't seen yet", () => {
    // Inverse of the ghost-prevention test: the global call_id guard must
    // not over-fire and suppress live events whose call_id is genuinely new
    // (the durable log entry hasn't landed yet — that's exactly why the
    // live overlay exists).
    const log: ActivityLogEntry[] = [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "...",
        stages: [[{ agent_name: "a", task: "t", call_id: "live-call" }]],
      },
      // No subagent_started entry in the log yet — node hasn't returned.
    ];
    const events: CustomEvent[] = [
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "live-call", agent_name: "a", agent_id: "a-id", task: "t" },
      { kind: "subagent_tool_call", call_id: "live-call", agent_name: "a", agent_id: "a-id", tool_call_id: "tc-1", tool_name: "web_search", args: { q: "x" } },
    ];
    const inflight = reduceActivity(log, events).get(IN_FLIGHT)!;
    expect(inflight.subagents).toHaveLength(1);
    expect(inflight.subagents[0].callId).toBe("live-call");
    expect(inflight.subagents[0].tools).toHaveLength(1);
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

  // The panel narrates *how*, not *what* (ADR-0001). The backend therefore
  // stopped sending `subagent_finished.content` (the agent's whole answer) and
  // `router_decided.stages` (the whole plan, each task potentially carrying
  // kilobytes of spliced upstream context). Both were dead weight in the
  // cumulative activity_log. This pins the consumer side: a timeline must be
  // complete without them, so the reducer can't start depending on them again.
  it("builds a full timeline without answer text or the plan", () => {
    const log: ActivityLogEntry[] = [
      { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "two specialists" },
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "c1", agent_name: "news", agent_id: "n1", task: "latest AI news" },
      {
        kind: "subagent_finished",
        ts: ts(90),
        stage: 0,
        call_id: "c1",
        agent_name: "news",
        agent_id: "n1",
        transcript: [
          { role: "ai", tool_calls: [{ id: "t1", name: "web_search", args: { q: "ai" } }] },
        ],
        transcript_truncated: false,
        duration_ms: 80,
      },
      { kind: "final_emitted", ts: ts(100), message_id: "m9", mode: "delegate", source_agents: ["news"] },
    ];

    const t = reduceActivity(log, []).get("m9")!;

    expect(t.mode).toBe("delegate");
    expect(t.rationale).toBe("two specialists");
    expect(t.agentCount).toBe(1);
    expect(t.subagents[0].status).toBe("complete");
    expect(t.subagents[0].durationMs).toBe(80);
    expect(t.subagents[0].task).toBe("latest AI news");
    expect(t.toolCount).toBe(1);
  });

  // Regression: the backend projects transcript messages with the kind under
  // `role` (subagent_dispatch._project_message). Reading `type` instead made
  // extractToolsFromTranscript return [] for every real payload, so cold-load
  // (reload / thread switch / time-travel) silently showed no tool chips.
  describe("cold-load tool chips project from the persisted transcript", () => {
    const withTranscript = (transcript: unknown[]): ActivityLogEntry[] => [
      {
        kind: "router_decided",
        ts: ts(0),
        mode: "delegate",
        rationale: "...",
        stages: [[{ agent_name: "research-agent", task: "t", call_id: "c1" }]],
      },
      { kind: "subagent_started", ts: ts(10), stage: 0, call_id: "c1", agent_name: "research-agent", agent_id: "a1", task: "t" },
      { kind: "subagent_finished", ts: ts(50), stage: 0, call_id: "c1", agent_name: "research-agent", agent_id: "a1", content: "ans", transcript, transcript_truncated: false, duration_ms: 40 },
      { kind: "final_emitted", ts: ts(60), message_id: "m1", mode: "delegate", source_agents: ["research-agent"] },
    ];

    it("reads the backend's `role` key", () => {
      const t = reduceActivity(
        withTranscript([
          { role: "ai", tool_calls: [{ id: "tc-1", name: "web_search", args: { q: "x" } }] },
        ]),
        [],
      ).get("m1")!;
      expect(t.toolCount).toBe(1);
      expect(t.subagents[0].tools[0].toolName).toBe("web_search");
    });

    it("also tolerates a raw LangChain-shaped `type` key", () => {
      const t = reduceActivity(
        withTranscript([
          { type: "ai", tool_calls: [{ id: "tc-1", name: "web_search", args: { q: "x" } }] },
        ]),
        [],
      ).get("m1")!;
      expect(t.toolCount).toBe(1);
    });

    it("skips non-ai transcript messages", () => {
      const t = reduceActivity(
        withTranscript([
          { role: "human" },
          { role: "tool", name: "web_search", tool_call_id: "tc-1" },
        ]),
        [],
      ).get("m1")!;
      expect(t.toolCount).toBe(0);
    });
  });
});

// ---------------------------------------------------------------------------
// P6 — the HITL round-trip has to look alive
// ---------------------------------------------------------------------------

describe("ask/answer row state", () => {
  const started = {
    kind: "subagent_started" as const,
    call_id: "c1",
    agent_name: "movie-agent",
    agent_id: "a1",
    task: "recommend a film",
    stage: 0,
    ts: ts(10),
  };

  function liveLog(): ActivityLogEntry[] {
    return [
      { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "one specialist" },
    ];
  }

  it("parks the row on 'awaiting' when the agent asks", () => {
    const t = reduceActivity(liveLog(), [
      started,
      {
        kind: "subagent_asked_user",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        questions: [q("genre"), q("era")],
      },
    ]).get(IN_FLIGHT)!;

    expect(t.subagents[0].status).toBe("awaiting");
    expect(t.awaitingCount).toBe(1);
  });

  it("returns the row to 'running' the moment the answer is submitted", () => {
    // This is the fix for the freeze: the row used to sit unchanged for the
    // whole resume round-trip, which includes the subagent's next model call.
    const t = reduceActivity(liveLog(), [
      started,
      {
        kind: "subagent_asked_user",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        questions: [q("genre")],
      },
      {
        kind: "subagent_user_responded",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
      },
    ]).get(IN_FLIGHT)!;

    expect(t.subagents[0].status).toBe("running");
    expect(t.awaitingCount).toBe(0);
  });

  it("counts several specialists waiting at once", () => {
    // Parallel-stage HITL (ADR-0013): two can be parked simultaneously, and the
    // queue banner needs to say so.
    const second = { ...started, call_id: "c2", agent_name: "fitness-agent", agent_id: "a2" };
    const t = reduceActivity(liveLog(), [
      started,
      second,
      { kind: "subagent_asked_user", call_id: "c1", agent_name: "movie-agent", agent_id: "a1", request_id: "r1", questions: [q("genre")] },
      { kind: "subagent_asked_user", call_id: "c2", agent_name: "fitness-agent", agent_id: "a2", request_id: "r2", questions: [q("genre")] },
    ]).get(IN_FLIGHT)!;

    expect(t.awaitingCount).toBe(2);
    expect(t.subagents.map((r) => r.agentName)).toEqual(["movie-agent", "fitness-agent"]);
  });

  it("ignores an ask for a row it has never seen", () => {
    const t = reduceActivity(liveLog(), [
      { kind: "subagent_asked_user", call_id: "ghost", agent_name: "x", agent_id: "x", request_id: "r", questions: [q("genre")] },
    ]).get(IN_FLIGHT)!;

    expect(t.subagents).toHaveLength(0);
  });

  it("a completed row is not dragged back to running by a late respond event", () => {
    const t = reduceActivity(
      [
        ...liveLog(),
        {
          kind: "subagent_started",
          ts: ts(10),
          stage: 0,
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          task: "recommend a film",
        },
        {
          kind: "subagent_finished",
          ts: ts(90),
          stage: 0,
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          transcript: [],
          transcript_truncated: false,
          duration_ms: 80,
        },
      ],
      [
        started,
        { kind: "subagent_user_responded", call_id: "c1", agent_name: "movie-agent", agent_id: "a1", request_id: "r1" },
      ],
    ).get(IN_FLIGHT)!;

    expect(t.subagents[0].status).toBe("complete");
  });
});

// ---------------------------------------------------------------------------
// P7 — direct-to-agent turns
// ---------------------------------------------------------------------------

describe("direct mode", () => {
  it("builds a timeline from a direct turn", () => {
    // The direct graph emits router_decided too — the reducer opens a turn ONLY
    // on that kind, so without it the Activity Panel would render nothing for a
    // direct turn at all.
    const log: ActivityLogEntry[] = [
      { kind: "router_decided", ts: ts(0), mode: "direct", rationale: "" },
      { kind: "subagent_started", ts: ts(5), stage: 0, call_id: "c1", agent_name: "movie-agent", agent_id: "a1", task: "recommend" },
      {
        kind: "subagent_finished",
        ts: ts(60),
        stage: 0,
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        transcript: [],
        transcript_truncated: false,
        duration_ms: 55,
      },
      { kind: "final_emitted", ts: ts(61), message_id: "m1", mode: "direct", source_agents: ["movie-agent"] },
    ];

    const t = reduceActivity(log, []).get("m1")!;

    expect(t.mode).toBe("direct");
    expect(t.status).toBe("collapsed");
    expect(t.subagents).toHaveLength(1);
    expect(t.subagents[0].status).toBe("complete");
  });

  it("marks a failed direct dispatch as an error row", () => {
    const log: ActivityLogEntry[] = [
      { kind: "router_decided", ts: ts(0), mode: "direct", rationale: "" },
      { kind: "subagent_started", ts: ts(5), stage: 0, call_id: "c1", agent_name: "movie-agent", agent_id: "a1", task: "x" },
      {
        kind: "subagent_finished",
        ts: ts(9),
        stage: 0,
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        transcript: [],
        transcript_truncated: false,
        duration_ms: 4,
        error: "LookupError: agent_config gone",
      },
      { kind: "final_emitted", ts: ts(10), message_id: "m2", mode: "direct", source_agents: ["movie-agent"] },
    ];

    const t = reduceActivity(log, []).get("m2")!;
    expect(t.subagents[0].status).toBe("error");
  });
});

// ---------------------------------------------------------------------------
// P8 — parallel delegation, made visible
// ---------------------------------------------------------------------------

describe("sub-sub-agent rows", () => {
  const started = {
    kind: "subagent_started" as const,
    call_id: "c1",
    agent_name: "researcher",
    agent_id: "a1",
    task: "research three players",
    stage: 0,
    ts: ts(10),
  };
  const live: ActivityLogEntry[] = [
    { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "one specialist" },
  ];

  function delegation(id: string, subagent: string, description: string) {
    return {
      kind: "subagent_tool_call" as const,
      call_id: "c1",
      agent_name: "researcher",
      agent_id: "a1",
      tool_call_id: id,
      tool_name: "task",
      args: { subagent_type: subagent, description },
    };
  }

  it("renders concurrent delegations as separate running children", () => {
    // deepagents already runs these concurrently — its prompt says to launch
    // them in one message and the runner schedules each as its own Send. They
    // were just invisible, rendering as identical `task` chips.
    const t = reduceActivity(live, [
      started,
      delegation("t1", "research-agent", "player one"),
      delegation("t2", "research-agent", "player two"),
    ]).get(IN_FLIGHT)!;

    const row = t.subagents[0];
    expect(row.children).toHaveLength(2);
    expect(row.children.every((c) => c.status === "running")).toBe(true);
    expect(row.children.map((c) => c.task)).toEqual(["player one", "player two"]);
  });

  it("keeps delegations out of the tool chips", () => {
    const t = reduceActivity(live, [
      started,
      delegation("t1", "research-agent", "dig"),
      {
        kind: "subagent_tool_call",
        call_id: "c1",
        agent_name: "researcher",
        agent_id: "a1",
        tool_call_id: "t2",
        tool_name: "web_search",
        args: { q: "x" },
      },
    ]).get(IN_FLIGHT)!;

    const row = t.subagents[0];
    expect(row.children).toHaveLength(1);
    expect(row.tools.map((x) => x.toolName)).toEqual(["web_search"]);
  });

  it("completes every child when the parent finishes", () => {
    const t = reduceActivity(
      [
        ...live,
        {
          kind: "subagent_started",
          ts: ts(10),
          stage: 0,
          call_id: "c1",
          agent_name: "researcher",
          agent_id: "a1",
          task: "research",
        },
        {
          kind: "subagent_finished",
          ts: ts(90),
          stage: 0,
          call_id: "c1",
          agent_name: "researcher",
          agent_id: "a1",
          transcript: [],
          transcript_truncated: false,
          duration_ms: 80,
        },
      ],
      [delegation("t1", "research-agent", "dig")],
    ).get(IN_FLIGHT)!;

    expect(t.subagents[0].children[0].status).toBe("complete");
  });

  it("recovers children from a persisted transcript on cold load", () => {
    const t = reduceActivity(
      [
        ...live,
        {
          kind: "subagent_started",
          ts: ts(10),
          stage: 0,
          call_id: "c1",
          agent_name: "researcher",
          agent_id: "a1",
          task: "research",
        },
        {
          kind: "subagent_finished",
          ts: ts(90),
          stage: 0,
          call_id: "c1",
          agent_name: "researcher",
          agent_id: "a1",
          transcript: [
            {
              role: "ai",
              tool_calls: [
                { id: "t1", name: "task", args: { subagent_type: "summarizer", description: "sum it" } },
                { id: "t2", name: "web_search", args: { q: "x" } },
              ],
            },
          ],
          transcript_truncated: false,
          duration_ms: 80,
        },
      ],
      [],
    ).get(IN_FLIGHT)!;

    const row = t.subagents[0];
    expect(row.children).toEqual([
      { toolCallId: "t1", name: "summarizer", task: "sum it", status: "complete" },
    ]);
    expect(row.tools.map((x) => x.toolName)).toEqual(["web_search"]);
  });

  it("degrades gracefully when args were capped to a string", () => {
    // `_cap_args` truncates oversized tool args to a JSON string, so the child
    // name/task may be unreadable — it must still render as a delegation.
    const t = reduceActivity(live, [
      started,
      {
        kind: "subagent_tool_call",
        call_id: "c1",
        agent_name: "researcher",
        agent_id: "a1",
        tool_call_id: "t1",
        tool_name: "task",
        args: '{"subagent_type":"research-age…',
      },
    ]).get(IN_FLIGHT)!;

    expect(t.subagents[0].children).toEqual([
      { toolCallId: "t1", name: "sub-agent", task: "", status: "running" },
    ]);
  });
});

describe("toolArgRows", () => {
  it("splits args into labelled rows, blocking out nested structures", () => {
    expect(
      toolArgRows({ query: "tomatoes", limit: 5, filters: { region: "IT" } }),
    ).toEqual([
      { key: "query", value: "tomatoes", block: false },
      { key: "limit", value: "5", block: false },
      { key: "filters", value: '{\n  "region": "IT"\n}', block: true },
    ]);
  });

  it("keeps a non-object arg instead of dropping it", () => {
    expect(toolArgRows("just a string")).toEqual([
      { key: "input", value: "just a string", block: false },
    ]);
  });

  it("has no rows when there are no args", () => {
    expect(toolArgRows(null)).toEqual([]);
    expect(toolArgRows({})).toEqual([]);
  });
});

describe("ask_user Q&A capture", () => {
  const started: CustomEvent = {
    kind: "subagent_started",
    call_id: "c1",
    agent_name: "movie-agent",
    agent_id: "a1",
    task: "recommend films",
    stage: 0,
    ts: ts(10),
  };

  it("keeps the questions, then matches the answers on request_id", () => {
    const t = reduceActivity(
      [{ kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" }],
      [
        started,
        {
          kind: "subagent_asked_user",
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          request_id: "r1",
          questions: [q("genre?")],
        },
        {
          kind: "subagent_user_responded",
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          request_id: "r1",
          answers: [{ selected: ["a"] }],
        },
      ],
    ).get(IN_FLIGHT)!;

    const [ask] = t.subagents[0].asks;
    expect(ask.questions[0].question).toBe("genre?");
    expect(ask.answered).toBe(true);
    expect(ask.answers).toEqual([{ selected: ["a"] }]);
  });

  it("ignores an answer whose request_id belongs to another ask", () => {
    // A parallel stage interleaves asks across rows; arrival order proves
    // nothing about which ask an answer belongs to.
    const t = reduceActivity(
      [{ kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" }],
      [
        started,
        {
          kind: "subagent_asked_user",
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          request_id: "r1",
          questions: [q("genre?")],
        },
        {
          kind: "subagent_user_responded",
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          request_id: "SOMEONE-ELSE",
          answers: [{ selected: ["b"] }],
        },
      ],
    ).get(IN_FLIGHT)!;

    const [ask] = t.subagents[0].asks;
    expect(ask.answered).toBe(false);
    expect(ask.answers).toBeNull();
  });

  it("does not fabricate an ask from a cold-loaded transcript", () => {
    // `_cap_args` truncates tool args to 200 chars and an ask_user payload
    // never fits, so a transcript-derived ask could only ever have zero
    // questions — which rendered as an empty bordered box. It also must not
    // fall back to a parameters row: that row is the truncated JSON.
    const t = reduceActivity(
      [
        { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
        {
          kind: "subagent_started",
          ts: ts(10),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          task: "recommend films",
          stage: 0,
        },
        {
          kind: "subagent_finished",
          ts: ts(20),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          stage: 0,
          duration_ms: 10,
          transcript_truncated: false,
          transcript: [
            {
              role: "ai",
              tool_calls: [
                { id: "tc-9", name: "ask_user", args: '{"questions": [{"quest…' },
              ],
            },
          ],
        },
        { kind: "final_emitted", ts: ts(30), message_id: "m1", mode: "delegate", source_agents: ["movie-agent"] },
      ],
      [],
    ).get("m1")!;

    expect(t.subagents[0].asks).toHaveLength(0);
    expect(t.subagents[0].tools).toHaveLength(0);
  });
});

describe("asks survive the turn closing", () => {
  it("keeps the live answers after final_emitted, not a bare 'answered'", () => {
    // The overlay that carries the answers is the ONLY source of them — the
    // durable transcript has the ask but not the reply. Scoped to the active
    // turn, the real answer showed during the run and silently downgraded the
    // instant the turn closed.
    const log: ActivityLogEntry[] = [
      { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
      {
        kind: "subagent_started",
        ts: ts(10),
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        task: "recommend films",
        stage: 0,
      },
      {
        kind: "subagent_finished",
        ts: ts(20),
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        stage: 0,
        duration_ms: 10,
        transcript_truncated: false,
        transcript: [
          {
            role: "ai",
            tool_calls: [
              { id: "tc-9", name: "ask_user", args: { questions: [q("genre?")] } },
            ],
          },
        ],
      },
      { kind: "final_emitted", ts: ts(30), message_id: "m1", mode: "delegate", source_agents: ["movie-agent"] },
    ];
    const events: CustomEvent[] = [
      {
        kind: "subagent_asked_user",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        questions: [q("genre?")],
      },
      {
        kind: "subagent_user_responded",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        answers: [{ selected: ["a"] }],
      },
    ];

    const row = reduceActivity(log, events).get("m1")!.subagents[0];
    // Exactly one ask — the transcript fallback must not add a duplicate.
    expect(row.asks).toHaveLength(1);
    expect(row.asks[0].answers).toEqual([{ selected: ["a"] }]);
    expect(row.asks[0].answered).toBe(true);
  });
});

describe("durable asks", () => {
  it("renders the Q&A of a past turn with no live events at all", () => {
    // The whole point: reload tomorrow, the events are gone, the panel still
    // shows what was asked and what was picked.
    const t = reduceActivity(
      [
        { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
        {
          kind: "subagent_started",
          ts: ts(10),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          task: "recommend films",
          stage: 0,
        },
        {
          kind: "subagent_asked_user",
          ts: ts(15),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          request_id: "r1",
          questions: [q("genre?")],
          answers: [{ selected: ["a"] }],
        },
        {
          kind: "subagent_finished",
          ts: ts(20),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          stage: 0,
          duration_ms: 10,
          transcript_truncated: false,
          transcript: [],
        },
        { kind: "final_emitted", ts: ts(30), message_id: "m1", mode: "delegate", source_agents: ["movie-agent"] },
      ],
      [],
    ).get("m1")!;

    expect(t.subagents[0].asks).toEqual([
      {
        requestId: "r1",
        questions: [q("genre?")],
        answers: [{ selected: ["a"] }],
        answered: true,
      },
    ]);
  });

  it("does not double up when the live overlay covers the same batch", () => {
    const log: ActivityLogEntry[] = [
      { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
      {
        kind: "subagent_started",
        ts: ts(10),
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        task: "recommend films",
        stage: 0,
      },
      {
        kind: "subagent_asked_user",
        ts: ts(15),
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        questions: [q("genre?")],
        answers: [{ selected: ["a"] }],
      },
    ];
    const events: CustomEvent[] = [
      {
        kind: "subagent_asked_user",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        questions: [q("genre?")],
      },
      {
        kind: "subagent_user_responded",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        request_id: "r1",
        answers: [{ selected: ["a"] }],
      },
    ];

    const row = reduceActivity(log, events).get(IN_FLIGHT)!.subagents[0];
    expect(row.asks).toHaveLength(1);
  });
});

describe("reasoning", () => {
  const base: ActivityLogEntry[] = [
    { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
    {
      kind: "subagent_started",
      ts: ts(10),
      call_id: "c1",
      agent_name: "movie-agent",
      agent_id: "a1",
      task: "recommend films",
      stage: 0,
    },
  ];

  it("is empty for an agent that never opted in", () => {
    // Off by default, so this is every agent until someone turns it on.
    const t = reduceActivity(base, []).get(IN_FLIGHT)!;
    expect(t.subagents[0].reasoning).toEqual([]);
  });

  it("renders on a past turn, from the durable log alone", () => {
    const t = reduceActivity(
      [
        ...base,
        {
          kind: "subagent_reasoning",
          ts: ts(15),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          blocks: ["Comedy, under 2h.", "Palm Springs fits both."],
        },
        { kind: "final_emitted", ts: ts(30), message_id: "m1", mode: "delegate", source_agents: ["movie-agent"] },
      ],
      [],
    ).get("m1")!;
    expect(t.subagents[0].reasoning).toEqual([
      "Comedy, under 2h.",
      "Palm Springs fits both.",
    ]);
  });

  it("replaces rather than appends, so a re-reduce cannot double it", () => {
    // The entry is written once per dispatch and already holds every block.
    const log: ActivityLogEntry[] = [
      ...base,
      {
        kind: "subagent_reasoning",
        ts: ts(15),
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        blocks: ["One thought."],
      },
    ];
    expect(reduceActivity(log, []).get(IN_FLIGHT)!.subagents[0].reasoning).toHaveLength(1);
    expect(reduceActivity(log, []).get(IN_FLIGHT)!.subagents[0].reasoning).toHaveLength(1);
  });
});

describe("live reasoning", () => {
  const started: CustomEvent = {
    kind: "subagent_started",
    call_id: "c1",
    agent_name: "movie-agent",
    agent_id: "a1",
    task: "recommend films",
    stage: 0,
    ts: ts(10),
  };
  const log: ActivityLogEntry[] = [
    { kind: "router_decided", ts: ts(0), mode: "delegate", rationale: "r" },
  ];

  it("fills in mid-run, before the dispatch has finished", () => {
    const t = reduceActivity(log, [
      started,
      {
        kind: "subagent_reasoning",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        blocks: ["First thought."],
      },
    ]).get(IN_FLIGHT)!;
    expect(t.subagents[0].reasoning).toEqual(["First thought."]);
  });

  it("replaces on each event, because the event is cumulative", () => {
    // A delta would double up on replay; the cumulative shape makes the live
    // event and the durable entry interchangeable.
    const t = reduceActivity(log, [
      started,
      {
        kind: "subagent_reasoning",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        blocks: ["First thought."],
      },
      {
        kind: "subagent_reasoning",
        call_id: "c1",
        agent_name: "movie-agent",
        agent_id: "a1",
        blocks: ["First thought.", "Second thought."],
      },
    ]).get(IN_FLIGHT)!;
    expect(t.subagents[0].reasoning).toEqual([
      "First thought.",
      "Second thought.",
    ]);
  });

  it("agrees with the durable entry rather than doubling it", () => {
    const t = reduceActivity(
      [
        ...log,
        {
          kind: "subagent_started",
          ts: ts(10),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          task: "recommend films",
          stage: 0,
        },
        {
          kind: "subagent_reasoning",
          ts: ts(15),
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          blocks: ["First thought.", "Second thought."],
        },
      ],
      [
        {
          kind: "subagent_reasoning",
          call_id: "c1",
          agent_name: "movie-agent",
          agent_id: "a1",
          blocks: ["First thought.", "Second thought."],
        },
      ],
    ).get(IN_FLIGHT)!;
    expect(t.subagents[0].reasoning).toHaveLength(2);
  });
});
