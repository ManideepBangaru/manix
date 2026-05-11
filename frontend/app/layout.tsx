import type { Metadata } from "next";
import "./globals.css";
import { ToastHost } from "@/components/ui/Toast";
import { SideRail } from "@/components/shell/SideRail";

export const metadata: Metadata = {
  title: "Manix — Agent Harness",
  description: "Self-hosted multi-agent platform",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="en"
      data-theme="dark"
      data-palette="warm"
      data-accent="purple"
      data-density="comfortable"
      data-chat="bubbles"
    >
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link
          href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap"
          rel="stylesheet"
        />
      </head>
      <body>
        <div style={{ display: "flex", height: "100vh", overflow: "hidden" }}>
          <SideRail />
          <main style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", background: "var(--bg)" }}>
            {children}
          </main>
        </div>
        <ToastHost />
      </body>
    </html>
  );
}
