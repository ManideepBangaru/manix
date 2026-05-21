import type { Config } from "tailwindcss";

// Tailwind is kept for legacy utility classes used by Toast and a few small
// helpers. Visual chrome lives in inline styles driven by the CSS-var design
// tokens declared in app/globals.css. Map a few familiar names so existing
// tailwind utilities (bg-bg, text-fg, border-border) continue to render with
// the new tokens.
export default {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        "bg-elev": "var(--bg-elev)",
        "bg-sunken": "var(--bg-sunken)",
        fg: "var(--fg)",
        muted: "var(--fg-muted)",
        "fg-subtle": "var(--fg-subtle)",
        accent: "var(--accent)",
        "accent-fg": "var(--accent-fg)",
        border: "var(--border)",
        "border-soft": "var(--border-soft)",
        ok: "var(--ok)",
        warn: "var(--warn)",
        err: "var(--err)",
      },
    },
  },
  plugins: [],
} satisfies Config;
