"use client";

import type { ReactNode } from "react";

interface Props {
  label: string;
  hint?: string;
  children: ReactNode;
}

export function Field({ label, hint, children }: Props) {
  return (
    <label className="block">
      <span className="text-sm font-medium">{label}</span>
      <div className="mt-1">{children}</div>
      {hint ? <span className="mt-1 block text-xs text-muted">{hint}</span> : null}
    </label>
  );
}

export const inputCls =
  "w-full rounded-md border border-border bg-bg px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-accent";

export const buttonCls =
  "rounded-md bg-accent px-4 py-2 text-sm font-medium text-bg disabled:opacity-50";

export const ghostBtnCls =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-border/30";
