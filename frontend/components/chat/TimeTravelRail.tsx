"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { threadHistory } from "@/lib/control-plane";
import { getClient } from "@/lib/langgraph-client";
import { env } from "@/lib/env";
import { ghostBtnCls } from "@/components/ui/Field";
import { toast } from "@/components/ui/Toast";

interface Props {
  threadId?: string;
}

interface Snapshot {
  checkpoint_id: string | null;
  messages: { type: string; content: string }[];
  created_at?: string;
  next: string[];
}

export function TimeTravelRail({ threadId }: Props) {
  const router = useRouter();
  const [snaps, setSnaps] = useState<Snapshot[] | null>(null);
  const [forkingId, setForkingId] = useState<string | null>(null);

  async function refresh() {
    if (!threadId) return;
    try {
      setSnaps(await threadHistory(threadId));
    } catch (e) {
      toast(String(e), "err");
    }
  }
  useEffect(() => {
    setSnaps(null);
    refresh().catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId]);

  useEffect(() => {
    const onRun = () => refresh().catch(() => undefined);
    window.addEventListener("harness:run-completed", onRun);
    return () => window.removeEventListener("harness:run-completed", onRun);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId]);

  async function fork(checkpointId: string) {
    if (!threadId) return;
    setForkingId(checkpointId);
    try {
      const client = getClient();
      const newThread = await client.threads.create({
        metadata: { owner_id: env.ownerId, forked_from: threadId },
      });
      await client.threads.updateState(newThread.thread_id, {
        values: undefined,
        checkpoint: { thread_id: threadId, checkpoint_id: checkpointId },
      });
      toast("Forked");
      router.push(`/chat/${newThread.thread_id}`);
      window.dispatchEvent(new CustomEvent("harness:thread-created", { detail: newThread.thread_id }));
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setForkingId(null);
    }
  }

  if (!threadId) {
    return (
      <aside className="w-64 shrink-0 border-l border-border p-3 text-xs text-muted">
        Time-travel will appear here after you start a thread.
      </aside>
    );
  }

  return (
    <aside className="flex w-64 shrink-0 flex-col border-l border-border">
      <div className="flex items-center justify-between border-b border-border p-3 text-sm font-medium">
        Timeline
        <button onClick={refresh} className={ghostBtnCls + " py-0.5 text-xs"}>Refresh</button>
      </div>
      <div className="flex-1 overflow-y-auto p-2">
        {snaps === null ? (
          <ul className="space-y-1.5">
            {[0, 1, 2, 3].map((i) => <li key={i} className="skeleton h-10" />)}
          </ul>
        ) : snaps.length === 0 ? (
          <p className="px-2 py-3 text-xs text-muted">No checkpoints yet.</p>
        ) : (
          <ol className="space-y-1.5">
            {snaps.map((s, i) => {
              const lastUser = [...s.messages].reverse().find((m) => m.type === "human");
              const preview = (lastUser?.content ?? s.messages[s.messages.length - 1]?.content ?? "")
                .slice(0, 60);
              return (
                <li
                  key={s.checkpoint_id ?? i}
                  className="rounded-md border border-border bg-bg p-2 text-xs"
                >
                  <p className="line-clamp-2 text-muted">{preview || "(empty)"}</p>
                  <div className="mt-1 flex items-center justify-between">
                    <span className="text-muted">{s.messages.length} msgs</span>
                    <button
                      onClick={() => s.checkpoint_id && fork(s.checkpoint_id)}
                      disabled={!s.checkpoint_id || forkingId === s.checkpoint_id}
                      className={ghostBtnCls + " py-0.5 text-xs"}
                    >
                      {forkingId === s.checkpoint_id ? "Forking…" : "Fork here"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </aside>
  );
}
