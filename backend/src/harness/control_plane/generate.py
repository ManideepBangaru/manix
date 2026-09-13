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
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness import model_registry
from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.db import connection
from harness.logging_setup import get_logger
from harness.model_registry import UnknownModelError
from harness.models import GenerateAgentPromptRequest, GenerateSkillRequest

log = get_logger(__name__)

_TIMEOUT_SECONDS = 60.0
_TEMPERATURE = 0.4  # a little room to write prose, still steered by the schema

# Pool size for the empty-chat marquee. Deep enough that the loop does not read
# as three cards repeating, shallow enough that opening a chat is not a long
# generation on a large roster.
_EXAMPLES_PER_AGENT = 4
_EXAMPLES_TOTAL_CAP = 16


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


class _ChatExample(BaseModel):
    agent_name: str = Field(
        description="Exactly one of the agent names given, verbatim."
    )
    prompt: str = Field(
        description=(
            "A short first-person request a user would actually type to start "
            "a conversation with that agent. One sentence, under 80 characters, "
            "no trailing period, no quotes."
        )
    )


class _ChatExamplesDraft(BaseModel):
    examples: list[_ChatExample] = Field(
        description=(
            "Several examples per agent, grouped by agent, in the order the "
            "agents were given."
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

_CHAT_EXAMPLES_SYSTEM_PROMPT = """You write example opening messages for a \
personal multi-agent assistant's empty chat screen.

You are given the user's own subagents — each with a name and a description \
written for the supervisor that routes to it. For EACH agent, write one \
example request the user might type to start a conversation that would be \
routed to that agent.

Rules:
- First person, as the user speaking ("Find me ...", "Summarise ...").
- Concrete and specific enough to be worth clicking — not "Help me with movies".
- Under 80 characters. No trailing period. No quotes. No agent names in the text.
- Stay inside what the agent's description actually claims. Do not invent \
capabilities it does not have.
- Write EXACTLY the requested number of examples for each agent, using the \
agent's name verbatim.
- Vary them: different tasks, different phrasings, different lengths. They are \
shown side by side, so two that read alike are a wasted slot.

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


async def generate_chat_examples(request: Request) -> Response:
    """Draft one example opening message per enabled subagent.

    Feeds the empty-chat screen. Unlike the other two routes in this module
    this is **not** user-clicked — it fires when a new chat is opened — so it
    fails soft like ``memory_extract`` rather than surfacing a toast: on any
    error the caller gets ``[]`` and simply renders no cards. A blank area is a
    fine empty chat; an error banner on every new chat is not.

    The roster is read here rather than taken from the request so the client
    cannot ask us to describe agents it does not own.
    """
    user_id = current_user_id(request)
    sql = text(
        """
        SELECT id, name, description FROM agent_configs
        WHERE (owner_id = :u OR visibility = 'public')
          AND subagent_enabled IS NOT FALSE
        ORDER BY name
        """
    )
    async with connection() as conn:
        rows = (await conn.execute(sql, {"u": user_id})).mappings().all()
    roster = [dict(r) for r in rows]
    if not roster:
        return ok([])

    by_name = {str(r["name"]): r for r in roster}
    listing = "\n".join(
        f"- {r['name']}: {str(r['description'] or '').strip() or '(no description)'}"
        for r in roster
    )
    # The empty screen scrolls these in two opposing rows, so it needs a pool
    # deep enough that the loop is not obviously three cards repeating. Per
    # agent rather than a flat total, so one agent cannot crowd out the rest —
    # and capped so a large roster does not turn one chat open into a very long
    # generation.
    per_agent = max(1, min(_EXAMPLES_PER_AGENT, _EXAMPLES_TOTAL_CAP // len(roster)))
    draft = await _generate(
        user_id,
        _CHAT_EXAMPLES_SYSTEM_PROMPT,
        f"The user's subagents:\n{listing}\n\n"
        f"Write {per_agent} example{'s' if per_agent != 1 else ''} for each agent.",
        _ChatExamplesDraft,
    )
    if isinstance(draft, JSONResponse):
        log.info("generate.chat_examples_soft_failed", user_id=user_id)
        return ok([])

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ex in draft.examples:
        row = by_name.get(ex.agent_name.strip())
        prompt = ex.prompt.strip()
        # Drop hallucinated agent names — a card that routes nowhere is worse
        # than one fewer card — and near-duplicate prompts, which are obvious
        # when two of them scroll past together.
        key = prompt.casefold()
        if row is None or not prompt or key in seen:
            continue
        seen.add(key)
        out.append(
            {"agent_id": str(row["id"]), "agent_name": str(row["name"]), "prompt": prompt}
        )
        if len(out) >= _EXAMPLES_TOTAL_CAP:
            break
    return ok(out)


routes: list[Route] = [
    Route("/generate/agent-prompt", generate_agent_prompt, methods=["POST"]),
    Route("/generate/skill", generate_skill, methods=["POST"]),
    Route("/generate/chat-examples", generate_chat_examples, methods=["POST"]),
]
