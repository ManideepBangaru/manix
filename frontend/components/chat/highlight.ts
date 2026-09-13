/**
 * A tiny syntax highlighter for fenced code blocks in chat answers.
 *
 * Why not a library: `highlight.js` is ~900KB unminified (~120KB gzipped for
 * the "common" bundle) and `shiki` ships a WASM regex engine plus JSON
 * grammars. Both are reasonable for a docs site and absurd for a code block
 * inside a chat bubble, where the job is "make strings and comments a
 * different colour so the eye can find the shape".
 *
 * Why this is safe regardless of how badly it tokenises: the output is a list
 * of `{text, kind}` pairs that the caller renders as React elements. There is
 * no HTML string anywhere and no `dangerouslySetInnerHTML`, so a mis-tokenised
 * span is a cosmetic bug and can never be an injection. That property is why a
 * hand-rolled tokeniser is acceptable here and would not be if we were
 * building markup.
 *
 * Unknown languages fall through to a single `plain` token, which renders
 * exactly as an unhighlighted block does today.
 */

export type TokenKind = "comment" | "string" | "number" | "keyword" | "plain";

export interface Token {
  text: string;
  kind: TokenKind;
}

const C_FAMILY =
  "as|async|await|break|case|catch|class|const|continue|default|delete|do|else|" +
  "enum|export|extends|finally|for|from|function|if|implements|import|in|" +
  "instanceof|interface|let|new|of|return|static|super|switch|this|throw|try|" +
  "type|typeof|var|void|while|yield|true|false|null|undefined";

const PYTHON =
  "and|as|assert|async|await|break|class|continue|def|del|elif|else|except|" +
  "finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|" +
  "return|try|while|with|yield|True|False|None|self";

const SQL =
  "select|from|where|insert|into|values|update|set|delete|create|table|index|" +
  "unique|primary|key|foreign|references|join|left|right|inner|outer|on|group|" +
  "order|by|limit|offset|having|union|all|as|and|or|not|null|distinct|with";

const SHELL =
  "if|then|else|elif|fi|for|while|do|done|case|esac|function|return|export|" +
  "local|echo|cd|source|set|unset";

/** Per-language: keyword alternation + which comment/string syntaxes apply. */
interface Grammar {
  keywords: string;
  lineComment?: string;
  blockComment?: boolean;
  hash?: boolean;
}

const GRAMMARS: Record<string, Grammar> = {
  ts: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  js: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  java: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  go: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  rust: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  c: { keywords: C_FAMILY, lineComment: "//", blockComment: true },
  css: { keywords: "", blockComment: true },
  json: { keywords: "true|false|null" },
  py: { keywords: PYTHON, hash: true },
  sql: { keywords: SQL, lineComment: "--", blockComment: true },
  sh: { keywords: SHELL, hash: true },
  yaml: { keywords: "true|false|null", hash: true },
  toml: { keywords: "true|false", hash: true },
};

const ALIASES: Record<string, string> = {
  typescript: "ts", tsx: "ts", javascript: "js", jsx: "js", mjs: "js",
  python: "py", python3: "py", bash: "sh", shell: "sh", zsh: "sh", console: "sh",
  golang: "go", rs: "rust", cpp: "c", "c++": "c", csharp: "java", kotlin: "java",
  postgres: "sql", postgresql: "sql", psql: "sql", yml: "yaml", scss: "css",
};

export function grammarFor(lang: string | undefined): Grammar | null {
  if (!lang) return null;
  const key = lang.toLowerCase();
  return GRAMMARS[ALIASES[key] ?? key] ?? null;
}

/** Compiled patterns, one per grammar. `tokenize` runs on every render of a
 *  streaming answer, and rebuilding a regex per frame per code block is the
 *  same shape of waste as the markdown typewriter that was deleted in v1.12. */
const PATTERNS = new WeakMap<Grammar, RegExp>();

function patternFor(g: Grammar): RegExp {
  let re = PATTERNS.get(g);
  if (!re) {
    re = buildPattern(g);
    PATTERNS.set(g, re);
  }
  // `g`-flagged regexes carry `lastIndex` between uses; a shared instance must
  // be rewound or the second block in a document starts mid-way through.
  re.lastIndex = 0;
  return re;
}

function buildPattern(g: Grammar): RegExp {
  const parts: string[] = [];
  // Comments and strings first: whichever matches at a position wins, and
  // these two must swallow anything that looks like a keyword inside them.
  if (g.blockComment) parts.push("/\\*[\\s\\S]*?(?:\\*/|$)");
  if (g.lineComment) {
    parts.push(`${g.lineComment.replace(/[/*-]/g, "\\$&")}[^\\n]*`);
  }
  if (g.hash) parts.push("#[^\\n]*");
  // Unterminated strings end at the newline rather than eating the rest of the
  // block — a half-typed line in a streamed answer is common.
  parts.push("\"(?:\\\\.|[^\"\\\\\\n])*\"?");
  parts.push("'(?:\\\\.|[^'\\\\\\n])*'?");
  parts.push("`(?:\\\\.|[^`\\\\])*`?");
  parts.push("\\b\\d[\\d_]*(?:\\.\\d+)?(?:[eE][+-]?\\d+)?\\b");
  if (g.keywords) parts.push(`\\b(?:${g.keywords})\\b`);
  return new RegExp(parts.join("|"), "g");
}

function kindOf(text: string, g: Grammar): TokenKind {
  const head = text[0];
  if (text.startsWith("/*")) return "comment";
  if (g.lineComment && text.startsWith(g.lineComment)) return "comment";
  if (g.hash && head === "#") return "comment";
  if (head === '"' || head === "'" || head === "`") return "string";
  if (head >= "0" && head <= "9") return "number";
  return "keyword";
}

/** Split `code` into runs. Concatenating every `text` reproduces the input. */
export function tokenize(code: string, lang: string | undefined): Token[] {
  const g = grammarFor(lang);
  if (!g) return code ? [{ text: code, kind: "plain" }] : [];

  const re = patternFor(g);
  const out: Token[] = [];
  let last = 0;
  for (let m = re.exec(code); m !== null; m = re.exec(code)) {
    if (m.index > last) out.push({ text: code.slice(last, m.index), kind: "plain" });
    out.push({ text: m[0], kind: kindOf(m[0], g) });
    last = m.index + m[0].length;
    // A zero-length match would loop forever; the patterns all require at
    // least one character, but the guard costs nothing.
    if (m[0].length === 0) re.lastIndex += 1;
  }
  if (last < code.length) out.push({ text: code.slice(last), kind: "plain" });
  return out;
}
