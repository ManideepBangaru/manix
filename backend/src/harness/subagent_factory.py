"""Build a compiled deep-agent graph from a stored ``AgentConfig``.

One file, one entry point: :func:`build_subagent`. Memoised per
``(agent_config_id, version)`` so that editing an agent does not retroactively
change in-flight threads — they are bound to the version they snapshotted at
their first message (the lock-config-per-thread rule from CLAUDE.md).
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from deepagents import create_deep_agent
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.types import interrupt
from pydantic import BaseModel
from sqlalchemy import text

from harness.config import get_settings
from harness.db import connection
from harness.logging_setup import get_logger
from harness.prompt_registry import get_prompt
from harness.skill_loader import LoadedSkill, build_skill_bundle
from harness.tools.ask_user import build_ask_user_tool
from harness.tools.builtin import builtin_descriptions, resolve_builtin_tools
from harness.tools.defaults import (
    DEFAULT_SUBSUBAGENT_PROMPT_KEYS,
    DEFAULT_SUBSUBAGENT_TOOLS,
    default_subagents,
)

log = get_logger(__name__)

_TTL_SECONDS = 300


@dataclass
class _CacheEntry:
    graph: Any
    version: int
    expires_at: float


_cache: dict[str, _CacheEntry] = {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@dataclass
class SubagentBuild:
    id: str
    owner_id: str
    name: str
    description: str
    graph: Any  # CompiledStateGraph
    version: int


async def build_subagent(agent_id: UUID | str) -> SubagentBuild:
    """Build (or fetch from cache) the compiled deep-agent graph for an agent_id."""
    aid = str(agent_id)
    config = await _load_agent_full(aid)
    if config is None:
        raise LookupError(f"agent_config {aid} not found")

    cached = _cache.get(aid)
    now = time.time()
    if cached and cached.version == config["version"] and cached.expires_at > now:
        return SubagentBuild(
            id=aid,
            owner_id=config["owner_id"],
            name=config["name"],
            description=config["description"],
            graph=cached.graph,
            version=config["version"],
        )

    graph = await _compile(config)
    _cache[aid] = _CacheEntry(graph=graph, version=config["version"], expires_at=now + _TTL_SECONDS)
    return SubagentBuild(
        id=aid,
        owner_id=config["owner_id"],
        name=config["name"],
        description=config["description"],
        graph=graph,
        version=config["version"],
    )


def invalidate_subagent(agent_id: UUID | str) -> None:
    _cache.pop(str(agent_id), None)


async def hydrate_for_test(agent_id: UUID | str) -> dict[str, Any] | None:
    """Load a saved agent's full config without compiling (POST /agents/test).

    Wraps :func:`_load_agent_full` for cross-module use. The caller overrides
    core fields (provider, model, system_prompt, model_params) on the returned
    dict before passing it to :func:`build_transient`.
    """
    return await _load_agent_full(str(agent_id))


async def build_transient(cfg: dict[str, Any]) -> Any:
    """Compile a deepagent from an in-memory config dict — no DB, no caching.

    Used by ``POST /agents/test`` to iterate on prompts without saving. Forces
    ``require_tool_approval=False`` so the run never interrupts (HITL is
    deliberately bypassed in test mode; the test panel UX is one-shot).
    Caller must supply every key :func:`_load_agent_full` returns.
    """
    cfg = {**cfg, "require_tool_approval": False}
    return await _compile(cfg)


# ---------------------------------------------------------------------------
# Loading config rows
# ---------------------------------------------------------------------------


async def _load_agent_full(agent_id: str) -> dict[str, Any] | None:
    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT id::text, owner_id, name, description, provider, model, "
                    "model_params, system_prompt, require_tool_approval, "
                    "ask_user_enabled, version "
                    "FROM agent_configs WHERE id = :id"
                ),
                {"id": agent_id},
            )
        ).mappings().first()
        if row is None:
            return None

        skills = (
            await conn.execute(
                text(
                    "SELECT s.id::text AS skill_id, ax.load_mode, "
                    "s.name, s.description, s.version, s.body, s.assets "
                    "FROM agent_skills ax JOIN skills s ON s.id = ax.skill_id "
                    "WHERE ax.agent_id = :id"
                ),
                {"id": agent_id},
            )
        ).mappings().all()

        mcps = (
            await conn.execute(
                text(
                    "SELECT name, url, auth_secret_ref "
                    "FROM agent_mcp_servers WHERE agent_id = :id AND enabled = TRUE"
                ),
                {"id": agent_id},
            )
        ).mappings().all()

        builtins = (
            await conn.execute(
                text("SELECT tool_name, config FROM agent_builtin_tools WHERE agent_id = :id"),
                {"id": agent_id},
            )
        ).mappings().all()

        sub_subagents = (
            await conn.execute(
                text(
                    "SELECT name, description, system_prompt, tools "
                    "FROM agent_sub_subagents WHERE agent_id = :id ORDER BY name"
                ),
                {"id": agent_id},
            )
        ).mappings().all()

        return {
            **dict(row),
            "skills": [
                {
                    "skill_id": r["skill_id"],
                    "load_mode": r["load_mode"],
                    "name": r["name"],
                    "description": r["description"],
                    "version": r["version"],
                    "body": r["body"] or "",
                    "assets": dict(r["assets"] or {}),
                }
                for r in skills
            ],
            "mcps": [dict(r) for r in mcps],
            "builtins": [(r["tool_name"], dict(r["config"] or {})) for r in builtins],
            "sub_subagents": [
                {
                    "name": r["name"],
                    "description": r["description"],
                    "system_prompt": r["system_prompt"],
                    "tools": list(r["tools"] or []),
                }
                for r in sub_subagents
            ],
        }


# ---------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------


def _build_model(provider: str, model: str, params: dict[str, Any]) -> BaseChatModel:
    """Provider-aware LLM construction via ``init_chat_model``."""
    kwargs: dict[str, Any] = dict(params or {})
    if provider == "ollama":
        kwargs.setdefault("base_url", get_settings().ollama_base_url)
    return init_chat_model(model=model, model_provider=provider, **kwargs)


async def _build_mcp_tools(mcps: list[dict[str, Any]]) -> list[BaseTool]:
    if not mcps:
        return []
    server_map: dict[str, dict[str, Any]] = {}
    for row in mcps:
        entry: dict[str, Any] = {"url": row["url"], "transport": _detect_transport(row["url"])}
        ref = row.get("auth_secret_ref")
        if ref:
            token = os.environ.get(ref)
            if token:
                entry["headers"] = {"Authorization": f"Bearer {token}"}
            else:
                log.warning("mcp.missing_secret", server=row["name"], ref=ref)
        server_map[row["name"]] = entry

    try:
        client = MultiServerMCPClient(server_map)
        return await client.get_tools()
    except Exception as e:  # pragma: no cover - network dependent
        log.error("mcp.load_failed", error=str(e))
        return []


def _detect_transport(url: str) -> str:
    return "sse" if url.rstrip("/").endswith("/sse") else "streamable_http"


def _wrap_for_hitl(tools: list[BaseTool], agent_name: str) -> list[BaseTool]:
    """Wrap each tool so it calls ``interrupt(...)`` before executing.

    Resume payload contract (frontend ↔ backend):
      "approve"            → run the tool with original args
      "reject"             → return a refusal message; tool not executed
      {"edit": {...args}}  → run the tool with edited args
    """
    wrapped: list[BaseTool] = []
    for tool in tools:
        wrapped.append(_wrap_tool(tool, agent_name))
    return wrapped


def _wrap_tool(tool: BaseTool, agent_name: str) -> BaseTool:
    """Return an async HITL-gated proxy of ``tool``.

    Why async: many tools (especially MCP-loaded ones) have only an async
    implementation. The previous sync wrapper called ``inner.invoke(kwargs)``
    which (a) blocks the event loop and (b) raises NotImplementedError for
    async-only tools. Using ``coroutine=`` + ``await inner.ainvoke(kwargs)``
    works for both sync and async tools (BaseTool.ainvoke proxies to invoke
    via thread executor when no async impl exists).

    The interrupt payload shape ({type, agent, tool, args, rationale}) is
    consumed by ``frontend/components/chat/HitlApprovalCard.tsx`` — do not
    reshape without updating that file in lockstep.
    """
    inner = tool

    async def _gated(**kwargs: Any) -> Any:
        decision = interrupt(
            {
                "type": "tool_approval",
                "agent": agent_name,
                "tool": inner.name,
                "args": kwargs,
                "rationale": inner.description,
            }
        )
        if decision == "approve" or decision is None:
            return await inner.ainvoke(kwargs)
        if isinstance(decision, dict) and "edit" in decision:
            return await inner.ainvoke(decision["edit"])
        return f"User rejected the tool call to {inner.name}."

    args_schema: type[BaseModel] | None = inner.args_schema  # type: ignore[assignment]
    return StructuredTool.from_function(
        coroutine=_gated,
        name=inner.name,
        description=inner.description,
        args_schema=args_schema,
    )


async def _compile(cfg: dict[str, Any]) -> Any:
    owner_id = cfg.get("owner_id")

    # 1. Skills → instruction appendix + VFS files + discoverable tools.
    # Bodies were fetched from Postgres in _load_agent_full (ADR-0010); build
    # LoadedSkill objects from them — no filesystem access.
    loaded_skills = [
        (
            LoadedSkill(
                name=s["name"],
                description=s["description"],
                version=s["version"],
                body=s["body"],
                assets=dict(s["assets"] or {}),
            ),
            s["load_mode"],
        )
        for s in cfg["skills"]
    ]
    bundle = build_skill_bundle(loaded_skills)

    # 2. Tools: builtin + MCP + discoverable skill loaders. Builtin tool
    # descriptions are resolved from the prompt registry (per-owner override →
    # global default) — no tool description is hardcoded. Resolve for both the
    # agent's own builtins and any sub-sub-agent builtins in one fetch.
    sub_subagents = cfg.get("sub_subagents") or []
    needed_builtins = (
        {name for name, _ in cfg["builtins"]}
        | {t for ss in sub_subagents for t in (ss.get("tools") or [])}
        | set(DEFAULT_SUBSUBAGENT_TOOLS)  # the fixed research-agent/summarizer tools
    )
    desc_map = await builtin_descriptions(needed_builtins, owner_id or "")
    builtin_tools = resolve_builtin_tools(cfg["builtins"], desc_map)
    mcp_tools = await _build_mcp_tools(cfg["mcps"])
    tools: list[BaseTool] = [*builtin_tools, *mcp_tools, *bundle.discoverable_tools]

    # 3. HITL gate (if enabled on this agent)
    if cfg["require_tool_approval"]:
        tools = _wrap_for_hitl(tools, cfg["name"])

    # 3b. ask_user — structured clarifying questions via chip-card HITL.
    # Added AFTER require_tool_approval wrapping on purpose: pausing for a
    # clarification is itself the human-in-the-loop step; double-wrapping
    # would require the user to approve the act of being asked.
    # See docs/adr/0007-ask-user-hitl-via-builtin-tool.md.
    ask_user_on = bool(cfg.get("ask_user_enabled", True))
    if ask_user_on:
        ask_user_desc = await get_prompt("tool.ask_user.description", owner_id)
        tools = [build_ask_user_tool(ask_user_desc), *tools]

    # 4. Compose final instructions
    instructions = cfg["system_prompt"].strip()
    if bundle.instruction_appendix:
        instructions = f"{instructions}\n\n{bundle.instruction_appendix}".strip()
    if ask_user_on:
        # Strategy block teaches the model *when* (and when not) to ask. It
        # lives in the prompt registry (key ``tool.ask_user.instruction``) so
        # it can be edited at runtime with no rebuild.
        ask_user_instructions = await get_prompt("tool.ask_user.instruction", owner_id)
        instructions = f"{instructions}\n\n{ask_user_instructions}".strip()

    # 5. Build the deepagent
    # `nostream` tag keeps subagent answer tokens out of the outer messages
    # stream so they don't double up with the supervisor's emit_final bubble.
    # See docs/adr/0001-subagent-panel-narrates-how-not-what.md.
    #
    # We set ``tags`` on the BaseChatModel directly rather than wrapping with
    # ``.with_config(tags=...)``: deepagents' ``resolve_model`` only treats
    # bare BaseChatModel instances as already-resolved, and would otherwise
    # try to re-init the RunnableBinding wrapper as a string spec.
    #
    # The "streaming reveal" UX is delivered by the frontend typewriter
    # effect in MessageBubble (see useTypewriter) — it fires once emit_final
    # lands and the panel collapses, giving the post-completion stream-in
    # the user expects without any actual chunk-streaming through the bubble.
    model = _build_model(cfg["provider"], cfg["model"], cfg["model_params"] or {})
    existing_tags: list[str] = list(getattr(model, "tags", None) or [])
    if "nostream" not in existing_tags:
        existing_tags.append("nostream")
    model.tags = existing_tags  # type: ignore[assignment]

    # Per-invocation persistence (LangChain default for tool-wrapped subagents):
    # omit the checkpointer so the subagent inherits the supervisor's at runtime.
    # That keeps HITL interrupt() unwinding through the transfer_to_* boundary
    # (the invariant from CLAUDE.md) while ensuring each subagent invocation
    # is treated as a nested sub-run on the supervisor's thread — not a new
    # top-level run, which is what was creating ghost rows in the sidebar.
    # Refs: https://docs.langchain.com/oss/python/langchain/multi-agent/subagents#checkpointing-and-state-inspection
    #       https://docs.langchain.com/oss/python/langgraph/use-subgraphs#subgraph-persistence
    # Default sub-sub-agent prompts/descriptions come from the registry too.
    ss_prompts = {
        key: await get_prompt(key, owner_id) for key in DEFAULT_SUBSUBAGENT_PROMPT_KEYS
    }
    graph = create_deep_agent(
        tools=tools,
        system_prompt=instructions,
        model=model,
        subagents=_merge_sub_subagents(
            default_subagents(desc_map, ss_prompts), sub_subagents, desc_map
        ),
    )

    # Preload virtual filesystem files via the deepagent's "files" state slot.
    if bundle.initial_files:
        graph = _attach_initial_files(graph, bundle.initial_files)

    return graph


def _merge_sub_subagents(
    defaults: list[dict[str, Any]],
    user: list[dict[str, Any]],
    descriptions: dict[str, str],
) -> list[dict[str, Any]]:
    """Combine built-in defaults with user-configured sub-sub-agents.

    User entries override defaults on name collision (e.g. user redefines
    "research-agent"). Tool names are resolved via the builtin REGISTRY at
    this point — unknown names are silently dropped to avoid crashing the
    parent agent on a stale config. ``descriptions`` carries the registry-
    sourced LLM-facing tool descriptions for any builtins these agents use.
    """
    user_compiled: list[dict[str, Any]] = []
    user_names: set[str] = set()
    for entry in user:
        name = entry.get("name", "")
        if not name:
            continue
        user_names.add(name)
        tool_names: list[str] = list(entry.get("tools") or [])
        resolved = resolve_builtin_tools([(t, {}) for t in tool_names], descriptions)
        if name in {d.get("name") for d in defaults}:
            log.warning("sub_subagent.override_default", name=name)
        user_compiled.append(
            {
                "name": name,
                "description": entry.get("description", ""),
                "system_prompt": entry.get("system_prompt", ""),
                "tools": resolved,
            }
        )
    surviving_defaults = [d for d in defaults if d.get("name") not in user_names]
    return [*surviving_defaults, *user_compiled]


def _attach_initial_files(graph: Any, files: dict[str, str]) -> Any:
    """Inject seed files into the deepagent state on first turn.

    deepagents stores virtual-filesystem contents under a ``files`` key in
    state. We attach a one-shot input transformer that merges these on the
    initial invocation.
    """
    original_invoke = graph.ainvoke

    async def _ainvoke(state: dict[str, Any], config: Any | None = None, **kw: Any) -> Any:
        if "files" not in state:
            state = {**state, "files": dict(files)}
        else:
            merged = {**files, **state["files"]}
            state = {**state, "files": merged}
        return await original_invoke(state, config=config, **kw)

    graph.ainvoke = _ainvoke  # type: ignore[method-assign]
    return graph


# Optional helper: warm the cache on startup ---------------------------------


async def warm_cache(owner_id: str) -> None:
    async with connection() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id::text FROM agent_configs "
                    "WHERE owner_id = :owner AND subagent_enabled = TRUE"
                ),
                {"owner": owner_id},
            )
        ).all()
    await asyncio.gather(*(build_subagent(r[0]) for r in rows), return_exceptions=True)
