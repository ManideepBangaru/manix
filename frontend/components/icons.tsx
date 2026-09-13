import type { CSSProperties, ReactNode } from "react";

interface IconProps {
  size?: number;
  stroke?: number;
  fill?: string;
  style?: CSSProperties;
  className?: string;
  color?: string;
}

function Svg({ size = 16, stroke = 1.6, fill = "none", style, className, color, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill={fill}
      stroke={color ?? "currentColor"}
      strokeWidth={stroke}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={{ display: "inline-block", flexShrink: 0, ...style }}
      className={className}
    >
      {children}
    </svg>
  );
}

export const Icons = {
  Chat: (p: IconProps) => <Svg {...p}><path d="M3 12c0-4 3.5-7 9-7s9 3 9 7-3.5 7-9 7c-1.2 0-2.4-.15-3.5-.45L3 21l1.6-4C3.6 15.6 3 13.86 3 12Z" /></Svg>,
  Agent: (p: IconProps) => <Svg {...p}><circle cx="12" cy="8.5" r="3.5" /><path d="M4.5 20.5c0-3.5 3.5-6 7.5-6s7.5 2.5 7.5 6" /></Svg>,
  Skill: (p: IconProps) => <Svg {...p}><path d="M8 4h8l4 5-8 11L4 9l4-5Z" /><path d="M8 4l4 5 4-5" /><path d="M4 9h16" /></Svg>,
  Settings: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.11-1.55 1.7 1.7 0 0 0-1.87.34l-.06.06A2 2 0 1 1 4.17 16.93l.06-.06A1.7 1.7 0 0 0 4.57 15a1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.64 8.91 1.7 1.7 0 0 0 4.3 7.04l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34h.01A1.7 1.7 0 0 0 10 3v-.09a2 2 0 1 1 4 0V3a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.55 1Z" />
    </Svg>
  ),
  Plus: (p: IconProps) => <Svg {...p}><path d="M12 5v14" /><path d="M5 12h14" /></Svg>,
  Send: (p: IconProps) => <Svg {...p}><path d="M5 12 19 5l-4 14-3-6-7-1Z" /></Svg>,
  Square: (p: IconProps) => <Svg {...p}><rect x="6" y="6" width="12" height="12" rx="2" /></Svg>,
  Trash: (p: IconProps) => (
    <Svg {...p}>
      <path d="M4 7h16" />
      <path d="M9 7V4h6v3" />
      <path d="M6 7l1 13h10l1-13" />
    </Svg>
  ),
  Edit: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5Z" />
    </Svg>
  ),
  Branch: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="6" cy="6" r="2.2" />
      <circle cx="6" cy="18" r="2.2" />
      <circle cx="18" cy="8" r="2.2" />
      <path d="M6 8v8" />
      <path d="M6 14c0-4 3-6 6-6h4" />
    </Svg>
  ),
  Chevron: (p: IconProps) => <Svg {...p}><path d="m9 6 6 6-6 6" /></Svg>,
  ChevronD: (p: IconProps) => <Svg {...p}><path d="m6 9 6 6 6-6" /></Svg>,
  Check: (p: IconProps) => <Svg {...p}><path d="M5 12.5 10 17.5 19.5 7" /></Svg>,
  X: (p: IconProps) => <Svg {...p}><path d="M6 6l12 12" /><path d="M18 6 6 18" /></Svg>,
  Search: (p: IconProps) => <Svg {...p}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></Svg>,
  Sparkle: (p: IconProps) => <Svg {...p}><path d="M12 3v4" /><path d="M12 17v4" /><path d="M3 12h4" /><path d="M17 12h4" /><path d="M5.5 5.5l2.5 2.5" /><path d="M16 16l2.5 2.5" /><path d="M5.5 18.5 8 16" /><path d="M16 8l2.5-2.5" /></Svg>,
  Bolt: (p: IconProps) => <Svg {...p}><path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z" /></Svg>,
  Tool: (p: IconProps) => <Svg {...p}><path d="M14.7 6.3a3 3 0 0 0 4 4l-9.4 9.4-4-4 9.4-9.4Z" /><path d="M3 21l2.3-2.3" /></Svg>,
  Dots: (p: IconProps) => <Svg {...p}><circle cx="5" cy="12" r="1.2" /><circle cx="12" cy="12" r="1.2" /><circle cx="19" cy="12" r="1.2" /></Svg>,
  Paper: (p: IconProps) => (
    <Svg {...p}>
      <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Z" />
      <path d="M14 3v6h6" />
      <path d="M8 13h8" />
      <path d="M8 17h6" />
    </Svg>
  ),
  Folder: (p: IconProps) => <Svg {...p}><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" /></Svg>,
  Clip: (p: IconProps) => <Svg {...p}><path d="M21 11.5 12 20a5 5 0 0 1-7-7l9-9a3.5 3.5 0 0 1 5 5l-9 9a2 2 0 0 1-3-3l8-8" /></Svg>,
  Copy: (p: IconProps) => (
    <Svg {...p}>
      <rect x="8" y="8" width="12" height="12" rx="2" />
      <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
    </Svg>
  ),
  Refresh: (p: IconProps) => (
    <Svg {...p}>
      <path d="M3 12a9 9 0 0 1 15-6.7L21 8" />
      <path d="M21 3v5h-5" />
      <path d="M21 12a9 9 0 0 1-15 6.7L3 16" />
      <path d="M3 21v-5h5" />
    </Svg>
  ),
  Shield: (p: IconProps) => <Svg {...p}><path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6l-8-3Z" /></Svg>,
  AlertTri: (p: IconProps) => <Svg {...p}><path d="M12 3 2 20h20L12 3Z" /><path d="M12 10v5" /><path d="M12 18v.5" /></Svg>,
  Warn: (p: IconProps) => <Svg {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7v6" /><path d="M12 16v.5" /></Svg>,
  Sidebar: (p: IconProps) => <Svg {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></Svg>,
  Cmd: (p: IconProps) => <Svg {...p}><path d="M9 6a3 3 0 1 0 0 6h6a3 3 0 1 0 0-6" /><path d="M9 18a3 3 0 1 1 0-6h6a3 3 0 1 1 0 6" /><path d="M9 6v12" /><path d="M15 6v12" /></Svg>,
  Stack: (p: IconProps) => <Svg {...p}><path d="M12 3 3 8l9 5 9-5-9-5Z" /><path d="M3 13l9 5 9-5" /><path d="M3 18l9 5 9-5" /></Svg>,
  Sun: (p: IconProps) => <Svg {...p}><circle cx="12" cy="12" r="4" /><path d="M12 2v2" /><path d="M12 20v2" /><path d="M4 12H2" /><path d="M22 12h-2" /><path d="M5 5l1.5 1.5" /><path d="M17.5 17.5 19 19" /><path d="M19 5l-1.5 1.5" /><path d="M6.5 17.5 5 19" /></Svg>,
  Moon: (p: IconProps) => <Svg {...p}><path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10Z" /></Svg>,
  Eye: (p: IconProps) => <Svg {...p}><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7Z" /><circle cx="12" cy="12" r="3" /></Svg>,
  Play: (p: IconProps) => <Svg {...p}><path d="M6 4l14 8-14 8V4Z" /></Svg>,
  Stop: (p: IconProps) => <Svg {...p}><rect x="6" y="6" width="12" height="12" rx="1.5" /></Svg>,
  Enter: (p: IconProps) => <Svg {...p}><path d="M19 7v6H6" /><path d="M10 9l-4 4 4 4" /></Svg>,
  Dot: ({ size = 8, color = "currentColor", style }: { size?: number; color?: string; style?: CSSProperties }) => (
    <span style={{ display: "inline-block", width: size, height: size, borderRadius: 999, background: color, flexShrink: 0, ...style }} />
  ),
};
