"""Subagent dispatcher node: wraps a compiled deep_agent as a StateGraph node.

The node invokes the underlying graph with the parent's full message timeline,
takes only the delta (messages produced by the subagent), and returns a
Command that appends them to the supervisor's state and routes to END. The
supervisor never runs another LLM step after this — the subagent's final
AIMessage is what the user sees, with its formatting intact.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

import structlog
from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.graph import END
from langgraph.types import Command

from harness.state import AgentRegistryEntry, SupervisorState

log = structlog.get_logger(__name__)


def build_subagent_node(
    entry: AgentRegistryEntry,
    compiled_subagent: Runnable,
) -> Callable[[SupervisorState, RunnableConfig], Awaitable[Command]]:
    """Returns an async node fn that invokes the subagent and ends the run.

    `compiled_subagent` is whatever `subagent_factory.build_subagent(config)`
    returns — typically a compiled deep_agent graph that accepts and returns
    a dict with a `messages` key.
    """

    async def subagent_node(
        state: SupervisorState, config: RunnableConfig
    ) -> Command:
        parent_messages = state["messages"]
        before_len = len(parent_messages)

        result: dict[str, Any] = await compiled_subagent.ainvoke(
            {"messages": parent_messages}, config
        )

        returned = result.get("messages", [])
        # Delta only — the subagent echoed the parent messages back; the
        # add_messages reducer would dedupe anyway, but slicing keeps the
        # checkpoint payload small and traces readable.
        new_messages = returned[before_len:]

        log.info(
            "subagent.completed",
            agent_id=entry.agent_id,
            node=entry.node_name,
            version=entry.version,
            emitted=len(new_messages),
        )
        return Command(goto=END, update={"messages": new_messages})

    subagent_node.__name__ = entry.node_name
    return subagent_node
