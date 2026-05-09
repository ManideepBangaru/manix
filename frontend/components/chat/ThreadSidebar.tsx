"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { listThreads, type ThreadSummary } from "@/lib/control-plane";

interface Props {
  activeThreadId?: string;
}

export function ThreadSidebar({ activeThreadId }: Props) {
  const [threads, setThreads] = useState<ThreadSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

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
    return () => window.removeEventListener("harness:thread-created", onCreated);
  }, []);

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
            const label = (t.metadata as { title?: string } | null)?.title
              ?? t.thread_id.slice(0, 8);
            return (
              <li key={t.thread_id}>
                <Link
                  href={`/chat/${t.thread_id}`}
                  className={`block truncate rounded-md px-2 py-1.5 text-sm ${
                    active ? "bg-border/60 text-fg" : "text-muted hover:bg-border/30"
                  }`}
                  title={t.thread_id}
                >
                  {label}
                </Link>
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
