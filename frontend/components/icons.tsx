import type { CSSProperties, ReactNode } from "react";

interface IconProps {
  size?: number;
  stroke?: number;
  fill?: string;
  style?: CSSProperties;
  className?: string;
}

function Svg({ size = 16, stroke = 1.75, fill = "none", style, className, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill={fill}
      stroke="currentColor"
      strokeWidth={stroke}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={style}
      className={className}
    >
      {children}
    </svg>
  );
}

export const Icons = {
  Chat: (p: IconProps) => <Svg {...p}><path d="M21 12a8 8 0 0 1-11.6 7.1L4 21l1.9-5.4A8 8 0 1 1 21 12z" /></Svg>,
  Agent: (p: IconProps) => <Svg {...p}><circle cx="12" cy="8" r="3.2" /><path d="M5 21a7 7 0 0 1 14 0" /></Svg>,
  Skill: (p: IconProps) => <Svg {...p}><path d="M4 7h16" /><path d="M4 12h16" /><path d="M4 17h10" /></Svg>,
  Settings: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="2.6" />
      <path d="M19.4 12a7.4 7.4 0 0 0-.1-1.3l2-1.6-2-3.4-2.4.7a7.4 7.4 0 0 0-2.2-1.3L14.3 3h-4l-.4 2a7.4 7.4 0 0 0-2.2 1.3L5.3 5.7l-2 3.4 2 1.6A7.4 7.4 0 0 0 5.2 12c0 .4 0 .9.1 1.3l-2 1.6 2 3.4 2.4-.7c.7.5 1.4 1 2.2 1.3l.4 2h4l.4-2c.8-.3 1.5-.8 2.2-1.3l2.4.7 2-3.4-2-1.6c.1-.4.1-.9.1-1.3z" />
    </Svg>
  ),
  Plus: (p: IconProps) => <Svg {...p}><path d="M12 5v14" /><path d="M5 12h14" /></Svg>,
  Send: (p: IconProps) => <Svg {...p}><path d="M3 12l18-8-8 18-2-8-8-2z" /></Svg>,
  Trash: (p: IconProps) => (
    <Svg {...p}>
      <path d="M3 6h18" />
      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
      <path d="M10 11v6" /><path d="M14 11v6" />
    </Svg>
  ),
  Edit: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z" />
    </Svg>
  ),
  Branch: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="6" cy="5" r="2" />
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="12" r="2" />
      <path d="M6 7v10" />
      <path d="M6 12c0 3 2 4 6 4" />
    </Svg>
  ),
  Chevron: (p: IconProps) => <Svg {...p}><path d="M9 6l6 6-6 6" /></Svg>,
  ChevronD: (p: IconProps) => <Svg {...p}><path d="M6 9l6 6 6-6" /></Svg>,
  Check: (p: IconProps) => <Svg {...p}><path d="M20 6L9 17l-5-5" /></Svg>,
  X: (p: IconProps) => <Svg {...p}><path d="M18 6L6 18" /><path d="M6 6l12 12" /></Svg>,
  Search: (p: IconProps) => <Svg {...p}><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" /></Svg>,
  Sparkle: (p: IconProps) => <Svg {...p}><path d="M12 3l1.6 4.6L18 9l-4.4 1.4L12 15l-1.6-4.6L6 9l4.4-1.4L12 3z" /></Svg>,
  Bolt: (p: IconProps) => <Svg {...p}><path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z" /></Svg>,
  Tool: (p: IconProps) => <Svg {...p}><path d="M14.7 6.3a4 4 0 0 1 5 5l-3 .8-2.8-2.8.8-3zm-1.6 4.4L4 19.8 6.2 22l9.1-9.1" /></Svg>,
  Dots: (p: IconProps) => <Svg {...p}><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></Svg>,
  Paper: (p: IconProps) => (
    <Svg {...p}>
      <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" />
      <path d="M14 3v6h6" />
    </Svg>
  ),
  Clip: (p: IconProps) => <Svg {...p}><path d="M21 12.5l-8.5 8.5a5.5 5.5 0 1 1-7.8-7.8L13 4.7a3.7 3.7 0 1 1 5.2 5.2L9.6 18.5a1.8 1.8 0 1 1-2.6-2.6l7.8-7.8" /></Svg>,
  Copy: (p: IconProps) => (
    <Svg {...p}>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a2 2 0 0 1 2-2h10" />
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
  Shield: (p: IconProps) => <Svg {...p}><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" /></Svg>,
  Sidebar: (p: IconProps) => <Svg {...p}><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></Svg>,
  Dot: ({ size = 8, color = "currentColor" }: { size?: number; color?: string }) => (
    <span style={{ display: "inline-block", width: size, height: size, borderRadius: 999, background: color }} />
  ),
};
