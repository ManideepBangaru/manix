"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  type CSSProperties,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Icons } from "@/components/icons";
import {
  deleteThread,
  listAgents,
  listSkills,
  listThreads,
  type Agent,
  type Skill,
  type ThreadSummary,
} from "@/lib/control-plane";
import { toast } from "@/components/ui/Toast";

const SB_PANEL_W = 300;
const SB_EASE = "cubic-bezier(.32,.72,.2,1)";
const SB_DUR = 280;

type PanelKey = "chats" | "agents" | "skills" | null;

type RouteName =
  | "chat"
  | "chat-thread"
  | "agents"
  | "agent"
  | "agent-new"
  | "skills"
  | "skill"
  | "skill-new"
  | "settings"
  | "other";

function routeFromPath(path: string | null): { name: RouteName; id?: string } {
  if (!path) return { name: "other" };
  if (path === "/" || path === "/chat") return { name: "chat" };
  if (path.startsWith("/chat/")) return { name: "chat-thread", id: path.slice("/chat/".length) };
  if (path === "/agents") return { name: "agents" };
  if (path === "/agents/new") return { name: "agent-new" };
  if (path.startsWith("/agents/")) return { name: "agent", id: path.slice("/agents/".length) };
  if (path === "/skills") return { name: "skills" };
  if (path === "/skills/new") return { name: "skill-new" };
  if (path.startsWith("/skills/")) return { name: "skill", id: path.slice("/skills/".length) };
  if (path === "/settings") return { name: "settings" };
  return { name: "other" };
}

function mainKeyForRoute(name: RouteName, path: string | null): string {
  // Keep /chat and /chat/<id> on the same key so the Chat component instance
  // survives the replaceState that happens when the first message creates a thread.
  if (name === "chat" || name === "chat-thread") return "chat";
  return path ?? "";
}

function defaultPanelForRoute(name: RouteName): PanelKey {
  if (name.startsWith("chat")) return "chats";
  if (name.startsWith("agent")) return "agents";
  if (name.startsWith("skill")) return "skills";
  return null;
}

export function AdminShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const path = usePathname();
  const route = useMemo(() => routeFromPath(path), [path]);

  // Initial panel: persisted, else derived from current route. Settings has no panel.
  const [panel, setPanel] = useState<PanelKey>(() => {
    if (typeof window === "undefined") return null;
    if (route.name === "settings") return null;
    try {
      const saved = window.localStorage.getItem("manix.sb.panel") as PanelKey | "" | null;
      if (saved === "chats" || saved === "agents" || saved === "skills") return saved;
    } catch { /* noop */ }
    return defaultPanelForRoute(route.name);
  });

  useEffect(() => {
    try { window.localStorage.setItem("manix.sb.panel", panel ?? ""); } catch { /* noop */ }
  }, [panel]);

  // Settings always closes the panel; navigating into a sectioned route reopens
  // the matching panel only when the rail is currently empty (so the user's
  // explicit close stays sticky elsewhere).
  useEffect(() => {
    if (route.name === "settings") {
      setPanel(null);
    }
  }, [route.name]);

  // ⌘\ collapses / restores
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        setPanel((p) => (p ? null : defaultPanelForRoute(route.name) ?? "chats"));
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [route.name]);

  function railClick(key: Exclude<PanelKey, null>) {
    // Toggle the side panel only — do not navigate. Main content changes only
    // when the user clicks a specific thread / agent / skill row.
    setPanel((p) => (p === key ? null : key));
  }

  return (
    <div style={SB_STYLES.shell}>
      <nav style={SB_STYLES.rail}>
        <Link href="/chat" style={SB_STYLES.logo} title="Manix">M</Link>
        <div style={SB_STYLES.railItems}>
          <RailButton
            icon={<Icons.Chat size={17} />}
            label="Chat"
            active={route.name.startsWith("chat")}
            panelOpen={panel === "chats"}
            onClick={() => railClick("chats")}
          />
          <RailButton
            icon={<Icons.Agent size={17} />}
            label="Agents"
            active={route.name.startsWith("agent")}
            panelOpen={panel === "agents"}
            onClick={() => railClick("agents")}
          />
          <RailButton
            icon={<Icons.Skill size={17} />}
            label="Skills"
            active={route.name.startsWith("skill")}
            panelOpen={panel === "skills"}
            onClick={() => railClick("skills")}
          />
        </div>
        <div style={{ flex: 1 }} />
        <RailButton
          icon={<Icons.Settings size={17} />}
          label="Settings"
          active={route.name === "settings"}
          panelOpen={false}
          onClick={() => { router.push("/settings"); setPanel(null); }}
        />
        <div style={SB_STYLES.railDivider} />
        <button
          onClick={() => setPanel((p) => (p ? null : defaultPanelForRoute(route.name) ?? "chats"))}
          title={panel ? "Hide sidebar (⌘\\)" : "Show sidebar (⌘\\)"}
          style={{ ...SB_STYLES.railIcon, color: "var(--fg-subtle)" }}
        >
          <span
            style={{
              display: "inline-flex",
              transition: `transform ${SB_DUR}ms ${SB_EASE}`,
              transform: panel ? "rotate(0deg)" : "rotate(180deg)",
            }}
          >
            <Icons.Sidebar size={15} />
          </span>
        </button>
      </nav>

      <div
        style={{
          width: panel ? SB_PANEL_W : 0,
          transition: `width ${SB_DUR}ms ${SB_EASE}`,
          background: "var(--bg-sunken)",
          borderRight: panel ? "1px solid var(--border-soft)" : "1px solid transparent",
          overflow: "hidden",
          position: "relative",
          flexShrink: 0,
          height: "100%",
        }}
      >
        <SlidePanel show={panel === "chats"}>
          <ChatsPanel activeId={route.name === "chat-thread" ? route.id : undefined} />
        </SlidePanel>
        <SlidePanel show={panel === "agents"}>
          <AgentsPanel activeId={route.name === "agent" ? route.id : undefined} />
        </SlidePanel>
        <SlidePanel show={panel === "skills"}>
          <SkillsPanel activeId={route.name === "skill" ? route.id : undefined} />
        </SlidePanel>
      </div>

      <main style={SB_STYLES.main} key={mainKeyForRoute(route.name, path)}>
        <div className="fade-in" style={{ height: "100%", display: "flex", flexDirection: "column", minHeight: 0 }}>
          {children}
        </div>
      </main>
    </div>
  );
}

