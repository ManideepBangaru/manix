<<<<<<< Updated upstream
"""Build the per-user supervisor graph.

The supervisor is a plain ``create_agent`` (not a deep-agent — it is a
router, not a worker). It owns no domain knowledge; its tool list is
generated dynamically from the current user's ``agent_configs`` rows, each
wrapped via :mod:`subagent_as_tool` as a ``transfer_to_<name>`` tool.

Memoised per ``(user_id, supervisor_settings.updated_at)`` with a short TTL.
Editing supervisor settings or any agent config invalidates the cache.
=======
"""Builds the supervisor StateGraph for a given user / thread snapshot.

Topology:

    START → router → { generic | <subagent_node_1> | ... | <subagent_node_N> } → END

The router emits Command(goto=...); the dispatched node writes the
user-facing AIMessage(s) and routes to END. No second LLM polish step.

Lock-config-per-thread:
- For a *new* thread, pass `snapshot=None` and the factory reads the user's
  currently enabled agents from the control plane.
- For an *existing* thread, pass the snapshot recorded at thread start so
  the router only sees (and only routes to) the agents that were valid then.
  Disabled/edited/new agents do not leak in retroactively.
>>>>>>> Stashed changes
"""

from __future__ import annotations

<<<<<<< Updated upstream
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
=======
import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import START, StateGraph

from harness.nodes import (
    GENERIC_NODE,
    ROUTER_NODE,
    build_generic_node,
    build_router_node,
    build_subagent_node,
)
from harness.state import AgentRegistrySnapshot, SupervisorState

# TODO(impl): wire these to real modules when they land.
#   load_thread_snapshot(thread_id)   -> AgentRegistrySnapshot | None
#   load_current_registry(user_id)    -> AgentRegistrySnapshot
#   build_subagent(entry)             -> compiled deep_agent (Runnable)
#   get_checkpointer()                -> PostgresSaver
from harness.registry_stubs import (  # type: ignore[import-not-found]
    build_subagent,
    load_current_registry,
)

log = structlog.get_logger(__name__)


def build_supervisor(
    user_id: str,
    snapshot: AgentRegistrySnapshot | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    router_model: str | None = None,
    generic_model: str | None = None,
):
    """Compile and return the supervisor StateGraph.

    Cheap enough (microseconds) that LangGraph Server can call this on every
    request via the `make_graph` factory hook in `langgraph.json`. No cache
    invalidation logic needed in v1.
    """

    registry = snapshot if snapshot is not None else load_current_registry(user_id)

    graph = StateGraph(SupervisorState)

    graph.add_node(
        ROUTER_NODE,
        build_router_node(router_model) if router_model else build_router_node(),
    )
    graph.add_node(
        GENERIC_NODE,
        build_generic_node(generic_model) if generic_model else build_generic_node(),
    )

    for entry in registry.entries:
        compiled_subagent = build_subagent(entry)
        graph.add_node(entry.node_name, build_subagent_node(entry, compiled_subagent))

    graph.add_edge(START, ROUTER_NODE)
    # No static edges from dispatch nodes — each returns Command(goto=END).
    # No static edges from router — it returns Command(goto=<destination>).

    log.info(
        "supervisor.built",
        user_id=user_id,
        subagent_count=len(registry.entries),
        node_names=sorted(registry.node_names()),
    )

    return graph.compile(checkpointer=checkpointer)


# ---- LangGraph Server entry point ------------------------------------------
# `langgraph.json` references this via:
#   { "graphs": { "supervisor": "harness.supervisor:make_graph" } }
# The Server calls it with the run's RunnableConfig; we extract user_id and
# thread snapshot from `configurable` and rebuild fresh per request.


async def make_graph(config: dict):  # pragma: no cover - server entry point
    from harness.checkpoint import get_checkpointer  # type: ignore[import-not-found]
    from harness.registry_stubs import load_thread_snapshot  # type: ignore[import-not-found]

    configurable = config.get("configurable", {}) if config else {}
    user_id: str = configurable.get("user_id", "me")
    thread_id: str | None = configurable.get("thread_id")

    snapshot = load_thread_snapshot(thread_id) if thread_id else None

    return build_supervisor(
        user_id=user_id,
        snapshot=snapshot,
        checkpointer=await get_checkpointer(),
    )
>>>>>>> Stashed changes
