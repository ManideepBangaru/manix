"""Shared state schema for the supervisor graph."""

from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field


class AgentRegistryEntry(BaseModel):
    """One row in a thread's locked agent registry.

    `node_name` is the StateGraph node id the router will hand off to. It is
    derived from `agent_id` (not `name`) so renames don't break time-travel.
    """

    agent_id: str
    version: int
    name: str
    description: str
    node_name: str = Field(..., description="StateGraph node id; stable across renames.")


class AgentRegistrySnapshot(BaseModel):
    """Frozen at thread start; never mutated mid-thread."""

    entries: list[AgentRegistryEntry] = Field(default_factory=list)

    def node_names(self) -> set[str]:
        return {e.node_name for e in self.entries}


class SupervisorState(TypedDict):
    """Single linear conversation timeline + the thread's locked registry.

    The router writes nothing to `messages` — only `Command(goto=...)`. The
    dispatched node (generic or a subagent) is the sole author of the
    user-facing AIMessage for the turn.
    """

    messages: Annotated[list[AnyMessage], add_messages]
    agent_config_snapshot: NotRequired[AgentRegistrySnapshot]
