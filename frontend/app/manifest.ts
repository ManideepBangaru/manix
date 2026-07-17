import type { MetadataRoute } from "next";

// PWA manifest — served by Next at /manifest.webmanifest (referenced from
// the root layout's metadata export). Colors are static: theme_color follows
// the dark-theme --bg / indigo accent, since the in-app light/dark toggle
// (TweaksProvider) can't drive a build-time manifest value.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Manix — Agent Harness",
    short_name: "Manix",
    description: "Self-hosted multi-agent platform",
    start_url: "/chat",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#1a1a1f",
    theme_color: "#1a1a1f",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