// ── rail button ─────────────────────────────────────────────────────────────

function RailButton({
  icon, label, active, panelOpen, onClick,
}: {
  icon: ReactNode; label: string; active: boolean; panelOpen: boolean; onClick: () => void;
}) {
  const [hover, setHover] = useState(false);
  return (
    <button
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      title={label}
      style={{
        ...SB_STYLES.railBtn,
        color: active || panelOpen ? "var(--fg)" : hover ? "var(--fg-muted)" : "var(--fg-subtle)",
        background: panelOpen
          ? "var(--bg-elev)"
          : hover ? "color-mix(in oklab, var(--fg) 5%, transparent)" : "transparent",
        boxShadow: panelOpen ? "inset 0 0 0 1px var(--border-soft)" : "none",
      }}
    >
      <span
        style={{
          position: "absolute", left: -2, top: 8, bottom: 8, width: 2,
          borderRadius: 2,
          background: "var(--accent)",
          opacity: active || panelOpen ? 1 : 0,
          transform: active || panelOpen ? "scaleY(1)" : "scaleY(.3)",
          transformOrigin: "center",
          transition: `opacity ${SB_DUR}ms ${SB_EASE}, transform ${SB_DUR}ms ${SB_EASE}`,
        }}
      />
      {icon}
      <span style={SB_STYLES.railLabel}>{label}</span>
    </button>
  );
}

function SlidePanel({ show, children }: { show: boolean; children: ReactNode }) {
  const [mounted, setMounted] = useState(show);
  useEffect(() => {
    if (show) { setMounted(true); return; }
    const id = setTimeout(() => setMounted(false), SB_DUR + 40);
    return () => clearTimeout(id);
  }, [show]);
  if (!mounted) return null;
  return (
    <div
      style={{
        position: "absolute", inset: 0, width: SB_PANEL_W,
        display: "flex", flexDirection: "column",
        transform: show ? "translateX(0)" : "translateX(-24px)",
        opacity: show ? 1 : 0,
        transition: `transform ${SB_DUR}ms ${SB_EASE}, opacity ${Math.round(SB_DUR * 0.7)}ms ${SB_EASE}`,
        willChange: "transform, opacity",
      }}
    >
      {children}
    </div>
  );
}

