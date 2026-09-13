// @vitest-environment jsdom
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, fireEvent, waitFor } from "@testing-library/react";
import { EmptyHero } from "../ChatChrome";
import * as cp from "@/lib/control-plane";

const agents = [
  { id: "a1", name: "movies-agent", description: "Recommends films." },
  { id: "a2", name: "fitness-agent" },
];

const examples = [
  { agent_id: "a1", agent_name: "movies-agent", prompt: "Find me a short comedy for tonight" },
  { agent_id: "a2", agent_name: "fitness-agent", prompt: "Plan a 20 minute workout" },
];

beforeEach(() => {
  vi.spyOn(cp, "generateChatExamples").mockResolvedValue(examples);
});
afterEach(() => vi.restoreAllMocks());

describe("EmptyHero", () => {
  it("shows the drafted example queries, attributed to their agent", async () => {
    const { container } = render(
      <EmptyHero agent={null} agents={agents} agentsLoaded onPick={() => {}} />,
    );
    await waitFor(() =>
      expect(container.textContent).toContain("Find me a short comedy for tonight"),
    );
    expect(container.textContent).toContain("Plan a 20 minute workout");
    expect(container.textContent).toContain("movies-agent");
  });

  it("hands back the example text and the agent it belongs to", async () => {
    const onPick = vi.fn();
    const { container } = render(
      <EmptyHero agent={null} agents={agents} agentsLoaded onPick={onPick} />,
    );
    await waitFor(() => expect(container.querySelectorAll("button.rf-suggest")).toHaveLength(2));
    fireEvent.click(container.querySelectorAll("button.rf-suggest")[0]);
    expect(onPick).toHaveBeenCalledWith({
      text: "Find me a short comedy for tonight",
      agent: { id: "a1", name: "movies-agent" },
    });
  });

  it("shows only the bound agent's examples", async () => {
    const { container } = render(
      <EmptyHero
        agent={{ id: "a2", name: "fitness-agent" }}
        agents={agents}
        agentsLoaded
      />,
    );
    await waitFor(() => expect(container.textContent).toContain("Plan a 20 minute workout"));
    expect(container.textContent).not.toContain("short comedy");
  });

  it("renders no cards and no error when drafting fails", async () => {
    vi.spyOn(cp, "generateChatExamples").mockRejectedValue(new Error("no default model"));
    const { container } = render(
      <EmptyHero agent={null} agents={agents} agentsLoaded onPick={() => {}} />,
    );
    await waitFor(() =>
      expect(container.querySelectorAll(".rf-suggest-ghost")).toHaveLength(0),
    );
    expect(container.querySelectorAll("button.rf-suggest")).toHaveLength(0);
    expect(container.textContent).not.toMatch(/error|failed/i);
  });

  it("never drafts, and never claims you have none, before /agents answers", async () => {
    const { container } = render(
      <EmptyHero agent={null} agents={[]} agentsLoaded={false} onPick={() => {}} />,
    );
    expect(container.textContent).not.toContain("No agents yet");
    expect(cp.generateChatExamples).not.toHaveBeenCalled();
  });

  it("says so when there are genuinely no agents", () => {
    const { container } = render(
      <EmptyHero agent={null} agents={[]} agentsLoaded onPick={() => {}} />,
    );
    expect(container.textContent).toContain("No agents yet");
    expect(cp.generateChatExamples).not.toHaveBeenCalled();
  });
});
