"use client";

import { useEffect, useRef, useState } from "react";
import { Icons } from "@/components/icons";
import type {
  AskUserAnswer,
  AskUserPayload,
  AskUserQuestion,
  AskUserResume,
} from "@/lib/control-plane";

// Re-exported so the existing `./AskUserCard` import sites keep working. The
// definitions live in lib/control-plane.ts — see the note there on the copy
// that had already drifted.
export type {
  AskUserOption,
  AskUserQuestion,
  AskUserPayload,
  AskUserPayloadV1,
  AskUserAnswer,
  AskUserResume,
} from "@/lib/control-plane";

interface Props {
  payload: AskUserPayload;
  onResume: (decision: AskUserResume) => void | Promise<void>;
  preview?: boolean;
  /** True once the stream reports an error — see the release effect below. */
  resumeFailed?: boolean;
}

const SKIP_ID = "__skip__";
const OTHER_ID = "other";

interface QState {
  selected: string[];
  otherMode: boolean;
  otherText: string;
  skipped: boolean;
}

const freshQState = (): QState => ({
  selected: [],
  otherMode: false,
  otherText: "",
  skipped: false,
});

function isTouched(s: QState): boolean {
  return s.skipped || s.selected.length > 0;
}

function isValid(s: QState): boolean {
  return isTouched(s) && !(s.otherMode && !s.otherText.trim());
}

/** Human-readable echo of one answer, for the answered summary. */
function answerLabel(q: AskUserQuestion, s: QState): string {
  if (s.skipped || s.selected.length === 0) return "skipped";
  const labels = s.selected.map((id) => {
    if (id === OTHER_ID) return s.otherText.trim() || "Other";
    return q.options.find((o) => o.id === id)?.label ?? id;
  });
  return labels.join(", ");
}

function toAnswer(s: QState): AskUserAnswer {
  if (s.skipped || s.selected.length === 0) return { selected: [SKIP_ID] };
  const text = s.otherText.trim();
  return s.otherMode && text
    ? { selected: s.selected, other: text }
    : { selected: s.selected };
}

