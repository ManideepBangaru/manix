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

from harness.app_config import load_app_config
from harness.logging_setup import get_logger
from harness.mcp_connection import build_connection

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

# Memory deadlines. Recall runs BEFORE the first token of a chitchat reply
# (`supervisor.chitchat_node`), so a stalled memory server delayed the user's
# whole turn. The existing try/except only ever caught a *dead* server; a slow
# one was indistinguishable from a slow model.
_CONNECT_TIMEOUT_S = 5.0
_READ_TIMEOUT_S = 30.0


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
            cfg = await load_app_config()
            headers = (
                {"Authorization": f"Bearer {cfg.memory_server_bearer_token}"}
                if cfg.memory_server_bearer_token
                else None
            )
            entry = build_connection(
                cfg.memory_server_url,
                headers=headers,
                timeout_s=_CONNECT_TIMEOUT_S,
                read_timeout_s=_READ_TIMEOUT_S,
            )
            _client = MultiServerMCPClient({"memory": entry})
    return _client


async def reset_client() -> None:
    """Drop the cached client so the next call rebuilds it from app config.

    ``_client`` is a process-wide global built once, and ``invalidate()`` only
    clears the *fact* cache — so a changed memory URL, bearer token, or timeout
    previously took effect only after a process restart, with nothing saying so.
    """
    global _client
    async with _client_lock:
        _client = None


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


# ---------------------------------------------------------------------------
# Step 6 / ADR-0006 — extract_now trigger
# ---------------------------------------------------------------------------


async def trigger_extract(
    *,
    user_id: str,
    thread_id: str,
    transcript: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract memory facts using the user's DEFAULT model (ADR-0006 / v1.9).

    The LLM call runs here (``harness.memory_extract``, via ``model_registry``)
    so extraction uses whatever provider/model the user set as default — not a
    hardcoded OpenAI key. The memory server still owns storage: we call its
    ``prepare_extraction`` (guards + cursor slice + current facts), run the LLM,
    then ``apply_extraction`` (insert + supersede).

    ``transcript`` is the supervisor's filtered slice — user + assistant
    messages only, oldest first, each ``{"id", "role", "content"}``. Returns the
    apply payload (``inserted_ids``/``superseded_ids``/``skipped``/
    ``skip_reason``) or a ``{"skipped": True, ...}`` marker. Fail-soft: a broken
    extractor never breaks the reply path.
    """
    if not thread_id or not transcript:
        return {"skipped": True, "skip_reason": "harness_empty_input"}
    try:
        from harness.memory_extract import run_extraction

        client = await _get_client()
        tools = await client.get_tools(server_name="memory")
        by_name = {t.name: t for t in tools}
        prepare = by_name.get("prepare_extraction")
        apply = by_name.get("apply_extraction")
        if prepare is None or apply is None:
            log.warning("memory_client.tool_missing", tools=list(by_name))
            return {"skipped": True, "skip_reason": "tool_missing"}

        prep = _unwrap_single_result(
            await prepare.ainvoke({"thread_id": thread_id, "transcript": transcript})
        )
        if not isinstance(prep, dict):
            return {"skipped": True, "skip_reason": "bad_prepare_payload"}
        if prep.get("skipped"):
            return {"skipped": True, "skip_reason": prep.get("skip_reason")}

        extracted = await run_extraction(
            user_id=user_id,
            source_label=prep.get("source_label") or "thread transcript slice",
            source_text=prep.get("source_text") or "",
            existing_facts=prep.get("existing_facts") or [],
        )
        if extracted is None:
            return {"skipped": True, "skip_reason": "no_default_model_or_extract_failed"}

        payload = _unwrap_single_result(
            await apply.ainvoke(
                {
                    "source": prep.get("source"),
                    "new_facts": extracted["new_facts"],
                    "supersedes": extracted["supersedes"],
                }
            )
        )
        if not isinstance(payload, dict):
            return {"skipped": True, "skip_reason": "bad_apply_payload"}

        inserted = payload.get("inserted_ids") or []
        superseded = payload.get("superseded_ids") or []
        if inserted or superseded:
            # Drop the profile-block cache so the next turn reads the new facts
            # (ADR-0006 names this invalidation load-bearing for the DoD).
            invalidate(user_id)
        log.info(
            "memory_client.extract.applied",
            thread_id=thread_id,
            inserted=len(inserted),
            superseded=len(superseded),
        )
        return payload
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("memory_client.extract.failed", error=str(exc))
        return {"skipped": True, "skip_reason": f"harness_error:{exc}"}


def _unwrap_single_result(raw: Any) -> Any:
    """Pull the dict payload back out of MCP content-block wrappers.

    Mirrors ``_unwrap_mcp_result`` but for a tool whose return shape is a
    single dict (not a list of facts). Same adapter version drift applies:
    newer versions hand back the dict directly, the streamable-HTTP path
    wraps it in ``[{"type": "text", "text": "<json>"}]``.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        for block in raw:
            if isinstance(block, dict) and block.get("type") == "text":
                text_value = block.get("text")
                if isinstance(text_value, str):
                    try:
                        return json.loads(text_value)
                    except json.JSONDecodeError:
                        continue
    return None


# Test-only seam: the unit tests inject a fake `_get_client` by replacing
# this attribute. Keeping it as a module-level symbol is cleaner than
# unittest.mock.patch chains in callers.
__all__ = [
    "get_user_profile_block",
    "invalidate",
    "trigger_extract",
    "_format_fact_block",
]
