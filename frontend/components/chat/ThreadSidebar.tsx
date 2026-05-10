"use client";

import Link from "next/link";
import { useRouter, usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { listThreads, deleteThread, type ThreadSummary } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

interface Props {
  activeThreadId?: string;
}

export function ThreadSidebar({ activeThreadId }: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const [threads, setThreads] = useState<ThreadSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    listThreads()
      .then((t) => alive && setThreads(t))
      .catch((e) => alive && setError(String(e)));
    return () => { alive = false; };
  }, [activeThreadId, refreshTick]);

  useEffect(() => {
    const onCreated = () => setRefreshTick((n) => n + 1);
    window.addEventListener("harness:thread-created", onCreated);
    window.addEventListener("harness:thread-deleted", onCreated);
    return () => {
      window.removeEventListener("harness:thread-created", onCreated);
      window.removeEventListener("harness:thread-deleted", onCreated);
    };
  }, []);

  // Dismiss the inline confirm if the user clicks elsewhere.
  useEffect(() => {
    if (!confirmingId) return;
    const onDocClick = () => setConfirmingId(null);
    // Defer to skip the click that opened it.
    const t = setTimeout(() => document.addEventListener("click", onDocClick), 0);
    return () => {
      clearTimeout(t);
      document.removeEventListener("click", onDocClick);
    };
  }, [confirmingId]);

  async function doDelete(threadId: string) {
    setDeletingId(threadId);
    try {
      const res = await deleteThread(threadId);
      const total = 1 + (res.cascaded?.length ?? 0);
      toast(total > 1 ? `Deleted thread + ${total - 1} branch${total - 1 === 1 ? "" : "es"}` : "Thread deleted");
      // If the active thread (or one of its descendants) was deleted, route home.
      const deletedSet = new Set([threadId, ...(res.cascaded ?? [])]);
      if (pathname && [...deletedSet].some((id) => pathname.includes(id))) {
        router.push("/chat");
      }
      window.dispatchEvent(new CustomEvent("harness:thread-deleted", { detail: threadId }));
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setDeletingId(null);
      setConfirmingId(null);
    }
  }

  return (
    <aside className="flex w-64 shrink-0 flex-col border-r border-border bg-bg">
      <div className="flex items-center justify-between border-b border-border p-3">
        <span className="text-sm font-medium">Threads</span>
        <Link
          href="/chat"
          className="rounded-md border border-border px-2 py-1 text-xs hover:bg-border/50"
        >
          + New
        </Link>
      </div>
      <nav className="flex-1 overflow-y-auto p-2">
        {threads === null && !error ? <ThreadSkeleton /> : null}
        {error ? <p className="px-2 py-3 text-xs text-muted">{error}</p> : null}
        {threads?.length === 0 ? (
          <p className="px-2 py-3 text-xs text-muted">No threads yet.</p>
        ) : null}
        <ul className="space-y-1">
          {threads?.map((t) => {
            const active = t.thread_id === activeThreadId;
            const meta = (t.metadata as { title?: string; parent_thread_id?: string } | null) ?? {};
            const label = meta.title ?? t.thread_id.slice(0, 8);
            const isBranch = !!meta.parent_thread_id;
            const isConfirming = confirmingId === t.thread_id;
            const isDeleting = deletingId === t.thread_id;
            return (
              <li key={t.thread_id} className="group relative">
                <Link
                  href={`/chat/${t.thread_id}`}
                  className={`block truncate rounded-md py-1.5 pl-2 pr-9 text-sm ${
                    active ? "bg-border/60 text-fg" : "text-muted hover:bg-border/30"
                  } ${isBranch ? "border-l-2 border-accent/40 pl-2.5" : ""}`}
                  title={t.thread_id}
                >
                  {label}
                </Link>
                {isConfirming ? (
                  <div
                    className="absolute right-1 top-1/2 -translate-y-1/2 flex items-center gap-1 rounded-md border border-red-500/40 bg-bg px-1.5 py-0.5 text-[11px] shadow-sm"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <button
                      onClick={() => doDelete(t.thread_id)}
                      disabled={isDeleting}
                      className="font-medium text-red-500 hover:text-red-400 disabled:opacity-50"
                    >
                      {isDeleting ? "…" : "Delete?"}
                    </button>
                    <span className="text-muted">·</span>
                    <button
                      onClick={() => setConfirmingId(null)}
                      className="text-muted hover:text-fg"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    aria-label={`Delete ${label}`}
                    title="Delete thread"
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setConfirmingId(t.thread_id);
                    }}
                    className="absolute right-1 top-1/2 -translate-y-1/2 rounded p-1 text-muted opacity-0 transition-opacity hover:bg-border/40 hover:text-fg focus:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100"
                  >
                    <TrashIcon />
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      </nav>
      <div className="border-t border-border p-3 text-xs text-muted">
        <Link href="/agents" className="block hover:text-fg">Agents</Link>
        <Link href="/skills" className="mt-1 block hover:text-fg">Skills</Link>
        <Link href="/settings" className="mt-1 block hover:text-fg">Settings</Link>
      </div>
    </aside>
  );
}

function ThreadSkeleton() {
  return (
    <ul className="space-y-1">
      {[0, 1, 2, 3, 4].map((i) => (
        <li key={i} className="skeleton h-6" />
      ))}
    </ul>
  );
}

function TrashIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 6h18" />
      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
      <path d="M10 11v6" />
      <path d="M14 11v6" />
    </svg>
  );
}
