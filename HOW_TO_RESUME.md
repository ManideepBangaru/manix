# How to Resume This Project in Claude Code

This is your runbook for moving from "design done in claude.ai" to "implementation in Claude Code" without losing context.

---

## What you have

Four files in this handoff packet:

| File | Purpose | Who reads it |
|---|---|---|
| `CLAUDE.md` | Terse project memory — preferences, conventions, locked decisions | **Claude Code auto-loads this from project root.** Also you. |
| `ARCHITECTURE.md` | Full v1.0 design with diagrams, rationale, state schemas, data model, wiring patterns | Claude (when implementing). You (when refreshing memory). |
| `DEFERRED.md` | Every postponed item with reasoning, triggers, and partial plans | Claude (so it doesn't accidentally implement these). You (when feature requests come up). |
| `HOW_TO_RESUME.md` | This file | You. |

Together these capture **everything** decided in the design conversation. There is no implicit context held only in the chat — it's all written down.

---

## Step-by-step: starting Claude Code

### 1. Create the project directory

```bash
mkdir -p ~/projects/agent-harness
cd ~/projects/agent-harness
git init
```

### 2. Drop the four handoff files into the root

```
~/projects/agent-harness/
├─ CLAUDE.md
├─ ARCHITECTURE.md
├─ DEFERRED.md
└─ HOW_TO_RESUME.md
```

### 3. (Recommended) Initial commit so the docs are versioned

```bash
git add CLAUDE.md ARCHITECTURE.md DEFERRED.md HOW_TO_RESUME.md
git commit -m "docs: v1.0 design handoff from claude.ai design session"
```

### 4. Open Claude Code in this directory

```bash
cd ~/projects/agent-harness
claude
```

Claude Code will automatically load `CLAUDE.md` as project memory — you'll see it acknowledged in the first response. `ARCHITECTURE.md` and `DEFERRED.md` are sitting there ready to be read but won't auto-load.

### 5. Paste this kickoff prompt

Copy the block below verbatim into Claude Code's first message:

```
We're resuming a project whose v1.0 design is locked. CLAUDE.md should already be loaded as project memory.

Before writing any code:
1. Read ARCHITECTURE.md in full (it has the topology, data model, wiring patterns, time travel + HITL approach, frontend structure — all the why behind the what in CLAUDE.md).
2. Read DEFERRED.md so you know what NOT to implement.
3. Confirm back to me: (a) the locked supervisor model and the lock-config-per-thread rule (so I know you read the right docs), (b) any ambiguity you found that you'd like clarified before implementation, (c) the order you'll generate files in (matching ARCHITECTURE.md's "Implementation plan" section).

Once I confirm, generate the full project tree as real, runnable files. Use uv for Python deps, pnpm for frontend. Default supervisor model: claude-haiku-4-5-20251001. Stack: LangGraph + deepagents + PostgresSaver + NextJS App Router + agent-chat-ui + Docker Compose.

If during implementation you find a reason to deviate from the locked design, stop and surface it as a tweak/refactor/rebuild classification per the production-architect skill conventions in CLAUDE.md. Do not silently change locked decisions.

Begin by reading the architecture documents.
```

### 6. Verify Claude Code understood the handoff

A correctly-resumed Claude Code response will:

- ✅ Acknowledge the v1.0 lock status
- ✅ Quote back the supervisor model: `claude-haiku-4-5-20251001`
- ✅ Quote back the lock-config-per-thread rule (snapshot `agent_config_version` at first message)
- ✅ List the implementation order (matching ARCHITECTURE.md's "Implementation plan")
- ✅ NOT propose implementing anything from `DEFERRED.md`
- ✅ Ask you to confirm before generating files

If any of those are missing or wrong, **stop and re-prompt** rather than letting it run. Most likely fix: tell it to "re-read ARCHITECTURE.md and DEFERRED.md, you missed [X]."

### 7. Greenlight implementation

Once Claude Code reads back the design correctly, reply with:

```
Confirmed. Proceed with implementation in the order you listed. Generate files completely — no stubs, no TODOs except where the design explicitly requires owner action (env var population). After each major component (backend core, control plane, frontend chat surface, frontend admin, infra), pause for me to review before moving on.
```

The "pause after each major component" pattern keeps the change reviewable. A 35-file dump is hard to audit; four ~10-file batches with an OK from you between each is much safer.

---

## What context does *not* get carried over

Be aware: Claude Code does **not** see:
- Our chat history on claude.ai
- The earlier v0.1 → v0.2 → v1.0 evolution of the design
- The discarded alternatives (single configurable graph, separate FastAPI, etc.)

That's fine — the locked design is what matters, and ARCHITECTURE.md captures the rationale. If Claude Code asks "why this and not that?" the answer is in the **Component selection** table or **Risks & known limitations** section. You usually won't need to re-explain.

If Claude Code proposes something that contradicts a locked decision, point it back at the relevant ARCHITECTURE.md section (or CLAUDE.md "What NOT to do") rather than re-arguing from scratch.

---

## After implementation: keeping the design current

CLAUDE.md and ARCHITECTURE.md are living documents. As you accept changes post-v1.0:

- **Tweak** (≤2 components, no schema change): apply, append a one-line entry to a `## Design changelog` section at the bottom of `ARCHITECTURE.md`.
- **Refactor** (3–5 components, additive schema change): pause, plan, get your nod, update affected sections of `ARCHITECTURE.md` (and `CLAUDE.md` if the changed thing is a locked decision).
- **Rebuild** (architectural style flip, non-additive schema change): explicit "this is a rebuild" call, restart from Phase a, archive the old design.

Claude Code (loaded via `CLAUDE.md`) is told to follow this discipline — but it's worth knowing yourself.

---

## If something feels off

If at any point during implementation Claude Code feels like it's drifting from the design (silently swapping libraries, ignoring `uv` for `pip`, generating partial files, etc.):

1. Stop it
2. Quote the relevant section of `CLAUDE.md` or `ARCHITECTURE.md`
3. Ask it to redo the step in compliance

The design has been locked deliberately. Drift is not a feature.

---

## TL;DR

1. Create folder, drop the 4 files, init git
2. Open Claude Code in folder
3. Paste the kickoff prompt
4. Verify Claude Code's read-back is accurate
5. Greenlight implementation in batches
6. Keep ARCHITECTURE.md updated as the source of truth

You're not losing context — it's all in the docs.
