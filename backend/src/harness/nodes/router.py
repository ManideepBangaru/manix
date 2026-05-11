"""Router node: one LLM call, emits Command(goto=<node>). Writes no messages."""

from __future__ import annotations

from typing import Awaitable, Callable

import structlog
from langchain.chat_models import init_chat_model
from langchain_core.messages import AnyMessage, SystemMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from harness.state import AgentRegistrySnapshot, SupervisorState

log = structlog.get_logger(__name__)

ROUTER_NODE = "router"
GENERIC_NODE = "generic"

DEFAULT_ROUTER_MODEL = "anthropic:claude-haiku-4-5-20251001"


class RouteDecision(BaseModel):
    """Structured output the router LLM is forced into."""

    destination: str = Field(
        ...,
        description=(
            "The node to hand off to: either 'generic' for chitchat, meta "
            "questions, or topics no subagent owns, or the exact node_name "
            "of a registered subagent."
        ),
    )
    reason: str = Field(..., description="One short sentence on why this route.")


def _build_system_prompt(snapshot: AgentRegistrySnapshot) -> str:
    lines = [
        "You are the router for a personal agent harness.",
        "Read the conversation and pick exactly one destination.",
        "",
        "Available destinations:",
        f"- {GENERIC_NODE}: harness-level chitchat, greetings, meta questions "
        "('what can you do?'), clarifying questions, or anything no subagent "
        "below owns.",
    ]
    for e in snapshot.entries:
        lines.append(f"- {e.node_name}: {e.description}")
    lines += [
        "",
        "Rules:",
        f"- If the last user turn fits a subagent's description, route there.",
        f"- Otherwise route to '{GENERIC_NODE}'.",
        "- Prefer the same destination as the prior turn unless the user "
        "clearly shifted topic.",
        "- Return only the destination name and a one-sentence reason.",
    ]
    return "\n".join(lines)


def build_router_node(
    model: str = DEFAULT_ROUTER_MODEL,
) -> Callable[[SupervisorState], Awaitable[Command]]:
    """Returns an async node fn that emits Command(goto=...) and nothing else."""

    llm = init_chat_model(model).with_structured_output(RouteDecision)

    async def router(state: SupervisorState) -> Command:
        snapshot = state.get("agent_config_snapshot") or AgentRegistrySnapshot()
        allowed = {GENERIC_NODE} | snapshot.node_names()

        messages: list[AnyMessage] = [
            SystemMessage(_build_system_prompt(snapshot)),
            *state["messages"],
        ]
        decision: RouteDecision = await llm.ainvoke(messages)

        target = decision.destination.strip()
        if target not in allowed:
            log.warning(
                "router.invalid_destination",
                destination=target,
                allowed=sorted(allowed),
                falling_back_to=GENERIC_NODE,
            )
            target = GENERIC_NODE

        log.info("router.decision", destination=target, reason=decision.reason)
        return Command(goto=target)

    return router
