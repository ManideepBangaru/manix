# ADR-0008: Batched ask-user — 1–3 questions per call

**Status:** accepted (v1.7 — 2026-05-23)

**Amends:** [ADR-0007](0007-ask-user-hitl-via-builtin-tool.md) — specifically
the "One question at a time. Never bundle." rule. Everything else in 0007
(default-on, builtin tool, interrupt/resume primitive, hard cap as safety
net, contextvars binding, sub-sub-agents excluded) stands. *[The
sub-sub-agent exclusion was amended in v1.12 — see
[ADR-0007](0007-ask-user-hitl-via-builtin-tool.md).]*

> **Amendment (2026-09-13, v1.12) — the batch budget is per *task*, not per turn.**
>
> `ASK_USER_BATCH_CAP` is keyed on `call_id`, which the supervisor mints per plan
> task. A five-task plan therefore grants five budgets. Four separate strings —
> the instruction block, the tool description, the cap-reached message and this
> ADR's framing — said "per turn", naming a scope the code has never enforced.
>
> **Per-task is the correct behaviour and the code is unchanged**; the wording
> moved. Three specialists working three independent tasks legitimately have
> three independent clarifications, and collapsing them to one shared budget
> would mean whichever agent happened to reach the tool first silenced the
> others. The per-batch ceiling of 3 questions is untouched, so a single
> specialist still cannot produce a questionnaire.
>
> A sub-agent shares its parent's `call_id` and therefore spends the parent's
> budget — see the amendment on
> [ADR-0007](0007-ask-user-hitl-via-builtin-tool.md).

## Context

ADR-0007 shipped a builtin `ask_user(question, options, ...)` tool with a
strict single-question rule. The intent was to kill the wall-of-questions
pattern where subagents bundled four open-ended questions into prose.

In production, the wall-of-questions pattern keeps re-emerging — in the
movie-recommender cold-start, in any onboarding-shaped flow. Looking at
the actual cold-start in `data/skills/me/<movie>/SKILL.md`:

> 1. Three films or shows you've loved in the last year or two
> 2. A genre, vibe, or trope you reliably avoid
> 3. Languages you're comfortable watching in
> 4. Stretch tolerance — playing it safe today, or open to something new?

Three of the four are perfectly chip-shaped (avoid-genres, languages,
stretch tolerance). One is open-ended (titles). Under the 0007 rules the
agent is forced into one of two bad outcomes:

- **Three sequential `ask_user` round-trips.** Each `interrupt` pauses the
  graph, requires a resume, and re-enters the tool. The user clicks
  Submit three times. The agent burns three turns to reach the same
  state. Each pause loses momentum; the calibration feels interrogative.
- **A single prose message with all four questions.** The pattern 0007
  was created to kill. Easy for the agent (one LLM turn), miserable for
  the user (no chips, no Skip ghost, no "Other" expansion — and
  answering even three of the four in prose is high-friction).

Faced with this choice, the model picks prose. The SKILL.md author
documented the workaround literally — *"Ask them as a single message —
not one at a time"* — which directly contradicts the tool's
INSTRUCTION_BLOCK. The conflict is real and structural; the model
resolves it correctly given the constraints, but the outcome is the
exact UX 0007 set out to prevent.

The cause is the single-question rule, not the rest of 0007. Lifting it
in a bounded way removes the conflict without re-opening the
wall-of-questions hole.

## Decision

`ask_user` takes a **batch of 1–3 chip-shaped questions** in one call,
emitted as a single `interrupt(...)` and rendered as a single card with
N stacked question groups. Resume returns N answers in one payload.

A batch of length 1 is the old card. A batch of length 3 is the new
ceiling. The single round-trip and the single Submit are the point.

Four guardrails keep this from drifting back to questionnaire territory:

1. **Schema hard limit: `1 ≤ len(questions) ≤ 3`.** Three caps visual
   density — past three, the card becomes a form, which is the
   questionnaire pattern 0007 killed.
2. **`ASK_USER_BATCH_CAP = 1`** distinct batch per dispatch. The total
   question budget per dispatch (≤3) is unchanged from 0007's
   `ASK_USER_HARD_CAP = 3`. We are *not* enabling more questions, only
   collapsing the round-trips.
