// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, fireEvent } from "@testing-library/react";
import { EmptyHero } from "../ChatChrome";

const agents = [
  { id: "a1", name: "movies-agent", description: "Recommends films." },
  { id: "a2", name: "fitness-agent" },
];

describe("EmptyHero", () => {
  it("lists the owner's actual agents, not invented ones", () => {
    const { container } = render(
      <EmptyHero agent={null} agents={agents} agentsLoaded onPick={() => {}} />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("movies-agent");
    expect(text).toContain("Recommends films.");
    // An agent with no description still gets a card, with honest copy.
    expect(text).toContain("fitness-agent");
    expect(text).toContain("No description yet.");
    expect(text).toContain("Manix routes to 2 subagents");
  });

  it("says nothing about having no agents until /agents has answered", () => {
    // Otherwise every new chat flashed "No agents yet" during the fetch.
    const { container, rerender } = render(
      <EmptyHero agent={null} agents={[]} agentsLoaded={false} onPick={() => {}} />,
    );
    expect(container.textContent).not.toContain("No agents yet");

    rerender(
      <EmptyHero agent={null} agents={[]} agentsLoaded onPick={() => {}} />,
    );
    expect(container.textContent).toContain("No agents yet");
  });

  it("binds the thread to the agent you click", () => {
    const onPick = vi.fn();
    const { container } = render(
      <EmptyHero agent={null} agents={agents} agentsLoaded onPick={onPick} />,
    );
    fireEvent.click(container.querySelectorAll("button.rf-suggest")[0]);
    expect(onPick).toHaveBeenCalledWith({ id: "a1", name: "movies-agent" });
  });

  it("shows only the bound agent, and does not offer to re-pick", () => {
    const { container } = render(
      <EmptyHero
        agent={{ id: "a2", name: "fitness-agent" }}
        agents={agents}
        agentsLoaded
      />,
    );
    expect(container.textContent).toContain("What should fitness-agent work on?");
    expect(container.textContent).not.toContain("movies-agent");
    expect(container.querySelectorAll("button.rf-suggest")).toHaveLength(0);
  });
});
