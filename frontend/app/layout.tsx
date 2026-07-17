import type { Metadata, Viewport } from "next";
import "./globals.css";
import { AdminShell } from "@/components/admin/AdminShell";
import { ToastHost } from "@/components/ui/Toast";
import { TweaksProvider } from "@/components/admin/TweaksProvider";

export const metadata: Metadata = {
  title: "Manix — Agent Harness",
  description: "Self-hosted multi-agent platform",
  applicationName: "Manix",
  manifest: "/manifest.webmanifest",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "Manix",
  },
  icons: {
    icon: [
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: [{ url: "/icons/apple-touch-icon.png", sizes: "180x180" }],
  },
};

// Next 15 keeps viewport separate from metadata. viewportFit:"cover" enables
// the env(safe-area-inset-*) values the mobile shell relies on. themeColor is
// static (see manifest.ts) — the in-app light/dark toggle can't drive it here.
export const viewport: Viewport = {
  themeColor: "#1a1a1f",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

// Inline pre-paint script: reads ``manix.tweaks`` from localStorage and
// stamps the matching data-* attributes onto <html> before the browser
// paints. Avoids the brief flash of default (dark / indigo / comfortable /
// hanken / jetbrains / bubbles) styling that would otherwise blink in on
// hard refresh for users with non-default settings.
const PRE_PAINT = `(function(){try{var t=JSON.parse(localStorage.getItem("manix.tweaks")||"{}");var h=document.documentElement;h.setAttribute("data-theme",t.theme||"dark");h.setAttribute("data-accent",t.accent||"indigo");h.setAttribute("data-density",t.density||"comfortable");h.setAttribute("data-font-sans",t.fontSans||"hanken");h.setAttribute("data-font-mono",t.fontMono||"jetbrains");h.setAttribute("data-chat",t.chat||"bubbles");}catch(e){}})();`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="en"
      data-theme="dark"
      data-accent="indigo"
      data-density="comfortable"
      data-font-sans="hanken"
      data-font-mono="jetbrains"
      data-chat="bubbles"
      suppressHydrationWarning
    >
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link
          href="https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@400;500;600;700&family=IBM+Plex+Sans:wght@400;500;600;700&family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&family=JetBrains+Mono:wght@400;500;600&display=swap"
          rel="stylesheet"
        />
        <script dangerouslySetInnerHTML={{ __html: PRE_PAINT }} />
      </head>
      <body>
        <TweaksProvider>
          <AdminShell>{children}</AdminShell>
          <ToastHost />
        </TweaksProvider>
      </body>
    </html>
  );
}
