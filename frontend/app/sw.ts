import { defaultCache } from "@serwist/next/worker";
import type { PrecacheEntry, RuntimeCaching, SerwistGlobalConfig } from "serwist";
import { NetworkOnly, Serwist } from "serwist";

// ─────────────────────────────────────────────────────────────
// Manix service worker (Serwist v9)
//
// Scope of this SW is intentionally narrow:
//   • Precache the static app shell only (self.__SW_MANIFEST, injected at
//     build by @serwist/next). No offline chat caching — this is a live app
//     against a cross-origin backend.
//   • All cross-origin traffic is NetworkOnly. The LangGraph backend runs over
//     the SDK's SSE/streaming responses (fetch cache:"no-store") and control-
//     plane calls — a SW that buffers or caches a streamed response BREAKS live
//     chat, so backend requests must pass straight through, untouched.
// ─────────────────────────────────────────────────────────────

declare global {
  interface WorkerGlobalScope extends SerwistGlobalConfig {
    __SW_MANIFEST: (PrecacheEntry | string)[] | undefined;
  }
}

declare const self: ServiceWorkerGlobalScope;

// Route every cross-origin request (the LangGraph backend + Google Fonts)
// network-only. We match on origin rather than reading NEXT_PUBLIC_API_URL:
// that var is inlined by Next's webpack pass into the app bundle, but the SW is
// compiled by a *separate* @serwist/next pass that doesn't reliably run it — so
// reading it here can silently resolve to undefined and miss the real backend
// on a production/HTTPS build. Same-origin static assets still use defaultCache.
const crossOriginNetworkOnly: RuntimeCaching = {
  matcher: ({ url }) => url.origin !== self.location.origin,
  handler: new NetworkOnly(),
};

const serwist = new Serwist({
  precacheEntries: self.__SW_MANIFEST,
  skipWaiting: true,
  clientsClaim: true,
  navigationPreload: true,
  // First match wins — the cross-origin rule must precede defaultCache so
  // backend/streaming traffic is never handed to a caching strategy.
  runtimeCaching: [crossOriginNetworkOnly, ...defaultCache],
});

serwist.addEventListeners();
