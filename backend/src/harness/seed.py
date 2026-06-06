"""First-boot autoseed: give a fresh install one working agent.

Without this, a brand-new install lands on ``/chat`` with an empty subagent
registry — the supervisor has nothing to route to, and the empty-state hero
advertises capabilities that don't exist yet. Seeding one general-purpose
agent makes the very first message work, removing the "create an agent before
anything happens" cliff.

Design decisions (kept deliberately in sync with the frontend onboarding
gate — see ``frontend/components/chat/OnboardingHero.tsx``):

* **"Usable provider" excludes Ollama.** ``/providers`` reports Ollama as
  always-configured, but we cannot verify at boot that the daemon is up or
  that a model is pulled. Seeding an Ollama agent that points at an absent
  model would recreate the exact broken-default cliff we're removing. So the
  fallback chain is anthropic → openai → google and we **skip** seeding when
  no cloud key is set. An Ollama-only user instead sees the gate's "create
  your first agent" card and picks Ollama explicitly in the form.

* **The agent description claims the catch-all.** The router sends any request
  "no specialist clearly owns" to chitchat (see ``router_prompt.py`` rule 1).
  A generic agent with a vague description would therefore never be delegated
  to. The description below explicitly claims ownership of substantive general
  work so the very first real question routes here instead of falling through
  to chitchat.

* **Idempotent + boot-safe.** Runs on every boot but inserts only when the
  owner has zero agents. The caller wraps this so a seeding failure can never
  take the backend down (autoseed is convenience, not critical path).
"""

from __future__ import annotations

import os

from sqlalchemy import text

from harness.db import transaction
from harness.logging_setup import get_logger
from harness.supervisor import invalidate_supervisor

log = get_logger(__name__)

# Fallback order for the seed agent's provider. Ollama is intentionally
# excluded — see module docstring. First env var that is set wins; the paired
# model is a sensible mini-class default for that provider.
_PROVIDER_CHAIN: list[tuple[str, str, str]] = [
    ("ANTHROPIC_API_KEY", "anthropic", "claude-haiku-4-5-20251001"),
    ("OPENAI_API_KEY", "openai", "gpt-4o-mini"),
    ("GOOGLE_API_KEY", "google", "gemini-2.0-flash"),
]

_SEED_NAME = "assistant"
_SEED_DESCRIPTION = (
    "General-purpose assistant. Owns any substantive request that no other "
    "specialist clearly handles — answering questions, explaining concepts, "
    "writing and editing, analysis, planning, step-by-step reasoning, and "
    "light research. This is the default destination for real work; only pure "
    "small talk should stay with the router."
)
_SEED_SYSTEM_PROMPT = (
    "You are a capable, friendly general-purpose assistant. Help the user with "
    "whatever they ask: answer questions, explain clearly, write and edit, "
    "reason step by step, and do light research. When a task is ambiguous, ask "
    "a brief clarifying question before diving in. Be concise by default and "
    "expand when the user wants depth."
)


def _pick_configured_provider() -> tuple[str, str] | None:
    """Return ``(provider, model)`` for the first configured cloud key, or None.

    Ollama is deliberately not a fallback here (see module docstring)."""
    for env_var, provider, model in _PROVIDER_CHAIN:
        if os.environ.get(env_var):
            return provider, model
    return None


async def autoseed_default_agent(owner_id: str) -> int:
    """Create one default agent for ``owner_id`` iff they have none yet.

    Returns the number of agents inserted (0 if skipped — already has agents,
    or no usable cloud provider configured). Idempotent: safe to call on every
    boot. Defensively upserts the owner's ``users`` row first so the
    ``agent_configs.owner_id`` foreign key is satisfied even for owners not
    seeded by migration 001.
    """
    async with transaction() as conn:
        existing = (
            await conn.execute(
                text("SELECT 1 FROM agent_configs WHERE owner_id = :u LIMIT 1"),
                {"u": owner_id},
            )
        ).first()
        if existing is not None:
            log.debug("autoseed.skip_nonempty", owner=owner_id)
            return 0

        picked = _pick_configured_provider()
        if picked is None:
            log.info("autoseed.skip_no_cloud_provider", owner=owner_id)
            return 0
        provider, model = picked

        # Satisfy the users FK for non-'me' owners (migration 001 only seeds
        # 'me'). No-op when the row already exists.
        await conn.execute(
            text(
                "INSERT INTO users (id, email) VALUES (:u, NULL) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"u": owner_id},
        )

        await conn.execute(
            text(
                """
                INSERT INTO agent_configs
                  (owner_id, name, description, provider, model, system_prompt,
                   visibility, require_tool_approval, ask_user_enabled,
                   subagent_enabled)
                VALUES
                  (:owner_id, :name, :description, :provider, :model,
                   :system_prompt, 'private', FALSE, TRUE, TRUE)
                ON CONFLICT (owner_id, name) DO NOTHING
                """
            ),
            {
                "owner_id": owner_id,
                "name": _SEED_NAME,
                "description": _SEED_DESCRIPTION,
                "provider": provider,
                "model": model,
                "system_prompt": _SEED_SYSTEM_PROMPT,
            },
        )

    invalidate_supervisor(owner_id)
    log.info(
        "autoseed.inserted",
        owner=owner_id,
        agent=_SEED_NAME,
        provider=provider,
        model=model,
    )
    return 1
