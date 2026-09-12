import { describe, expect, it } from "vitest";

import {
  errorText,
  looksLikeRouterPlan,
  normaliseMessages,
  roleFor,
  stringifyContent,
} from "../messages";

describe("looksLikeRouterPlan", () => {
  it("drops the router's structured output", () => {
    const plan = JSON.stringify({
      mode: "delegate",
      stages: [[{ agent_name: "movie-agent", task: "recommend" }]],
      rationale: "one specialist",
    });
    expect(looksLikeRouterPlan(plan)).toBe(true);
  });

  it("drops a chitchat plan too", () => {
    expect(
      looksLikeRouterPlan('{"mode":"chitchat","stages":[],"rationale":"greeting"}'),
    ).toBe(true);
  });

  it("keeps a legitimate answer that happens to be JSON", () => {
    // The old check was `startsWith("{")`, so this whole reply was silently
    // deleted from the transcript while still sitting in thread state. Ask any
    // agent for a config snippet and the answer simply vanished.
    const answer = '{"name": "manix", "version": "1.11", "port": 2024}';
    expect(looksLikeRouterPlan(answer)).toBe(false);
  });

  it("keeps prose, fenced code, and lists", () => {
    expect(looksLikeRouterPlan("Here are three films you might like.")).toBe(false);
    expect(looksLikeRouterPlan('```json\n{"mode":"delegate"}\n```')).toBe(false);
    expect(looksLikeRouterPlan("- one\n- two")).toBe(false);
  });

  it("keeps a partially-streamed JSON answer", () => {
    // Mid-stream the content does not parse yet. Treating every unparseable
    // brace as router output would make a legitimate JSON reply blink out of
    // the transcript and reappear when it completed.
    expect(looksLikeRouterPlan('{"name": "man')).toBe(false);
  });

  it("still drops a partially-streamed router plan", () => {
    expect(looksLikeRouterPlan('{"mode": "delegate", "stag')).toBe(true);
  });
});

describe("normaliseMessages", () => {
  it("maps roles and drops tool messages", () => {
    const out = normaliseMessages([
      { id: "1", type: "human", content: "hi" },
      { id: "2", type: "tool", content: "tool result" },
      { id: "3", type: "ai", content: "hello" },
    ]);
    expect(out.map((m) => m.role)).toEqual(["user", "assistant"]);
  });

  it("drops empty assistant messages but keeps empty user turns out of the way", () => {
    const out = normaliseMessages([
      { id: "1", type: "ai", content: "   " },
      { id: "2", type: "ai", content: "real" },
    ]);
    expect(out).toHaveLength(1);
    expect(out[0].content).toBe("real");
  });

  it("does not delete a JSON answer", () => {
    const out = normaliseMessages([
      { id: "1", type: "ai", content: '{"port": 2024}' },
    ]);
    expect(out).toHaveLength(1);
  });

  it("handles undefined input", () => {
    expect(normaliseMessages(undefined)).toEqual([]);
  });
});

describe("stringifyContent", () => {
  it("flattens Anthropic-style content blocks", () => {
    expect(
      stringifyContent([
        { type: "text", text: "one " },
        { type: "text", text: "two" },
      ]),
    ).toBe("one two");
  });

  it("passes strings through and degrades safely", () => {
    expect(stringifyContent("plain")).toBe("plain");
    expect(stringifyContent(null)).toBe("");
    expect(stringifyContent(42)).toBe("");
  });
});

describe("roleFor", () => {
  it("maps the LangChain message kinds", () => {
    expect(roleFor("human")).toBe("user");
    expect(roleFor("ai")).toBe("assistant");
    expect(roleFor("tool")).toBe("tool");
    expect(roleFor("system")).toBe("system");
  });

  it("defaults an unknown kind to assistant", () => {
    expect(roleFor(undefined)).toBe("assistant");
    expect(roleFor("something-new")).toBe("assistant");
  });
});

describe("errorText", () => {
  it("renders the message, not [object Object]", () => {
    expect(errorText(new Error("boom"))).toBe("boom");
    expect(errorText("plain string")).toBe("plain string");
  });

  it("falls back for an opaque value", () => {
    expect(errorText({ weird: true })).toMatch(/went wrong/i);
  });
});
