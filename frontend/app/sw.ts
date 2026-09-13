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

// Never-cache list: everything cross-origin (the LangGraph backend + Google
// Fonts), plus same-origin API paths. Same-origin static assets still use
// defaultCache.
//
// Origin is matched rather than NEXT_PUBLIC_API_URL read: that var is inlined
// by Next's webpack pass into the app bundle, but the SW is compiled by a
// *separate* @serwist/next pass that doesn't reliably run it — so reading it
// here can silently resolve to undefined and miss the real backend on a
// production/HTTPS build.
//
// The path list exists because origin alone only holds while the backend is a
// different host, which is true of the compose setup and stops being true the
// moment this sits behind a reverse proxy serving the API from the same host —
// the obvious way to deploy it. Then every control-plane response, and worse
// every streamed run, becomes eligible for defaultCache. That failure is
// silent and reads as a stale UI, not as a caching bug.
const API_PREFIXES = ["/api/", "/harness/", "/threads", "/runs", "/assistants"];

const neverCache: RuntimeCaching = {
  matcher: ({ url }) =>
    url.origin !== self.location.origin ||
    API_PREFIXES.some((p) => url.pathname.startsWith(p)),
  handler: new NetworkOnly(),
};

const serwist = new Serwist({
  precacheEntries: self.__SW_MANIFEST,
  skipWaiting: true,
  clientsClaim: true,
  navigationPreload: true,
  // First match wins — the never-cache rule must precede defaultCache so
  // backend/streaming traffic is never handed to a caching strategy.
  runtimeCaching: [neverCache, ...defaultCache],
});

serwist.addEventListeners();
