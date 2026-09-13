import { describe, expect, it } from "vitest";

import { tokenize, grammarFor, type Token } from "../highlight";

const join = (ts: Token[]) => ts.map((t) => t.text).join("");
const kinds = (ts: Token[], kind: string) =>
  ts.filter((t) => t.kind === kind).map((t) => t.text);

describe("tokenize", () => {
  it("is lossless — concatenating the tokens reproduces the input", () => {
    const src = `const x = "hi"; // note\nif (x) { return 42; }`;
    expect(join(tokenize(src, "ts"))).toBe(src);
  });

  it("does not highlight keywords inside strings or comments", () => {
    const ts = tokenize(`// return true\nconst s = "class function";`, "ts");
    expect(kinds(ts, "keyword")).toEqual(["const"]);
    expect(kinds(ts, "comment")).toEqual(["// return true"]);
    expect(kinds(ts, "string")).toEqual(['"class function"']);
  });

  it("stops an unterminated string at the newline", () => {
    // Streamed answers arrive half-typed; eating the rest of the block would
    // make the whole thing look like one string until the run finished.
    const ts = tokenize(`const a = "oops\nconst b = 1;`, "ts");
    expect(kinds(ts, "string")).toEqual(['"oops']);
    expect(kinds(ts, "keyword")).toEqual(["const", "const"]);
  });

  it("uses the right comment syntax per language", () => {
    expect(kinds(tokenize("# a note\nx = 1", "python"), "comment")).toEqual(["# a note"]);
    expect(kinds(tokenize("-- a note\nSELECT 1", "sql"), "comment")).toEqual(["-- a note"]);
    // `#` is not a comment in TypeScript — it's a private field.
    expect(kinds(tokenize("#count = 1", "ts"), "comment")).toEqual([]);
  });

  it("falls through to one plain token for an unknown language", () => {
    const ts = tokenize("some prose", "brainfuck");
    expect(ts).toEqual([{ text: "some prose", kind: "plain" }]);
    expect(grammarFor("brainfuck")).toBeNull();
    expect(grammarFor(undefined)).toBeNull();
  });

  it("resolves aliases", () => {
    expect(kinds(tokenize("def f(): pass", "python3"), "keyword")).toEqual(["def", "pass"]);
    expect(kinds(tokenize("export const a = 1", "tsx"), "keyword")).toEqual(["export", "const"]);
  });

  it("handles an empty block", () => {
    expect(tokenize("", "ts")).toEqual([]);
  });
});

describe("the shared compiled pattern", () => {
  it("does not carry lastIndex between calls", () => {
    // The regex is memoised per grammar and `g`-flagged, so a second block in
    // the same document would otherwise start scanning from wherever the first
    // one stopped — silently losing highlighting on everything before that.
    const src = `const a = "one";`;
    const first = tokenize(src, "ts");
    const second = tokenize(src, "ts");
    expect(second).toEqual(first);
    expect(kinds(second, "keyword")).toEqual(["const"]);
  });
});
