"""Build the per-user supervisor graph.

The supervisor is a plain ``create_agent`` (not a deep-agent — it is a
router, not a worker). It owns no domain knowledge; its tool list is
generated dynamically from the current user's ``agent_configs`` rows, each
wrapped via :mod:`subagent_as_tool` as a ``transfer_to_<name>`` tool.

Memoised per ``(user_id, supervisor_settings.updated_at)`` with a short TTL.
Editing supervisor settings or any agent config invalidates the cache.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model
from sqlalchemy import text

from harness.checkpoint import get_checkpointer
from harness.config import get_settings
from harness.db import connection
from harness.logging_setup import get_logger
from harness.subagent_as_tool import make_transfer_tool
from harness.subagent_factory import build_subagent

log = get_logger(__name__)

_TTL_SECONDS = 60


@dataclass
class _CacheEntry:
    graph: Any
    settings_stamp: str
    expires_at: float


_cache: dict[str, _CacheEntry] = {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def build_supervisor(user_id: str | None = None) -> Any:
    """Return a compiled supervisor graph for ``user_id`` (default: solo owner)."""
    user_id = user_id or get_settings().owner_id

    settings = await _load_supervisor_settings(user_id)
    stamp = settings["updated_at"].isoformat()

    cached = _cache.get(user_id)
    now = time.time()
    if cached and cached.settings_stamp == stamp and cached.expires_at > now:
        return cached.graph

    agent_ids = await _list_visible_agents(user_id)
    builds = await asyncio.gather(*(build_subagent(aid) for aid in agent_ids))
    transfer_tools = [make_transfer_tool(b) for b in builds]

    log.info(
        "supervisor.build",
        user_id=user_id,
        model=settings["supervisor_model"],
        subagents=[b.name for b in builds],
    )

    model = init_chat_model(
        model=settings["supervisor_model"],
        model_provider=_provider_for(settings["supervisor_model"]),
    )
    checkpointer = await get_checkpointer()

    graph = create_agent(
        model=model,
        tools=transfer_tools,
        system_prompt=settings["routing_prompt"],
        checkpointer=checkpointer,
    )

    # Static LangSmith tags + metadata for the supervisor's outer trace. The
    # supervisor's project is set via the ``LANGSMITH_PROJECT`` env var (default
    # ``harness-{owner}-supervisor`` from config). Subagent invocations override
    # the project per-call inside ``make_transfer_tool``.
    graph = graph.with_config(
        tags=["supervisor", f"owner:{user_id}", f"model:{settings['supervisor_model']}"],
        metadata={
            "is_supervisor": True,
            "owner_id": user_id,
            "supervisor_model": settings["supervisor_model"],
        },
    )

    _cache[user_id] = _CacheEntry(graph=graph, settings_stamp=stamp, expires_at=now + _TTL_SECONDS)
    return graph


def invalidate_supervisor(user_id: str | None = None) -> None:
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)


# ---------------------------------------------------------------------------
# LangGraph Server entry point — registered in langgraph.json
# ---------------------------------------------------------------------------


async def make_supervisor_graph() -> Any:
    """Factory referenced by ``langgraph.json``. Solo mode → owner from env."""
    return await build_supervisor()


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------


async def _load_supervisor_settings(user_id: str) -> dict[str, Any]:
    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT supervisor_model, routing_prompt, updated_at "
                    "FROM user_supervisor_settings WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ).mappings().first()
    if row is None:
        raise LookupError(f"no user_supervisor_settings row for {user_id}")
    return dict(row)


async def _list_visible_agents(user_id: str) -> list[str]:
    """Owned + subscribed (active) + public — the multi-tenant query.

    In v1 only the first clause matches (`owner_id = 'me'`). The other
    clauses are present so flipping multi-user on requires no schema or
    query changes (CLAUDE.md "multi-tenancy posture").
    """
    sql = text(
        """
        SELECT id::text AS id FROM agent_configs
        WHERE subagent_enabled = TRUE AND (
              owner_id = :u
           OR id IN (
                SELECT agent_id FROM subscriptions
                WHERE user_id = :u AND ended_at IS NULL
              )
           OR visibility = 'public'
        )
        ORDER BY name
        """
    )
    async with connection() as conn:
        rows = (await conn.execute(sql, {"u": user_id})).all()
    return [r[0] for r in rows]


def _provider_for(model_name: str) -> str:
    """Heuristic provider inference for the supervisor's model id.

    The default is Anthropic's claude-haiku — but we keep this open so the
    user's ``user_supervisor_settings.supervisor_model`` can point anywhere
    ``init_chat_model`` understands.
    """
    name = model_name.lower()
    if name.startswith("claude"):
        return "anthropic"
    if name.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai"
    if name.startswith(("gemini", "google")):
        return "google_genai"
    if name.startswith(("ollama", "llama", "qwen", "mistral")):
        return "ollama"
    return "anthropic"
