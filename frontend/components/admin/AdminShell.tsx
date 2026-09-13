"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Icons } from "@/components/icons";
import { announceNewChat } from "@/lib/chat-nav";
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
import { useList } from "@/lib/useList";
import { CommandPalette } from "@/components/admin/CommandPalette";
import { BottomNav } from "@/components/admin/BottomNav";
import { useTweaks } from "@/components/admin/TweaksProvider";
import { useIsMobile } from "@/lib/useMediaQuery";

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

interface RouteInfo { name: RouteName; id?: string }

function routeFromPath(path: string | null): RouteInfo {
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
  const isMobile = useIsMobile();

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

  useEffect(() => {
    if (route.name === "settings") setPanel(null);
  }, [route.name]);

  // On mobile the side panel is an overlay drawer. Close it whenever the route
  // changes (a navigation happened) or when the viewport crosses into mobile,
  // so the drawer never lingers over freshly-loaded content.
  useEffect(() => {
    if (isMobile) setPanel(null);
  }, [path, isMobile]);

  const [paletteOpen, setPaletteOpen] = useState(false);

  // Remember the last non-settings path so the Settings button can toggle —
  // click once to open Settings, click again to return to where you were.
  const lastNonSettingsRef = useRef<string>("/chat");
  useEffect(() => {
    if (route.name !== "settings" && path) lastNonSettingsRef.current = path;
  }, [path, route.name]);

  function toggleSettings() {
    if (route.name === "settings") {
      router.push(lastNonSettingsRef.current as never);
    } else {
      router.push("/settings");
    }
    setPanel(null);
  }

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      } else if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        setPanel((p) => (p ? null : defaultPanelForRoute(route.name) ?? "chats"));
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [route.name]);

  function railClick(key: Exclude<PanelKey, null>) {
    setPanel((p) => (p === key ? null : key));
  }

  function openDrawer() {
    setPanel(defaultPanelForRoute(route.name) ?? "chats");
  }

  const activeSection: "chat" | "agents" | "skills" | "settings" | null =
    route.name.startsWith("chat") ? "chat"
    : route.name.startsWith("agent") ? "agents"
    : route.name.startsWith("skill") ? "skills"
    : route.name === "settings" ? "settings"
    : null;

  // Hide the tab bar on an active thread — the composer docks to the bottom
  // there, and stacking two bottom bars wastes space and safe-area zones.
  const showBottomNav = isMobile && route.name !== "chat-thread";

  return (
    <div
      className="rf-shell"
      data-mobile={isMobile || undefined}
      data-bottomnav={showBottomNav || undefined}
    >
      {!isMobile ? (
        <nav className="rf-rail">
          <Link
            href="/chat"
            className="rf-logo"
            title="Manix — home"
            onClick={announceNewChat}
          >
            M
          </Link>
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
          <div className="rf-rail-spacer" />
          <button
            className="rf-rail-btn"
            title="Command palette (⌘K)"
            onClick={() => setPaletteOpen(true)}
            style={{ height: 36 }}
          >
            <Icons.Cmd size={15} />
          </button>
          <RailButton
            icon={<Icons.Settings size={17} />}
            label="Settings"
            active={route.name === "settings"}
            panelOpen={false}
            onClick={toggleSettings}
          />
        </nav>
      ) : null}

      {isMobile && panel ? (
        <div className="rf-drawer-scrim" onClick={() => setPanel(null)} aria-hidden="true" />
      ) : null}

      <div
        className="rf-side"
        data-drawer={isMobile || undefined}
        data-open={isMobile && panel ? true : undefined}
        style={
          isMobile
            ? undefined
            : {
                width: panel ? 280 : 0,
                borderRight: panel ? "1px solid var(--line-soft)" : "1px solid transparent",
              }
        }
        // On mobile the drawer overlays content; close it when a list item
        // (any real link) is tapped. Row action buttons stopPropagation, so
        // this bubble-phase handler won't fire for delete/cancel.
        onClick={
          isMobile
            ? (e) => {
                if ((e.target as HTMLElement).closest("a[href]")) setPanel(null);
              }
            : undefined
        }
      >
        {panel === "chats" ? (
          <ChatsPanel activeId={route.name === "chat-thread" ? route.id : undefined} />
        ) : null}
        {panel === "agents" ? (
          <AgentsPanel activeId={route.name === "agent" ? route.id : undefined} />
        ) : null}
        {panel === "skills" ? (
          <SkillsPanel activeId={route.name === "skill" ? route.id : undefined} />
        ) : null}
      </div>

      <main className="rf-main" key={mainKeyForRoute(route.name, path)}>
        <TopBar
          route={route}
          isMobile={isMobile}
          onOpenPalette={() => setPaletteOpen(true)}
          onToggleSettings={toggleSettings}
          onOpenDrawer={openDrawer}
          onBack={() => {
            announceNewChat();
            router.push("/chat");
          }}
        />
        <div className="fade-in" style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
          {children}
        </div>
      </main>

      {showBottomNav ? <BottomNav activeSection={activeSection} /> : null}

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}

