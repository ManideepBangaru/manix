"""MCP resources for the memory server.

`memory://user/profile` is the killer feature for Claude Desktop and any
other resource-capable MCP client: attach once and the assistant just knows
the user.
"""

from __future__ import annotations

from fastmcp import FastMCP

from .auth import current_owner_user_id
from .storage import semantic


def register(mcp: FastMCP) -> None:
    @mcp.resource(
        "memory://user/profile",
        name="user_profile",
        description=(
            "Assembled user-global semantic facts as a prompt block. Attach "
            "this once in your MCP client and the assistant will have a "
            "persistent picture of the user across sessions."
        ),
        mime_type="text/markdown",
    )
    async def user_profile() -> str:
        owner = current_owner_user_id()
        facts = await semantic.recall_facts(
            owner_user_id=owner,
            scope="global",
        )
        return semantic.render_profile_block(facts)