3. **INSTRUCTION_BLOCK rewrite** (below) defines the *only* conditions
   under which bundling is permitted: questions must be independent,
   chip-shaped, and feed the same downstream decision. Padding the batch
   to fill the cap is explicitly called out as a UX harm.
4. **Open-ended questions stay out of `ask_user` entirely.** The 0007
   rule "never use for open-ended answer spaces" is unchanged. The
   movie-titles question stays in prose; only the chip-shaped trio
   becomes a batch.

### Tool args schema

```python
class QuestionSpec(BaseModel):
    question: str               # ≤140 chars
    options: list[OptionSpec]   # 2-6 entries each
    multi_select: bool = False
    allow_other: bool = True

class _AskUserArgs(BaseModel):
    questions: list[QuestionSpec] = Field(..., min_length=1, max_length=3)
    rationale: str = ""         # one shared rationale for the whole batch
```

Questions are matched to answers **by position** — the frontend
preserves array order; the backend renders answers in the same order.
No per-question id. Reasoning: every extra contract field is a place
the LLM can mess up, and the frontend has no use case for reordering
today. If drag-to-reorder or a11y reshuffling ever lands, we add
caller-supplied ids then — additive change, no protocol break.

### Interrupt payload contract

```jsonc
{
  "type": "ask_user",
  "request_id": "<hex>",          // deterministic per (call_id, full batch)
  "agent": "movie-recommender",
  "agent_id": "<uuid>",
  "questions": [
    {
      "question": "Any genres or vibes you usually avoid?",
      "options": [
        {"id": "horror",   "label": "Horror",        "value": "Horror"},
        {"id": "musical",  "label": "Musicals",      "value": "Musicals"},
        {"id": "slowburn", "label": "Slow burns",    "value": "Slow burns"}
      ],
      "allow_other": true,
      "multi_select": true
    },
    {
      "question": "Languages you're comfortable watching in?",
      "options": [
        {"id": "en", "label": "English", "value": "English"},
        {"id": "hi", "label": "Hindi",   "value": "Hindi"},
        {"id": "es", "label": "Spanish", "value": "Spanish"},
        {"id": "ja", "label": "Japanese","value": "Japanese"}
      ],
      "allow_other": true,
      "multi_select": true
    },
    {
      "question": "Stretch tolerance tonight?",
      "options": [
        {"id": "safe",     "label": "Play it safe",      "value": "Safe"},
        {"id": "adjacent", "label": "Adjacent picks",    "value": "Adjacent"},
        {"id": "wild",     "label": "Push me out",       "value": "Wild"}
      ],
      "allow_other": false,
      "multi_select": false
    }
  ],
  "rationale": "Quick calibration before I recommend."
}
```

The `type` field stays `"ask_user"` (not `"ask_user_batch"`) — a
length-1 batch is the old shape; the frontend dispatch branch is the
same.

### Resume payload contract (`Command(resume=...)`)

`answers[i]` corresponds to `questions[i]` from the interrupt payload —
position-matched, no ids. The array length must equal the interrupt's
`questions` length; the tool rejects mismatched resumes as a contract
violation.

```jsonc
{
  "answers": [
    {"selected": ["horror", "musical"]},
    {"selected": ["en", "hi"]},
    {"selected": ["adjacent"]}
  ]
}
```

Per-question Skip / Other are unchanged from 0007:

```jsonc
{"selected": ["__skip__"]}
{"selected": ["other"], "other": "anything overly grim"}
```

Skip is per-question; there is no "skip the whole batch" affordance.
The Submit button is global to the batch and **requires every question
to have an explicit answer or Skip** before it enables — see "Submit
semantics" below.

### Submit semantics (frontend)

Auto-Skip on Submit was rejected as silently lossy: in a 3-question
card the user has more chances to overlook a question, and dropping
their intent without telling them changes the model's reasoning
surface without their knowledge. The model paid the cost of asking N
questions because it judged all N load-bearing; the resume payload
should reflect deliberate user actions, not oversights.

Per-question state machine:

```typescript
type QuestionState =
  | { kind: "untouched" }
  | { kind: "selected", selected: string[] }
  | { kind: "other", text: string }       // text must be non-empty
  | { kind: "skip" };

const submitEnabled = states.every(s => s.kind !== "untouched"
                                     && !(s.kind === "other" && !s.text.trim()));
```

Submit is **disabled** while any question is `untouched` or in
`other`-with-empty-text. Visual affordances:

