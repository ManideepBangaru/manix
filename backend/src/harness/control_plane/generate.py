"""AI-assisted authoring routes.

One-shot LLM calls that draft an agent's system prompt or a whole SKILL.md
from a rough description the user typed. They run on the owner's DEFAULT
catalog model (``model_registry.default_provider_and_model``), the same way
memory extraction does.

Unlike ``memory_extract`` (a background call that fails soft and returns
``None``), these are user-clicked: errors are surfaced to the client with a
clear message and status — mirroring ``/agents/test``. The button spins, then
either fills the fields or shows a toast; it never silently no-ops.
"""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness import model_registry
from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.logging_setup import get_logger
from harness.model_registry import UnknownModelError
from harness.models import GenerateAgentPromptRequest, GenerateSkillRequest

log = get_logger(__name__)

_TIMEOUT_SECONDS = 60.0
_TEMPERATURE = 0.4  # a little room to write prose, still steered by the schema


# ---------------------------------------------------------------------------
# Structured-output schemas (the shape the model must return)
# ---------------------------------------------------------------------------


class _AgentPromptDraft(BaseModel):
    description: str = Field(
        description=(
            "A concise 1-2 sentence, third-person summary the SUPERVISOR reads "
            "to decide when to delegate to this agent. States scope and trigger "
            "conditions. No first/second person."
        )
    )
    system_prompt: str = Field(
        description=(
            "The full operating instructions the subagent itself follows, "
            "written in the second person ('You are ...'). Markdown allowed."
        )
    )


class _SkillDraft(BaseModel):
    name: str = Field(description="A kebab-case slug: lowercase letters, digits, hyphens.")
    description: str = Field(
        description="A single-line hook (<=120 chars) telling the agent WHEN to use this skill."
    )
    body: str = Field(
        description=(
            "The markdown body of SKILL.md WITHOUT the '---' frontmatter block: "
            "actionable instructions the agent follows when the skill is active."
        )
    )


# ---------------------------------------------------------------------------
# Meta-prompts — encode this harness's conventions so output actually fits
# ---------------------------------------------------------------------------

_AGENT_SYSTEM_PROMPT = """You help a user author a SUBAGENT for a personal multi-agent harness.

Topology: a supervisor LLM sits above several subagents and delegates work by \
calling transfer_to_<name>(task). You are given a rough description of what \
this subagent should do; turn it into two polished fields.

1. description — a concise 1-2 sentence summary the SUPERVISOR reads to decide \
when to route a task here. Write in the third person ("Handles ...", \
"Answers ..."). Make the agent's scope and trigger conditions obvious so \
routing is accurate. No first person, no "you".

2. system_prompt — the full instructions the subagent itself follows. Write in \
the second person ("You are ..."). Cover: role and goal, how to approach \
tasks, expected output format, and any guardrails implied by the description. \
Be specific and actionable — no generic filler, and do not invent capabilities \
the description doesn't imply. Use short markdown sections or bullet lists \
where they aid clarity.

Return structured output only."""

_SKILL_SYSTEM_PROMPT = """You help a user author an Anthropic-style SKILL for a personal agent harness.

A skill is a markdown pack: YAML frontmatter (name, description, version) plus \
a markdown body. An agent loads the body into context to gain a focused \
capability or workflow. You are given a rough description; turn it into a \
complete skill.

1. name — a short kebab-case slug (lowercase letters, digits, hyphens), e.g. \
"movie-recommender".

2. description — a single-line hook (<=120 chars) that tells the agent WHEN to \
use this skill; a loader step reads it to decide relevance.

3. body — the markdown body of SKILL.md. Do NOT include the '---' frontmatter \
block. Write clear, actionable instructions the agent follows when the skill \
is active: purpose, when to use it, a step-by-step procedure, and any \
conventions or output format. Use markdown headings and lists. Keep it \
focused and practical, not generic.

Return structured output only."""


async def _generate[T: BaseModel](
    user_id: str,
    system_prompt: str,
    user_prompt: str,
    schema: type[T],
) -> T | JSONResponse:
    """Run one structured-output call on the owner's default model.

    Returns the parsed schema instance, or a ``JSONResponse`` error the caller
    should return as-is.
    """
    try:
        provider, model = await model_registry.default_provider_and_model(user_id)
    except UnknownModelError:
        return err(
            "No default model configured — add one in Settings → Models & keys.",
            400,
        )

    try:
        chat = await model_registry.build_chat_model(
            user_id, provider, model, {"temperature": _TEMPERATURE}
        )
        structured = model_registry.structured_output(chat, schema)
        result: Any = await asyncio.wait_for(
            structured.ainvoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
            ),
            timeout=_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        log.warning("generate.timeout", user_id=user_id, provider=provider, model=model)
        return err(f"generation exceeded {int(_TIMEOUT_SECONDS)}s", 504)
    except ValueError as e:
        # init_chat_model raises ValueError on unknown provider/model combos.
        return err(f"invalid provider/model: {e}", 400)
    except Exception as exc:  # noqa: BLE001 — surface, don't crash the route
        log.warning(
            "generate.failed", user_id=user_id, provider=provider, model=model, error=str(exc)
        )
        return err(f"generation failed: {exc}", 502)

    if not isinstance(result, schema):
        try:
            result = schema.model_validate(result)
        except Exception:  # noqa: BLE001
            log.warning("generate.malformed", user_id=user_id, provider=provider, model=model)
            return err("model returned malformed output — try again", 502)
    return result


async def generate_agent_prompt(request: Request) -> Response:
    parsed = await parse_body(request, GenerateAgentPromptRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: GenerateAgentPromptRequest = parsed  # type: ignore[assignment]
    if not body.description.strip():
        return err("description is required to generate a prompt", 422)
    user_id = current_user_id(request)

    name_line = f"Agent name: {body.name.strip()}\n\n" if body.name.strip() else ""
    user_prompt = f"{name_line}Rough description of what this agent should do:\n{body.description.strip()}"

    draft = await _generate(user_id, _AGENT_SYSTEM_PROMPT, user_prompt, _AgentPromptDraft)
    if isinstance(draft, JSONResponse):
        return draft
    return ok({"description": draft.description, "system_prompt": draft.system_prompt})


async def generate_skill(request: Request) -> Response:
    parsed = await parse_body(request, GenerateSkillRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: GenerateSkillRequest = parsed  # type: ignore[assignment]
    if not body.description.strip():
        return err("description is required to generate a skill", 422)
    user_id = current_user_id(request)

    user_prompt = f"Rough description of what this skill should do:\n{body.description.strip()}"

    draft = await _generate(user_id, _SKILL_SYSTEM_PROMPT, user_prompt, _SkillDraft)
    if isinstance(draft, JSONResponse):
        return draft
    return ok(
        {"name": draft.name, "description": draft.description, "body": draft.body}
    )


routes: list[Route] = [
    Route("/generate/agent-prompt", generate_agent_prompt, methods=["POST"]),
    Route("/generate/skill", generate_skill, methods=["POST"]),
]
