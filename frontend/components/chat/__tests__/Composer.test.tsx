// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { render, fireEvent } from "@testing-library/react";
import { Composer } from "../Composer";

describe("Composer focus", () => {
  it("does not steal focus on mount, but restores it when a run ends", () => {
    const { container, rerender } = render(<Composer onSend={() => {}} />);
    const ta = container.querySelector("textarea")!;
    expect(document.activeElement).not.toBe(ta);

    // Run starts: the browser blurs the now-disabled textarea.
    rerender(<Composer onSend={() => {}} disabled />);
    expect(document.activeElement).not.toBe(ta);

    // Run ends: the caret comes back without a click.
    rerender(<Composer onSend={() => {}} />);
    expect(document.activeElement).toBe(ta);
  });
});

describe("Composer prefill", () => {
  it("applies the same example twice when clicked twice", () => {
    // Keyed on `seq`, not the text — otherwise clicking the same card again
    // after clearing the box did nothing.
    const { container, rerender } = render(
      <Composer onSend={() => {}} prefill={{ text: "Find me a comedy", seq: 1 }} />,
    );
    const ta = container.querySelector("textarea")!;
    expect(ta.value).toBe("Find me a comedy");
    expect(document.activeElement).toBe(ta);

    fireEvent.change(ta, { target: { value: "" } });
    rerender(<Composer onSend={() => {}} prefill={{ text: "Find me a comedy", seq: 2 }} />);
    expect(ta.value).toBe("Find me a comedy");
  });
});
