"use client";

import { useEffect, useMemo, useState } from "react";
import { Icons } from "@/components/icons";

export interface AskUserOption {
  id: string;
  label: string;
  value: string;
}

export interface AskUserQuestion {
  question: string;
  options: AskUserOption[];
  allow_other: boolean;
  multi_select: boolean;
}

/** V2 (ADR-0008) batched payload — 1-3 questions per card. */
export interface AskUserPayloadV2 {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  questions: AskUserQuestion[];
  rationale?: string;
}

/** V1 (ADR-0007) single-question payload. Kept for stale-skew detection only. */
export interface AskUserPayloadV1 {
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

export type AskUserPayload = AskUserPayloadV2 | AskUserPayloadV1;

export type AskUserAnswer = { selected: string[]; other?: string };
export type AskUserResume = { answers: AskUserAnswer[] };

const SKIP_ID = "__skip__";
const OTHER_ID = "other";

// ---------------------------------------------------------------------------
// Per-question state machine (ADR-0008 Submit semantics)
// ---------------------------------------------------------------------------

type QState =
  | { kind: "untouched" }
  | { kind: "selected"; selected: string[] }
  | { kind: "other"; text: string }
  | { kind: "skip" };

function isTouched(s: QState): boolean {
  if (s.kind === "untouched") return false;
  if (s.kind === "other" && !s.text.trim()) return false;
  return true;
}

function answerFromState(s: QState): AskUserAnswer {
  if (s.kind === "skip") return { selected: [SKIP_ID] };
  if (s.kind === "selected") return { selected: s.selected };
  if (s.kind === "other") return { selected: [OTHER_ID], other: s.text.trim() };
  // "untouched" should be guarded by isTouched before reaching here.
  return { selected: [] };
}

// ---------------------------------------------------------------------------
// Type guards used by Chat.tsx to discriminate V2 vs stale V1 payloads
// ---------------------------------------------------------------------------

export function isAskUserV2(v: unknown): v is AskUserPayloadV2 {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; questions?: unknown };
  return obj.type === "ask_user" && Array.isArray(obj.questions);
}

export function isAskUserV1(v: unknown): v is AskUserPayloadV1 {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as { type?: unknown; question?: unknown; options?: unknown };
  return (
    obj.type === "ask_user" &&
    typeof obj.question === "string" &&
    Array.isArray(obj.options)
  );
}

export function isAskUser(v: unknown): v is AskUserPayload {
  return isAskUserV2(v) || isAskUserV1(v);
}

// ---------------------------------------------------------------------------
// Outer card — renders V2 batches and dispatches V1 fallback to a notice
// ---------------------------------------------------------------------------

interface CardProps {
  payload: AskUserPayload;
  onResume: (decision: AskUserResume) => void;
  preview?: boolean;
}

export function AskUserCard({ payload, onResume, preview }: CardProps) {
  if (isAskUserV2(payload)) {
    return <AskUserBatchCard payload={payload} onResume={onResume} preview={preview} />;
  }
  // V1 payload from a backend we didn't expect. Render a defensive notice
  // rather than nothing — silent stuck threads are the worst failure mode.
  return <AskUserStaleNotice />;
}

