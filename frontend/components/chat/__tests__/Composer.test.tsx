// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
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
