"""Wrap a compiled subagent graph as a ``transfer_to_<name>`` supervisor tool.

This is the single piece of glue that lets the supervisor — a plain
``create_react_agent`` — delegate to deep-agent subagents while preserving
the shared-checkpointer property (so HITL ``interrupt()`` calls bubble up
through the tool call cleanly).
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.config import get_config
from pydantic import BaseModel, Field

from harness.subagent_factory import SubagentBuild


_SAFE = re.compile(r"[^a-zA-Z0-9_]+")


def _sanitize(name: str) -> str:
    return _SAFE.sub("_", name).strip("_")


class _TransferArgs(BaseModel):
    task: str = Field(
        ...,
        description=(
            "A clear, self-contained task for the subagent. Restate any context "
            "the subagent will need — it does NOT see the conversation history."
        ),
    )


def make_transfer_tool(build: SubagentBuild) -> StructuredTool:
    """Return a supervisor-side tool that hands off to ``build.graph``."""
    safe = _sanitize(build.name)
    tool_name = f"transfer_to_{safe}"
    description = (
        f"Delegate a task to the '{build.name}' subagent. "
        f"{build.description.strip() or 'No description provided.'} "
        f"Pass a single self-contained `task` string."
    )

    async def _transfer(task: str) -> str:
        # Inherit the current run config so the subagent shares thread context
        # and (crucially) the same checkpointer instance. LangGraph namespaces
        # subgraph checkpoints automatically when the parent passes its config
        # through.
        parent_cfg: RunnableConfig = get_config() or {}  # type: ignore[assignment]

        # Configurable values that bind the subagent to its locked version.
        configurable = dict(parent_cfg.get("configurable", {}))
        configurable.update(
            {
                "agent_config_id": build.id,
                "agent_config_version": build.version,
            }
        )
        child_cfg: RunnableConfig = {**parent_cfg, "configurable": configurable}

        result: dict[str, Any] = await build.graph.ainvoke(
            {"messages": [HumanMessage(content=task)]},
            config=child_cfg,
        )

        msgs = result.get("messages", [])
        if not msgs:
            return "(subagent returned no messages)"
        last = msgs[-1]
        return getattr(last, "content", str(last))

    return StructuredTool.from_function(
        coroutine=_transfer,
        name=tool_name,
        description=description,
        args_schema=_TransferArgs,
    )


