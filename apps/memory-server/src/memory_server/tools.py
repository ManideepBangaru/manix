"""MCP tools for the memory server.

Step 1 surface: `recall_user_facts` (Tier 2 reads).
Step 2 surface: `record_document_interaction`, `update_document_feedback`,
`recall_recent_documents`, `recall_similar_documents` (Tier 3).

Plan §10 ("things to push back on"): writes for Tier 2 (`record_fact`) and
the procedural overlay tool are NOT in scope here — they ship with the
extractor in Step 6 / Step 7 respectively.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from .auth import current_owner_user_id
from .config import get_settings
from .embeddings import embed_text
from .storage import episodic, semantic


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

    # ── Tier 3 — document interactions (Step 2) ─────────────────────────

    @mcp.tool
    async def record_document_interaction(
        agent_id: Annotated[
            str,
            Field(
                description=(
                    "Which agent the user is talking to. Required — recall is "
                    "isolated per agent so movie-recco can't see fitness's "
                    "documents and vice versa. The plan §3.1 signature omits "
                    "this for brevity; ADR-0002 / §4.2 makes it load-bearing."
                )
            ),
        ],
        doc_summary: Annotated[
            str,
            Field(
                description=(
                    "Short summary of the document, written by the agent. "
                    "This is what gets embedded — not the raw document "
                    "(plan §4.2 schema decision)."
                )
            ),
        ],
        context_tags: Annotated[
            list[str] | None,
            Field(
                default=None,
                description=(
                    "Topical tags the agent assigns at write time. Plan §10: "
                    "cheap to fill now, expensive to backfill — fill them."
                ),
            ),
        ] = None,
        thread_id: Annotated[
            str | None,
            Field(
                default=None,
                description=(
                    "Harness thread this interaction came from, if any. "
                    "Claude Desktop and other clients can leave it null."
                ),
            ),
        ] = None,
        doc_ref: Annotated[
            str | None,
            Field(
                default=None,
                description=(
                    "Optional pointer to the document (URL, filename, hash). "
                    "Server stores it verbatim; never dereferences."
                ),
            ),
        ] = None,
    ) -> dict[str, str]:
        """Embed the summary and persist a new document interaction.

        Returns the new interaction id. Feedback starts NULL — the harness
        (via the control-plane route per ADR-0002) calls
        `update_document_feedback` once the user clicks a chip.
        """
        owner = current_owner_user_id()
        settings = get_settings()
        embedding = await embed_text(doc_summary, settings=settings)
        interaction_id = await episodic.insert_doc_interaction(
            owner_user_id=owner,
            agent_id=agent_id,
            doc_summary=doc_summary,
            embedding=embedding,
            thread_id=thread_id,
            doc_ref=doc_ref,
            context_tags=context_tags,
        )
        return {"interaction_id": interaction_id}

    @mcp.tool
    async def update_document_feedback(
        interaction_id: Annotated[
            str,
            Field(description="Id returned by `record_document_interaction`."),
        ],
        feedback: Annotated[
            Literal["like", "dislike", "neutral"],
            Field(
                description=(
                    "Explicit user reaction. NULL state (no reaction yet) is "
                    "the column default and is not settable here — pass one "
                    "of like / dislike / neutral. 'neutral' means the user "
                    "explicitly clicked meh; it is NOT the same as 'no "
                    "reaction' (plan §4.2)."
                )
            ),
        ],
    ) -> dict[str, bool]:
        """Patch the user's reaction onto a prior interaction.

        Re-running with a different value updates the row; the embedding is
        never recomputed (the summary didn't change).
        Returns `{"updated": false}` when the interaction id doesn't match
        any row owned by the caller — same response for "unknown id" and
        "owned by someone else", so a client can't probe for foreign ids.
        """
        owner = current_owner_user_id()
        updated = await episodic.update_feedback(
            owner_user_id=owner,
            interaction_id=interaction_id,
            feedback=feedback,
        )
        return {"updated": updated}

    @mcp.tool
    async def recall_recent_documents(
        agent_id: Annotated[
            str | None,
            Field(
                default=None,
                description=(
                    "Filter to one agent's interactions. Omit to see the "
                    "user's interactions across every agent."
                ),
            ),
        ] = None,
        k: Annotated[
            int,
            Field(
                default=10,
                description="Max rows to return (clamped to 1..100).",
                ge=1,
                le=100,
            ),
        ] = 10,
    ) -> list[dict[str, object]]:
        """Most-recent N document interactions for the authenticated user."""
        owner = current_owner_user_id()
        rows = await episodic.recall_recent(
            owner_user_id=owner,
            agent_id=agent_id,
            k=k,
        )
        return [r.to_jsonable() for r in rows]

    @mcp.tool
    async def recall_similar_documents(
        query_text: Annotated[
            str,
            Field(
                description=(
                    "Free-text query. The server embeds it (plan §3.1: "
                    "'server embeds; lands in Step 2') and runs cosine-"
                    "nearest neighbor over the user's interactions."
                )
            ),
        ],
        agent_id: Annotated[
            str | None,
            Field(
                default=None,
                description=(
                    "Filter to one agent's interactions. Omit to search "
                    "across every agent."
                ),
            ),
        ] = None,
        k: Annotated[
            int,
            Field(
                default=5,
                description="Max rows to return (clamped to 1..50).",
                ge=1,
                le=50,
            ),
        ] = 5,
    ) -> list[dict[str, object]]:
        """Top-k cosine-nearest document interactions for the query text."""
        owner = current_owner_user_id()
        settings = get_settings()
        query_embedding = await embed_text(query_text, settings=settings)
        rows = await episodic.recall_similar(
            owner_user_id=owner,
            query_embedding=query_embedding,
            agent_id=agent_id,
            k=k,
        )
        return [r.to_jsonable() for r in rows]