- Untouched questions get a subtle "needs an answer" outline.
- Submit button label flips between `Submit` (enabled) and
  `Answer all questions (N of M)` (disabled, with a live count).
- Skip is one click per question (ghost button on each card).

A length-1 batch behaves identically to the old single-question card:
Skip submits immediately, a chip selection auto-submits (per
existing 0007 behaviour for single-select). Multi-select length-1
batches require explicit Submit — same as today.

### Tool result rendering

The tool renders the batch resume to a multi-line natural-language
string before returning to the LLM. The model never sees the JSON.

```
User answers:
- Any genres or vibes you usually avoid? → Horror, Musicals
- Languages you're comfortable watching in? → English, Hindi
- Stretch tolerance tonight? → Adjacent
```

Skip and Other render as in 0007:

```
- Languages you're comfortable watching in? → declined to answer
- Any genres or vibes you usually avoid? → Other — "anything overly grim"
```

### Hard cap accounting

- `ASK_USER_BATCH_CAP = 1` batches per dispatch.
- Each batch has at most 3 questions (schema-enforced).
- Beyond the batch cap, the tool short-circuits with: *"ask_user
  blocked: you've already used your one batch this turn. Produce an
  answer with the information you have."*

### Validation granularity

A malformed batch is rejected **whole** — first validation failure in
any question returns an error string as the tool result; the rest of
the batch is not partially honoured. Crucially, validation runs
*before* hash + counter logic, so a rejected batch does not consume
the dispatch's one-batch budget. The model can fix and retry within
the existing cap.

```python
def _validate(questions: list[dict]) -> str | None:
    if not (1 <= len(questions) <= 3):
        return f"ask_user error: batch must have 1-3 questions (got {len(questions)})."
    for i, q in enumerate(questions, start=1):
        err = _validate_question(q, position=i)
        if err is not None:
            return err
    return None
```

Errors are returned prefixed with the position (`"question 2 — options
must be 2-6 (got 7)"`) so the model can pinpoint and fix.

Reasoning: the model constructed the batch as a coherent unit — it
picked N questions because it judged all N load-bearing. Dropping one
silently and returning a partial result leaves the model reasoning
with fewer answers than it expected, which the model cannot see.
Whole-batch reject keeps error legibility high (one clear failure
message) and counter accounting clean (a malformed batch is not a
consumed batch).

### Replay-safe `request_id` derivation

The `request_id` is a deterministic hash over the batch in **emitted
order** — not sorted. Sorting would conflate distinct batches that ask
the same questions in different orders (which is a legitimate signal:
the LLM may re-prioritise on a second turn).

```python
blob = json.dumps(
    {
        "questions": [
            {
                "question": q["question"],
                "options": [o["id"] for o in q["options"]],
                "allow_other": q["allow_other"],
                "multi_select": q["multi_select"],
            }
            for q in questions       # preserves emit order
        ],
        "rationale": rationale,
    },
    sort_keys=True,                  # stable field-order WITHIN each object
    ensure_ascii=False,
)
request_id = hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]
```

Why this is replay-safe:

- LangGraph caches the tool-call args verbatim across replay. After
  `Command(resume=...)`, the function re-enters from
  `interrupt(...)`'s call site with byte-identical args, so the hash
  is identical, and the `_seen_request_ids[call_id]` set treats it
  as the same logical batch (no double-count).
- `sort_keys=True` only sorts dict keys inside each question object —
  defensive against Pydantic field-iteration changes across Python
  versions. The questions *list* stays in emit order.
- `rationale` is part of the hash: changing the rationale changes the
  visible card, so the user might answer differently. Treating it as
  the same ask would be incorrect.

Cap accounting in batched form: the first batch hashes to `X`,
increments `len(seen)` to 1, passes (≤ `ASK_USER_BATCH_CAP`). A replay
of that same batch hashes to `X` again and is recognised as
already-seen (no increment). A genuinely new batch hashes to `Y`,
increments to 2, exceeds the cap, and short-circuits.

### Activity Timeline event shape

One event per batch — not one per question. A batch is one HITL
pause-resume cycle (one `interrupt(...)`, one `Command(resume=...)`),
so emitting it as N events would misrepresent what actually happened
in the graph. The timeline narrates execution; execution had one
pause.

