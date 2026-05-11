"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { CSSProperties } from "react";
import { Icons } from "./icons";

const ITEMS = [
  { href: "/chat", label: "Chat", icon: Icons.Chat, match: (p: string) => p === "/" || p.startsWith("/chat") },
  { href: "/agents", label: "Agents", icon: Icons.Agent, match: (p: string) => p.startsWith("/agents") },
  { href: "/skills", label: "Skills", icon: Icons.Skill, match: (p: string) => p.startsWith("/skills") },
  { href: "/settings", label: "Settings", icon: Icons.Settings, match: (p: string) => p.startsWith("/settings") },
] as const;

export function SideRail() {
  const path = usePathname() ?? "/";
  return (
    <nav style={Sh.rail}>
      <div style={Sh.logo}>M</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 8 }}>
        {ITEMS.map((it) => {
          const active = it.match(path);
          const Icon = it.icon;
          return (
            <Link
              key={it.href}
              href={it.href}
              title={it.label}
              style={{ ...Sh.btn, ...(active ? Sh.btnActive : null) }}
            >
              <Icon size={17} />
              <span style={Sh.label}>{it.label}</span>
            </Link>
          );
        })}
      </div>
      <div style={{ flex: 1 }} />
      <button style={{ ...Sh.btn, color: "var(--fg-subtle)" }} title="Help">
        <Icons.Sparkle size={16} />
      </button>
    </nav>
  );
}

const Sh: Record<string, CSSProperties> = {
  rail: {
    width: 64,
    flexShrink: 0,
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    padding: "14px 0",
    background: "var(--bg-sunken)",
    borderRight: "1px solid var(--border-soft)",
  },
  logo: {
    width: 30,
    height: 30,
    borderRadius: 8,
    background: "var(--accent)",
    color: "var(--accent-fg)",
    display: "grid",
    placeItems: "center",
    fontWeight: 700,
    fontSize: 15,
    boxShadow: "inset 0 -2px 0 color-mix(in oklab, black 18%, transparent)",
  },
  btn: {
    width: 44,
    height: 44,
    borderRadius: 10,
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: 2,
    color: "var(--fg-subtle)",
    fontSize: 10,
    transition: "color .12s, background .12s",
  },
  btnActive: {
    color: "var(--fg)",
    background: "var(--bg-elev)",
    boxShadow: "inset 0 0 0 1px var(--border)",
  },
  label: { fontSize: 9.5, letterSpacing: 0.1 },
};