// ── CHATS PANEL ─────────────────────────────────────────────────────────────

function relTime(d: Date, now: Date = new Date()): string {
  const m = (now.getTime() - d.getTime()) / 60000;
  if (m < 1) return "now";
  if (m < 60) return `${Math.round(m)}m`;
  const h = m / 60;
  if (h < 24) return `${Math.round(h)}h`;
  const days = h / 24;
  if (days < 7) return `${Math.round(days)}d`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

interface ChatRow {
  id: string;
  title: string;
  updated: Date;
  branch: boolean;
}

function groupThreads(list: ChatRow[], now: Date): Record<string, ChatRow[]> {
  const groups: Record<string, ChatRow[]> = { Today: [], Yesterday: [], "This week": [], Earlier: [] };
  for (const t of list) {
    const days = (now.getTime() - t.updated.getTime()) / 86_400_000;
    if (days < 1) groups.Today.push(t);
    else if (days < 2) groups.Yesterday.push(t);
    else if (days < 7) groups["This week"].push(t);
    else groups.Earlier.push(t);
  }
  return groups;
}

function ChatsPanel({ activeId }: { activeId?: string }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [threads, setThreads] = useState<ThreadSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const refresh = useCallback(() => {
    listThreads()
      .then((t) => setThreads(t))
      .catch((e) => setError(String(e)));
  }, []);

  useEffect(() => { refresh(); }, [refresh, tick]);

  useEffect(() => {
    const onChanged = () => setTick((n) => n + 1);
    window.addEventListener("harness:thread-created", onChanged);
    window.addEventListener("harness:thread-deleted", onChanged);
    return () => {
      window.removeEventListener("harness:thread-created", onChanged);
      window.removeEventListener("harness:thread-deleted", onChanged);
    };
  }, []);

  useEffect(() => {
    if (!confirmingId) return;
    const onDocClick = () => setConfirmingId(null);
    const t = setTimeout(() => document.addEventListener("click", onDocClick), 0);
    return () => { clearTimeout(t); document.removeEventListener("click", onDocClick); };
  }, [confirmingId]);

  const now = useMemo(() => new Date(), [threads]);

  const rows: ChatRow[] = useMemo(() => {
    if (!threads) return [];
    return threads.map((t) => {
      const meta = (t.metadata as { title?: string; parent_thread_id?: string } | null) ?? {};
      return {
        id: t.thread_id,
        title: meta.title ?? t.thread_id.slice(0, 8),
        updated: new Date(t.updated_at),
        branch: !!meta.parent_thread_id,
      };
    });
  }, [threads]);

  const filtered = useMemo(
    () => rows.filter((r) => r.title.toLowerCase().includes(q.toLowerCase())),
    [rows, q],
  );
  const groups = groupThreads(filtered, now);

  async function doDelete(id: string) {
    setDeletingId(id);
    try {
      await deleteThread(id);
      toast("Thread deleted");
      setConfirmingId(null);
      window.dispatchEvent(new CustomEvent("harness:thread-deleted", { detail: id }));
      // If active thread is the one deleted, route home.
      if (activeId === id) router.push("/chat");
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <>
      <PanelHead
        title="Chats"
        sub={threads ? `${threads.length} thread${threads.length === 1 ? "" : "s"}` : "Loading…"}
        action={
          <Link href="/chat" style={SB_STYLES.newBtn} title="New thread">
            <Icons.Plus size={13} /><span>New</span>
          </Link>
        }
      />
      <div style={{ padding: "0 12px 8px" }}>
        <div style={SB_STYLES.search}>
          <Icons.Search size={13} />
          <input
            placeholder="Search threads…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={SB_STYLES.searchInput}
          />
          <span className="mono" style={SB_STYLES.kbdHint}>⌘K</span>
        </div>
      </div>

      <nav style={SB_STYLES.list}>
        {threads === null && !error ? (
          <div style={{ padding: "4px 8px" }}>
            {[0, 1, 2, 3, 4].map((i) => <div key={i} className="skeleton" style={{ height: 24, marginBottom: 6 }} />)}
          </div>
        ) : null}
        {error ? <div style={{ padding: 12, color: "var(--err)", fontSize: 12 }}>{error}</div> : null}
        {Object.entries(groups).map(([label, items]) =>
          items.length ? (
            <div key={label} style={{ marginBottom: 14 }}>
              <div style={SB_STYLES.groupHead}>
                <span>{label}</span>
                <span className="mono" style={{ color: "var(--fg-subtle)" }}>{items.length}</span>
              </div>
              {items.map((t) => (
                <ThreadRowSB
                  key={t.id}
                  t={t}
                  active={t.id === activeId}
                  now={now}
                  confirming={confirmingId === t.id}
                  deleting={deletingId === t.id}
                  onConfirm={() => setConfirmingId(t.id)}
                  onCancel={() => setConfirmingId(null)}
                  onDelete={() => doDelete(t.id)}
                />
              ))}
            </div>
          ) : null,
        )}
        {threads && filtered.length === 0 ? <EmptyHint q={q} fallback="No threads yet." /> : null}
      </nav>
      <UserFoot />
    </>
  );
}

function ThreadRowSB({
  t, active, now, confirming, deleting, onConfirm, onCancel, onDelete,
}: {
  t: ChatRow; active: boolean; now: Date;
  confirming: boolean; deleting: boolean;
  onConfirm: () => void; onCancel: () => void; onDelete: () => void;
}) {
  const [hover, setHover] = useState(false);
  const [delHover, setDelHover] = useState(false);
  const showDelete = hover || confirming;
  return (
    <div style={{ position: "relative" }} onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      <Link
        href={`/chat/${t.id}`}
        style={{
          ...SB_STYLES.threadRow,
          ...(active ? SB_STYLES.threadRowActive : null),
          ...(hover && !active ? { background: "color-mix(in oklab, var(--fg) 5%, transparent)", color: "var(--fg)" } : null),
        }}
      >
        <span style={SB_STYLES.branchTick}>
          {t.branch ? <Icons.Branch size={11} /> : null}
        </span>
        <span style={SB_STYLES.threadLabel}>{t.title}</span>
        <span
          className="mono"
          style={{
            ...SB_STYLES.threadTime,
            visibility: showDelete ? "hidden" : "visible",
          }}
        >
          {relTime(t.updated, now)}
        </span>
      </Link>
      {confirming ? (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            position: "absolute", right: 4, top: "50%", transform: "translateY(-50%)",
            display: "flex", gap: 4, alignItems: "center",
            background: "var(--bg-elev)", border: "1px solid color-mix(in oklab, var(--err) 40%, var(--border))",
            borderRadius: 6, padding: "2px 6px", fontSize: 11,
          }}
        >
          <button onClick={onDelete} disabled={deleting} style={{ color: "var(--err)", fontWeight: 600 }}>
            {deleting ? "…" : "Delete?"}
          </button>
          <span style={{ color: "var(--fg-subtle)" }}>·</span>
          <button onClick={onCancel} style={{ color: "var(--fg-muted)" }}>Cancel</button>
        </div>
      ) : (
        <button
          aria-label="Delete thread"
          onClick={(e) => { e.preventDefault(); e.stopPropagation(); onConfirm(); }}
          onMouseEnter={() => setDelHover(true)}
          onMouseLeave={() => setDelHover(false)}
          style={{
            position: "absolute", right: 4, top: "50%", transform: "translateY(-50%)",
            opacity: hover ? 1 : 0, transition: "opacity .12s, color .12s",
            color: delHover ? "var(--err)" : "var(--fg-subtle)",
            padding: 4, borderRadius: 4,
          }}
        >
          <Icons.Trash size={12} />
        </button>
      )}
    </div>
  );
}

