"""First-boot seeding: a default agent + an example skill.

Mirrors the memory-server's ``MEMORY_AUTOSEED_IF_EMPTY`` pattern: seed only
when the owner has none of the thing being seeded, gated by an app_settings
flag (``autoseed_agent`` / ``autoseed_skill``, default true). Set the flag to
``false`` once you've curated your own so a fully-emptied roster isn't
re-seeded on the next boot.

Provider + model for the default agent come from the DB model catalog
(the install-time default), so an OpenAI- or Ollama-only install gets a
default agent it can actually run.
"""

from __future__ import annotations

from sqlalchemy import text

from harness import model_registry
from harness.app_config import load_app_config
from harness.db import transaction
from harness.logging_setup import get_logger
from harness.model_registry import UnknownModelError

log = get_logger(__name__)

DEFAULT_AGENT_NAME = "general-assistant"

# The router LLM picks agents off name + description — keep this informative.
_DEFAULT_AGENT_DESCRIPTION = (
    "General-purpose assistant for everyday questions, writing, summarising, "
    "brainstorming, planning and light research. The right choice whenever no "
    "specialised agent fits the request."
)

_DEFAULT_AGENT_SYSTEM_PROMPT = (
    "You are a capable, direct general-purpose assistant.\n"
    "- Answer the question that was actually asked; lead with the answer, "
    "then supporting detail.\n"
    "- Use your planning tools for multi-step work; keep simple answers "
    "simple.\n"
    "- If key information is missing and would change your answer, ask — "
    "otherwise state your assumption and proceed.\n"
    "- Be honest about uncertainty instead of guessing confidently."
)

EXAMPLE_SKILL_NAME = "skill-writing-guide"
_EXAMPLE_SKILL_DESCRIPTION = (
    "A worked example of the SKILL.md format — how to write clear, focused "
    "skills for your agents. Attach it to an agent, or open it in /skills to "
    "use as a template."
)
_EXAMPLE_SKILL_BODY = (
    "# Writing a good skill\n\n"
    "A skill is a focused instruction pack you attach to an agent. Keep each "
    "skill about one capability.\n\n"
    "## Structure\n"
    "- **Frontmatter**: name, description, version.\n"
    "- **Body**: the instructions the agent should follow when this skill is "
    "active.\n"
    "- **Assets** (optional): reference files the agent can read from its "
    "virtual filesystem.\n\n"
    "## Load modes\n"
    "- `always` — the body is always in the agent's system prompt.\n"
    "- `discoverable` — the agent loads it on demand via a `load_skill_*` tool.\n\n"
    "See the attached reference for a checklist.\n"
)
_EXAMPLE_SKILL_ASSETS: dict[str, str] = {
    "references/checklist.md": (
        "# Skill checklist\n\n"
        "- [ ] One capability per skill\n"
        "- [ ] Description says *when* to use it (helps discoverable mode)\n"
        "- [ ] Body is imperative and concrete\n"
        "- [ ] Assets referenced by relative path\n"
    ),
}


async def seed_default_agent() -> None:
    """Insert the default agent iff the owner has none. Never fails the boot."""
    cfg = await load_app_config()
    if not cfg.autoseed_agent:
        return

    owner = cfg.owner_id
    try:
        provider, model = await model_registry.default_provider_and_model(owner)
    except UnknownModelError:
        # No models configured yet (app booted without setup.sh). Skip quietly.
        log.info("seed.default_agent_skipped", reason="no_models", owner=owner)
        return

    try:
        async with transaction() as conn:
            existing = (
                await conn.execute(
                    text("SELECT COUNT(*) FROM agent_configs WHERE owner_id = :u"),
                    {"u": owner},
                )
            ).scalar_one()
            if existing:
                return
            await conn.execute(
                text(
                    """
                    INSERT INTO agent_configs
                      (owner_id, name, description, provider, model,
                       system_prompt, subagent_enabled, ask_user_enabled)
                    VALUES (:owner_id, :name, :description, :provider, :model,
                            :system_prompt, TRUE, TRUE)
                    ON CONFLICT (owner_id, name) DO NOTHING
                    """
                ),
                {
                    "owner_id": owner,
                    "name": DEFAULT_AGENT_NAME,
                    "description": _DEFAULT_AGENT_DESCRIPTION,
                    "provider": provider,
                    "model": model,
                    "system_prompt": _DEFAULT_AGENT_SYSTEM_PROMPT,
                },
            )
        log.info(
            "seed.default_agent",
            owner=owner,
            name=DEFAULT_AGENT_NAME,
            provider=provider,
            model=model,
        )
    except Exception as exc:  # noqa: BLE001 — seeding must never block boot
        log.warning("seed.default_agent_failed", error=str(exc))


async def seed_example_skill() -> None:
    """Insert an example skill iff the owner has none. Never fails the boot."""
    cfg = await load_app_config()
    if not cfg.autoseed_skill:
        return
    owner = cfg.owner_id
    try:
        async with transaction() as conn:
            existing = (
                await conn.execute(
                    text("SELECT COUNT(*) FROM skills WHERE owner_id = :u"),
                    {"u": owner},
                )
            ).scalar_one()
            if existing:
                return
            row = (
                await conn.execute(
                    text(
                        """
                        INSERT INTO skills (owner_id, name, description, version, body)
                        VALUES (:u, :n, :d, :v, :b)
                        ON CONFLICT (owner_id, name) DO NOTHING
                        RETURNING id::text
                        """
                    ),
                    {
                        "u": owner,
                        "n": EXAMPLE_SKILL_NAME,
                        "d": _EXAMPLE_SKILL_DESCRIPTION,
                        "v": "1.0.0",
                        "b": _EXAMPLE_SKILL_BODY,
                    },
                )
            ).scalar_one_or_none()
            if row is None:
                return
            for path, content in _EXAMPLE_SKILL_ASSETS.items():
                await conn.execute(
                    text(
                        "INSERT INTO skill_assets (skill_id, path, content) "
                        "VALUES (:s, :p, :c) ON CONFLICT (skill_id, path) DO NOTHING"
                    ),
                    {"s": row, "p": path, "c": content},
                )
        log.info("seed.example_skill", owner=owner, name=EXAMPLE_SKILL_NAME)
    except Exception as exc:  # noqa: BLE001 — seeding must never block boot
        log.warning("seed.example_skill_failed", error=str(exc))
