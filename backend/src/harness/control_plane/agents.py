"""CRUD on agent_configs + attached skills/MCPs/builtin tools.

Editing an agent bumps ``agent_configs.version`` and busts the subagent
factory cache (lock-config-per-thread: in-flight threads keep using whatever
version they snapshotted at first message).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, cast
from uuid import UUID, uuid4

from langchain_core.messages import BaseMessage, HumanMessage
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness import model_registry
from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.crypto import encrypt
from harness.db import connection, transaction
from harness.logging_setup import get_logger
from harness.models import (
    AgentConfigCreate,
    AgentConfigUpdate,
    AgentMcpServerCreate,
    AgentSkillAssignment,
    SubSubagentCreate,
    SubSubagentPatch,
    TestAgentRequest,
)
from harness.subagent_factory import (
    build_transient,
    hydrate_for_test,
    invalidate_subagent,
    seed_files,
)
from harness.supervisor import invalidate_supervisor
from harness.tools.builtin import REGISTRY

log = get_logger(__name__)

_TEST_TIMEOUT_SECONDS = 60.0


async def list_agents(request: Request) -> Response:
    user_id = current_user_id(request)
    sql = text(
        """
        SELECT * FROM agent_configs
        WHERE owner_id = :u
           OR id IN (SELECT agent_id FROM subscriptions
                     WHERE user_id = :u AND ended_at IS NULL)
           OR visibility = 'public'
        ORDER BY name
        """
    )
    async with connection() as conn:
        rows = (await conn.execute(sql, {"u": user_id})).mappings().all()
    return ok([dict(r) for r in rows])


def _catalog_error(provider: str, model: str) -> Response:
    return err(
        f"model {model!r} ({provider}) is not in your enabled catalog — "
        "add it in Settings → Models & keys",
        400,
    )


async def create_agent(request: Request) -> Response:
    parsed = await parse_body(request, AgentConfigCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: AgentConfigCreate = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    # Hard-enforce the model catalog (ADR-0009): an agent can only use a model
    # that exists + is enabled in the `models` table.
    if not await model_registry.is_enabled(user_id, body.provider.value, body.model):
        return _catalog_error(body.provider.value, body.model)

    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    INSERT INTO agent_configs
                      (owner_id, name, description, provider, model, model_params,
                       system_prompt, visibility, require_tool_approval,
                       ask_user_enabled, subagent_enabled,
                       reasoning_enabled, reasoning_budget)
                    VALUES (:owner_id, :name, :description, :provider, :model,
                            CAST(:model_params AS jsonb), :system_prompt, :visibility,
                            :require_tool_approval, :ask_user_enabled,
                            :subagent_enabled, :reasoning_enabled,
                            :reasoning_budget)
                    RETURNING *
                    """
                ),
                {
                    "owner_id": user_id,
                    "name": body.name,
                    "description": body.description,
                    "provider": body.provider.value,
                    "model": body.model,
                    "model_params": _jsonb(body.model_params),
                    "system_prompt": body.system_prompt,
                    "visibility": body.visibility.value,
                    "require_tool_approval": body.require_tool_approval,
                    "ask_user_enabled": body.ask_user_enabled,
                    "subagent_enabled": body.subagent_enabled,
                    "reasoning_enabled": body.reasoning_enabled,
                    "reasoning_budget": body.reasoning_budget,
                },
            )
        ).mappings().first()
    invalidate_supervisor(user_id)
    return ok(dict(row), 201)


