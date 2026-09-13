"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "@/components/ui/Toast";

/**
 * Fetch a list once on mount, surface failures as a toast.
 *
 * Six places hand-rolled the same three lines — `useState<T[] | null>(null)`,
 * a `useEffect` calling the control-plane function, `.catch(e => toast(...))`
 * — and `null` versus `[]` is what every one of them uses to tell "loading"
 * from "empty". That distinction is load-bearing for the skeletons, so it is
 * preserved rather than collapsed into a `loading` boolean.
 *
 * `reload` is returned for the pages that mutate and then re-fetch.
 */
export function useList<T>(
  fetcher: () => Promise<T[]>,
  deps: readonly unknown[] = [],
): { data: T[] | null; reload: () => void; set: (next: T[] | null) => void } {
  const [data, setData] = useState<T[] | null>(null);

  // The fetcher is almost always an inline arrow, so it cannot be a dependency
  // without re-fetching on every render. `deps` is the caller's explicit answer
  // to "when should this run again?".
  //
  // The `[]` default is a fresh array on every call — safe only because
  // useCallback compares element-by-element and two empty arrays are equal. If
  // you pass `deps`, pass a stable reference or primitives: an inline
  // `[{ id }]` is a new object each render and will re-fetch in a loop.
  const reload = useCallback(() => {
    fetcher()
      .then(setData)
      .catch((e) => toast(String(e), "err"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(reload, [reload]);

  return { data, reload, set: setData };
}