export function AskUserCard({ payload, onResume, preview, resumeFailed }: Props) {
  const questions = payload.questions;
  const single = questions.length === 1;
  const cardRef = useRef<HTMLDivElement>(null);
  const [states, setStates] = useState<QState[]>(() =>
    questions.map(freshQState),
  );
  const [busy, setBusy] = useState(false);

  // The queue drains one card at a time. Chat now keys this component by the
  // interrupt id, so a new ask gets a fresh instance and fresh `states` — which
  // is what stops question 2's answers being submitted against question 3's
  // (different question counts produced a wrong-length `answers` array or threw
  // on a missing index). This effect stays as a belt for any caller that
  // renders the card unkeyed, e.g. the agent-form Test panel.
  useEffect(() => {
    setBusy(false);
  }, [payload.request_id, payload.call_id]);

  // Release the card when the resume fails.
  //
  // `stream.submit` resolves even on failure — the SDK catches everything into
  // its own `error` state — so neither awaiting it nor a try/catch can tell us
  // the run died. Without this the card stayed disabled forever on a 5xx or a
  // dropped connection, and the composer is disabled while an interrupt is
  // pending, so reloading was the only way out.
  useEffect(() => {
    if (resumeFailed) setBusy(false);
  }, [resumeFailed]);

  function patch(qi: number, updater: (s: QState) => QState) {
    setStates((prev) => prev.map((s, i) => (i === qi ? updater(s) : s)));
  }

  async function submitAnswers(answers: AskUserAnswer[]) {
    if (preview || busy) return;
    setBusy(true);
    try {
      await onResume({ answers });
    } catch (e) {
      // Only unfreeze if the submit itself failed. Resolving `busy` in a
      // `finally` set it back in the same tick — `onResume` is synchronous, so
      // React batched true→false and no frame ever rendered the busy state.
      // The card then looked fully interactive for the whole resume round-trip
      // (which includes the subagent's next LLM call), i.e. frozen.
      setBusy(false);
      throw e;
    }
  }

  function submitAll(overrides?: Map<number, QState>) {
    const finalStates = states.map((s, i) => overrides?.get(i) ?? s);
    void submitAnswers(finalStates.map(toAnswer));
  }

  function toggle(qi: number, id: string) {
    if (preview || busy) return;
    const q = questions[qi];
    if (id === OTHER_ID) {
      patch(qi, (s) => {
        if (q.multi_select) {
          const nextOn = !s.otherMode;
          return {
            ...s,
            skipped: false,
            otherMode: nextOn,
            otherText: nextOn ? s.otherText : "",
            selected: nextOn
              ? s.selected.includes(OTHER_ID)
                ? s.selected
                : [...s.selected, OTHER_ID]
              : s.selected.filter((x) => x !== OTHER_ID),
          };
        }
        return { ...s, skipped: false, otherMode: true, selected: [OTHER_ID] };
      });
      return;
    }
    if (q.multi_select) {
      patch(qi, (s) => ({
        ...s,
        skipped: false,
        selected: s.selected.includes(id)
          ? s.selected.filter((x) => x !== id)
          : [...s.selected, id],
      }));
      return;
    }
    const next: QState = {
      selected: [id],
      otherMode: false,
      otherText: "",
      skipped: false,
    };
    patch(qi, () => next);
    // Length-1 single-select keeps the old card's behaviour: a chip pick
    // auto-submits. In a batch, the pick just marks the question answered.
    if (single) submitAll(new Map([[qi, next]]));
  }

  function skipQuestion(qi: number) {
    if (preview || busy) return;
    const next: QState = { ...freshQState(), skipped: true };
    if (single) {
      submitAll(new Map([[qi, next]]));
      return;
    }
    patch(qi, (s) => (s.skipped ? { ...s, skipped: false } : next));
  }

  // The card advertises `A B C to pick · Esc to skip` and, until now, only
  // Escape-inside-the-Other-field existed — the letters did nothing at all.
  // Same class of problem as the inert route chip: the UI taught people it
  // lies. Single-question cards only, which is where the hint is rendered.
  //
  // Registered on the document rather than the card because the card is not
  // reliably focused: the composer disables in the same commit that mounts
  // this, so focus falls to <body>. The mount-focus effect below fixes that
  // for screen readers, but a document listener is what makes the keys work
  // even if focus has wandered.
  useEffect(() => {
    if (!single || busy || preview) return;
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      // The Other field owns its own keys — it has its own Escape handler.
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || el?.isContentEditable) return;
      if (e.key === "Escape") {
        e.preventDefault();
        skipQuestion(0);
        return;
      }
      const i = e.key.toLowerCase().charCodeAt(0) - 97;
      const option = i >= 0 && i < 3 ? questions[0].options[i] : undefined;
      if (e.key.length === 1 && option) {
        e.preventDefault();
        toggle(0, option.id);
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
    // No dependency array on purpose: `toggle` and `skipQuestion` close over
    // `states`, and a stale listener would submit the wrong answer. Re-binding
    // one document listener per render is cheaper than the bug.
  });

  // Move focus onto the card when it appears. Without this the interrupt lands
  // with focus on <body> — the composer disables in the same commit — so a
  // screen-reader user is given no indication anything happened, and Tab
  // restarts from the top of the page.
  useEffect(() => {
    if (preview) return;
    cardRef.current?.focus();
  }, [preview, payload.request_id]);

  function submitOtherSingle(qi: number) {
    const s = states[qi];
    const text = s.otherText.trim();
    if (!text) return;
    submitAll(
      new Map([
        [qi, { selected: [OTHER_ID], otherMode: true, otherText: text, skipped: false }],
      ]),
    );
  }

  const touchedCount = states.filter(isTouched).length;
  const allValid = states.every(isValid);
  const selectedTotal = states.reduce((n, s) => n + s.selected.length, 0);

  return (
    <div
      className="rf-askuser slide-up"
      ref={cardRef}
      tabIndex={-1}
      role="group"
      aria-label={`Question from ${payload.agent}`}
    >
      <div className="rf-askuser-head">
        <span className="rf-askuser-glyph"><Icons.Sparkle size={15} /></span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="rf-askuser-title">
            {single ? questions[0].question : payload.rationale || "A few quick questions"}
          </div>
          {single && payload.rationale ? (
            <div className="rf-askuser-sub">{payload.rationale}</div>
          ) : null}
          <div className="rf-askuser-meta">
            <span className="pip">
              {preview
                ? "PREVIEW"
                : single
                  ? questions[0].multi_select
                    ? "MULTI"
                    : "ASK"
                  : `${questions.length} QUESTIONS`}
            </span>
            <span>{payload.agent}</span>
            <span style={{ color: "var(--fg-faint)" }}>·</span>
            <span>
              {single
                ? questions[0].multi_select
                  ? "pick one or more"
                  : "pick one"
                : "one submit for all"}
            </span>
          </div>
        </div>
      </div>

      {/* Once answered, the card collapses to what you chose.
       *
       * The transcript otherwise showed the unchanged question card for the
       * whole resume round-trip — which restarts the subagent and usually means
       * another model call. Nothing moved, so it read as a freeze. Echoing the
       * answer here is honest: it is this card's own state, not a synthetic
       * message injected into the thread that would vanish when real state
       * arrived. */}
      {busy ? (
        <div className="rf-askuser-answered">
          {questions.map((q, qi) => (
            <div key={qi} className="rf-askuser-answered-row">
              <span className="q">{q.question}</span>
              <span className="a">{answerLabel(q, states[qi])}</span>
            </div>
          ))}
        </div>
      ) : null}

      {!busy && questions.map((q, qi) => {
        const s = states[qi];
        const chosen = (id: string) => s.selected.includes(id);
        const needsAnswer = !single && !isTouched(s);
        return (
          <div
            key={qi}
            style={
              single
                ? undefined
                : {
                    marginTop: qi === 0 ? 4 : 12,
                    paddingTop: qi === 0 ? 0 : 12,
                    borderTop: qi === 0 ? "none" : "1px solid var(--line-soft)",
                    borderLeft: needsAnswer
                      ? "2px solid color-mix(in oklab, var(--accent) 45%, transparent)"
                      : "2px solid transparent",
                    paddingLeft: 10,
                  }
            }
          >
            {!single ? (
              <div
                style={{
                  display: "flex",
                  alignItems: "baseline",
                  gap: 8,
                  marginBottom: 2,
                }}
              >
                <span className="rf-askuser-title" style={{ fontSize: 13.5 }}>
                  {q.question}
                </span>
                <span style={{ fontSize: 11, color: "var(--fg-subtle)" }}>
                  {q.multi_select ? "pick one or more" : "pick one"}
                </span>
                <span style={{ flex: 1 }} />
                <button
                  className="rf-ghost-btn"
                  style={{ fontSize: 11, padding: "2px 8px" }}
                  onClick={() => skipQuestion(qi)}
                  disabled={busy || preview}
                  aria-pressed={s.skipped}
                >
                  {s.skipped ? "Skipped" : "Skip"}
                </button>
              </div>
            ) : null}

            <div className="rf-askuser-chips">
              {q.options.map((opt, i) => (
                <button
                  key={opt.id}
                  type="button"
                  className="rf-askuser-chip"
                  data-active={chosen(opt.id)}
                  onClick={() => toggle(qi, opt.id)}
                  disabled={busy || preview}
                  aria-pressed={chosen(opt.id)}
                >
                  <span className="nu">{String.fromCharCode(65 + i)}</span>
                  <span>{opt.label}</span>
                </button>
              ))}

              {q.allow_other ? (
                s.otherMode ? (
                  <div className="rf-askuser-other-wrap">
                    <input
                      autoFocus
                      type="text"
                      className="rf-askuser-other-input"
                      value={s.otherText}
                      onChange={(e) => {
                        const text = e.target.value;
                        patch(qi, (st) => ({ ...st, otherText: text }));
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          if (single && !q.multi_select) submitOtherSingle(qi);
                        }
                        if (e.key === "Escape") {
                          e.preventDefault();
                          patch(qi, (st) => ({
                            ...st,
                            otherMode: false,
                            otherText: "",
                            selected: q.multi_select
                              ? st.selected.filter((x) => x !== OTHER_ID)
                              : [],
                          }));
                        }
                      }}
                      placeholder={
                        single && !q.multi_select
                          ? "Type a custom answer…"
                          : "Type another answer (then Submit)…"
                      }
                      disabled={busy || preview}
                      maxLength={500}
                    />
                    {single && !q.multi_select ? (
                      <button
                        type="button"
                        className="rf-askuser-other-send"
                        onClick={() => submitOtherSingle(qi)}
                        disabled={busy || preview || !s.otherText.trim()}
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
                    onClick={() => toggle(qi, OTHER_ID)}
                    disabled={busy || preview}
                  >
                    <span className="nu">+</span>
                    <span>Other…</span>
                  </button>
                )
              ) : null}
            </div>
          </div>
        );
      })}

      <div className="rf-askuser-actions">
        {busy ? (
          // The resume round-trip restarts the subagent, which usually means
          // another model call — seconds, not milliseconds. Say so, or the
          // still-mounted card reads as a frozen UI.
          <span className="hint" aria-live="polite">
            Sending your answer — {payload.agent} is picking up where it left
            off…
          </span>
        ) : single ? (
          <span className="hint">
            {questions[0].options.slice(0, 3).map((o, i) => (
              <kbd key={o.id}>{String.fromCharCode(65 + i)}</kbd>
            ))}
            {" "}to pick · <kbd>Esc</kbd> to skip
          </span>
        ) : (
          <span className="hint">Skip is per question — answer or skip each one</span>
        )}
        <span style={{ flex: 1 }} />
        {single ? (
          <button
            className="rf-ghost-btn"
            onClick={() => skipQuestion(0)}
            disabled={busy || preview}
          >
            Skip
          </button>
        ) : null}
        {single && !questions[0].multi_select ? (
          <button
            className="rf-primary-btn"
            disabled={busy || preview || !allValid || touchedCount === 0}
            onClick={() => submitAll()}
          >
            <Icons.Check size={13} /> {busy ? "Sending…" : "Send answer"}
          </button>
        ) : (
          <button
            className="rf-primary-btn"
            onClick={() => submitAll()}
            disabled={
              busy ||
              preview ||
              !allValid ||
              (single && selectedTotal === 0)
            }
          >
            <Icons.Check size={13} />{" "}
            {busy
              ? "Sending…"
              : single
                ? `Submit (${selectedTotal})`
                : allValid
                  ? "Submit"
                  : `Answer all questions (${touchedCount} of ${questions.length})`}
          </button>
        )}
      </div>
    </div>
  );
}
