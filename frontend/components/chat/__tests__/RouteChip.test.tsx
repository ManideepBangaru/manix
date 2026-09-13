// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, fireEvent } from "@testing-library/react";
import { RouteChip } from "../RouteChip";

const options = [
  { id: "a1", name: "movies-agent", description: "Recommends films." },
  { id: "a2", name: "general-assistant" },
];

describe("RouteChip", () => {
  it("stays mounted when closed, so the transition can run both ways", () => {
    // Conditional rendering would give an entry animation and an instant close.
    // The CSS keys entirely on `data-open`, so that attribute is the contract.
    const { container } = render(
      <RouteChip value={null} options={options} onChange={() => {}} />,
    );
    const menu = container.querySelector(".rf-route-menu")!;
    expect(menu).toBeTruthy();
    expect(menu.hasAttribute("data-open")).toBe(false);

    fireEvent.click(container.querySelector(".rf-route-chip")!);
    expect(menu.hasAttribute("data-open")).toBe(true);
  });

  it("picks an agent and closes", () => {
    const onChange = vi.fn();
    const { container } = render(
      <RouteChip value={null} options={options} onChange={onChange} />,
    );
    fireEvent.click(container.querySelector(".rf-route-chip")!);
    // Index 0 is Auto-route; 1 is the first agent.
    fireEvent.click(container.querySelectorAll(".rf-route-item")[1]);
    expect(onChange).toHaveBeenCalledWith({ id: "a1", name: "movies-agent" });
    expect(container.querySelector(".rf-route-menu")!.hasAttribute("data-open")).toBe(false);
  });

  it("goes back to auto-route", () => {
    const onChange = vi.fn();
    const { container } = render(
      <RouteChip value={{ id: "a1", name: "movies-agent" }} options={options} onChange={onChange} />,
    );
    fireEvent.click(container.querySelector(".rf-route-chip")!);
    fireEvent.click(container.querySelectorAll(".rf-route-item")[0]);
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("cannot be opened once the thread is locked to its agent", () => {
    const { container } = render(
      <RouteChip value={null} options={options} onChange={() => {}} locked />,
    );
    const chip = container.querySelector(".rf-route-chip") as HTMLButtonElement;
    expect(chip.disabled).toBe(true);
    fireEvent.click(chip);
    expect(container.querySelector(".rf-route-menu")!.hasAttribute("data-open")).toBe(false);
  });

  it("closes on Escape", () => {
    const { container } = render(
      <RouteChip value={null} options={options} onChange={() => {}} />,
    );
    fireEvent.click(container.querySelector(".rf-route-chip")!);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(container.querySelector(".rf-route-menu")!.hasAttribute("data-open")).toBe(false);
  });
});
