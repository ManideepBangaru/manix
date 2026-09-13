"""Build a compiled deep-agent graph from a stored ``AgentConfig``.

One file, one entry point: :func:`build_subagent`. Memoised per
``(agent_config_id, version)`` so that editing an agent does not retroactively
change in-flight threads — they are bound to the version they snapshotted at
their first message (the lock-config-per-thread rule from CLAUDE.md).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from deepagents import create_deep_agent
from deepagents.backends.utils import create_file_data
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.types import interrupt
from pydantic import BaseModel
from sqlalchemy import text

from harness import model_registry
from harness.crypto import DecryptionError, decrypt
from harness.db import connection
from harness.logging_setup import get_logger
from harness.mcp_connection import build_connection
from harness.skill_loader import build_skill_bundle, fetch_skills_for_agent
from harness.tools.ask_user import INSTRUCTION_BLOCK as ASK_USER_INSTRUCTIONS
from harness.tools.ask_user import build_ask_user_tool
from harness.tools.builtin import resolve_builtin_tools
from harness.tools.defaults import default_subagents

log = get_logger(__name__)

_TTL_SECONDS = 300

# MCP deadlines. The SDK's default read timeout is 300s, so an MCP server that
# accepts a connection and then stalls held a whole turn for five minutes.
_MCP_CONNECT_TIMEOUT_S = 15.0
_MCP_READ_TIMEOUT_S = 120.0   # a real tool call can be slow; five minutes is not "slow"
_MCP_LOAD_TIMEOUT_S = 20.0    # schema fetch at build time — should be fast

#: Harness-side reinforcement of parallel delegation.
#:
#: deepagents already says this in its own `task` tool description and system
#: prompt, and the runtime genuinely executes concurrent `task` calls — each
#: becomes its own `Send`. The harness contributed nothing of its own, and in
#: practice models still serialise delegation unless told twice. This is the
#: second telling, worded around the concrete mistake (one call, wait, next
#: call) rather than repeating the abstract instruction.
#:
#: Concurrency is bounded at dispatch by `max_concurrency`, so an
#: over-enthusiastic fan-out queues rather than stampeding the provider.
DELEGATION_INSTRUCTIONS = """\
## Delegating to your sub-agents

When a request breaks into parts that do not depend on each other, dispatch
them **in one message, as several `task` calls at once**. They run genuinely
concurrently.

- Three independent lookups = one message with three `task` calls, not three
  messages with one each. Sequencing independent work wastes the user's time
  for no benefit.
- Only sequence when part B genuinely needs part A's *output*. "Related" is not
  a dependency.
- Keep each `description` self-contained: a sub-agent sees only what you write
  in that call, not your conversation.
"""


#: House output format, appended to every subagent.
#:
#: The chat surface renders answers as GitHub-flavoured markdown — headings,
#: tables, lists, blockquotes — and until now nothing told the models that, so
#: a long comparison came back as an undifferentiated run of bolded lines. This
#: says what the renderer can do; it does not say what to write.
#:
#: Explicitly subordinate to the agent's own system prompt. An agent authored
#: to answer in one plain sentence, or to emit JSON, must keep doing that —
#: this block is a default for agents that were never told, not a house style
#: imposed over the owner's own instructions.
OUTPUT_FORMAT_INSTRUCTIONS = """\
## Formatting your answer

Your answer is rendered as GitHub-flavoured markdown. Use it to make the shape
of the answer visible at a glance.

- More than one section? Use `##` headings. One short answer needs none.
- Comparing three or more things on the same attributes? Use a table — it is
  far easier to scan than the same facts repeated as prose per item.
- Repeating the same fields per item (verdict, caveat, score)? Lead each with a
  bold label so the labels line up down the left edge.
- Lists for enumerations, prose for reasoning. Do not bullet a paragraph.
- Match the formatting to the length. A one-line answer formatted into sections
  reads as padding.

