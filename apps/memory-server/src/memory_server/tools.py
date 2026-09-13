"""MCP tools for the memory server.

Step 1 surface: `recall_user_facts` (Tier 2 reads).
Step 2 surface: `record_document_interaction`, `update_document_feedback`,
`recall_recent_documents`, `recall_similar_documents` (Tier 3).
Step 6 surface: `extract_now` (harness-driven post-turn extraction).
Step 6 also wires `asyncio.create_task(extractor.run_for_document(...))`
onto `record_document_interaction` per ADR-0004 fire-and-forget.

Plan §10 ("things to push back on"): writes for Tier 2 (`record_fact`)
remain extractor-owned — there is no `record_fact` MCP tool, only
`extract_now` which the harness calls with a transcript. Procedural
overlay (Step 7) is still deferred.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

import structlog
from fastmcp import FastMCP
from pydantic import BaseModel, Field

from .auth import current_owner_user_id
from .config import get_settings
from .embeddings import embed_text
from .extractor import (
    TranscriptMessage,
    apply_extracted,
    prepare_thread_slice,
    run_for_document,
    run_for_thread,
)
from .storage import episodic, semantic

log = structlog.get_logger(__name__)


# Module-level set of in-flight document-extraction tasks (ADR-0004
# fire-and-forget). We hold strong references so the asyncio runtime
# doesn't garbage-collect a Task before it finishes; the set self-prunes
# via each task's done callback.
_doc_extract_tasks: set[asyncio.Task[None]] = set()


# Pydantic shape for `extract_now`'s transcript argument. FastMCP turns
# this into a JSON-schema fragment that MCP clients see in the tool spec.
# Keeping it BaseModel-shaped (vs. a TypedDict) gives strict validation
# at the protocol boundary — a malformed transcript fails at the MCP
# layer with a useful error, not deep inside the extractor.
class TranscriptMessageIn(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str


# Shapes for the harness-driven split (v1.9): the harness runs the extraction
# LLM with the user's default model, then hands the result back to apply.
class NewFactIn(BaseModel):
    fact: str
    confidence: float
    scope: Literal["global"] = "global"


class SupersedeIn(BaseModel):
    old_fact_id: str
    new_fact_index: int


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
        limit: Annotated[
            int,
            Field(
                default=semantic.DEFAULT_RECALL_LIMIT,
                ge=1,
                le=200,
                description="Max facts to return, highest-confidence first.",
            ),
        ] = semantic.DEFAULT_RECALL_LIMIT,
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
            limit=limit,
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
        # Fire-and-forget extraction (ADR-0004). The runner catches every
        # exception itself, so we don't need a wrapper Task to absorb
        # errors — but we keep the reference local so the runtime doesn't
        # garbage-collect the task before it runs (Python docs:
        # asyncio.create_task() callers should hold a reference).
        _task = asyncio.create_task(  # noqa: RUF006 — see comment above
            run_for_document(
                owner_user_id=owner,
                interaction_id=interaction_id,
                doc_summary=doc_summary,
                context_tags=context_tags,
            )
        )
        # Stash the task on the function attribute so the local goes out of
        # scope cleanly without dropping the task. The set self-prunes via
        # the done callback below.
        _doc_extract_tasks.add(_task)
        _task.add_done_callback(_doc_extract_tasks.discard)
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

    # ── Step 6 — extractor trigger (ADR-0006) ───────────────────────────

    @mcp.tool
    async def extract_now(
        thread_id: Annotated[
            str,
            Field(
                description=(
                    "Stable id of the supervisor thread this slice came "
                    "from. Used to build the structured `source` cursor "
                    "`thread:{thread_id}:up_to_msg:{message_id}` so reruns "
                    "are idempotent (ADR-0006)."
                )
            ),
        ],
        transcript: Annotated[
            list[TranscriptMessageIn],
            Field(
                description=(
                    "Recent supervisor + user messages, oldest first. The "
                    "extractor will slice this to messages strictly after "
                    "its last cursor for `thread_id`. Filter out system "
                    "and tool messages before sending — only user/assistant "
                    "turns carry assertions worth extracting."
                )
            ),
        ],
    ) -> dict[str, object]:
        """Run the extractor over a transcript slice. Awaitable.

        Returns telemetry: `inserted_ids`, `superseded_ids`, `skipped`,
        `skip_reason`. The harness uses `inserted_ids` to decide whether
        to invalidate its profile-block cache (only worth invalidating if
        something actually changed). See ADR-0006 sync semantics — this
        tool awaits the extractor inline, unlike the doc-write trigger
        which is fire-and-forget.
        """
        owner = current_owner_user_id()
        msgs = [
            TranscriptMessage(id=m.id, role=m.role, content=m.content)
            for m in transcript
        ]
        result = await run_for_thread(
            owner_user_id=owner,
            thread_id=thread_id,
            transcript=msgs,
        )
        return {
            "inserted_ids": result.inserted_ids,
            "superseded_ids": result.superseded_ids,
            "skipped": result.skipped,
            "skip_reason": result.skip_reason,
        }

    # ── v1.9 — harness-driven extraction split (ADR-0006 amendment) ─────
    # The harness runs the extraction LLM with the user's DEFAULT model
    # (any provider), so the LLM call left the memory server. These two
    # tools expose the halves that stay here: prepare (guards + cursor
    # slice + current facts) and apply (insert + supersede, server is the
    # confidence authority). No provider key ever reaches this server.

    @mcp.tool
    async def prepare_extraction(
        thread_id: Annotated[str, Field(description="Supervisor thread id (cursor key).")],
        transcript: Annotated[
            list[TranscriptMessageIn],
            Field(description="Recent user/assistant messages, oldest first."),
        ],
    ) -> dict[str, object]:
        """Pre-LLM half: apply guards + cursor slice, return the slice text +
        current global facts for the caller's LLM. `skipped` ⇒ do nothing."""
        owner = current_owner_user_id()
        msgs = [TranscriptMessage(id=m.id, role=m.role, content=m.content) for m in transcript]
        prep = await prepare_thread_slice(
            owner_user_id=owner, thread_id=thread_id, transcript=msgs
        )
        return {
            "skipped": prep.skipped,
            "skip_reason": prep.skip_reason,
            "source": prep.source,
            "source_label": prep.source_label,
            "source_text": prep.source_text,
            "existing_facts": prep.existing_facts,
        }

    @mcp.tool
    async def apply_extraction(
        source: Annotated[str, Field(description="The `source` cursor from prepare_extraction.")],
        new_facts: Annotated[
            list[NewFactIn],
            Field(description="Facts the caller's LLM extracted."),
        ],
        supersedes: Annotated[
            list[SupersedeIn],
            Field(description="Supersede judgments (old_fact_id + new_fact_index)."),
        ],
    ) -> dict[str, object]:
        """Post-LLM half: insert new facts + apply supersedes. The server
        enforces the strictly-higher-confidence supersede rule."""
        owner = current_owner_user_id()
        result = await apply_extracted(
            owner_user_id=owner,
            source=source,
            new_facts=[f.model_dump() for f in new_facts],
            supersedes=[s.model_dump() for s in supersedes],
        )
        return {
            "inserted_ids": result.inserted_ids,
            "superseded_ids": result.superseded_ids,
            "skipped": result.skipped,
            "skip_reason": result.skip_reason,
        }
