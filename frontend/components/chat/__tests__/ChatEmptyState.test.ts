import { describe, expect, it } from "vitest";
import { decideGate } from "../chatEmptyState.logic";

const cloud = { id: "anthropic", configured: true };
const cloudUnset = { id: "anthropic", configured: false };
const ollama = { id: "ollama", configured: true };

describe("decideGate", () => {
  it("shows the aspirational hero once any agent exists", () => {
    expect(decideGate(1, [])).toBe("ready");
    // Agents present trumps the provider check entirely.
    expect(decideGate(3, [cloudUnset])).toBe("ready");
  });

  it("prompts for a key when no cloud provider is configured", () => {
    expect(decideGate(0, [cloudUnset])).toBe("no-provider");
    expect(decideGate(0, [])).toBe("no-provider");
  });

  it("does not count Ollama as a usable provider", () => {
    // Ollama-only + zero agents → still 'add a key', mirroring autoseed.
    expect(decideGate(0, [ollama])).toBe("no-provider");
  });

  it("prompts to create an agent when a cloud key is set but no agents exist", () => {
    expect(decideGate(0, [cloud])).toBe("no-agents");
    expect(decideGate(0, [cloud, ollama])).toBe("no-agents");
  });
});