If your instructions above already specify an output format, follow those
instead — they win over everything in this section.
"""


@dataclass
class _CacheEntry:
    graph: Any
    version: int
    expires_at: float
    initial_files: dict[str, str]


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
    #: Always-mode skill assets to seed into the deepagent virtual filesystem on
    #: the first leg of a dispatch. Defaulted so hand-built test instances and
    #: any external caller keep working.
    initial_files: dict[str, str] = field(default_factory=dict)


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
            initial_files=cached.initial_files,
        )

    graph, initial_files = await _compile(config)
    _cache[aid] = _CacheEntry(
        graph=graph,
        version=config["version"],
        expires_at=now + _TTL_SECONDS,
        initial_files=initial_files,
    )
    return SubagentBuild(
        id=aid,
        owner_id=config["owner_id"],
        name=config["name"],
        description=config["description"],
        graph=graph,
        version=config["version"],
        initial_files=initial_files,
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


async def build_transient(cfg: dict[str, Any]) -> tuple[Any, dict[str, str]]:
    """Compile a deepagent from an in-memory config dict — no DB, no caching.

    Used by ``POST /agents/test`` to iterate on prompts without saving. Forces
    ``require_tool_approval=False`` so the run never interrupts (HITL is
    deliberately bypassed in test mode; the test panel UX is one-shot).
    Caller must supply every key :func:`_load_agent_full` returns.
    """
    cfg = {**cfg, "require_tool_approval": False}
    return await _compile(cfg)  # (graph, initial_files)


# ---------------------------------------------------------------------------
# Loading config rows
# ---------------------------------------------------------------------------


#: Columns `_compile` reads off the config row.
#:
#: An explicit list, not `SELECT *` — but that means **a new agent_configs
#: column is invisible here until it is added**, and invisible silently:
#: `cfg.get(...)` just returns None and the feature is quietly off. That is
#: exactly what happened to `reasoning_enabled` on its first day. Anything
#: `_compile` or `build_subagent` reads must appear here, and
#: `test_agent_columns_cover_what_compile_reads` checks it.
_AGENT_COLUMNS = (
    "id::text, owner_id, name, description, provider, model, "
    "model_params, system_prompt, require_tool_approval, "
    "ask_user_enabled, reasoning_enabled, reasoning_budget, version"
)


async def _load_agent_full(agent_id: str) -> dict[str, Any] | None:
    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    f"SELECT {_AGENT_COLUMNS} FROM agent_configs WHERE id = :id"
                ),
                {"id": agent_id},
            )
        ).mappings().first()
        if row is None:
            return None

        skills = await fetch_skills_for_agent(conn, agent_id)

        mcps = (
            await conn.execute(
                text(
                    "SELECT name, url, auth_token_encrypted "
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
            "skills": skills,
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


async def _build_model(
    owner_id: str, provider: str, model: str, params: dict[str, Any]
) -> BaseChatModel:
    """Provider-aware LLM construction with a DB-sourced, decrypted API key."""
    return await model_registry.build_chat_model(owner_id, provider, model, params)


#: Anthropic rejects a thinking budget below this, and the budget must leave
#: room under `max_tokens` for the answer itself.
_MIN_THINKING_BUDGET = 1024
_ANSWER_HEADROOM = 4096


#: Providers `_apply_reasoning` has a verified mapping for. Exported so the
#: agent form can gate its toggle on the same fact the dispatch acts on —
#: a second copy in the frontend is a copy that drifts.
REASONING_PROVIDERS: frozenset[str] = frozenset({"anthropic", "openai"})


#: OpenAI families that actually produce reasoning. A name-prefix heuristic,
#: with the same caveat `model_registry._OPENAI_RESPONSES_ONLY_PREFIXES`
#: carries: it will go stale, and the durable fix is a capability column on
#: `models` (migration 006's `deployment` is the precedent). Kept narrow on
#: purpose — a model wrongly included here 400s the whole dispatch, while one
#: wrongly excluded just logs `reasoning_unsupported`.
_OPENAI_REASONING_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def _openai_model_reasons(model_name: str) -> bool:
    return model_name.lower().startswith(_OPENAI_REASONING_PREFIXES)


def _apply_reasoning(
    model: BaseChatModel, provider: str, model_name: str, budget: int | None
) -> bool:
    """Turn on extended thinking for a model that supports it (ADR-0015).

    Set on the built instance, deliberately — **not** through ``model_params``.
    That path runs `sanitize_model_params`, whose whitelist exists so a
    per-agent setting cannot reach a transport key (ADR-0009 amendment), and
    widening it for this would reopen exactly what it was narrowed to close.
    Same technique the `nostream` tag already uses two functions down.

    Returns whether anything was applied, so the caller can log a request that
    silently did nothing rather than leaving the user to wonder.
    """
    if provider == "anthropic":
        want = max(budget or _MIN_THINKING_BUDGET, _MIN_THINKING_BUDGET)
        if not hasattr(model, "thinking"):
            return False
        model.thinking = {"type": "enabled", "budget_tokens": want}  # type: ignore[attr-defined]
        # The budget is spent *inside* max_tokens, so a default cap below it is
        # an immediate API error rather than a smaller answer.
        current = getattr(model, "max_tokens", None)
        if not isinstance(current, int) or current <= want:
            model.max_tokens = want + _ANSWER_HEADROOM  # type: ignore[attr-defined]
        return True

    if provider == "openai":
        # Two things have to be true, and the first version of this got both
        # wrong by only setting `reasoning`.
        #
        # 1. Only *some* OpenAI models reason. Sending `reasoning` to one that
        #    does not is an API error, so a gpt-4o agent with the switch on
        #    must degrade to "unsupported", not break every dispatch.
        # 2. Reasoning summaries exist **only on `/v1/responses`**. Chat
        #    Completions never returns reasoning content — an o-series model
        #    reasons internally and the tokens are simply not in the response.
        #    The harness otherwise routes OpenAI to Chat Completions unless the
        #    model name forces Responses (`_prefers_responses_api`), so without
        #    flipping the transport here the flag was applied, logged as
        #    enabled, and produced nothing, for ever.
        if not _openai_model_reasons(model_name):
            return False
        if not hasattr(model, "reasoning") or not hasattr(model, "use_responses_api"):
            return False
        model.use_responses_api = True  # type: ignore[attr-defined]
        model.reasoning = {"effort": "medium", "summary": "auto"}  # type: ignore[attr-defined]
        return True

    # Everything else (Ollama, Google) — no verified mapping, so do nothing
    # rather than guess at a kwarg and fail the whole dispatch.
    return False


def seed_files(files: dict[str, str]) -> dict[str, Any]:
    """Graph-input fragment that preloads the virtual filesystem.

    deepagents stores the VFS under a ``files`` state key typed
    ``dict[str, FileData]`` — a ``{content, encoding, created_at, modified_at}``
    dict, NOT a bare string (``deepagents.backends.protocol``). The old
    monkeypatch wrote raw strings, so even the one code path that reached it was
    writing a shape the backend cannot read.
    """
    if not files:
        return {}
    return {"files": {path: create_file_data(content) for path, content in files.items()}}


async def _build_mcp_tools(mcps: list[dict[str, Any]]) -> list[BaseTool]:
    if not mcps:
        return []
    server_map: dict[str, dict[str, Any]] = {}
    for row in mcps:
        headers: dict[str, str] | None = None
        enc = row.get("auth_token_encrypted")
        if enc:
            try:
                headers = {"Authorization": f"Bearer {decrypt(enc)}"}
            except DecryptionError:
                log.warning("mcp.token_decrypt_failed", server=row["name"])
        server_map[row["name"]] = build_connection(
            row["url"],
            headers=headers,
            timeout_s=_MCP_CONNECT_TIMEOUT_S,
            read_timeout_s=_MCP_READ_TIMEOUT_S,
        )

    try:
        client = MultiServerMCPClient(server_map)
        # Bound the schema fetch too: `get_tools` opens a session per server and
        # runs at agent-build time, so an unreachable server used to stall the
        # build — and with it the supervisor build that gathers over every agent.
        return await asyncio.wait_for(
            client.get_tools(), timeout=_MCP_LOAD_TIMEOUT_S
        )
    except Exception as e:  # pragma: no cover - network dependent
        # Includes TimeoutError. Degrading to no tools is deliberate: an agent
        # that answers without its MCP tools beats an agent that cannot answer.
        # The failure is surfaced, not silent — see the Activity Panel note.
        log.error("mcp.load_failed", error=str(e), servers=sorted(server_map))
        return []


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
        # `None` is NOT approval. It means a malformed or empty resume — no
        # client we ship sends it, and ADR-0013's partial resume maps leave an
        # unanswered branch *pending* rather than handing it None. Treating it
        # as approve meant a bad payload silently executed the very tool the
        # user asked to gate. Fail closed.
        if decision == "approve":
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


async def _compile(cfg: dict[str, Any]) -> tuple[Any, dict[str, str]]:
    # 1. Skills → instruction appendix + VFS files + discoverable tools
    bundle = build_skill_bundle(cfg["skills"])

    # 2. Tools: builtin + MCP + discoverable skill loaders
    builtin_tools = resolve_builtin_tools(cfg["builtins"])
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
        tools = [build_ask_user_tool(), *tools]

    # 3c. Sub-sub-agents — resolved before instructions so the delegation
    # block is only added when the agent has someone to delegate to.
    sub_subagents = _merge_sub_subagents(
        default_subagents(), cfg.get("sub_subagents") or []
    )

    # 4. Compose final instructions
    instructions = cfg["system_prompt"].strip()
    if bundle.instruction_appendix:
        instructions = f"{instructions}\n\n{bundle.instruction_appendix}".strip()
    if ask_user_on:
        # Strategy block teaches the model *when* (and when not) to ask.
        # Lives in tools.ask_user.INSTRUCTION_BLOCK so the rule and the
        # tool stay co-located — change one, you'll see the other.
        instructions = f"{instructions}\n\n{ASK_USER_INSTRUCTIONS}".strip()
        sub_subagents = _with_ask_user_guidance(sub_subagents)

    # Only worth saying when the agent actually has someone to delegate to.
    # `_merge_sub_subagents` always yields at least the two defaults, so this is
    # effectively always on — but the guard keeps it honest if that changes.
    if sub_subagents:
        instructions = f"{instructions}\n\n{DELEGATION_INSTRUCTIONS}".strip()

    # Last, so it is the nearest thing to the answer the model is about to
    # write — and after the agent's own prompt, which it defers to explicitly.
    instructions = f"{instructions}\n\n{OUTPUT_FORMAT_INSTRUCTIONS}".strip()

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
    model = await _build_model(
        cfg["owner_id"], cfg["provider"], cfg["model"], cfg["model_params"] or {}
    )
    existing_tags: list[str] = list(getattr(model, "tags", None) or [])
    if "nostream" not in existing_tags:
        existing_tags.append("nostream")
    model.tags = existing_tags  # type: ignore[assignment]

    # Extended thinking, per agent and off by default (ADR-0015). Applied after
    # the tag for readability only — they are independent: `nostream` gates the
    # model-level callbacks, while reasoning rides the node-end emission, which
    # has no such gate. See `tests/test_nostream_reasoning_reach.py`.
    if cfg.get("reasoning_enabled"):
        raw_budget = cfg.get("reasoning_budget")
        budget = raw_budget if isinstance(raw_budget, int) else None
        if _apply_reasoning(model, cfg["provider"], cfg["model"], budget):
            # Logged on the success path too. Without it, "I turned it on and
            # saw nothing" has no evidence either way: silence looked identical
            # whether the flag never arrived, the provider declined, or the
            # model simply returned no reasoning blocks.
            log.info(
                "subagent.reasoning_enabled",
                agent=cfg["name"],
                provider=cfg["provider"],
                model=cfg["model"],
                budget=budget,
            )
        else:
            log.warning(
                "subagent.reasoning_unsupported",
                agent=cfg["name"],
                provider=cfg["provider"],
                model=cfg["model"],
                note="reasoning_enabled is set but this provider/model has no mapping",
            )

    # Per-invocation persistence (LangChain default for tool-wrapped subagents):
    # omit the checkpointer so the subagent inherits the supervisor's at runtime.
    # That keeps HITL interrupt() unwinding through the transfer_to_* boundary
    # (the invariant from CLAUDE.md) while ensuring each subagent invocation
    # is treated as a nested sub-run on the supervisor's thread — not a new
    # top-level run, which is what was creating ghost rows in the sidebar.
    # Refs: https://docs.langchain.com/oss/python/langchain/multi-agent/subagents#checkpointing-and-state-inspection
    #       https://docs.langchain.com/oss/python/langgraph/use-subgraphs#subgraph-persistence
    graph = create_deep_agent(
        tools=tools,
        system_prompt=instructions,
        model=model,
        subagents=sub_subagents,
    )

    # The VFS seed travels with the build rather than being monkeypatched onto
    # the graph — see `seed_files` and the note on `_attach_initial_files`'s
    # removal in the changelog.
    return graph, bundle.initial_files


#: The batch budget is keyed on ``call_id``, which a helper shares with the
#: agent that dispatched it — so the block's "one batch for the task you were
#: given" is a layer off when the reader is a helper. Say so rather than let it
#: burn the parent's budget believing it has its own.
_SHARED_BUDGET_NOTE = (
    "Your one `ask_user` batch is shared with the agent that delegated to "
    "you — if it has already asked, yours is refused. Ask only if the "
    "sub-task genuinely cannot be completed without it."
)


def _with_ask_user_guidance(
    specs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Give the ask_user strategy block to helpers that inherit the tool.

    deepagents hands a helper the parent's tools only when its spec omits the
    ``tools`` key (``spec.get("tools") if "tools" in spec else tools``,
    deepagents/graph.py:577). Ours always sets it except for
    ``general-purpose`` — so that is the one helper that receives ``ask_user``,
    and until now it received the tool with none of the guidance governing it.

    Returns new dicts: the caller's list is rebuilt per compile, but mutating
    shared spec dicts in place is a landmine that only stays disarmed by
    accident.
    """
    return [
        (
            {**spec, "system_prompt": f"{spec.get('system_prompt', '')}\n\n{ASK_USER_INSTRUCTIONS}\n{_SHARED_BUDGET_NOTE}".strip()}
            if "tools" not in spec
            else spec
        )
        for spec in specs
    ]


def _merge_sub_subagents(
    defaults: list[dict[str, Any]],
    user: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Combine built-in defaults with user-configured sub-sub-agents.

    User entries override defaults on name collision (e.g. user redefines
    "research-agent"). Tool names are resolved via the builtin REGISTRY at
    this point — unknown names are silently dropped to avoid crashing the
    parent agent on a stale config.
    """
    user_compiled: list[dict[str, Any]] = []
    user_names: set[str] = set()
    for entry in user:
        name = entry.get("name", "")
        if not name:
            continue
        user_names.add(name)
        tool_names: list[str] = list(entry.get("tools") or [])
        resolved = resolve_builtin_tools([(t, {}) for t in tool_names])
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
