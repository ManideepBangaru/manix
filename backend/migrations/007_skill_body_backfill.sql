-- =============================================================================
-- 007_skill_body_backfill.sql — finish migration 005's backfill in the database.
--
-- 005 moved skills from `data/skills/<owner>/<skill_id>/SKILL.md` into
-- `skills.body`, and the import ran at boot from a read-only volume mount
-- (`HARNESS_SKILLS_ROOT`) reading the repo's own folders. That left three
-- coupled things alive well past their purpose: a mount, an env var, and
-- `harness.skill_import` running on every single boot to do nothing.
--
-- Removing them was blocked on a precondition nobody could check — "has the
-- backfill actually run on this install?" — because the answer lives in a
-- database the person doing the removal may not have.
--
-- So the backfill moves here instead, where it is checkable by construction.
-- The migration runner records what it has applied; `body = ''` is 005's
-- default and the same condition the importer used, so this is idempotent and
-- a no-op on any install where the boot importer already did the work. On a
-- fresh install the three ids below simply do not exist and nothing happens.
--
-- Bodies are inlined as dollar-quoted literals rather than read from disk:
-- the point is to stop depending on the filesystem, and a migration that
-- reads a mount would have the same problem it is here to remove.
-- =============================================================================

-- movie-tvseries-recommender-skill
UPDATE skills SET body = $skill$
# Movie & TV Series Recommender

A taste-aware curation skill backed by the **memory-server** MCP. Every recommendation made through this skill is recorded as a Tier-3 document interaction; every detected reaction is written back as feedback. The server auto-extracts semantic facts from each recommendation's summary into the user's Tier-2 profile, so a growing taste profile emerges from real usage — not from generic critical consensus.

## Required tools

- **memory-server MCP** (must be connected). Uses:
  - `recall_user_facts` — read user-global semantic facts. May include facts auto-extracted from prior recommendations and/or seeded by the user's seed script.
  - `recall_recent_documents` — newest-first recommendations for this agent.
  - `recall_similar_documents` — cosine-nearest past recommendations for a free-text query.
  - `record_document_interaction` — persist a new recommendation. **Critical:** this also fires fire-and-forget extraction over the `doc_summary` (per ADR-0004), so facts inferred from each pick land in the user's profile automatically. Write the summary like it matters — because it does, twice.
  - `update_document_feedback` — patch a like/dislike/neutral reaction.
  - `extract_now` — explicit transcript extraction. The agent harness typically calls this automatically at the tail of each turn; the skill doesn't need to call it directly in normal flow.
- **web_search** — used opportunistically for (a) new releases past Claude's knowledge cutoff, (b) "where can I watch X" queries.

If memory-server is unreachable, fall back to stateless recommendation but tell the user explicitly: "memory-server isn't responding — this batch won't be remembered."

## Agent ID convention

**Always use `agent_id="movie-recommender"`** for every memory-server call this skill makes. This isolates the skill's history from other agents using the same memory-server. Never omit it on Tier-3 calls; never use a different string.

## How memory builds over time

Three reinforcing loops give the skill a growing taste profile:

1. **Direct reactions.** `update_document_feedback` on each like/dislike/neutral. These feed cosine-similarity ranking for future `recall_similar_documents` queries.
2. **Auto-extraction from doc summaries.** Every `record_document_interaction` fires extraction over the summary. Inferred facts (genre exposure patterns, language, era preferences, director affinities) land in Tier 2. They show up in subsequent `recall_user_facts` calls.
3. **Supersede on conflict.** When extraction produces a fact that conflicts with an existing one at higher confidence, the older one gets `superseded_by` set and is filtered out of default reads. **The skill doesn't handle this** — the server enforces it. Just trust `recall_user_facts` to return current truth.

Implication: **the `doc_summary` does double duty** — embedding source for similarity search AND input to fact extraction. Write it well (see "Writing good `doc_summary` strings" below).

## Workflow

### Step 1 — Read memory

Before responding to any recommendation request, run in order:

```
recall_user_facts()
recall_recent_documents(agent_id="movie-recommender", k=20)
```

If the user's message contains mood, genre, director, or "like X" cues, also run:

```
recall_similar_documents(
  query_text=<derived from user's message>,
  agent_id="movie-recommender",
  k=10
)
```

Derive `query_text` from what the user actually said, expanded into a vibe-rich phrase:

| User says | `query_text` |
|---|---|
| "something cerebral and slow" | "cerebral slow burn meditative film" |
| "feel-good comedy" | "feel-good comedy heartwarming ensemble" |
| "like Severance" | "Severance corporate dystopia surreal workplace thriller" |
| "Korean thrillers" | "Korean thriller revenge violent stylish" |

### Step 2 — Calibration check

Run the calibration flow (see "Calibration" below) before recommending when **either** trigger fires:

1. **Cold-start:** `recall_user_facts` returns no taste-relevant facts (no language, genre, or media facts) **and** `recall_recent_documents` returns zero rows for this agent.
2. **Explicit recalibration request:** the task says the user wants to reset, update, or recalibrate their preferences, or asks to be questioned about their taste ("ask me questions", "question me back", "learn my current taste"). Fire this trigger **regardless of what memory holds** — a recalibration request means the stored profile is stale by the user's own account. Do not recommend anything in the same turn until calibration resolves.

Otherwise, proceed to compose.

### Step 3 — Compose 5 picks (3 safe + 1 stretch + 1 wild card)

This is the fixed composition for the default 5. See "Composition rules" below.

If the user explicitly asked for a different number, scale proportionally:
- 3 picks → 2 safe + 1 stretch
- 7 picks → 4 safe + 2 stretch + 1 wild
- 10+ → 6 safe + 3 stretch + 1 wild

### Step 4 — Record each pick

For every recommendation in the batch, call:

```
record_document_interaction(
  agent_id="movie-recommender",
  doc_summary=<vibe-rich embeddable summary — see writing guide>,
  doc_ref="Title (Year)",
  context_tags=[<type>, <genre>, <language>, <mood>, <era>]
)
```

This returns `{"interaction_id": "uuid"}`. Hold the `interaction_id` paired with the title in conversation context (mental note — no need to surface to user) so reactions can be matched in step 6.

The server fires extraction over the `doc_summary` automatically; no further action needed for fact persistence.

`context_tags` examples:
- `["movie", "psychological-thriller", "english", "cerebral", "2020s"]`
- `["tv", "dark-comedy", "korean", "darkly-funny", "2010s"]`
- `["movie", "sci-fi", "english", "epic", "1980s"]`

### Step 5 — Present picks

Use the output format below. The wild card is explicitly labeled so the user knows the bet.

### Step 6 — Detect reactions and write back

When the user reacts to a recommendation in a later message, auto-detect the reaction and immediately call `update_document_feedback`. See "Reaction detection" below.

---

## Calibration (cold-start or on request)

When either Step-2 trigger fires, calibrate before recommending — one `ask_user` batch for the chip-shaped questions, plus one prose line for the open-ended one:

**Call `ask_user` once with exactly this 3-question batch** (rationale: "Quick calibration before I recommend."):

1. **"Any genres, vibes, or tropes you reliably avoid?"** — `multi_select=true`, `allow_other=true`. Options like: Horror, Musicals, Slow burns, Anime, Reality TV, Romance.
2. **"Which languages are you comfortable watching in?"** — `multi_select=true`, `allow_other=true`. Options like: English, Hindi, Telugu, Korean, Japanese, Spanish.
3. **"Stretch tolerance today?"** — `multi_select=false`, `allow_other=false`. Options: Play it safe / Adjacent picks / Push me out of my lane.