function AskUserStaleNotice() {
  return (
    <div className="rf-askuser rf-askuser-stale slide-up" role="status">
      <div className="rf-askuser-head">
        <span className="rf-askuser-glyph"><Icons.Sparkle size={15} /></span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="rf-askuser-title">Ask-user payload format mismatch</div>
          <div className="rf-askuser-sub">
            The backend returned an older payload shape this UI no longer renders.
            Please refresh the page — if the issue persists, the backend may need an update.
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Batch card — N stacked question sub-cards + one global Submit
// ---------------------------------------------------------------------------

interface BatchProps {
  payload: AskUserPayloadV2;
  onResume: (decision: AskUserResume) => void;
  preview?: boolean;
}

function AskUserBatchCard({ payload, onResume, preview }: BatchProps) {
  const n = payload.questions.length;
  const [states, setStates] = useState<QState[]>(() =>
    payload.questions.map(() => ({ kind: "untouched" } as QState)),
  );
  const [busy, setBusy] = useState(false);

  // Reset state when a new ask arrives (request_id changes).
  useEffect(() => {
    setStates(payload.questions.map(() => ({ kind: "untouched" } as QState)));
    setBusy(false);
  }, [payload.request_id, payload.questions]);

  const allTouched = useMemo(() => states.every(isTouched), [states]);
  const touchedCount = useMemo(
    () => states.filter(isTouched).length,
    [states],
  );

  function updateState(i: number, next: QState) {
    setStates((prev) => prev.map((s, j) => (i === j ? next : s)));
  }

  function submitBatch(overrides?: { index: number; state: QState }) {
    if (preview || busy) return;
    const effective = overrides
      ? states.map((s, j) => (j === overrides.index ? overrides.state : s))
      : states;
    if (!effective.every(isTouched)) return;
    setBusy(true);
    try {
      onResume({ answers: effective.map(answerFromState) });
    } finally {
      setBusy(false);
    }
  }

  // Length-1 visual parity (ADR-0008): single-select auto-submits on chip
  // click; Skip submits immediately; multi-select requires explicit Submit.
  const isSinglet = n === 1;
  function onQuestionAction(i: number, next: QState, opts: { autoSubmit: boolean }) {
    updateState(i, next);
    if (opts.autoSubmit && isSinglet) {
      submitBatch({ index: i, state: next });
    }
  }

  return (
    <div className="rf-askuser slide-up" data-batch-size={n}>
      <div className="rf-askuser-head">
        <span className="rf-askuser-glyph"><Icons.Sparkle size={15} /></span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="rf-askuser-title">
            {isSinglet ? payload.questions[0].question : "A few quick questions"}
          </div>
          {payload.rationale ? (
            <div className="rf-askuser-sub">{payload.rationale}</div>
          ) : null}
          <div className="rf-askuser-meta">
            <span className="pip">
              {preview ? "PREVIEW" : isSinglet ? (payload.questions[0].multi_select ? "MULTI" : "ASK") : `BATCH ${n}`}
            </span>
            <span>{payload.agent}</span>
            {!isSinglet ? (
              <>
                <span style={{ color: "var(--fg-faint)" }}>·</span>
                <span>{touchedCount} of {n} answered</span>
              </>
            ) : null}
          </div>
        </div>
      </div>

      <div className="rf-askuser-questions">
        {payload.questions.map((q, i) => (
          <AskUserQuestionSubcard
            key={`${payload.request_id}-${i}`}
            question={q}
            state={states[i]}
            position={i}
            hideTitle={isSinglet}
            disabled={busy || !!preview}
            onAction={(next, opts) => onQuestionAction(i, next, opts)}
          />
        ))}
      </div>

      {/* Singlet single-select auto-submits via the inner card; only render
          the global action row when the user actually needs to click it. */}
      {isSinglet && !payload.questions[0].multi_select ? null : (
        <div className="rf-askuser-actions">
          <span className="hint">
            {isSinglet
              ? <>Pick to send · <kbd>Esc</kbd> to skip</>
              : <>Answer or Skip each question, then Submit</>}
          </span>
          <span style={{ flex: 1 }} />
          <button
            className="rf-primary-btn"
            onClick={() => submitBatch()}
            disabled={busy || !!preview || !allTouched}
          >
            <Icons.Check size={13} />
            {allTouched ? " Submit" : ` Answer all (${touchedCount} of ${n})`}
          </button>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Per-question sub-card
// ---------------------------------------------------------------------------

interface SubProps {
  question: AskUserQuestion;
  state: QState;
  position: number;
  hideTitle: boolean;
  disabled: boolean;
  onAction: (next: QState, opts: { autoSubmit: boolean }) => void;
}

function AskUserQuestionSubcard({
  question,
  state,
  hideTitle,
  disabled,
  onAction,
}: SubProps) {
  const selected =
    state.kind === "selected" ? state.selected : state.kind === "other" ? [OTHER_ID] : [];
  const otherMode = state.kind === "other";
  const otherText = state.kind === "other" ? state.text : "";
  const isSkip = state.kind === "skip";
  const isUntouched = state.kind === "untouched";

  function chosen(id: string) {
    return selected.includes(id);
  }

  function toggleChip(id: string) {
    if (disabled) return;
    if (id === OTHER_ID) {
      if (question.multi_select) {
        if (otherMode) {
          // Closing Other in multi-select; demote to selected-without-other.
          const remaining = selected.filter((x) => x !== OTHER_ID);
          onAction(
            remaining.length > 0
              ? { kind: "selected", selected: remaining }
              : { kind: "untouched" },
            { autoSubmit: false },
          );
        } else {
          // Open Other alongside existing selections.
          onAction({ kind: "other", text: "" }, { autoSubmit: false });
        }
      } else {
        // Single-select: Other replaces selection, never auto-submits
        // because we need the user to type.
        onAction({ kind: "other", text: "" }, { autoSubmit: false });
      }
      return;
    }

    if (question.multi_select) {
      const base = state.kind === "selected" ? state.selected : [];
      const next = base.includes(id)
        ? base.filter((x) => x !== id)
        : [...base, id];
      onAction(
        next.length > 0 ? { kind: "selected", selected: next } : { kind: "untouched" },
        { autoSubmit: false },
      );
    } else {
      // Single-select: replace selection; this is the auto-submit trigger
      // for length-1 batches (per ADR-0008 visual parity).
      onAction({ kind: "selected", selected: [id] }, { autoSubmit: true });
    }
  }

  function setOtherText(text: string) {
    onAction({ kind: "other", text }, { autoSubmit: false });
  }

  function commitOther() {
    if (state.kind !== "other") return;
    if (!state.text.trim()) return;
    // For single-select singlet, submit now; otherwise leave Submit to the
    // global button.
    onAction(state, { autoSubmit: !question.multi_select });
  }

  function skip() {
    if (disabled) return;
    // Skip on a length-1 batch submits immediately (visual parity).
    onAction({ kind: "skip" }, { autoSubmit: true });
  }

  function cancelOther() {
    onAction({ kind: "untouched" }, { autoSubmit: false });
  }

  return (
    <div
      className="rf-askuser-q"
      data-touched={!isUntouched}
      data-skipped={isSkip}
    >
      {!hideTitle ? (
        <div className="rf-askuser-q-title">{question.question}</div>
      ) : null}

      {isSkip ? (
        <div className="rf-askuser-q-skipped">
          <span>Skipped</span>
          <button
            type="button"
            className="rf-ghost-btn"
            onClick={() => onAction({ kind: "untouched" }, { autoSubmit: false })}
            disabled={disabled}
          >
            Undo
          </button>
        </div>
      ) : (
        <>
          <div className="rf-askuser-chips">
            {question.options.map((opt, i) => (
              <button
                key={opt.id}
                type="button"
                className="rf-askuser-chip"
                data-active={chosen(opt.id)}
                onClick={() => toggleChip(opt.id)}
                disabled={disabled}
                aria-pressed={chosen(opt.id)}
              >
                <span className="nu">{String.fromCharCode(65 + i)}</span>
                <span>{opt.label}</span>
              </button>
            ))}

            {question.allow_other ? (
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
                        commitOther();
                      }
                      if (e.key === "Escape") {
                        e.preventDefault();
                        cancelOther();
                      }
                    }}
                    placeholder="Type a custom answer…"
                    disabled={disabled}
                    maxLength={500}
                  />
                </div>
              ) : (
                <button
                  type="button"
                  className="rf-askuser-chip"
                  data-active={chosen(OTHER_ID)}
                  onClick={() => toggleChip(OTHER_ID)}
                  disabled={disabled}
                >
                  <span className="nu">+</span>
                  <span>Other…</span>
                </button>
              )
            ) : null}

            <button
              type="button"
              className="rf-askuser-chip rf-askuser-chip-skip"
              onClick={skip}
              disabled={disabled}
              aria-label="Skip this question"
            >
              <span className="nu">−</span>
              <span>Skip</span>
            </button>
          </div>
        </>
      )}
    </div>
  );
}
