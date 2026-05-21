"""MCP tools for the memory server.

Step 1 surface: `recall_user_facts` only. Writes and similarity search land
in Step 2; sub-sub-agent rollups in Step 6.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from .auth import current_owner_user_id
from .storage import semantic


def register(mcp: FastMCP) -> None:
    """Attach every tool to the given FastMCP instance.

    Kept as a function (not module-level decorators) so the server module
    owns the lifecycle of the FastMCP instance and tests can mount tools on
    a fresh instance per case.
    """

    @mcp.tool
    async def recall_user_facts(
        scope: Annotated[
            Literal["global", "agent"] | None,
            Field(
                default=None,
                description=(
                    "Restrict to a single scope. Omit to union global + the "
                    "agent's facts (agent_id required in that union case)."
                ),
            ),
        ] = None,
        agent_id: Annotated[
            str | None,
            Field(
                default=None,
                description=(
                    "Required when scope='agent'. Optional union hint when "
                    "scope is omitted."
                ),
            ),
        ] = None,
    ) -> list[dict[str, object]]:
        """Return the authenticated user's semantic facts, filtered by namespace.

        The caller never specifies `owner_user_id`; it is derived from the
        bearer token (see ADR-0001 §Consequences).
        """
        owner = current_owner_user_id()
        facts = await semantic.recall_facts(
            owner_user_id=owner,
            scope=scope,
            agent_id=agent_id,
        )
        return [f.to_jsonable() for f in facts]
