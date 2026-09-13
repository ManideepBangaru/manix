"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Icons } from "@/components/icons";
import { announceNewChat } from "@/lib/chat-nav";
import { listAgents, listSkills, listThreads, type Agent, type Skill, type ThreadSummary } from "@/lib/control-plane";
import { useTweaks } from "@/components/admin/TweaksProvider";

interface PaletteItem {
  key: string;
  name: string;
  sub?: string;
  icon: ReactNode;
  kbd?: string[];
  onPick: () => void;
}

interface Group { label: string; items: PaletteItem[] }

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const { tweaks, setTweak } = useTweaks();
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [skills, setSkills] = useState<Skill[]>([]);

  useEffect(() => {
    if (!open) return;
    setQ("");
    setSel(0);
    const id = setTimeout(() => inputRef.current?.focus(), 30);
    return () => clearTimeout(id);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    listThreads().then(setThreads).catch(() => { /* swallow */ });
    listAgents().then(setAgents).catch(() => { /* swallow */ });
    listSkills().then(setSkills).catch(() => { /* swallow */ });
  }, [open]);

  const groups: Group[] = useMemo(() => {
    const out: Group[] = [];

    if (threads.length > 0) {
      out.push({
        label: "Recent",
        items: threads.slice(0, 4).map((t) => {
          const meta = (t.metadata as { title?: string; parent_thread_id?: string } | null) ?? {};
          const isBranch = !!meta.parent_thread_id;
          return {
            key: `t:${t.thread_id}`,
            name: meta.title ?? t.thread_id.slice(0, 8),
            sub: isBranch ? "branch" : "thread",
            icon: isBranch ? <Icons.Branch size={12} /> : <Icons.Chat size={12} />,
            onPick: () => router.push(`/chat/${t.thread_id}`),
          };
        }),
      });
    }

    if (agents.length > 0) {
      out.push({
        label: "Agents",
        items: agents.map((a) => ({
          key: `a:${a.id}`,
          name: a.name,
          sub: a.model,
          icon: <Icons.Agent size={12} />,
          onPick: () => router.push(`/agents/${a.id}`),
        })),
      });
    }

    if (skills.length > 0) {
      out.push({
        label: "Skills",
        items: skills.map((s) => ({
          key: `s:${s.id}`,
          name: s.name,
          sub: `v${s.version}`,
          icon: <Icons.Skill size={12} />,
          onPick: () => router.push(`/skills/${s.id}`),
        })),
      });
    }

    out.push({
      label: "Actions",
      items: [
        { key: "new-chat", name: "New chat", sub: "Start a fresh thread", icon: <Icons.Plus size={12} />, kbd: ["⌘", "N"], onPick: () => { announceNewChat(); router.push("/chat"); } },
        { key: "new-agent", name: "New agent", sub: "Configure a subagent", icon: <Icons.Agent size={12} />, onPick: () => router.push("/agents/new") },
        { key: "new-skill", name: "New skill", sub: "Bundle of files + prompt", icon: <Icons.Skill size={12} />, onPick: () => router.push("/skills/new") },
        {
          key: "toggle-theme",
          name: "Toggle theme",
          sub: tweaks.theme === "dark" ? "Switch to light" : "Switch to dark",
          icon: tweaks.theme === "dark" ? <Icons.Sun size={12} /> : <Icons.Moon size={12} />,
          kbd: ["⌘", "⇧", "T"],
          onPick: () => setTweak("theme", tweaks.theme === "dark" ? "light" : "dark"),
        },
        { key: "open-settings", name: "Open settings", sub: "Theme, density, defaults", icon: <Icons.Settings size={12} />, onPick: () => router.push("/settings") },
      ],
    });

    if (!q.trim()) return out;
    const ql = q.toLowerCase();
    return out
      .map((g) => ({ ...g, items: g.items.filter((it) => `${it.name} ${it.sub ?? ""}`.toLowerCase().includes(ql)) }))
      .filter((g) => g.items.length > 0);
  }, [q, threads, agents, skills, tweaks.theme, router, setTweak]);

  const flat = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const clampedSel = Math.min(Math.max(sel, 0), Math.max(0, flat.length - 1));

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") { e.preventDefault(); onClose(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, flat.length - 1)); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
      else if (e.key === "Enter") { e.preventDefault(); flat[clampedSel]?.onPick(); onClose(); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, flat, clampedSel, onClose]);

  if (!open) return null;

  let idx = -1;
  return (
    <div className="rf-palette-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="rf-palette">
        <div className="rf-palette-search">
          <Icons.Search size={15} color="var(--fg-subtle)" />
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => { setQ(e.target.value); setSel(0); }}
            placeholder="Search threads, agents, skills, run a command…"
          />
          <span className="tag">⌘K</span>
        </div>
        <div className="rf-palette-list">
          {groups.length === 0 ? (
            <div style={{ padding: "28px 12px", textAlign: "center", color: "var(--fg-subtle)", fontSize: 13 }}>
              Nothing matches <span className="mono">&ldquo;{q}&rdquo;</span>.<br />
              <span style={{ fontSize: 12, color: "var(--fg-faint)" }}>Try a different query, or hit <kbd>Esc</kbd> to dismiss.</span>
            </div>
          ) : groups.map((g) => (
            <div key={g.label}>
              <div className="rf-palette-group">{g.label}</div>
              {g.items.map((it) => {
                idx++;
                const isSel = idx === clampedSel;
                const myIdx = idx;
                return (
                  <div
                    key={it.key}
                    className="rf-palette-row"
                    data-sel={isSel}
                    onMouseMove={() => setSel(myIdx)}
                    onClick={() => { it.onPick(); onClose(); }}
                  >
                    <span className="ic">{it.icon}</span>
                    <div style={{ display: "flex", flexDirection: "column", lineHeight: 1.25 }}>
                      <span className="name">{it.name}</span>
                      {it.sub ? <span className="sub">{it.sub}</span> : null}
                    </div>
                    {it.kbd ? <span className="kbds">{it.kbd.map((k, i) => <kbd key={i}>{k}</kbd>)}</span> : null}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        <div className="rf-palette-foot">
          <span className="kbd-grp"><kbd>↑</kbd><kbd>↓</kbd> navigate</span>
          <span className="kbd-grp"><kbd>⏎</kbd> open</span>
          <span className="kbd-grp"><kbd>Esc</kbd> dismiss</span>
          <span className="grow" />
          <span style={{ color: "var(--fg-faint)" }}>{flat.length} result{flat.length === 1 ? "" : "s"}</span>
        </div>
      </div>
    </div>
  );
}
