import { describe, expect, it } from "vitest";

import { isAskUser, isAskUserLegacy, isToolApproval } from "../interrupts";

/**
 * These guards decide which card renders for a paused run. Getting one wrong
 * does not throw — it renders nothing, and the run stays paused with no way
 * for the user to answer it.
 */
describe("interrupt payload guards", () => {
  it("distinguishes the batched shape from the pre-batch one", () => {
    const batched = { type: "ask_user", questions: [{ question: "Genre?" }] };
    const legacy = { type: "ask_user", question: "Genre?", options: [] };

    expect(isAskUser(batched)).toBe(true);
    expect(isAskUser(legacy)).toBe(false);
    // ADR-0007 payloads resume with a different contract, so they must be
    // recognised separately and shown as a notice rather than a live card.
    expect(isAskUserLegacy(legacy)).toBe(true);
    expect(isAskUserLegacy(batched)).toBe(false);
  });

  it("recognises a tool approval", () => {
    expect(isToolApproval({ type: "tool_approval", tool: "http_get" })).toBe(true);
    expect(isToolApproval({ type: "ask_user" })).toBe(false);
  });

  it("rejects non-objects rather than throwing on them", () => {
    for (const v of [null, undefined, "ask_user", 42, []]) {
      expect(isAskUser(v)).toBe(false);
      expect(isAskUserLegacy(v)).toBe(false);
      expect(isToolApproval(v)).toBe(false);
    }
  });
});
