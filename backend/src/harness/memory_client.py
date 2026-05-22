"""Client for the standalone memory MCP server (Step 4).

The harness talks to the memory server (ADR-0001) over MCP exactly like any
other MCP tool source: through ``MultiServerMCPClient``. This module is the
single seam.

Responsibilities:
  1. Hold one long-lived ``MultiServerMCPClient`` configured against the
     memory server's URL and bearer token.
  2. Expose :func:`get_user_profile_block`: call ``recall_user_facts``,
     format the result as a markdown block ready to splice into a system
     prompt, and cache that block per ``(user_id, agent_id)`` with a short
     TTL. The cache key includes ``agent_id`` so that an agent-scoped
     invocation doesn't poison the global-only cache used by the supervisor.
  3. Fail soft. If the memory server is unreachable or the call raises, log
     a warning and return an empty string. A broken memory server must
     never break the supervisor's reply path.

Plan §5 Step 4 wires this into the chitchat node's pre-model step. The
DoD ("what do you know about me?") flows: supervisor → router (no
injection) → chitchat (this client) → assembled SystemMessage → LLM.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

from langchain_mcp_adapters.client import MultiServerMCPClient

from harness.config import get_settings
from harness.logging_setup import get_logger

log = get_logger(__name__)


# Mirror the existing 60s TTL the supervisor uses for its build cache; keeps
# perceived freshness aligned without burning a recall on every turn.
_TTL_SECONDS = 60
# Negative caching has a much shorter window so a transient failure (memory
# server restarted, brief Postgres connection blip) doesn't lock the harness
# out of memory for a full minute. The trade-off: a *persistently* down
# memory server gets re-probed every ~5s, which is fine — the failure path
# is a single fast HTTP call with no retry.
_NEGATIVE_TTL_SECONDS = 5


@dataclass
class _CacheEntry:
    text: str
    expires_at: float


_cache: dict[tuple[str, str | None], _CacheEntry] = {}
_client: MultiServerMCPClient | None = None
_client_lock = asyncio.Lock()


def _detect_transport(url: str) -> str:
    return "sse" if url.rstrip("/").endswith("/sse") else "streamable_http"


async def _get_client() -> MultiServerMCPClient:
    """Return the process-wide client, building it once on first call.

    ``MultiServerMCPClient`` is cheap to keep around — it lazily opens tool
    sessions per call. Rebuilding on every recall would re-resolve tool
    schemas every turn for no benefit.
    """
    global _client
    if _client is not None:
        return _client
    async with _client_lock:
        if _client is None:
            settings = get_settings()
            entry: dict[str, Any] = {
                "url": settings.memory_server_url,
                "transport": _detect_transport(settings.memory_server_url),
            }
            if settings.memory_server_bearer_token:
                entry["headers"] = {
                    "Authorization": f"Bearer {settings.memory_server_bearer_token}"
                }
            _client = MultiServerMCPClient({"memory": entry})
    return _client


def _unwrap_mcp_result(raw: Any) -> list[dict[str, Any]]:
    """Normalise whatever ``langchain-mcp-adapters`` hands back into a list of facts.

    Adapter behaviour by version:
      * Newer adapters return the tool's structured result directly, i.e. a
        ``list[dict]``.
      * The streamable-HTTP path observed in this repo returns the raw MCP
        content blocks: ``[{"type": "text", "text": "<JSON string>"}, ...]``.
        That's what the protocol layer carries when the server returns
        non-image content; the JSON inside is the tool's actual return value.
      * A single content block whose ``text`` is the JSON is also possible
        when the server packs the whole list into one block.

    We accept any of those shapes and produce a flat ``list[dict]``. Anything
    we can't interpret returns ``[]`` so the caller's fail-soft contract
    holds.
    """
    if not isinstance(raw, list):
        return []
    # Case 1: already a list of fact dicts.
    if raw and all(isinstance(item, dict) and "fact" in item for item in raw):
        return [item for item in raw if isinstance(item, dict)]
    # Case 2/3: MCP content blocks ``{"type": "text", "text": "..."}``.
    facts: list[dict[str, Any]] = []
    for block in raw:
        if not (isinstance(block, dict) and block.get("type") == "text"):
            continue
        text_value = block.get("text")
        if not isinstance(text_value, str):
            continue
        try:
            decoded = json.loads(text_value)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, list):
            facts.extend(item for item in decoded if isinstance(item, dict))
        elif isinstance(decoded, dict):
            facts.append(decoded)
    return facts


def _format_fact_block(facts: list[dict[str, Any]]) -> str:
    """Render a list of fact dicts into a system-prompt-ready markdown block.

    The memory server's own ``render_profile_block`` produces nearly the
    same shape for the ``memory://user/profile`` resource — we re-implement
    here rather than fetching the resource so that Step 4 sticks to the
    plan's wording ("calls ``recall_user_facts``") and so that future
    agent-scoped variants (different fact subsets) format identically.
    """
    if not facts:
        return ""

    lines = ["# What you know about the user", ""]
    for f in facts:
        text = f.get("fact")
        if not isinstance(text, str) or not text.strip():
            continue
        confidence = f.get("confidence")
        if isinstance(confidence, (int, float)):
            lines.append(f"- {text} _(confidence {float(confidence):.2f})_")
        else:
            lines.append(f"- {text}")
    if len(lines) <= 2:
        return ""
    lines.append("")
    return "\n".join(lines)


async def get_user_profile_block(
    user_id: str,
    *,
    agent_id: str | None = None,
) -> str:
    """Return a markdown block of the user's facts, ready for splicing.

    Args:
      user_id: kept in the cache key for forward-compat with multi-tenant
        (v1 always passes the solo owner_id). The memory server itself
        derives the owner from the bearer token — `user_id` here does not
        cross the wire.
      agent_id: if set, asks the server to union global + this agent's
        facts. The DoD ("what do you know about me?") routes through
        chitchat, which has no agent scope, so the supervisor passes
        ``None`` and gets globals only.

    Returns ``""`` on any failure. Callers must check for empty.
    """
    now = time.time()
    key = (user_id, agent_id)

    cached = _cache.get(key)
    if cached is not None and cached.expires_at > now:
        return cached.text

    block = ""
    try:
        client = await _get_client()
        tools = await client.get_tools(server_name="memory")
        recall = next(
            (t for t in tools if t.name == "recall_user_facts"),
            None,
        )
        if recall is None:
            log.warning("memory_client.tool_missing", tool="recall_user_facts")
        else:
            args: dict[str, Any] = {}
            if agent_id:
                args["agent_id"] = agent_id
            facts_raw: Any = await recall.ainvoke(args)
            facts = _unwrap_mcp_result(facts_raw)
            if facts:
                block = _format_fact_block(facts)
            elif not isinstance(facts_raw, list):
                log.warning(
                    "memory_client.unexpected_payload",
                    type=type(facts_raw).__name__,
                )
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("memory_client.recall_failed", error=str(exc))
        block = ""

    ttl = _TTL_SECONDS if block else _NEGATIVE_TTL_SECONDS
    _cache[key] = _CacheEntry(text=block, expires_at=now + ttl)
    return block


def invalidate(user_id: str | None = None) -> None:
    """Drop cached profile blocks. Called from control-plane mutations later."""
    if user_id is None:
        _cache.clear()
        return
    for key in list(_cache):
        if key[0] == user_id:
            _cache.pop(key, None)


# Test-only seam: the unit tests inject a fake `_get_client` by replacing
# this attribute. Keeping it as a module-level symbol is cleaner than
# unittest.mock.patch chains in callers.
__all__ = [
    "get_user_profile_block",
    "invalidate",
    "_format_fact_block",
]
