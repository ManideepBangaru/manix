"use client";

import type { Route } from "next";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

const NAV: { href: Route; label: string }[] = [
  { href: "/chat", label: "Chat" },
  { href: "/agents", label: "Agents" },
  { href: "/skills", label: "Skills" },
  { href: "/settings", label: "Settings" },
];

export function AdminShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  return (
    <div className="flex h-screen flex-col">
      <header className="flex items-center gap-1 border-b border-border bg-bg px-4 py-2">
        <span className="mr-4 text-sm font-semibold">Manix</span>
        {NAV.map((n) => {
          const active = path === n.href || path.startsWith(n.href + "/");
          return (
            <Link
              key={n.href}
              href={n.href}
              className={`rounded-md px-2.5 py-1 text-sm ${
                active ? "bg-border/60 text-fg" : "text-muted hover:bg-border/30"
              }`}
            >
              {n.label}
            </Link>
          );
        })}
      </header>
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl px-6 py-6">{children}</div>
      </div>
    </div>
  );
}
