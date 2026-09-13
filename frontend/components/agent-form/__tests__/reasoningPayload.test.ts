import { describe, expect, it } from "vitest";
import { reasoningPayload } from "../reasoning";

describe("reasoningPayload", () => {
  it("sends the budget as a number, not the form's string", () => {
    expect(reasoningPayload(true, true, "2048")).toEqual({
      reasoning_enabled: true,
      reasoning_budget: 2048,
    });
  });

  it("treats a blank budget as the provider default", () => {
    expect(reasoningPayload(true, true, "")).toEqual({
      reasoning_enabled: true,
      reasoning_budget: null,
    });
  });

  it("forces the flag off on a provider with no mapping", () => {
    // Switching an agent from Anthropic to Ollama must not leave a toggle
    // saved as on that the dispatch silently ignores.
    expect(reasoningPayload(false, true, "2048")).toEqual({
      reasoning_enabled: false,
      reasoning_budget: null,
    });
  });

  it("drops a stale budget when reasoning is switched off", () => {
    expect(reasoningPayload(true, false, "4096")).toEqual({
      reasoning_enabled: false,
      reasoning_budget: null,
    });
  });
});