// ── AGENTS PANEL ────────────────────────────────────────────────────────────

function AgentsPanel({ activeId }: { activeId?: string }) {
  const [q, setQ] = useState("");
  const [agents, setAgents] = useState<Agent[] | null>(null);

  useEffect(() => {
    listAgents().then(setAgents).catch((e) => toast(String(e), "err"));
  }, []);

  const list = useMemo(
    () => (agents ?? []).filter((a) =>
      `${a.name} ${a.description} ${a.model}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [agents, q],
  );

  const enabled = (agents ?? []).filter((a) => a.subagent_enabled).length;

  return (
    <>
      <PanelHead
        title="Agents"
        sub={agents ? `${enabled} enabled · ${agents.length} total` : "Loading…"}
        action={
          <Link href="/agents/new" style={SB_STYLES.newBtn}>
            <Icons.Plus size={13} /><span>New</span>
          </Link>
        }
      />
      <div style={{ padding: "0 12px 8px" }}>
        <div style={SB_STYLES.search}>
          <Icons.Search size={13} />
          <input
            placeholder="Search agents…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={SB_STYLES.searchInput}
          />
        </div>
      </div>
      <div style={SB_STYLES.list}>
        <Link
          href="/agents"
          style={{ ...SB_STYLES.miniLink }}
        >
          <Icons.Agent size={13} />
          <span>All agents</span>
          <span className="mono" style={{ marginLeft: "auto", color: "var(--fg-subtle)", fontSize: 11 }}>
            {agents?.length ?? "…"}
          </span>
        </Link>
        <div style={SB_STYLES.groupHead}>
          <span>Available</span>
          <span className="mono" style={{ color: "var(--fg-subtle)" }}>{list.length}</span>
        </div>
        {agents === null ? (
          [0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 36, margin: "4px 8px" }} />)
        ) : (
          list.map((a) => <AgentRowSB key={a.id} a={a} active={a.id === activeId} />)
        )}
        {agents && list.length === 0 ? <EmptyHint q={q} fallback="No agents yet." /> : null}
      </div>
      <UserFoot />
    </>
  );
}

function AgentRowSB({ a, active }: { a: Agent; active: boolean }) {
  const [hover, setHover] = useState(false);
  return (
    <Link
      href={`/agents/${a.id}`}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        ...SB_STYLES.agentRow,
        ...(active ? SB_STYLES.threadRowActive : null),
        ...(hover && !active ? { background: "color-mix(in oklab, var(--fg) 5%, transparent)", color: "var(--fg)" } : null),
      }}
    >
      <span style={SB_STYLES.agentDisc}>
        <Icons.Agent size={12} />
      </span>
      <span style={{ display: "flex", flexDirection: "column", minWidth: 0, lineHeight: 1.25, flex: 1 }}>
        <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span style={SB_STYLES.threadLabel}>{a.name}</span>
          {a.require_tool_approval ? <span style={SB_STYLES.hitlPip} title="Requires approval">HITL</span> : null}
        </span>
        <span className="mono" style={{ fontSize: 10.5, color: "var(--fg-subtle)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{a.model}</span>
      </span>
      <Icons.Dot size={6} color={a.subagent_enabled ? "var(--ok)" : "var(--fg-subtle)"} />
    </Link>
  );
}

// ── SKILLS PANEL ────────────────────────────────────────────────────────────

function SkillsPanel({ activeId }: { activeId?: string }) {
  const [q, setQ] = useState("");
  const [skills, setSkills] = useState<Skill[] | null>(null);

  useEffect(() => {
    listSkills().then(setSkills).catch((e) => toast(String(e), "err"));
  }, []);

  const list = useMemo(
    () => (skills ?? []).filter((s) =>
      `${s.name} ${s.description}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [skills, q],
  );

  return (
    <>
      <PanelHead
        title="Skills"
        sub={skills ? `${skills.length} skill${skills.length === 1 ? "" : "s"}` : "Loading…"}
        action={
          <Link href="/skills/new" style={SB_STYLES.newBtn}>
            <Icons.Plus size={13} /><span>New</span>
          </Link>
        }
      />
      <div style={{ padding: "0 12px 8px" }}>
        <div style={SB_STYLES.search}>
          <Icons.Search size={13} />
          <input
            placeholder="Search skills…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={SB_STYLES.searchInput}
          />
        </div>
      </div>
      <div style={SB_STYLES.list}>
        <Link href="/skills" style={SB_STYLES.miniLink}>
          <Icons.Skill size={13} />
          <span>All skills</span>
          <span className="mono" style={{ marginLeft: "auto", color: "var(--fg-subtle)", fontSize: 11 }}>
            {skills?.length ?? "…"}
          </span>
        </Link>
        <div style={SB_STYLES.groupHead}>
          <span>Available</span>
          <span className="mono" style={{ color: "var(--fg-subtle)" }}>{list.length}</span>
        </div>
        {skills === null ? (
          [0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 36, margin: "4px 8px" }} />)
        ) : (
          list.map((s) => <SkillRowSB key={s.id} s={s} active={s.id === activeId} />)
        )}
        {skills && list.length === 0 ? <EmptyHint q={q} fallback="No skills yet." /> : null}
      </div>
      <UserFoot />
    </>
  );
}

