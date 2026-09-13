import { describe, expect, it } from "vitest";
import { answerText, isEchoOfRequest } from "../ActivityPanel";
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

describe("isEchoOfRequest", () => {
  const request = "can you help me with all time best hits from hollywood";

  it("drops a brief that is the request handed straight back", () => {
    // The router often passes a simple single-agent request through unchanged.
    // Rendering that under "Thought for 8.4s" quotes the user at themselves.
    expect(isEchoOfRequest(request, request)).toBe(true);
    expect(isEchoOfRequest("Can you help me with all-time best hits from Hollywood?", request)).toBe(true);
  });

  it("keeps a brief that says more than the request", () => {
    expect(
      isEchoOfRequest(
        `${request}. Ask clarifying questions first. MISSING: era, genre`,
        request,
      ),
    ).toBe(false);
    expect(isEchoOfRequest("Recommend five recent comedies", request)).toBe(false);
  });

  it("keeps the brief when there is no request to compare against", () => {
    expect(isEchoOfRequest(request, undefined)).toBe(false);
    expect(isEchoOfRequest("", request)).toBe(false);
  });
});