async def get_agent(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        row = (
            await conn.execute(
                text("SELECT * FROM agent_configs WHERE id = :id AND owner_id = :u"),
                {"id": aid, "u": user_id},
            )
        ).mappings().first()
    if row is None:
        return err("not found", 404)
    return ok(dict(row))


async def update_agent(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    parsed = await parse_body(request, AgentConfigUpdate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: AgentConfigUpdate = parsed  # type: ignore[assignment]

    fields = body.model_dump(exclude_unset=True)
    if not fields:
        return err("no fields to update", 400)

    # If provider/model change, the resulting pair must be in the enabled
    # catalog (ADR-0009). Resolve the effective pair against the current row.
    if "provider" in fields or "model" in fields:
        async with connection() as conn:
            current = (
                await conn.execute(
                    text("SELECT provider, model FROM agent_configs WHERE id = :id AND owner_id = :u"),
                    {"id": aid, "u": user_id},
                )
            ).mappings().first()
        if current is None:
            return err("not found", 404)
        eff_provider = body.provider.value if body.provider is not None else current["provider"]
        eff_model = body.model if body.model is not None else current["model"]
        if not await model_registry.is_enabled(user_id, eff_provider, eff_model):
            return _catalog_error(eff_provider, eff_model)

    sets: list[str] = []
    params: dict[str, object] = {"id": aid, "u": user_id}
    for k, v in fields.items():
        if k == "model_params":
            sets.append("model_params = CAST(:model_params AS jsonb)")
            params["model_params"] = _jsonb(v)
        elif k in {"provider", "visibility"} and hasattr(v, "value"):
            sets.append(f"{k} = :{k}")
            params[k] = v.value  # type: ignore[union-attr]
        else:
            sets.append(f"{k} = :{k}")
            params[k] = v

    sets.append("version = version + 1")
    sql = text(
        f"UPDATE agent_configs SET {', '.join(sets)} "
        "WHERE id = :id AND owner_id = :u RETURNING *"
    )
    async with transaction() as conn:
        row = (await conn.execute(sql, params)).mappings().first()
    if row is None:
        return err("not found", 404)
    invalidate_subagent(aid)
    invalidate_supervisor(user_id)
    return ok(dict(row))


async def delete_agent(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        result = await conn.execute(
            text("DELETE FROM agent_configs WHERE id = :id AND owner_id = :u"),
            {"id": aid, "u": user_id},
        )
    if result.rowcount == 0:
        return err("not found", 404)
    invalidate_subagent(aid)
    invalidate_supervisor(user_id)
    return ok({"deleted": aid})


# ---- Attached skills -------------------------------------------------------


async def list_agent_skills(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT s.id, s.name, s.description, s.version, ax.load_mode
                    FROM agent_skills ax
                    JOIN skills s ON s.id = ax.skill_id
                    WHERE ax.agent_id = :id
                    ORDER BY s.name
                    """
                ),
                {"id": aid},
            )
        ).mappings().all()
    return ok([dict(r) for r in rows])


async def attach_skill(request: Request) -> Response:
    aid = request.path_params["id"]
    parsed = await parse_body(request, AgentSkillAssignment)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: AgentSkillAssignment = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        await conn.execute(
            text(
                """
                INSERT INTO agent_skills (agent_id, skill_id, load_mode)
                VALUES (:a, :s, :m)
                ON CONFLICT (agent_id, skill_id) DO UPDATE SET load_mode = EXCLUDED.load_mode
                """
            ),
            {"a": aid, "s": str(body.skill_id), "m": body.load_mode.value},
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"agent_id": aid, "skill_id": str(body.skill_id), "load_mode": body.load_mode.value})


async def detach_skill(request: Request) -> Response:
    aid = request.path_params["id"]
    sid = request.path_params["skill_id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        await conn.execute(
            text("DELETE FROM agent_skills WHERE agent_id = :a AND skill_id = :s"),
            {"a": aid, "s": sid},
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"detached": sid})


# ---- Attached MCP servers --------------------------------------------------


def _mcp_public(row: dict[str, object]) -> dict[str, object]:
    """Project an agent_mcp_servers row for the API — never leak the token."""
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "name": row["name"],
        "url": row["url"],
        "enabled": row["enabled"],
        "has_auth_token": bool(row.get("auth_token_encrypted")),
    }


async def list_agent_mcps(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        rows = (
            await conn.execute(
                text("SELECT * FROM agent_mcp_servers WHERE agent_id = :id ORDER BY name"),
                {"id": aid},
            )
        ).mappings().all()
    return ok([_mcp_public(dict(r)) for r in rows])


async def add_agent_mcp(request: Request) -> Response:
    aid = request.path_params["id"]
    parsed = await parse_body(request, AgentMcpServerCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: AgentMcpServerCreate = parsed  # type: ignore[assignment]

    enc = encrypt(body.auth_token) if body.auth_token else None
    user_id = current_user_id(request)
    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        row = (
            await conn.execute(
                text(
                    """
                    INSERT INTO agent_mcp_servers (agent_id, name, url, auth_token_encrypted, enabled)
                    VALUES (:a, :n, :u, :s, :e) RETURNING *
                    """
                ),
                {
                    "a": aid,
                    "n": body.name,
                    "u": body.url,
                    "s": enc,
                    "e": body.enabled,
                },
            )
        ).mappings().first()
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok(_mcp_public(dict(row)), 201)


async def remove_agent_mcp(request: Request) -> Response:
    aid = request.path_params["id"]
    mcp_id = request.path_params["mcp_id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        await conn.execute(
            text("DELETE FROM agent_mcp_servers WHERE id = :m AND agent_id = :a"),
            {"m": mcp_id, "a": aid},
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"deleted": mcp_id})


# ---- Attached builtin tools ------------------------------------------------


async def list_agent_tools(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        rows = (
            await conn.execute(
                text("SELECT tool_name, config FROM agent_builtin_tools WHERE agent_id = :id"),
                {"id": aid},
            )
        ).mappings().all()
    return ok([dict(r) for r in rows])


async def attach_tool(request: Request) -> Response:
    aid = request.path_params["id"]
    body = await request.json()
    tool_name = body.get("tool_name")
    config = body.get("config", {})
    if not tool_name:
        return err("tool_name required", 400)
    # Unknown names were persisted happily and then silently dropped at
    # compile time (`_merge_sub_subagents` skips them), so a typo produced an
    # agent whose tool never loaded and no error anywhere.
    if tool_name not in REGISTRY:
        return err(f"unknown builtin tool {tool_name!r}", 400)
    user_id = current_user_id(request)
    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        await conn.execute(
            text(
                """
                INSERT INTO agent_builtin_tools (agent_id, tool_name, config)
                VALUES (:a, :t, CAST(:c AS jsonb))
                ON CONFLICT (agent_id, tool_name) DO UPDATE SET config = EXCLUDED.config
                """
            ),
            {"a": aid, "t": tool_name, "c": _jsonb(config)},
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"agent_id": aid, "tool_name": tool_name})


async def detach_tool(request: Request) -> Response:
    aid = request.path_params["id"]
    tool_name = request.path_params["tool_name"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        await conn.execute(
            text(
                "DELETE FROM agent_builtin_tools WHERE agent_id = :a AND tool_name = :t"
            ),
            {"a": aid, "t": tool_name},
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"detached": tool_name})


def _jsonb(value: object) -> str:
    import json

    return json.dumps(value)


async def _require_owned_agent(conn: Any, aid: str, user_id: str) -> JSONResponse | None:
    """Guard a sub-resource route. Returns an error response, or None to proceed.

    Ten routes under ``/agents/{id}/…`` (skills, MCP servers, builtin tools, and
    the sub-subagent *list*) never derived a user at all, while their siblings
    three lines away did the check properly. Any agent's MCP roster was readable
    and any agent was mutable by id alone. Bounded today by solo mode, but
    ``current_user_id`` reads a client-supplied header, so it is not a real
    boundary — this is the set to have fixed before auth lands.

    It also supplies the 404 that ``_bump_agent_version_if_exists`` was written
    to enable and that no caller ever used: attaching a tool to a nonexistent
    agent id returned 200 with nothing written, or a 500 from an FK violation.

    A malformed id is a 404 rather than an unhandled 500 — ``{id}`` is not
    validated anywhere, so a non-UUID used to reach Postgres as
    ``invalid input syntax for type uuid``.
    """
    try:
        UUID(aid)
    except (ValueError, AttributeError, TypeError):
        return err("not found", 404)
    row = (
        await conn.execute(
            text("SELECT owner_id FROM agent_configs WHERE id = :id"), {"id": aid}
        )
    ).first()
    if row is None:
        return err("not found", 404)
    if row[0] != user_id:
        return err("forbidden", 403)
    return None


async def _bump_agent_version_if_exists(aid: str, conn: Any) -> bool:
    """Increment ``agent_configs.version`` for sub-resource mutations.

    Returns True if a row was updated, False if the agent doesn't exist (so
    the caller can 404). Mirrors the pattern at ``update_agent``.

    **Every** route that changes what an agent *is* must call this — attaching
    or detaching a skill, MCP server, builtin tool, or sub-sub-agent all change
    the agent's behaviour just as much as a PATCH does. ``version`` is the
    signal ``subagent_dispatch._ensure_version_snapshot`` snapshots per thread
    and ``threads.thread_agent_versions`` compares against to raise the
    config-drift banner; a mutation that skips the bump changes a running
    thread's behaviour (the ``invalidate_subagent`` cache drop is picked up on
    the next dispatch) with no warning shown to the user.
    """
    result = await conn.execute(
        text(
            "UPDATE agent_configs SET version = version + 1 "
            "WHERE id = :id RETURNING id"
        ),
        {"id": aid},
    )
    return result.first() is not None


# ---- Sub-sub-agents --------------------------------------------------------


async def list_sub_subagents(request: Request) -> Response:
    aid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        guard = await _require_owned_agent(conn, aid, user_id)
        if guard is not None:
            return guard
        rows = (
            await conn.execute(
                text(
                    "SELECT name, description, system_prompt, tools "
                    "FROM agent_sub_subagents WHERE agent_id = :id ORDER BY name"
                ),
                {"id": aid},
            )
        ).mappings().all()
    return ok(
        [
            {
                "name": r["name"],
                "description": r["description"],
                "system_prompt": r["system_prompt"],
                "tools": list(r["tools"] or []),
            }
            for r in rows
        ]
    )


async def add_sub_subagent(request: Request) -> Response:
    aid = request.path_params["id"]
    parsed = await parse_body(request, SubSubagentCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: SubSubagentCreate = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    async with transaction() as conn:
        owner = (
            await conn.execute(
                text("SELECT owner_id FROM agent_configs WHERE id = :id"),
                {"id": aid},
            )
        ).first()
        if owner is None:
            return err("not found", 404)
        if owner[0] != user_id:
            return err("forbidden", 403)

        await conn.execute(
            text(
                """
                INSERT INTO agent_sub_subagents (agent_id, name, description, system_prompt, tools)
                VALUES (:a, :n, :d, :p, CAST(:t AS jsonb))
                ON CONFLICT (agent_id, name) DO UPDATE
                  SET description = EXCLUDED.description,
                      system_prompt = EXCLUDED.system_prompt,
                      tools = EXCLUDED.tools
                """
            ),
            {
                "a": aid,
                "n": body.name,
                "d": body.description,
                "p": body.system_prompt,
                "t": _jsonb(body.tools),
            },
        )
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok(
        {
            "agent_id": aid,
            "name": body.name,
            "description": body.description,
            "system_prompt": body.system_prompt,
            "tools": body.tools,
        },
        201,
    )


async def update_sub_subagent(request: Request) -> Response:
    aid = request.path_params["id"]
    name = request.path_params["name"]
    parsed = await parse_body(request, SubSubagentPatch)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: SubSubagentPatch = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    fields = body.model_dump(exclude_unset=True)
    if not fields:
        return err("no fields to update", 400)

    sets: list[str] = []
    params: dict[str, object] = {"a": aid, "n": name}
    for k, v in fields.items():
        if k == "tools":
            sets.append("tools = CAST(:tools AS jsonb)")
            params["tools"] = _jsonb(v)
        else:
            sets.append(f"{k} = :{k}")
            params[k] = v

    async with transaction() as conn:
        owner = (
            await conn.execute(
                text("SELECT owner_id FROM agent_configs WHERE id = :id"),
                {"id": aid},
            )
        ).first()
        if owner is None:
            return err("not found", 404)
        if owner[0] != user_id:
            return err("forbidden", 403)

        result = await conn.execute(
            text(
                f"UPDATE agent_sub_subagents SET {', '.join(sets)} "
                "WHERE agent_id = :a AND name = :n RETURNING name"
            ),
            params,
        )
        if result.first() is None:
            return err("sub-subagent not found", 404)
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"agent_id": aid, "name": name})


async def delete_sub_subagent(request: Request) -> Response:
    aid = request.path_params["id"]
    name = request.path_params["name"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        owner = (
            await conn.execute(
                text("SELECT owner_id FROM agent_configs WHERE id = :id"),
                {"id": aid},
            )
        ).first()
        if owner is None:
            return err("not found", 404)
        if owner[0] != user_id:
            return err("forbidden", 403)

        result = await conn.execute(
            text(
                "DELETE FROM agent_sub_subagents WHERE agent_id = :a AND name = :n"
            ),
            {"a": aid, "n": name},
        )
        if result.rowcount == 0:
            return err("sub-subagent not found", 404)
        await _bump_agent_version_if_exists(aid, conn)
    invalidate_subagent(aid)
    return ok({"deleted": name})


# ---- Test panel ------------------------------------------------------------


async def test_agent(request: Request) -> Response:
    """One-shot evaluation of an unsaved agent configuration.

    Builds a deepagent transiently from the request body (optionally layering
    in skills/MCPs/builtins saved against ``agent_id``), runs one user message
    against it, returns the final reply. No DB write. HITL bypassed.
    """
    parsed = await parse_body(request, TestAgentRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: TestAgentRequest = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    # Even a throwaway test run must use a catalogued, enabled model (ADR-0009).
    if not await model_registry.is_enabled(user_id, body.provider.value, body.model):
        return _catalog_error(body.provider.value, body.model)

    cfg: dict[str, Any] = {
        "id": str(body.agent_id) if body.agent_id else "test",
        "owner_id": user_id,
        "name": "test-run",
        "description": "",
        "provider": body.provider.value,
        "model": body.model,
        "model_params": body.model_params,
        "system_prompt": body.system_prompt,
        "require_tool_approval": False,
        # Mirror the saved agent's ask_user_enabled when an agent_id is given;
        # otherwise default-on so the test panel surfaces the chip UI for
        # unsaved configs too.
        "ask_user_enabled": True,
        # Off in the test panel regardless of the saved agent: the panel is a
        # one-shot prompt-iteration surface with no Activity Panel, so
        # reasoning would be captured nowhere and billed anyway. Stated
        # explicitly because `build_transient` requires every key the loader
        # returns — an omission here reads as an oversight.
        "reasoning_enabled": False,
        "reasoning_budget": None,
        "version": 0,
        "skills": [],
        "mcps": [],
        "builtins": [],
        "sub_subagents": [],
    }
    if body.agent_id is not None:
        saved = await hydrate_for_test(body.agent_id)
        if saved is None:
            return err("agent_id not found", 404)
        if saved["owner_id"] != user_id:
            return err("forbidden", 403)
        cfg["skills"] = saved["skills"]
        cfg["mcps"] = saved["mcps"]
        cfg["builtins"] = saved["builtins"]
        cfg["sub_subagents"] = saved.get("sub_subagents", [])
        cfg["ask_user_enabled"] = bool(saved.get("ask_user_enabled", True))

    started = time.monotonic()
    try:
        graph, initial_files = await asyncio.wait_for(
            build_transient(cfg), timeout=_TEST_TIMEOUT_SECONDS
        )
        result = await asyncio.wait_for(
            graph.ainvoke(
                {
                    "messages": [HumanMessage(content=body.message)],
                    # Same seed the real dispatch uses, so the Test panel
                    # exercises the agent the chat surface will actually build.
                    **seed_files(initial_files),
                },
                config={"configurable": {"thread_id": f"test-{uuid4()}"}},
            ),
            timeout=_TEST_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        log.warning("test_agent.timeout", agent_id=str(body.agent_id) if body.agent_id else None)
        return err(f"compile or run exceeded {int(_TEST_TIMEOUT_SECONDS)}s", 504)
    except ValueError as e:
        # init_chat_model raises ValueError on unknown provider/model combos.
        return err(f"invalid provider/model: {e}", 400)
    except BaseException as exc:
        # GraphInterrupt fires when the model called ask_user (or another
        # interrupt-shaped tool). The test panel is one-shot and doesn't
        # carry the resume machinery, so we surface the payload directly so
        # the user can preview what the chip card would look like in chat.
        payload = _maybe_interrupt_payload(exc)
        if payload is None:
            raise
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if isinstance(payload, dict) and payload.get("type") == "ask_user":
            return ok(
                {"kind": "ask_user", "payload": payload, "elapsed_ms": elapsed_ms}
            )
        return ok(
            {"kind": "interrupt", "payload": payload, "elapsed_ms": elapsed_ms}
        )
    elapsed_ms = int((time.monotonic() - started) * 1000)

    content = _extract_final_content(result)
    return ok({"kind": "content", "content": content, "elapsed_ms": elapsed_ms})


def _maybe_interrupt_payload(exc: BaseException) -> Any:
    """Extract the interrupt value from a langgraph ``GraphInterrupt``.

    The exception type lives at ``langgraph.errors.GraphInterrupt`` (or under
    ``langgraph.types`` in some versions). To avoid an import-time coupling
    that breaks if the symbol moves, we duck-type via class name and pluck
    the value out of ``e.args[0]`` defensively.
    """
    if type(exc).__name__ != "GraphInterrupt":
        return None
    args = getattr(exc, "args", None) or ()
    if not args:
        return None
    head = args[0]
    # Newer LangGraph: a tuple/list of Interrupt objects (each with `.value`).
    if isinstance(head, (list, tuple)):
        if not head:
            return None
        first = head[0]
        return getattr(first, "value", first)
    # Older shape: the raw value.
    return getattr(head, "value", head)


def _extract_final_content(result: Any) -> str:
    """Pull the last AI message's text from a deepagent ainvoke return value."""
    if not isinstance(result, dict):
        return ""
    msgs = cast(list[BaseMessage], cast(dict[str, Any], result).get("messages") or [])
    if not msgs:
        return ""
    raw: Any = msgs[-1].content  # type: ignore[reportUnknownMemberType]
    if isinstance(raw, str):
        return raw
    return "" if raw is None else str(raw)


routes: list[Route] = [
    Route("/agents", list_agents, methods=["GET"]),
    Route("/agents", create_agent, methods=["POST"]),
    Route("/agents/test", test_agent, methods=["POST"]),
    Route("/agents/{id}", get_agent, methods=["GET"]),
    Route("/agents/{id}", update_agent, methods=["PATCH"]),
    Route("/agents/{id}", delete_agent, methods=["DELETE"]),
    Route("/agents/{id}/skills", list_agent_skills, methods=["GET"]),
    Route("/agents/{id}/skills", attach_skill, methods=["POST"]),
    Route("/agents/{id}/skills/{skill_id}", detach_skill, methods=["DELETE"]),
    Route("/agents/{id}/mcps", list_agent_mcps, methods=["GET"]),
    Route("/agents/{id}/mcps", add_agent_mcp, methods=["POST"]),
    Route("/agents/{id}/mcps/{mcp_id}", remove_agent_mcp, methods=["DELETE"]),
    Route("/agents/{id}/tools", list_agent_tools, methods=["GET"]),
    Route("/agents/{id}/tools", attach_tool, methods=["POST"]),
    Route("/agents/{id}/tools/{tool_name}", detach_tool, methods=["DELETE"]),
    Route("/agents/{id}/sub-subagents", list_sub_subagents, methods=["GET"]),
    Route("/agents/{id}/sub-subagents", add_sub_subagent, methods=["POST"]),
    Route("/agents/{id}/sub-subagents/{name}", update_sub_subagent, methods=["PATCH"]),
    Route("/agents/{id}/sub-subagents/{name}", delete_sub_subagent, methods=["DELETE"]),
]
