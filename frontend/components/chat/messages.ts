/**
 * Pure transforms between the LangGraph SDK's message shape and what the
 * transcript renders. Extracted from Chat so they can be tested without a DOM —
 * they are the most defect-prone code in the chat surface and were previously
 * unreachable from any test.
 */

import type { DisplayMessage } from "./MessageBubble";

export interface RawMessage {
  id?: string;
  type?: string;
  content?: string | unknown[];
}

export function normaliseMessages(raw: unknown[] | undefined): DisplayMessage[] {
  if (!raw) return [];
  const out: DisplayMessage[] = [];
  for (const m of raw as RawMessage[]) {
    const role = roleFor(m.type);
    if (role === "tool") continue;
    const content = stringifyContent(m.content);
    if (role === "assistant") {
      if (!content.trim()) continue;
      if (looksLikeRouterPlan(content)) continue;
    }
    out.push({ id: m.id, role, content });
  }
  return out;
}

/**
 * True only for the supervisor router's structured-output object.
 *
 * This used to be `content.trimStart().startsWith("{")`, which deleted *any*
 * assistant answer beginning with a brace — ask for a config snippet or a JSON
 * example and the reply vanished from the transcript with no error, while
 * still sitting in thread state.
 *
 * The narrow check is safe because the shape is known: `PlanLLM` is
 * `{mode, stages, rationale}` and `mode` is always "chitchat" or "delegate".
 * Router output is not in persisted state either way — `router_node` returns no
 * `messages` key at all — so this only ever has to catch a live chunk, and the
 * router model already runs with `disable_streaming=True`.
 */
export function looksLikeRouterPlan(content: string): boolean {
  const trimmed = content.trimStart();
  if (!trimmed.startsWith("{")) return false;
  try {
    const parsed = JSON.parse(trimmed) as { mode?: unknown; stages?: unknown };
    return (
      (parsed.mode === "chitchat" || parsed.mode === "delegate") &&
      Array.isArray(parsed.stages)
    );
  } catch {
    // A partial chunk mid-stream won't parse yet. Only treat it as router
    // output if it already carries the plan's discriminator — otherwise a
    // legitimate JSON answer would blink out of the transcript while it
    // streams and reappear when it completes.
    return /"mode"\s*:\s*"(chitchat|delegate)"/.test(trimmed);
  }
}

/** `stream.error` is typed `unknown`; render the message, not "[object Object]". */
export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  return "Something went wrong. Try again.";
}

export function roleFor(type: string | undefined): DisplayMessage["role"] {
  switch (type) {
    case "human": return "user";
    case "ai": return "assistant";
    case "tool": return "tool";
    case "system": return "system";
    default: return "assistant";
  }
}

export function stringifyContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object" && "text" in part) {
          return (part as { text?: string }).text ?? "";
        }
        return "";
      })
      .join("");
  }
  return "";
}
