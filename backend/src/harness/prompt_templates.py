"""Database-backed runtime prompt templates.

This module intentionally contains no LLM-facing instruction text. Template
content is seeded and versioned in PostgreSQL; callers supply only constrained
runtime values for rendering.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text

from harness.db import connection

ROUTER_TEMPLATE = "supervisor_router"
CHITCHAT_TEMPLATE = "supervisor_chitchat"
ASK_USER_POLICY_TEMPLATE = "subagent_ask_user_policy"
ASK_USER_DESCRIPTION_TEMPLATE = "tool_ask_user_description"
RESEARCH_DESCRIPTION_TEMPLATE = "subagent_research_description"
RESEARCH_PROMPT_TEMPLATE = "subagent_research_prompt"
SUMMARIZER_DESCRIPTION_TEMPLATE = "subagent_summarizer_description"
SUMMARIZER_PROMPT_TEMPLATE = "subagent_summarizer_prompt"
CALIBRATION_FIRST_POLICY_TEMPLATE = "subagent_calibration_first_policy"
ALWAYS_CONFIRM_POLICY_TEMPLATE = "subagent_always_confirm_policy"

REQUIRED_TEMPLATE_KEYS = (
    ROUTER_TEMPLATE,
    CHITCHAT_TEMPLATE,
    ASK_USER_POLICY_TEMPLATE,
    ASK_USER_DESCRIPTION_TEMPLATE,
    RESEARCH_DESCRIPTION_TEMPLATE,
    RESEARCH_PROMPT_TEMPLATE,
    SUMMARIZER_DESCRIPTION_TEMPLATE,
    SUMMARIZER_PROMPT_TEMPLATE,
    CALIBRATION_FIRST_POLICY_TEMPLATE,
    ALWAYS_CONFIRM_POLICY_TEMPLATE,
)


@dataclass(frozen=True)
class PromptTemplate:
    key: str
    content: str
    version: int


async def load_prompt_templates(
    keys: tuple[str, ...] = REQUIRED_TEMPLATE_KEYS,
) -> dict[str, PromptTemplate]:
    """Load required live templates, failing closed when the DB is incomplete."""
    async with connection() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT key, content, version FROM prompt_templates "
                    "WHERE key = ANY(:keys)"
                ),
                {"keys": list(keys)},
            )
        ).mappings().all()
    found = {
        str(row["key"]): PromptTemplate(
            key=str(row["key"]), content=str(row["content"]), version=int(row["version"])
        )
        for row in rows
    }
    missing = [key for key in keys if key not in found or not found[key].content.strip()]
    if missing:
        raise RuntimeError(f"missing required prompt templates: {', '.join(missing)}")
    return found


def render(template: PromptTemplate, **values: str) -> str:
    """Render a template with named runtime values and fail on malformed text."""
    try:
        return template.content.format(**values)
    except KeyError as exc:
        raise RuntimeError(f"prompt template {template.key!r} has unknown variable {exc}") from exc
