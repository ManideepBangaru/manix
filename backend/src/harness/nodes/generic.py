"""Generic node: harness-level fallback. Single LLM call, no tools in v1."""

from __future__ import annotations

from typing import Awaitable, Callable

import structlog
from langchain.chat_models import init_chat_model
from langchain_core.messages import SystemMessage
from langgraph.graph import END
from langgraph.types import Command

from harness.state import SupervisorState

log = structlog.get_logger(__name__)

DEFAULT_GENERIC_MODEL = "anthropic:claude-haiku-4-5-20251001"

GENERIC_SYSTEM_PROMPT = (
    "You are the default assistant of a personal agent harness. The user "
    "has configured zero or more specialized subagents (each with its own "
    "tools, skills, and system prompt); the router has decided this turn is "
    "not for any of them.\n\n"
    "Answer directly and concisely. Handle greetings, meta questions about "
    "the harness, clarifying questions, and general conversation. If the "
    "user asks for something a specialized subagent would clearly own and "
    "you can tell they have one configured, suggest they rephrase to invoke "
    "it — but don't invent capabilities you can't see."
)


def build_generic_node(
    model: str = DEFAULT_GENERIC_MODEL,
) -> Callable[[SupervisorState], Awaitable[Command]]:
    llm = init_chat_model(model)

    async def generic(state: SupervisorState) -> Command:
        response = await llm.ainvoke(
            [SystemMessage(GENERIC_SYSTEM_PROMPT), *state["messages"]]
        )
        log.info("generic.responded", chars=len(response.content or ""))
        return Command(goto=END, update={"messages": [response]})

    return generic