function SkillRowSB({ s, active }: { s: Skill; active: boolean }) {
  const [hover, setHover] = useState(false);
  return (
    <Link
      href={`/skills/${s.id}`}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        ...SB_STYLES.agentRow,
        ...(active ? SB_STYLES.threadRowActive : null),
        ...(hover && !active ? { background: "color-mix(in oklab, var(--fg) 5%, transparent)", color: "var(--fg)" } : null),
      }}
    >
      <span style={SB_STYLES.skillDisc}>
        <Icons.Skill size={12} />
      </span>
      <span style={{ display: "flex", flexDirection: "column", minWidth: 0, lineHeight: 1.25, flex: 1 }}>
        <span className="mono" style={{ ...SB_STYLES.threadLabel, fontSize: 12.5 }}>{s.name}</span>
        <span style={{ fontSize: 10.5, color: "var(--fg-subtle)" }}>v{s.version}</span>
      </span>
    </Link>
  );
}

// ── shared bits ─────────────────────────────────────────────────────────────

function PanelHead({ title, sub, action }: { title: string; sub?: string; action?: ReactNode }) {
  return (
    <div style={SB_STYLES.panelHead}>
      <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
        <span style={{ fontWeight: 600, letterSpacing: -0.2, fontSize: 14 }}>{title}</span>
        {sub ? <span style={{ fontSize: 11, color: "var(--fg-subtle)" }} className="mono">{sub}</span> : null}
      </div>
      {action}
    </div>
  );
}

