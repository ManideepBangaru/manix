"use client";

import { useState } from "react";
import { Icons } from "@/components/icons";

export interface AskUserOption {
  id: string;
  label: string;
  value: string;
}

export interface AskUserPayload {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  question: string;
  options: AskUserOption[];
  allow_other: boolean;
  multi_select: boolean;
  rationale?: string;
}

export type AskUserResume = { selected: string[]; other?: string };

interface Props {
  payload: AskUserPayload;
  onResume: (decision: AskUserResume) => void;
  preview?: boolean;
}

const SKIP_ID = "__skip__";
const OTHER_ID = "other";

export function AskUserCard({ payload, onResume, preview }: Props) {
  const [selected, setSelected] = useState<string[]>([]);
  const [otherMode, setOtherMode] = useState(false);
  const [otherText, setOtherText] = useState("");
  const [busy, setBusy] = useState(false);

  function toggle(id: string) {
    if (preview || busy) return;
    if (id === OTHER_ID) {
      if (payload.multi_select) {
        setOtherMode((on) => {
          const nextOn = !on;
          setSelected((s) => (nextOn ? (s.includes(OTHER_ID) ? s : [...s, OTHER_ID]) : s.filter((x) => x !== OTHER_ID)));
          if (!nextOn) setOtherText("");
          return nextOn;
        });
      } else {
        setOtherMode(true);
        setSelected([OTHER_ID]);
      }
      return;
    }
    if (payload.multi_select) {
      setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
    } else {
      if (otherMode) {
        setOtherMode(false);
        setOtherText("");
      }
      setSelected([id]);
      submit([id], undefined);
    }
  }

  function submit(sel: string[], other: string | undefined) {
    if (preview || busy) return;
    setBusy(true);
    try {
      const out: AskUserResume = other != null ? { selected: sel, other } : { selected: sel };
      onResume(out);
    } finally {
      setBusy(false);
    }
  }

  function submitOther() {
    const t = otherText.trim();
    if (!t) return;
    submit([OTHER_ID], t);
  }

  function submitMulti() {
    if (selected.length === 0) return;
    if (otherMode && !otherText.trim()) return;
    const otherPayload = otherMode ? otherText.trim() : undefined;
    submit(selected, otherPayload);
  }

  function skip() { submit([SKIP_ID], undefined); }

  const chosen = (id: string) => selected.includes(id);

  return (
    <div className="rf-askuser slide-up">
      <div className="rf-askuser-head">
        <span className="rf-askuser-glyph"><Icons.Sparkle size={15} /></span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="rf-askuser-title">{payload.question}</div>
          {payload.rationale ? <div className="rf-askuser-sub">{payload.rationale}</div> : null}
          <div className="rf-askuser-meta">
            <span className="pip">{preview ? "PREVIEW" : payload.multi_select ? "MULTI" : "ASK"}</span>
            <span>{payload.agent}</span>
            <span style={{ color: "var(--fg-faint)" }}>·</span>
            <span>{payload.multi_select ? "pick one or more" : "pick one"}</span>
          </div>
        </div>
      </div>

      <div className="rf-askuser-chips">
        {payload.options.map((opt, i) => (
          <button
            key={opt.id}
            type="button"
            className="rf-askuser-chip"
            data-active={chosen(opt.id)}
            onClick={() => toggle(opt.id)}
            disabled={busy || preview}
            aria-pressed={chosen(opt.id)}
          >
            <span className="nu">{String.fromCharCode(65 + i)}</span>
            <span>{opt.label}</span>
          </button>
        ))}

        {payload.allow_other ? (
          otherMode ? (
            <div className="rf-askuser-other-wrap">
              <input
                autoFocus
                type="text"
                className="rf-askuser-other-input"
                value={otherText}
                onChange={(e) => setOtherText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    if (payload.multi_select) submitMulti();
                    else submitOther();
                  }
                  if (e.key === "Escape") {
                    e.preventDefault();
                    setOtherMode(false);
                    setOtherText("");
                    if (!payload.multi_select) setSelected([]);
                    else setSelected((s) => s.filter((x) => x !== OTHER_ID));
                  }
                }}
                placeholder={payload.multi_select ? "Type another answer (then Submit)…" : "Type a custom answer…"}
                disabled={busy || preview}
                maxLength={500}
              />
              {!payload.multi_select ? (
                <button
                  type="button"
                  className="rf-askuser-other-send"
                  onClick={submitOther}
                  disabled={busy || preview || !otherText.trim()}
                  aria-label="Send custom answer"
                >
                  <Icons.Check size={13} />
                </button>
              ) : null}
            </div>
          ) : (
            <button
              type="button"
              className="rf-askuser-chip"
              data-active={chosen(OTHER_ID)}
              onClick={() => toggle(OTHER_ID)}
              disabled={busy || preview}
            >
              <span className="nu">+</span>
              <span>Other…</span>
            </button>
          )
        ) : null}
      </div>

      <div className="rf-askuser-actions">
        <span className="hint">
          {payload.options.slice(0, 3).map((_, i) => (
            <kbd key={i}>{String.fromCharCode(65 + i)}</kbd>
          ))}
          {" "}to pick · <kbd>Esc</kbd> to skip
        </span>
        <span style={{ flex: 1 }} />
        <button className="rf-ghost-btn" onClick={skip} disabled={busy || preview}>Skip</button>
        {payload.multi_select ? (
          <button
            className="rf-primary-btn"
            onClick={submitMulti}
            disabled={busy || preview || selected.length === 0 || (otherMode && !otherText.trim())}
          >
            <Icons.Check size={13} /> Submit ({selected.length})
          </button>
        ) : (
          <button
            className="rf-primary-btn"
            disabled={busy || preview || selected.length === 0}
            onClick={() => submit(selected, undefined)}
          >
            <Icons.Check size={13} /> Send answer
          </button>
        )}
      </div>
    </div>
  );
}
