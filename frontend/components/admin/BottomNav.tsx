"use client";

import Link from "next/link";
import type { ComponentType } from "react";
import { Icons } from "@/components/icons";
import { announceNewChat } from "@/lib/chat-nav";

type Section = "chat" | "agents" | "skills" | "settings";

interface Tab {
  section: Section;
  href: "/chat" | "/agents" | "/skills" | "/settings";
  label: string;
  Icon: ComponentType<{ size?: number }>;
}

const TABS: Tab[] = [
  { section: "chat", href: "/chat", label: "Chat", Icon: Icons.Chat },
  { section: "agents", href: "/agents", label: "Agents", Icon: Icons.Agent },
  { section: "skills", href: "/skills", label: "Skills", Icon: Icons.Skill },
  { section: "settings", href: "/settings", label: "Settings", Icon: Icons.Settings },
];

/**
 * Mobile bottom tab bar — the primary navigation on phones, a 1:1 translation
 * of the desktop rail's four sections. Rendered only on mobile by AdminShell,
 * and hidden on the active chat thread (where the composer docks instead).
 */
export function BottomNav({ activeSection }: { activeSection: Section | null }) {
  return (
    <nav className="rf-bottomnav" aria-label="Primary">
      {TABS.map(({ section, href, label, Icon }) => (
        <Link
          key={section}
          href={href}
          className="rf-bottomnav-tab"
          data-active={activeSection === section}
          // The Chat tab is a <Link href="/chat"> like the logo, and hits the
          // same stale-tree no-op on a replaceState'd thread.
          onClick={section === "chat" ? announceNewChat : undefined}
          aria-current={activeSection === section ? "page" : undefined}
        >
          <Icon size={20} />
          <span className="lbl">{label}</span>
        </Link>
      ))}
    </nav>
  );
}