// ── rail button ─────────────────────────────────────────────────────────────

function RailButton({
  icon, label, active, panelOpen, onClick,
}: {
  icon: ReactNode; label: string; active: boolean; panelOpen: boolean; onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      title={label}
      data-active={active || panelOpen}
      aria-pressed={panelOpen}
      className="rf-rail-btn"
    >
      <span className="rf-rail-pip" />
      {icon}
      <span className="lbl">{label}</span>
    </button>
  );
}

// ── topbar ──────────────────────────────────────────────────────────────────

interface Crumb { label: string; href?: string }

function useCrumbs(route: RouteInfo): Crumb[] {
  const out: Crumb[] = [];
  if (route.name.startsWith("chat")) {
    out.push({ label: "Chat", href: "/chat" });
    if (route.name === "chat-thread") out.push({ label: "Thread" });
    else out.push({ label: "New thread" });
  } else if (route.name.startsWith("agent")) {
    out.push({ label: "Agents", href: "/agents" });
    if (route.name === "agent") out.push({ label: route.id ?? "" });
    else if (route.name === "agent-new") out.push({ label: "New agent" });
  } else if (route.name.startsWith("skill")) {
    out.push({ label: "Skills", href: "/skills" });
    if (route.name === "skill") out.push({ label: route.id ?? "" });
    else if (route.name === "skill-new") out.push({ label: "New skill" });
  } else if (route.name === "settings") {
    out.push({ label: "Settings" });
  }
  return out;
}

