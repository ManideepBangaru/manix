import { describe, expect, it } from "vitest";
import { answerText } from "../ActivityPanel";
import type { AskUserQuestion } from "@/lib/control-plane";

const q: AskUserQuestion = {
  question: "genre?",
  options: [
    { id: "a", label: "Comedy", value: "comedy" },
    { id: "b", label: "Drama", value: "drama" },
  ],
  allow_other: true,
  multi_select: true,
};

describe("answerText", () => {
  it("reads correctly in all four states the panel can be in", () => {
    expect(answerText(q, undefined, false)).toBe("waiting…");
    // Cold load: the transcript carries the ask but not the reply, so there is
    // no answer to show — and a blank would read as a bug.
    expect(answerText(q, undefined, true)).toBe("answered");
    expect(answerText(q, { selected: ["__skip__"] }, true)).toBe("skipped");
    expect(answerText(q, { selected: [] }, true)).toBe("skipped");
    expect(answerText(q, { selected: ["a", "b"] }, true)).toBe("Comedy, Drama");
  });

  it("prints the free-text answer, not the sentinel id", () => {
    expect(answerText(q, { selected: ["other"], other: " noir " }, true)).toBe("noir");
    expect(answerText(q, { selected: ["other"] }, true)).toBe("Other");
  });

  it("falls back to the raw id when an option is gone", () => {
    expect(answerText(q, { selected: ["vanished"] }, true)).toBe("vanished");
  });
});
