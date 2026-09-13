/**
 * Interrupt payload shapes and their guards.
 *
 * The guards are the boundary between "whatever the runtime handed us" and the
 * cards that render it: the payload arrives as `unknown` through the SDK, and
 * a shape we do not recognise must still count as pending — see the note on
 * `interruptPending` in `Chat.tsx`.
 */

import type { AskUserPayload, AskUserPayloadV1 } from "@/lib/control-plane";
import type { ToolApprovalPayload } from "./HitlApprovalCard";

export interface MessageMetadata {
  branch?: string;
  branchOptions?: string[];
  firstSeenState?: {
    parent_checkpoint?: {
      thread_id?: string;
      checkpoint_id: string;
      checkpoint_ns: string;
      checkpoint_map: Record<string, unknown>;
    } | null;
  };
}

export function isToolApproval(v: unknown): v is ToolApprovalPayload {
  return (
    typeof v === "object" &&
    v !== null &&
    (v as { type?: unknown }).type === "tool_approval"
  );
}

/** Batched shape (ADR-0008): top-level `questions[]`. */
export function isAskUser(v: unknown): v is AskUserPayload {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; questions?: unknown };
  return obj.type === "ask_user" && Array.isArray(obj.questions);
}

/** Pre-batch shape (ADR-0007): top-level `question` string. Only reachable
 * when the backend predates the batched contract — its resume payload
 * differs, so we surface a restart notice instead of an interactive card. */
export function isAskUserLegacy(v: unknown): v is AskUserPayloadV1 {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; question?: unknown; options?: unknown };
  return (
    obj.type === "ask_user" &&
    typeof obj.question === "string" &&
    Array.isArray(obj.options)
  );
}