function TopBar({
  route,
  isMobile,
  onOpenPalette,
  onToggleSettings,
  onOpenDrawer,
  onBack,
}: {
  route: RouteInfo;
  isMobile: boolean;
  onOpenPalette: () => void;
  onToggleSettings: () => void;
  onOpenDrawer: () => void;
  onBack: () => void;
}) {
  const crumbs = useCrumbs(route);
  const { tweaks, setTweak } = useTweaks();
  const onSettings = route.name === "settings";

  if (isMobile) {
    const leaf = crumbs.length ? crumbs[crumbs.length - 1].label : "Manix";
    const isThread = route.name === "chat-thread";
    const canDrawer = defaultPanelForRoute(route.name) !== null;
    return (
      <div className="rf-topbar" data-mobile="true">
        {isThread ? (
          <button className="rf-topbar-icon-btn" onClick={onBack} title="Back" aria-label="Back">
            <Icons.Chevron size={16} style={{ transform: "rotate(180deg)" }} />
          </button>
        ) : canDrawer ? (
          <button className="rf-topbar-icon-btn" onClick={onOpenDrawer} title="Menu" aria-label="Open list">
            <Icons.Sidebar size={16} />
          </button>
        ) : (
          <span style={{ width: 4 }} />
        )}
        <span className="rf-topbar-title">{leaf}</span>
        <span style={{ flex: 1 }} />
        <button className="rf-topbar-icon-btn" onClick={onOpenPalette} title="Search" aria-label="Search">
          <Icons.Search size={15} />
        </button>
        <button
          className="rf-topbar-icon-btn"
          title={tweaks.theme === "dark" ? "Switch to light" : "Switch to dark"}
          onClick={() => setTweak("theme", tweaks.theme === "dark" ? "light" : "dark")}
          aria-label="Toggle theme"
        >
          {tweaks.theme === "dark" ? <Icons.Sun size={14} /> : <Icons.Moon size={14} />}
        </button>
      </div>
    );
  }

  return (
    <div className="rf-topbar">
      <div className="rf-crumb">
        {crumbs.map((c, i) => (
          <span key={i} style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
            {i > 0 ? <span className="sep">/</span> : null}
            {c.href ? (
              <Link href={c.href as never} className={i === crumbs.length - 1 ? "leaf" : ""}>{c.label}</Link>
            ) : (
              <span className={i === crumbs.length - 1 ? "leaf" : ""}>{c.label}</span>
            )}
          </span>
        ))}
      </div>
      <span style={{ flex: 1 }} />
      <button className="rf-topbar-search" onClick={onOpenPalette}>
        <Icons.Search size={12} />
        <span>Search or jump to…</span>
        <span style={{ marginLeft: 14, display: "inline-flex", gap: 3 }}>
          <kbd>⌘</kbd><kbd>K</kbd>
        </span>
      </button>
      <button
        className="rf-topbar-icon-btn"
        title={tweaks.theme === "dark" ? "Switch to light" : "Switch to dark"}
        onClick={() => setTweak("theme", tweaks.theme === "dark" ? "light" : "dark")}
      >
        {tweaks.theme === "dark" ? <Icons.Sun size={14} /> : <Icons.Moon size={14} />}
      </button>
      <button
        type="button"
        className="rf-topbar-icon-btn"
        onClick={onToggleSettings}
        title={onSettings ? "Close settings" : "Settings"}
        aria-pressed={onSettings}
        style={onSettings ? { color: "var(--fg)", background: "color-mix(in oklab, var(--fg) 6%, transparent)" } : undefined}
      >
        <Icons.Settings size={14} />
      </button>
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
  title: string | null;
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

  // A real clock. This was `useMemo(() => new Date(), [threads])`, which is not
  // a clock at all — "now" only moved when the thread list changed, so every
  // relative timestamp froze at whatever it read on load and a sidebar left
  // open for an hour still said "2m ago". A minute is the resolution relTime
  // renders, so it is the right tick.
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, []);

  const rows: ChatRow[] = useMemo(() => {
    if (!threads) return [];
    return threads.map((t) => {
      const meta = (t.metadata as { title?: string; parent_thread_id?: string } | null) ?? {};
      return {
        id: t.thread_id,
        title: meta.title ?? null,
        updated: new Date(t.updated_at),
        branch: !!meta.parent_thread_id,
      };
    });
  }, [threads]);

  const filtered = useMemo(
    () => rows.filter((r) => (r.title ?? "").toLowerCase().includes(q.toLowerCase())),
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
      if (activeId === id) {
        announceNewChat();
        router.push("/chat");
      }
    } catch (e) {
      toast(String(e), "err");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <>
      <div className="rf-side-head">
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
          <h2>Chats</h2>
          <span className="sub">{threads ? `${threads.length} thread${threads.length === 1 ? "" : "s"}` : "Loading…"}</span>
        </div>
        <Link
          href="/chat"
          className="rf-new-btn"
          title="New thread"
          // The href alone is a no-op when the open thread got its URL from
          // `history.replaceState` — Chat is still mounted under the `/chat`
          // segment, so there is nothing for the router to change.
          onClick={announceNewChat}
        >
          <Icons.Plus size={12} /> New
        </Link>
      </div>
      <div className="rf-search">
        <Icons.Search size={13} />
        <input
          placeholder="Search threads…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <span className="kbdh">⌘K</span>
      </div>

      <nav className="rf-list">
        {threads === null && !error ? (
          [0, 1, 2, 3, 4].map((i) => <div key={i} className="skeleton" style={{ height: 24, marginBottom: 6 }} />)
        ) : null}
        {error ? <div style={{ padding: 12, color: "var(--err)", fontSize: 12 }}>{error}</div> : null}
        {Object.entries(groups).map(([label, items]) =>
          items.length ? (
            <div key={label} style={{ marginBottom: 12 }}>
              <div className="rf-group-head">
                <span>{label}</span>
                <span className="mono" style={{ color: "var(--fg-faint)", fontWeight: 500 }}>{items.length}</span>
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
  // A row is a link PLUS its own delete control. Nesting the button inside the
  // <Link> — which is what this was — is invalid HTML: an interactive element
  // inside an interactive element. Browsers render it, but the button is not
  // reachable as a button by keyboard or screen reader, and every handler
  // needed `preventDefault` + `stopPropagation` to stop the row navigating,
  // which was the tell. The link is now a stretched overlay sibling, so the
  // whole row is still clickable and the controls are real siblings above it.
  return (
    <div className="rf-thread-row" data-active={active}>
      <Link
        href={`/chat/${t.id}`}
        className="rf-row-hit"
        aria-label={t.title ? `Open ${t.title}` : "Open thread"}
      />
      <span className="tick">{t.branch ? <Icons.Branch size={11} /> : null}</span>
      {t.title ? (
        <span className="lbl">{t.title}</span>
      ) : (
        <span className="lbl" aria-label="Loading thread title">
          <span className="shimmer" style={{ display: "inline-block", height: 11, width: 140, verticalAlign: "middle" }} />
        </span>
      )}
      {confirming ? (
        <span
          className="rf-row-controls"
          style={{
            display: "inline-flex", gap: 4, alignItems: "center",
            background: "var(--bg-elev)", border: "1px solid color-mix(in oklab, var(--err) 40%, var(--line))",
            borderRadius: 6, padding: "2px 6px", fontSize: 11,
          }}
        >
          <button onClick={onDelete} disabled={deleting} style={{ color: "var(--err)", fontWeight: 600 }}>
            {deleting ? "…" : "Delete?"}
          </button>
          <span style={{ color: "var(--fg-subtle)" }}>·</span>
          <button onClick={onCancel} style={{ color: "var(--fg-muted)" }}>Cancel</button>
        </span>
      ) : (
        <>
          <span className="time">{relTime(t.updated, now)}</span>
          <button
            className="row-delete rf-row-controls"
            aria-label={t.title ? `Delete ${t.title}` : "Delete thread"}
            onClick={onConfirm}
          >
            <Icons.Trash size={12} />
          </button>
        </>
      )}
    </div>
  );
}

// ── AGENTS PANEL ────────────────────────────────────────────────────────────

function AgentsPanel({ activeId }: { activeId?: string }) {
  const [q, setQ] = useState("");
  const { data: agents } = useList(listAgents);

  const list = useMemo(
    () => (agents ?? []).filter((a) =>
      `${a.name} ${a.description} ${a.model}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [agents, q],
  );

  const enabled = (agents ?? []).filter((a) => a.subagent_enabled).length;

  return (
    <>
      <div className="rf-side-head">
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
          <h2>Agents</h2>
          <span className="sub">{agents ? `${enabled} on · ${agents.length} total` : "Loading…"}</span>
        </div>
        <Link href="/agents/new" className="rf-new-btn">
          <Icons.Plus size={12} /> New
        </Link>
      </div>
      <div className="rf-search">
        <Icons.Search size={13} />
        <input placeholder="Search agents…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="rf-list">
        <Link href="/agents" className="rf-mini-link">
          <Icons.Agent size={13} />
          <span>All agents</span>
          <span className="mono" style={{ marginLeft: "auto", color: "var(--fg-faint)", fontSize: 11 }}>
            {agents?.length ?? "…"}
          </span>
        </Link>
        <div className="rf-group-head">
          <span>Available</span>
          <span className="mono" style={{ color: "var(--fg-faint)", fontWeight: 500 }}>{list.length}</span>
        </div>
        {agents === null ? (
          [0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 36, margin: "4px 8px" }} />)
        ) : (
          list.map((a) => (
            <Link
              key={a.id}
              href={`/agents/${a.id}`}
              className="rf-agent-row"
              data-active={a.id === activeId}
            >
              <span className="rf-disc"><Icons.Agent size={12} /></span>
              <span className="meta">
                <span className="name">
                  {a.name}
                  {a.require_tool_approval ? <span className="rf-hitl-chip">HITL</span> : null}
                </span>
                <span className="sub">{a.model}</span>
              </span>
              <span className="rf-pip" data-state={a.subagent_enabled ? "on" : "off"} />
            </Link>
          ))
        )}
        {agents && list.length === 0 ? <EmptyHint q={q} fallback="No agents yet." /> : null}
      </div>
      <UserFoot />
    </>
  );
}

// ── SKILLS PANEL ────────────────────────────────────────────────────────────

function SkillsPanel({ activeId }: { activeId?: string }) {
  const [q, setQ] = useState("");
  const { data: skills } = useList(listSkills);

  const list = useMemo(
    () => (skills ?? []).filter((s) =>
      `${s.name} ${s.description}`.toLowerCase().includes(q.toLowerCase()),
    ),
    [skills, q],
  );

  return (
    <>
      <div className="rf-side-head">
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.15, minWidth: 0 }}>
          <h2>Skills</h2>
          <span className="sub">{skills ? `${skills.length} skill${skills.length === 1 ? "" : "s"}` : "Loading…"}</span>
        </div>
        <Link href="/skills/new" className="rf-new-btn">
          <Icons.Plus size={12} /> New
        </Link>
      </div>
      <div className="rf-search">
        <Icons.Search size={13} />
        <input placeholder="Search skills…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="rf-list">
        <Link href="/skills" className="rf-mini-link">
          <Icons.Skill size={13} />
          <span>All skills</span>
          <span className="mono" style={{ marginLeft: "auto", color: "var(--fg-faint)", fontSize: 11 }}>
            {skills?.length ?? "…"}
          </span>
        </Link>
        <div className="rf-group-head">
          <span>Available</span>
          <span className="mono" style={{ color: "var(--fg-faint)", fontWeight: 500 }}>{list.length}</span>
        </div>
        {skills === null ? (
          [0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 36, margin: "4px 8px" }} />)
        ) : (
          list.map((s) => (
            <Link
              key={s.id}
              href={`/skills/${s.id}`}
              className="rf-skill-row"
              data-active={s.id === activeId}
            >
              <span className="rf-skill-disc"><Icons.Skill size={12} /></span>
              <span className="meta">
                <span className="name">{s.name}</span>
                <span className="sub">v{s.version}</span>
              </span>
            </Link>
          ))
        )}
        {skills && list.length === 0 ? <EmptyHint q={q} fallback="No skills yet." /> : null}
      </div>
      <UserFoot />
    </>
  );
}

// ── shared bits ─────────────────────────────────────────────────────────────

function UserFoot() {
  return (
    <div className="rf-foot">
      <div style={{ display: "flex", alignItems: "center", gap: 9, minWidth: 0 }}>
        <div className="rf-avatar">ME</div>
        <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.2, minWidth: 0 }}>
          <span className="name">You</span>
          <span className="sub">solo · admin</span>
        </div>
      </div>
      <Link href="/settings" className="iconbtn" title="Settings">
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