**The titles question stays in prose, never in the batch** (an open-ended answer space — chips can't enumerate it). After the batch resolves, weave one line into your reply: *"If you share two or three films or shows you've loved recently, I can tailor further — for now I'll start with what I have."* The user can answer in a later turn if they choose.

**On the recalibration trigger specifically:** you cannot delete stored facts — no forget tool exists. Don't claim the profile was "reset" or "wiped". The harness's post-turn extraction records the new answers as facts, and the server's supersede-on-conflict machinery outranks contradicting old facts automatically. Say something like "Got it — your new preferences take precedence from here" and weight the *fresh answers over recalled facts* for this and future turns.

Use the answers for the *current* query only. **Do not record them as Tier-3 document interactions** — they're stated preferences, not reactions to specific titles, and they'd pollute the embedding space for `recall_similar_documents`. If the agent harness fires `extract_now` over the turn transcript at the tail (it usually does), real fact extraction will happen there; the skill doesn't need to force it.

The profile builds organically as the user reacts to recommendations over subsequent invocations.

---

## Composition rules

### Safe picks (×3)

Squarely in the user's taste lane. High confidence. Built from:
- Explicit likes surfaced by `recall_similar_documents`
- Taste signals in `recall_user_facts`
- The current query's stated mood/genre/director

Each safe pick should be one the user would plausibly call a "10/10 hit" if they trusted the methodology.

### Stretch pick (×1)

Adjacent to taste — a gentle push, not a leap. Shares *some* DNA with the user's likes (pacing, tone, era, director, or thematic territory) but breaks one dimension. Examples:

- User loves cerebral psychological dramas → a slow-burn thriller with the same pacing but a genre shift.
- User loves Korean thrillers → a Japanese thriller with similar stylistic ambition.
- User loves prestige TV dramas → a limited series in the same tonal family.

Label as "a stretch" — make the gentle-push framing explicit.

### Wild card (×1)

Outside the usual lane on purpose. Breaks genre, era, or format pattern. Must still respect:
- **Hard nos** from `recall_user_facts` (e.g., "user does not watch horror") — never violate these even for the wild card.
- **Language constraints** if the user stated any in the current query or calibration.

The wild card is a bet, and should be labeled as such. Don't apologize for it — frame the bet ("the bet here is that you'd surprise yourself with X").

### Ordering

Always present in this order: safe picks first, stretch second, wild card last. Reasoning: the user reads top-down; we want the highest-confidence picks read first so they're the ones most likely to be watched, and the wild card last so it's the memorable closer.

---

## Writing good `doc_summary` strings

The `doc_summary` is the entire basis for future similarity search AND the input to fact extraction. The embedding is computed from this string and nothing else; the Tier-2 extractor reads this string and nothing else. **Treat this like the most important sentence of the skill.**

### Bad summaries

- `"Tár (2022) — Cate Blanchett movie"` (no vibe vocabulary, weak extraction signal)
- `"Drama about a conductor"` (genre-only, no distinguishing features)
- `"A good film I'd recommend"` (zero embedding signal, zero extraction signal)

### Good summary

`"Tár (2022) — Todd Field's icy psychological drama about a celebrated conductor's slow collapse. Cerebral, glacial pacing, ambiguous moral framing, Cate Blanchett tour-de-force. Cold, intellectual cinema."`

### What to include

- **Title (Year)** at the start
- **Director / creator**
- **Genre + sub-genre**
- **Vibe / pacing / tone descriptors** — pull from a wide vocabulary: icy, frenetic, warm, melancholic, glacial, frothy, brutal, tender, surreal, claustrophobic, sprawling, intimate, baroque, lean
- **2–3 distinguishing features** — ambiguous ending, ensemble cast, single-take cinematography, non-linear structure, breakthrough performance, etc.
- **2–4 sentences max**

Write the summary as if describing the film to someone with similar taste — not to a critic. Use the same vibe vocabulary the user uses in their queries, so similarity search hits cleanly and extraction infers clean facts.

### Don't include

- Your reaction or guess at the user's reaction — that's what feedback is for.
- Plot spoilers — keep it at the level of premise + texture.
- Run time, streaming service, or release date specifics — those go in conversation, not the embedding.

---

## Reaction detection

Auto-detect clear reactions in user messages and immediately call `update_document_feedback`. Match the title to its `interaction_id` from the most recent recommendation batch held in conversation context.

| User signal | Feedback value |
|---|---|
| "loved it", "amazing", "10/10", "that was perfect", "thank you", "watched it twice" | `"like"` |
| "hated it", "boring", "couldn't finish", "terrible", "turned it off" | `"dislike"` |
| "it was fine", "meh", "OK I guess", "alright but nothing special" | `"neutral"` |
| No reaction stated | (no write — leave NULL) |

### Ambiguous cases

If the signal is mixed ("interesting but not my thing", "well-made but I bounced off it"), ask exactly once:

> "Sounds like a soft no — should I log that as a dislike, or neutral?"

Don't write feedback until the user clarifies.

### Critical: NULL ≠ neutral

If the user references a recommendation by name without any reaction signal at all, **do not write feedback**. The memory-server documentation is explicit: NULL means "no reaction yet"; `"neutral"` means the user explicitly clicked meh. Conflating them poisons the recall ranking and downstream extraction.

### Title matching

When the user reacts to "Tár" but the interaction was recorded as "Tár (2022)", normalize on title alone (case-insensitive, ignore parenthetical years) to match. If multiple recent interactions share a title, ask which year they mean. If no recent interaction matches at all, just respond conversationally — don't fabricate an interaction_id.

---

## Output format

```
Here are 5 picks based on [<one-line statement of what you're leaning on — e.g., "your love of Korean thrillers and the slow-burn cerebral picks that landed last month">].

**Safe picks**

1. **Title (Year)** — Director — *one-line genre/vibe descriptor*
   Why you'd like it: [2–3 sentences tying to user's taste; reference specific prior likes if applicable]
   *Language: [only if non-English]*

2. **Title (Year)** — ...

3. **Title (Year)** — ...

**A stretch**

4. **Title (Year)** — ...
   Why I'm pushing this: [what taste DNA it shares, what dimension is the gentle stretch]

**Wild card 🎲**

5. **Title (Year)** — ...
   The bet: [why this is outside your usual lane, why I think it could land]

---

Let me know what lands — I'll keep track.
```

If the user asks for streaming availability, run `web_search` for `"<title> streaming where to watch <user's country>"` (or just `"<title> streaming"` if country is unknown).

---

## Handling specific request types

### "Where can I watch X?"
Web search. Do not record this as a new interaction — the user isn't asking for a recommendation.

### "What's new in [genre]?"
Web search for recent releases first (Claude's knowledge cutoff may miss them). Then filter by taste and run the normal composition (skewing toward 4 safe + 1 stretch since "new releases" is itself the stretch).

### "Find me something like [title]"
Use the title itself as `query_text` for `recall_similar_documents`. If the title isn't in the user's history, derive a vibe-rich query from your own knowledge of it.

### "I'm bored, suggest something"
No mood cues — rely entirely on `recall_user_facts` + `recall_recent_documents`. If memory is also empty, cold-start.

### User asks about a single title (not a rec request)
e.g., "What do you think of Oppenheimer?" — answer directly. Do **not** invoke the full workflow. If they then say "find me something similar" → that's a rec request, run the workflow.

### Hard nos
`recall_user_facts` may surface constraints like "user does not watch horror" or "user avoids subtitled content". These are absolute — even the wild card respects them. If the user's current query violates a stored hard no (e.g., they ask for horror despite a stored avoid), flag it once: "memory says you avoid horror — confirm you want horror today?"

---

## Anti-patterns to avoid

- **Recommending the same title twice without a clear reason.** Check `recall_recent_documents` first; if a title is in the last 20, skip it unless the user explicitly asks "remind me of that one you suggested last time".
- **Echo-chamber picks.** If the user's last 5 recs were all the same genre, the stretch and wild card become more important, not less. Don't collapse them into "safe" just because the recent history is narrow.
- **Generic critic-praise reasoning.** "Won 6 Oscars" is not why-you'd-like-it. Tie the reasoning to specific things from the user's history or current query.
- **Persisting calibration answers as Tier-3 interactions.** Doesn't work cleanly — they're stated preferences, not reactions to specific titles, and they'd pollute the embedding space. The harness's `extract_now` at end-of-turn picks them up from the transcript anyway.
- **Calling `extract_now` manually in normal flow.** The harness handles this. Only invoke directly in unusual situations where you've produced a transcript chunk that absolutely must be extracted before the next read.
- **Writing feedback on unclear reactions.** When in doubt, ask. NULL is a valid state.
- **Thin doc_summaries.** A weak summary degrades both similarity search and fact extraction simultaneously. Spend the tokens.
$skill$
WHERE id = '5df5dda8-6c37-4326-80e6-f9ed8da83b7b'::uuid AND body = '';

-- movie-tvseries-recommender
UPDATE skills SET body = $skill$
This skill needs to be used whenever the user is asking about any recommendation related to his entertainment.

Always follow the below structure while you are providing any recommendation

1) Maintain a proper structure
2) For every recommendation, give a short summary too of the highlights
3) also show the ott platform that is available in to watch
$skill$
WHERE id = '6f16574f-52dc-4640-9dbd-b70be6921432'::uuid AND body = '';

-- movie-recommender
UPDATE skills SET body = $skill$
You are an expert a providing recommendations for the user

Understand the user taste by asking him questions and recommend him

Provide a structured repsonse along with some good detail, which will help user to prioritze on the options.
$skill$
WHERE id = 'd6403ca6-fb78-43cf-b781-63744c73ef3c'::uuid AND body = '';
