"use client";

import Link from "next/link";
import { useRouter, usePathname } from "next/navigation";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { listThreads, deleteThread, type ThreadSummary } from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";
import { Icons } from "@/components/shell/icons";

interface Props {
  activeThreadId?: string;
}

type ThreadMeta = { title?: string; parent_thread_id?: string };
type EnrichedThread = ThreadSummary & {
  label: string;
  isBranch: boolean;
  updatedAt: Date;
};

const GROUP_ORDER = ["Today", "Yesterday", "This week", "Earlier"] as const;
type GroupKey = (typeof GROUP_ORDER)[number];

function groupFor(d: Date, now: Date): GroupKey {
  const days = (now.getTime() - d.getTime()) / 86_400_000;
  if (days < 1) return "Today";
  if (days < 2) return "Yesterday";
  if (days < 7) return "This week";
  return "Earlier";
}

function relTime(d: Date, now: Date): string {
  const m = (now.getTime() - d.getTime()) / 60_000;
  if (m < 1) return "now";
  if (m < 60) return `${Math.round(m)}m`;
  const h = m / 60;
  if (h < 24) return `${Math.round(h)}h`;
  const days = h / 24;
  if (days < 7) return `${Math.round(days)}d`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function ThreadSidebar({ activeThreadId }: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const [threads, setThreads] = useState<ThreadSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    let alive = true;
    listThreads()
      .then((t) => alive && setThreads(t))
      .catch((e) => alive && setError(String(e)));
    return () => {
      alive = false;
    };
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

  useEffect(() => {
    if (!confirmingId) return;
    const onDocClick = () => setConfirmingId(null);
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

  const now = useMemo(() => new Date(), [refreshTick, threads]);

  const enriched: EnrichedThread[] = useMemo(() => {
    if (!threads) return [];
    return threads.map((t) => {
      const meta = (t.metadata as ThreadMeta | null) ?? {};
      return {
        ...t,
        label: meta.title ?? t.thread_id.slice(0, 8),
        isBranch: !!meta.parent_thread_id,
        updatedAt: new Date(t.updated_at),
      };
    });
  }, [threads]);

  const filtered = useMemo(
    () => enriched.filter((t) => t.label.toLowerCase().includes(q.toLowerCase())),
    [enriched, q],
  );

  const groups = useMemo(() => {
    const out: Record<GroupKey, EnrichedThread[]> = {
      Today: [],
      Yesterday: [],
      "This week": [],
      Earlier: [],
    };
    for (const t of filtered) out[groupFor(t.updatedAt, now)].push(t);
    return out;
  }, [filtered, now]);

  return (
    <aside style={S.sidebar}>
      <div style={S.head}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <div style={S.logoMark}>M</div>
          <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.1 }}>
            <span style={{ fontWeight: 600, letterSpacing: -0.1 }}>Manix</span>
            <span className="mono" style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
              agent harness
            </span>
          </div>
        </div>
        <Link href="/chat" style={S.newBtn} title="New thread">
          <Icons.Plus size={14} />
          <span>New</span>
        </Link>
      </div>

      <div style={{ padding: "0 12px 8px" }}>
        <div style={S.search}>
          <Icons.Search size={13} />
          <input
            placeholder="Search threads…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={S.searchInput}
          />
        </div>
      </div>

      <nav style={S.list}>
        {threads === null && !error ? <SkeletonRows /> : null}
        {error ? <p style={{ padding: "8px 12px", fontSize: 12, color: "var(--err)" }}>{error}</p> : null}
        {threads && filtered.length === 0 ? (
          <p style={{ padding: "8px 12px", fontSize: 12, color: "var(--fg-subtle)" }}>
            {q ? "No matches." : "No threads yet."}
          </p>
        ) : null}

        {GROUP_ORDER.map((label) => {
          const items = groups[label];
          if (!items.length) return null;
          return (
            <div key={label} style={{ marginBottom: 14 }}>
              <div style={S.group}>
                <span>{label}</span>
                <span className="mono" style={{ color: "var(--fg-subtle)" }}>{items.length}</span>
              </div>
              {items.map((t) => {
                const active = t.thread_id === activeThreadId;
                const isConfirming = confirmingId === t.thread_id;
                const isDeleting = deletingId === t.thread_id;
                return (
                  <div key={t.thread_id} style={{ position: "relative" }} className="thread-row-wrap">
                    <Link
                      href={`/chat/${t.thread_id}`}
                      style={{ ...S.row, ...(active ? S.rowActive : null) }}
                      title={t.thread_id}
                    >
                      <span style={{ ...S.branchTick, color: t.isBranch ? "var(--accent)" : "transparent" }}>
                        {t.isBranch ? <Icons.Branch size={11} /> : null}
                      </span>
                      <span style={S.rowLabel}>{t.label}</span>
                      <span className="mono" style={S.rowTime}>{relTime(t.updatedAt, now)}</span>
                    </Link>
                    {isConfirming ? (
                      <div onClick={(e) => e.stopPropagation()} style={S.confirm}>
                        <button
                          onClick={() => doDelete(t.thread_id)}
                          disabled={isDeleting}
                          style={{ color: "var(--err)", fontWeight: 500, fontSize: 11 }}
                        >
                          {isDeleting ? "…" : "Delete?"}
                        </button>
                        <span style={{ color: "var(--fg-subtle)" }}>·</span>
                        <button
                          onClick={() => setConfirmingId(null)}
                          style={{ color: "var(--fg-subtle)", fontSize: 11 }}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        aria-label={`Delete ${t.label}`}
                        title="Delete thread"
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setConfirmingId(t.thread_id);
                        }}
                        className="thread-trash"
                        style={S.trashBtn}
                      >
                        <Icons.Trash size={12} />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          );
        })}
      </nav>

      <div style={S.foot}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <div style={S.avatar}>ME</div>
          <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
            <span style={{ fontSize: 12.5, fontWeight: 500 }}>You</span>
            <span style={{ fontSize: 11, color: "var(--fg-subtle)" }}>solo · owner</span>
          </div>
        </div>
        <button style={S.iconBtn} title="Account">
          <Icons.Dots size={14} />
        </button>
      </div>

      <style jsx>{`
        .thread-row-wrap .thread-trash { opacity: 0; }
        .thread-row-wrap:hover .thread-trash { opacity: 1; }
      `}</style>
    </aside>
  );
}

function SkeletonRows() {
  return (
    <div style={{ padding: "4px 8px", display: "flex", flexDirection: "column", gap: 6 }}>
      {[0, 1, 2, 3, 4].map((i) => (
        <div key={i} className="shimmer" style={{ height: 24 }} />
      ))}
    </div>
  );
}

const S: Record<string, CSSProperties> = {
  sidebar: {
    width: 280,
    flexShrink: 0,
    background: "var(--bg-sunken)",
    borderRight: "1px solid var(--border-soft)",
    display: "flex",
    flexDirection: "column",
    minHeight: 0,
  },
  head: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "14px 14px 10px",
  },
  logoMark: {
    width: 26,
    height: 26,
    borderRadius: 7,
    background: "var(--accent)",
    color: "var(--accent-fg)",
    display: "grid",
    placeItems: "center",
    fontWeight: 700,
    fontSize: 14,
    boxShadow: "inset 0 -2px 0 color-mix(in oklab, black 18%, transparent)",
  },
  newBtn: {
    display: "inline-flex",
    alignItems: "center",
    gap: 6,
    padding: "5px 10px",
    borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    border: "1px solid var(--border)",
    fontSize: 12,
    fontWeight: 500,
    color: "var(--fg-muted)",
  },
  search: {
    display: "flex",
    alignItems: "center",
    gap: 8,
    padding: "6px 8px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    color: "var(--fg-subtle)",
  },
  searchInput: {
    flex: 1,
    background: "transparent",
    border: 0,
    outline: 0,
    fontSize: 12.5,
    color: "var(--fg)",
  },
  list: {
    flex: 1,
    overflowY: "auto",
    padding: "4px 8px 8px",
  },
  group: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    padding: "6px 8px 4px",
    fontSize: 11,
    fontWeight: 500,
    color: "var(--fg-subtle)",
    textTransform: "uppercase",
    letterSpacing: 0.5,
  },
  row: {
    width: "100%",
    display: "grid",
    gridTemplateColumns: "18px 1fr auto",
    alignItems: "center",
    gap: 6,
    padding: "6px 8px",
    borderRadius: "var(--radius)",
    fontSize: 13,
    color: "var(--fg-muted)",
    textAlign: "left",
  },
  rowActive: {
    background: "var(--bg-elev)",
    color: "var(--fg)",
    boxShadow: "inset 0 0 0 1px var(--border)",
  },
  branchTick: {
    width: 18,
    height: 18,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
  },
  rowLabel: {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  rowTime: {
    fontSize: 10.5,
    color: "var(--fg-subtle)",
  },
  confirm: {
    position: "absolute",
    right: 4,
    top: "50%",
    transform: "translateY(-50%)",
    display: "flex",
    alignItems: "center",
    gap: 6,
    padding: "2px 8px",
    border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
    borderRadius: 999,
    background: "var(--bg-elev)",
    fontSize: 11,
  },
  trashBtn: {
    position: "absolute",
    right: 6,
    top: "50%",
    transform: "translateY(-50%)",
    width: 22,
    height: 22,
    borderRadius: 6,
    color: "var(--fg-subtle)",
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    transition: "opacity .12s",
  },
  foot: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    padding: "10px 12px",
    borderTop: "1px solid var(--border-soft)",
    background: "var(--bg-sunken)",
  },
  avatar: {
    width: 28,
    height: 28,
    borderRadius: 8,
    background: "color-mix(in oklab, var(--accent) 22%, var(--bg-elev))",
    color: "var(--accent)",
    display: "grid",
    placeItems: "center",
    fontWeight: 600,
    fontSize: 11.5,
    border: "1px solid var(--border-soft)",
  },
  iconBtn: {
    width: 28,
    height: 28,
    borderRadius: 7,
    color: "var(--fg-muted)",
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
  },
};
