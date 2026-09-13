import { useEffect, useState } from "react";

import { isAskUser, isAskUserLegacy, isToolApproval } from "./interrupts";
import type { AskUserPayload, AskUserPayloadV1 } from "@/lib/control-plane";
import type { ToolApprovalPayload } from "./HitlApprovalCard";

/** What the chat needs to know about the interrupt currently on screen. */
export interface InterruptQueue {
  head: { id?: string; value?: unknown } | undefined;
  depth: number;
  pending: boolean;
  approval: ToolApprovalPayload | null;
  askUser: AskUserPayload | null;
  askUserLegacy: AskUserPayloadV1 | null;
  /** True between submitting an answer and the run reporting back. */
  resuming: boolean;
  setResuming: (v: boolean) => void;
}

/**
 * Select the head of the interrupt queue and classify its payload.
 *
 * `stream.interrupts` is the ADR-0013 plural field and the access is behind a
 * cast, so a hook version that doesn't populate it would silently yield an
 * empty queue and render NO card at all — including the single-agent case that
 * works today. `interrupt` is documented as an alias for `interrupts[0]`, so
 * the fallback degrades to exactly the pre-ADR-0013 behaviour rather than
 * losing HITL entirely.
 */
export function useInterruptQueue(
  stream: unknown,
  isLoading: boolean,
): InterruptQueue {
  const [resuming, setResuming] = useState(false);

  const s = stream as {
    interrupts?: { id?: string; value?: unknown }[];
    interrupt?: { id?: string; value?: unknown };
  };
  const queue = s.interrupts?.length
    ? s.interrupts
    : s.interrupt
      ? [s.interrupt]
      : [];
  const head = queue[0];
  const value = head?.value;
  const askUser = isAskUser(value) ? value : null;

  // Clear the resume flag once the run reports back — either it finished, or
  // the queue advanced to a different question.
  const headId = head?.id;
  useEffect(() => {
    if (!isLoading) setResuming(false);
  }, [isLoading]);
  useEffect(() => {
    setResuming(false);
  }, [headId]);

  return {
    head,
    depth: queue.length,
    // Gate on the QUEUE, not on whether we recognised the head's shape. A
    // payload we can't render still holds the run paused; treating it as "not
    // pending" would re-enable the composer and — now that answers drain a
    // queue — hide every question behind it forever.
    pending: queue.length > 0,
    approval: isToolApproval(value) ? value : null,
    askUser,
    askUserLegacy: !askUser && isAskUserLegacy(value) ? value : null,
    resuming,
    setResuming,
  };
}
