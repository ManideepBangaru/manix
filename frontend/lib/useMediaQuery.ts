import { useCallback, useSyncExternalStore } from "react";

// Hydration-safe media-query hook. AdminShell is a client component but is
// still SSR'd under reactStrictMode, so a naive matchMedia read would differ
// between server and client and trip a hydration mismatch. useSyncExternalStore
// gives React a fixed server snapshot (desktop) and a live client snapshot that
// subscribes to matchMedia changes. The tradeoff: a phone may flash the desktop
// frame for one paint before the effect corrects it — the same tradeoff the
// pre-paint theme script in the root layout already accepts.

const MOBILE_QUERY = "(max-width: 767px)";

const _mqlCache = new Map<string, MediaQueryList>();

function mediaQueryList(query: string): MediaQueryList {
  let mql = _mqlCache.get(query);
  if (!mql) {
    mql = window.matchMedia(query);
    _mqlCache.set(query, mql);
  }
  return mql;
}

export function useMediaQuery(query: string): boolean {
  // Stable per-query subscribe/getSnapshot so useSyncExternalStore doesn't tear
  // down and re-add the matchMedia listener on every render (this hook runs in
  // every MessageBubble — a long thread would otherwise churn N listeners/render).
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (typeof window === "undefined") return () => {};
      const mql = mediaQueryList(query);
      mql.addEventListener("change", onChange);
      return () => mql.removeEventListener("change", onChange);
    },
    [query],
  );

  // Reuse one MediaQueryList per query. `getSnapshot` is called on every
  // render of every consumer — allocating a fresh matchMedia each time meant N
  // allocations per stream tick on a long thread.
  const getSnapshot = useCallback(() => mediaQueryList(query).matches, [query]);

  return useSyncExternalStore(
    subscribe,
    getSnapshot,
    () => false, // server snapshot — assume desktop
  );
}

/** True when the viewport is phone-sized (≤767px). Desktop on the server. */
export function useIsMobile(): boolean {
  return useMediaQuery(MOBILE_QUERY);
}
