"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

export type Theme = "dark" | "light";
export type Accent = "indigo" | "purple" | "emerald" | "amber" | "rose";
export type Density = "compact" | "comfortable" | "spacious";
export type FontSans = "hanken" | "ibm" | "dm" | "manrope";
export type FontMono = "jetbrains" | "ibm";
export type ChatStyle = "bubbles" | "flat";

export interface Tweaks {
  theme: Theme;
  accent: Accent;
  density: Density;
  fontSans: FontSans;
  fontMono: FontMono;
  chat: ChatStyle;
}

export const DEFAULT_TWEAKS: Tweaks = {
  theme: "dark",
  accent: "indigo",
  density: "comfortable",
  fontSans: "hanken",
  fontMono: "jetbrains",
  chat: "bubbles",
};

const STORAGE_KEY = "manix.tweaks";

interface TweaksContext {
  tweaks: Tweaks;
  setTweak: <K extends keyof Tweaks>(k: K, v: Tweaks[K]) => void;
  reset: () => void;
}

const Ctx = createContext<TweaksContext | null>(null);

function readStored(): Tweaks {
  if (typeof window === "undefined") return DEFAULT_TWEAKS;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_TWEAKS;
    const parsed = JSON.parse(raw) as Partial<Tweaks>;
    return { ...DEFAULT_TWEAKS, ...parsed };
  } catch {
    return DEFAULT_TWEAKS;
  }
}

function applyToDom(t: Tweaks) {
  const h = document.documentElement;
  h.setAttribute("data-theme", t.theme);
  h.setAttribute("data-accent", t.accent);
  h.setAttribute("data-density", t.density);
  h.setAttribute("data-font-sans", t.fontSans);
  h.setAttribute("data-font-mono", t.fontMono);
  h.setAttribute("data-chat", t.chat);
}

export function TweaksProvider({ children }: { children: ReactNode }) {
  // Start from defaults to avoid hydration mismatch — the pre-paint script
  // in <head> has already stamped the right data-attrs on <html> before
  // first paint, so the brief render against defaults is never seen.
  const [tweaks, setTweaks] = useState<Tweaks>(DEFAULT_TWEAKS);

  useEffect(() => {
    const stored = readStored();
    setTweaks(stored);
    applyToDom(stored);
  }, []);

  const setTweak = useCallback(<K extends keyof Tweaks>(k: K, v: Tweaks[K]) => {
    setTweaks((prev) => {
      const next = { ...prev, [k]: v };
      try { window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next)); } catch { /* noop */ }
      applyToDom(next);
      return next;
    });
  }, []);

  const reset = useCallback(() => {
    setTweaks(DEFAULT_TWEAKS);
    try { window.localStorage.removeItem(STORAGE_KEY); } catch { /* noop */ }
    applyToDom(DEFAULT_TWEAKS);
  }, []);

  return <Ctx.Provider value={{ tweaks, setTweak, reset }}>{children}</Ctx.Provider>;
}

export function useTweaks(): TweaksContext {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useTweaks must be used inside <TweaksProvider>");
  return ctx;
}