```python
class _AskedQuestion(TypedDict):
    question: str
    options: list[dict[str, Any]]
    allow_other: bool
    multi_select: bool

class _AnswerEntry(TypedDict, total=False):
    selected: list[str]
    other: str | None

class ActivityEventAskedUser(TypedDict, total=False):
    kind: Literal["subagent_asked_user", "subagent_user_responded"]
    ts: str
    call_id: str
    agent_name: str
    agent_id: str
    request_id: str
    questions: list[_AskedQuestion]    # NEW — replaces question/options/allow_other/multi_select
    rationale: str
    answers: list[_AnswerEntry]        # NEW — replaces selected/other_text (populated on "responded")
```

Top-level `question`/`options`/`allow_other`/`multi_select`/`selected`/
`other_text` are removed (not aliased). Existing threads have
`activity_log` rows in the old shape that will be re-rendered after
the rollout; the frontend timeline renderer detects the old shape and
renders a one-line placeholder (`legacy single-question ask` with the
preserved `question` text) so old threads don't show blank rows. The
placeholder branch can be deleted after a sweep of old threads or a
retention cutoff — whichever comes first.

Timeline rendering: the row label is
`asked: "<first question>" (+N more)` for `N > 0`; click expands to
the full question/answer list in chip-style format. A 1-question
batch renders identically to the old per-ask row (no `(+0 more)`
suffix) so the dominant case has no visual change.

### INSTRUCTION_BLOCK rewrite (excerpt)

> You have an `ask_user` tool that pauses the run and asks the user
> 1–3 chip-shaped questions via a single card. Use it when missing
> information would meaningfully change your answer — never as a safety
> blanket.
>
> Strict rules:
> - **Batch only when batching is correct.** Bundle 2–3 questions in
>   one call ONLY when ALL of these hold:
>   1. Every question is chip-shaped (a small constrained answer set).
>      Open-ended questions are NEVER in a batch.
>   2. The questions are independent — none depends on the answer to
>      another. If question B's options depend on A's answer, ask A
>      first, see the answer, then ask B in a separate call.
>   3. All questions feed the same downstream decision. Don't bundle
>      "what genre?" with "what's your favourite restaurant?" just
>      because you have the cap available.
> - **Don't pad batches.** If only one question would meaningfully
>   change your answer, ask one. Two related ones, ask two. Three is the
>   ceiling, not the goal. Padding to fill the cap is a UX harm.
> - **One batch per turn.** You have one batch per dispatch. Use it
>   well or skip it. *[Amended v1.12: the shipped prompt says "per task",
>   which is what the `call_id`-keyed cap has always enforced. See the note
>   at the top of this ADR.]*
> - **Open-ended answers still go in prose.** Movie titles, names,
>   anything from an unbounded set — ask in your final answer, not via
>   `ask_user`, even alongside a chip batch.

The 0007 guidance on option coherence, multi_select choice,
short labels, and "prefer not asking" stays verbatim.

## Considered alternatives

- **Keep single-question, fix it in the skill.** Rewrite movie cold-start
  to 3 sequential asks. Rejected — same UX wall, just paid in three
  installments. Every chip-shaped onboarding flow would re-discover this.
- **Allow up to 5 questions per batch.** Rejected — at 4+ the card
  becomes a form. Three is the visual-density ceiling for a chip card
  that still reads as a question, not a survey.
- **Sibling tool `ask_user_batch`, keep `ask_user` single-question.**
  Rejected — adds the choice "single or batch?" to every ask. Given
  0007's strong "never bundle" rule, the model would default to single,
  and we'd be back to status quo. Replacing the schema in place removes
  the choice and lets prompt + cap do the work.
- **Programmatic supervisor-level batcher** that observes consecutive
  `ask_user` calls and merges them into one card. Rejected — same
  brittleness arguments as the supervisor-level clarifier rejected in
  0007. The agent owns its asking strategy.
- **Defer to v1.8.** Rejected — the wall-of-questions pattern is
  emerging *now* in the only skill that ships with cold-start. Deferring
  guarantees more skills will encode the prose workaround as gospel,
  making the eventual migration harder.

## Consequences

**Wire-protocol break + stale-tab failure mode.** Backend interrupt
payload and frontend resume payload both change shape. Backend and
frontend ship together — the chat UI talks only to its own harness,
so there is no third party to coordinate with. The only realistic
skew window is a browser tab the user opened before the deploy and
left open across it.