function UserFoot() {
  return (
    <div style={SB_STYLES.foot}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
        <div style={SB_STYLES.avatar}>ME</div>
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
          <span style={{ fontSize: 12.5, fontWeight: 500, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>You</span>
          <span style={{ fontSize: 11, color: "var(--fg-subtle)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>solo · admin</span>
        </div>
      </div>
      <Link href="/settings" style={SB_STYLES.iconBtn} title="Settings">
        <Icons.Dots size={14} />
      </Link>
    </div>
  );
}

function EmptyHint({ q, fallback }: { q: string; fallback: string }) {
  return (
    <div style={{ padding: "12px 14px", color: "var(--fg-subtle)", fontSize: 12.5, textAlign: "center" }}>
      {q ? <>No matches for <span className="mono">&ldquo;{q}&rdquo;</span></> : fallback}
    </div>
  );
}

// ── styles ──────────────────────────────────────────────────────────────────

const SB_STYLES: Record<string, CSSProperties> = {
  shell: { display: "flex", height: "100vh", width: "100%" },
  main: { flex: 1, minWidth: 0, display: "flex", flexDirection: "column", background: "var(--bg)", overflow: "hidden" },

  rail: {
    width: 56, flexShrink: 0,
    display: "flex", flexDirection: "column", alignItems: "center",
    padding: "12px 0",
    gap: 4,
    background: "var(--bg-sunken)",
    borderRight: "1px solid var(--border-soft)",
    position: "relative",
    zIndex: 2,
  },
  logo: {
    width: 30, height: 30, borderRadius: 8,
    background: "var(--accent)", color: "var(--accent-fg)",
    display: "grid", placeItems: "center",
    fontWeight: 700, fontSize: 15,
    boxShadow: "inset 0 -2px 0 color-mix(in oklab, black 18%, transparent)",
    marginBottom: 8,
  },
  railItems: { display: "flex", flexDirection: "column", gap: 2 },
  railBtn: {
    width: 44, height: 44, borderRadius: 10,
    position: "relative",
    display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 2,
    fontSize: 10,
    transition: `color ${SB_DUR}ms ${SB_EASE}, background ${SB_DUR}ms ${SB_EASE}, box-shadow ${SB_DUR}ms ${SB_EASE}`,
  },
  railLabel: { fontSize: 9.5, letterSpacing: 0.1, fontWeight: 500 },
  railDivider: { width: 24, height: 1, background: "var(--border-soft)", margin: "6px 0" },
  railIcon: {
    width: 36, height: 36, borderRadius: 8,
    display: "inline-flex", alignItems: "center", justifyContent: "center",
    transition: `background ${SB_DUR}ms ${SB_EASE}, color ${SB_DUR}ms ${SB_EASE}`,
  },

  panelHead: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    gap: 8, padding: "14px 14px 10px",
  },
  newBtn: {
    display: "inline-flex", alignItems: "center", gap: 5,
    padding: "5px 9px", borderRadius: "var(--radius)",
    background: "var(--bg-elev)",
    border: "1px solid var(--border)",
    fontSize: 12, fontWeight: 500,
    color: "var(--fg-muted)",
    flexShrink: 0,
  },
  search: {
    display: "flex", alignItems: "center", gap: 8,
    padding: "6px 8px",
    background: "var(--bg-elev)",
    border: "1px solid var(--border-soft)",
    borderRadius: "var(--radius)",
    color: "var(--fg-subtle)",
  },
  searchInput: {
    flex: 1, background: "transparent", border: 0, outline: 0,
    fontSize: 12.5, color: "var(--fg)", minWidth: 0,
  },
  kbdHint: {
    fontSize: 10, color: "var(--fg-subtle)",
    border: "1px solid var(--border-soft)",
    padding: "1px 5px", borderRadius: 4,
  },

  list: { flex: 1, overflowY: "auto", padding: "4px 8px 8px" },
  groupHead: {
    display: "flex", justifyContent: "space-between", alignItems: "center",
    padding: "8px 8px 4px",
    fontSize: 10.5, fontWeight: 600,
    color: "var(--fg-subtle)",
    textTransform: "uppercase", letterSpacing: 0.6,
  },
  miniLink: {
    width: "100%",
    display: "flex", alignItems: "center", gap: 8,
    padding: "7px 9px",
    borderRadius: "var(--radius)",
    fontSize: 12.5, color: "var(--fg-muted)",
    textAlign: "left",
    marginBottom: 2,
    transition: "background .12s, color .12s",
  },

  threadRow: {
    width: "100%",
    display: "grid",
    gridTemplateColumns: "16px 1fr auto",
    alignItems: "center", gap: 6,
    padding: "6px 8px",
    borderRadius: "var(--radius)",
    fontSize: 13, color: "var(--fg-muted)",
    textAlign: "left",
    transition: "background .12s, color .12s",
  },
  threadRowActive: {
    background: "var(--bg-elev)", color: "var(--fg)",
    boxShadow: "inset 0 0 0 1px var(--border)",
  },
  branchTick: {
    width: 16, height: 16,
    display: "inline-flex", alignItems: "center", justifyContent: "center",
    color: "var(--accent)",
  },
  threadLabel: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: 13 },
  threadTime: { fontSize: 10.5, color: "var(--fg-subtle)" },

  agentRow: {
    width: "100%",
    display: "flex", alignItems: "center", gap: 9,
    padding: "7px 8px",
    borderRadius: "var(--radius)",
    color: "var(--fg-muted)",
    textAlign: "left",
    transition: "background .12s, color .12s",
    minWidth: 0,
  },
  agentDisc: {
    width: 26, height: 26, borderRadius: 7,
    background: "var(--accent-soft)", color: "var(--accent)",
    display: "grid", placeItems: "center",
    border: "1px solid color-mix(in oklab, var(--accent) 30%, transparent)",
    flexShrink: 0,
  },
  skillDisc: {
    width: 26, height: 26, borderRadius: 7,
    background: "color-mix(in oklab, var(--fg) 8%, transparent)",
    color: "var(--fg-muted)",
    display: "grid", placeItems: "center",
    border: "1px solid var(--border-soft)",
    flexShrink: 0,
  },
  hitlPip: {
    fontSize: 9, fontWeight: 600, letterSpacing: 0.5,
    padding: "1px 5px", borderRadius: 4,
    color: "var(--warn)",
    background: "color-mix(in oklab, var(--warn) 16%, transparent)",
  },

  foot: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    padding: "10px 12px",
    borderTop: "1px solid var(--border-soft)",
    background: "var(--bg-sunken)",
    gap: 8, minWidth: 0,
  },
  avatar: {
    width: 28, height: 28, borderRadius: 8,
    background: "color-mix(in oklab, var(--accent) 22%, var(--bg-elev))",
    color: "var(--accent)",
    display: "grid", placeItems: "center",
    fontWeight: 600, fontSize: 11.5,
    border: "1px solid var(--border-soft)",
    flexShrink: 0,
  },
  iconBtn: {
    width: 28, height: 28, borderRadius: 7, color: "var(--fg-muted)",
    display: "inline-flex", alignItems: "center", justifyContent: "center",
  },
};