The old `isAskUser` type guard checks `typeof obj.question === "string"`
([`Chat.tsx`](../../frontend/components/chat/Chat.tsx)). The new payload
has `questions: []` and no top-level `question`, so the guard returns
`false`, the card never mounts, and the composer stays enabled. The
user types another message, which lands in thread state while the
graph is still paused on the unresolved interrupt — silently stuck.
This is the worst failure mode: no error, no affordance, requires
deleting the thread to recover.

The frontend MUST therefore discriminate both shapes:

```typescript
function isAskUserV1(v): v is AskUserPayloadV1 { /* old, top-level question */ }
function isAskUserV2(v): v is AskUserPayloadV2 { /* new, top-level questions[] */ }
function isAskUser(v) { return isAskUserV1(v) || isAskUserV2(v); }
```

When the backend has shipped V2 but the cached browser bundle is V1
(an unknown shape from V1's perspective), render an inline
"refresh required" card in the same DOM slot the AskUserCard would
occupy. The slot sits inside the interrupt-pending gating, so the
composer is implicitly disabled while the card is visible. The card
text directs the user to refresh; refresh loads V2 and the card
renders correctly.

Once we ship V2 only and confirm no V1 backends remain in the wild,
the V1 branch can be deleted. No protocol version field is required —
shape discrimination is sufficient.

**SKILL.md authors get a sharper tool.** The movie cold-start changes
from one prose message to: a one-line prose ask for titles + a
3-question `ask_user` batch for the chip-shaped trio. Future skills
with onboarding flows have a first-class path that's neither a
questionnaire nor a sequential pause loop.

**Hard cap budget unchanged.** Three questions per dispatch was the
0007 ceiling and stays the ceiling. We are not enabling more elicitation
per turn, only collapsing the round-trips. LangSmith dashboards that
track ask volume per turn continue to work.

**`AskUserCard.tsx` becomes a multi-question renderer.** Within one
card: N stacked question groups, each with its own chip row + Skip /
Other affordances. One global Submit. Animations and focus management
need a pass — auto-focus the first question's first chip; on
Tab/Enter cycle through questions; Submit enabled when at least one
question has any selection (the rest auto-Skip on Submit). Length-1
batches render identically to the previous single-question card; no
visual regression for the dominant case.

**Test-panel preview** ([`POST /agents/test`]) catches `GraphInterrupt`
and returns `{kind: "ask_user", payload, …}`. The payload shape change
flows through — the preview renderer is the same component.

**Activity-log events update.** One event per batch, not per question
— a batch is one interrupt/resume cycle, so per-question fan-out would
misrepresent execution. TypedDicts and rendering rules in the
"Activity Timeline event shape" section above. Legacy V1-shaped rows
on pre-rollout threads render via a placeholder branch in the
frontend renderer (also documented above).

**Lock-config-per-thread unaffected.** This is a tool-shape change, not
an agent-config change. No new agent column, no version-bump cascade.

**Sub-sub-agents still do not get `ask_user`.** ADR-0007 excluded them
as background workers; batching does not change that principle —
pausing a background worker to ask the end-user a question would be
just as jarring with a 3-question card as with a 1-question card.

**Observability: LangSmith tags for batch-quality detection.** The
tool emits the following tags on each call so we can measure whether
batching is being used well after rollout: `ask_user.batch_size`
(integer, 1-3), `ask_user.had_other_enabled` (per-question rollup),
`ask_user.had_multi_select` (per-question rollup), and
`ask_user.same_dispatch_had_prose_questions` (heuristic — true if the
subagent's final answer in the same dispatch contains a question-mark
in prose, suggesting the model bundled chip-shaped questions correctly
but still had to ask something open-ended; not a problem by itself,
useful signal for whether the cold-start pattern is working). These
are emit-only — no behaviour gating — so the cost is one
`log.info(..., extra={...})` per call. Wired in the same
`_emit_asked_event` site.

**CONTEXT.md updated inline as part of this ADR's grilling pass.** The
"Ask-User card" definition and the "1–3 questions per batch" design
rule landed alongside this document. No separate doc PR needed; the
ADR's acceptance and the CONTEXT.md update are atomic.

**Re-introducing the wall-of-questions pattern would still require a
new ADR.** A `len > 3` batch, or bundling open-ended questions, or
making batches the default for single-ask cases — any of these
re-opens the hole this ADR + 0007 closed. The schema cap and
INSTRUCTION_BLOCK guard against the most common drift directions.

## Migration plan

Everything except step 9 ships in a single PR. The protocol is purely
internal (chat UI ↔ harness backend), so there is no skew window to
manage. SKILL.md migration moves into the same PR — *not* lagged —
because the only existing skill that does cold-start is the one this
whole change was motivated by; shipping the V2 tool without updating
that skill means the model uses a new tool with no skill guidance and
the first real-world batch is likely to be malformed.

1. **Backend tool + schema** (`backend/src/harness/tools/ask_user.py`):
   new `_AskUserArgs` shape, `_validate` over the list, batch
   request_id hashing per the canonical form above, `_render_decision`
   over `answers`, `ASK_USER_BATCH_CAP = 1` accounting.
2. **Backend unit tests** (`backend/tests/test_ask_user.py`): ~14 of
   17 existing tests rewritten to the batch shape. Specifically:
   6 validate/normalise tests (now per-question-inside-batch),
   7 `render_decision` tests (now render a list of answers),
   2 `request_id` hash tests (new canonical form),
   1 `hard_cap` test (new 1-batch semantics).
   3 tests survive untouched: `test_context_manager_clears_seen_set`
   + 2 option-level normalise edge cases.
3. **Backend integration test** (`backend/tests/test_routes.py`, NEW):
   exercise `POST /agents/test` catching `GraphInterrupt` with a
   batched ask_user payload. Currently uncovered; payload-shape change
   would silently break the test-panel preview without it.
4. **Activity events** (`harness/models.py`, `subagent_dispatch.py`
   emit sites): TypedDicts gain `questions[]`/`answers[]`, drop
   top-level `question`/`options`/`allow_other`/`multi_select`/
   `selected`/`other_text`. Emit one event per batch (one per
   interrupt, one per resume — same cadence as today, different shape).
5. **Frontend client + card** (`frontend/components/chat/AskUserCard.tsx`,
   resume payload builder): multi-question renderer with per-question
   state machine, global Submit gated on all-questions-touched,
   length-1 visual parity. Stale-tab fallback: `isAskUserV1` /
   `isAskUserV2` discrimination with inline "refresh required" card
   in the AskUser DOM slot.
6. **Frontend timeline renderer**: detect old-shape activity events
   on pre-rollout threads and render a one-line legacy placeholder
   so old threads don't show blank rows. Placeholder branch deletable
   after a sweep or retention cutoff.
7. **Test-panel preview** (`frontend/components/agents/TestPanel.tsx`):
   verify the V2 payload round-trips through the same AskUserCard
   component in preview mode.
8. **SKILL.md migration** (movie-recommender,
   `backend/data/skills/me/<movie>/SKILL.md`): rewrite cold-start to
   one-prose-ask for titles + one batched `ask_user` for the 3
   chip-shaped questions (avoid-genres, languages, stretch tolerance).
   Ships in this PR.
9. **CONTEXT.md and DEFERRED.md**: CONTEXT.md "Ask-User card" entry
   updated inline as part of this ADR's grilling pass (already done).
   DEFERRED.md gains a `v1.7 (shipped)` row referencing this ADR
   *after* implementation lands, not before — same convention as
   prior baseline bumps.

**Dropped from prior plan:** LangSmith eval dataset updates. No
ask_user-specific datasets exist today (`grep` over the repo confirms);
the work was aspirational. Will revisit if/when a dataset is authored.

## Schema impact

- No DB migration. Tool args + interrupt/resume payloads only.
- `ActivityEventAskedUser` / `ActivityEventUserResponded` TypedDicts
  in `harness/models.py` change shape to carry the batch — additive
  on the wire (existing `request_id` / `agent` / `agent_id` fields
  unchanged; `question` / `options` move under `questions[]`).

## References

- [ADR-0007](0007-ask-user-hitl-via-builtin-tool.md) — base ask-user
  design. This ADR replaces only the single-question rule.
- LangGraph `interrupt(...)` / `Command(resume=...)`:
  https://docs.langchain.com/oss/python/langgraph/persistence#interrupt-and-resume
- [`ARCHITECTURE.md`](../../ARCHITECTURE.md) §HITL — the
  interrupt-resume primitive this builds on.
