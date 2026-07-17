"""Tests for ``harness.memory_client`` (Step 4 — connect harness to memory server).

We mock the MCP tool surface so the unit tests never need a live memory
server; an end-to-end DoD against ``docker compose up`` covers the wire.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from harness import memory_client


@pytest.fixture(autouse=True)
def _reset_client_state() -> None:
    """Clear the module-level cache and singleton between tests."""
    memory_client._cache.clear()
    memory_client._client = None


def test_format_fact_block_renders_each_fact() -> None:
    facts = [
        {"fact": "Prefers tea over coffee", "confidence": 0.9},
        {"fact": "Lives in Berlin"},
    ]
    block = memory_client._format_fact_block(facts)
    assert "What you know about the user" in block
    assert "Prefers tea over coffee" in block
    assert "_(confidence 0.90)_" in block
    assert "Lives in Berlin" in block


def test_format_fact_block_empty_returns_empty_string() -> None:
    # An empty list AND a list where every fact has no usable text both
    # collapse to "" — chitchat then runs with its unaltered system prompt.
    assert memory_client._format_fact_block([]) == ""
    assert memory_client._format_fact_block([{"fact": ""}, {"fact": "   "}]) == ""


def test_unwrap_mcp_result_accepts_plain_fact_list() -> None:
    raw = [{"fact": "Prefers tea", "confidence": 0.9}]
    assert memory_client._unwrap_mcp_result(raw) == raw


def test_unwrap_mcp_result_decodes_text_content_blocks() -> None:
    # langchain-mcp-adapters' streamable_http path returns MCP content blocks
    # rather than the tool's structured result directly. The JSON the tool
    # actually returned is inside ``block["text"]``.
    payload = [
        {"fact": "Prefers tea", "confidence": 0.9},
        {"fact": "Lives in Berlin"},
    ]
    import json as _json

    raw = [{"type": "text", "text": _json.dumps(payload)}]
    out = memory_client._unwrap_mcp_result(raw)
    assert out == payload


def test_unwrap_mcp_result_drops_garbage() -> None:
    assert memory_client._unwrap_mcp_result(None) == []  # type: ignore[arg-type]
    assert memory_client._unwrap_mcp_result("not a list") == []  # type: ignore[arg-type]
    assert memory_client._unwrap_mcp_result(
        [{"type": "text", "text": "not json"}]
    ) == []


class _FakeTool:
    def __init__(self, name: str, payload: Any) -> None:
        self.name = name
        self._payload = payload
        self.calls: list[dict[str, Any]] = []

    async def ainvoke(self, args: dict[str, Any]) -> Any:
        self.calls.append(args)
        return self._payload


class _FakeClient:
    def __init__(self, tools: list[_FakeTool]) -> None:
        self._tools = tools
        self.tool_fetches = 0

    async def get_tools(self, server_name: str | None = None) -> list[_FakeTool]:
        self.tool_fetches += 1
        return self._tools


async def _install_fake(monkeypatch: pytest.MonkeyPatch, tool: _FakeTool) -> _FakeClient:
    fake = _FakeClient([tool])

    async def _fake_get_client() -> _FakeClient:
        return fake

    monkeypatch.setattr(memory_client, "_get_client", _fake_get_client)
    return fake


@pytest.mark.asyncio
async def test_get_user_profile_block_calls_recall_and_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _FakeTool(
        "recall_user_facts",
        [
            {"fact": "Prefers tea", "confidence": 0.8},
            {"fact": "Lives in Berlin", "confidence": None},
        ],
    )
    fake = await _install_fake(monkeypatch, tool)

    block_1 = await memory_client.get_user_profile_block("me")
    assert "Prefers tea" in block_1
    assert "Lives in Berlin" in block_1
    assert len(tool.calls) == 1
    assert tool.calls[0] == {}  # no agent_id ⇒ globals-only on the server

    # Second call within TTL must hit the cache — no second recall, no
    # second get_tools fetch.
    block_2 = await memory_client.get_user_profile_block("me")
    assert block_2 == block_1
    assert len(tool.calls) == 1
    assert fake.tool_fetches == 1


@pytest.mark.asyncio
async def test_agent_id_is_separate_cache_key(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _FakeTool("recall_user_facts", [{"fact": "Likes thrillers"}])
    await _install_fake(monkeypatch, tool)

    await memory_client.get_user_profile_block("me")
    await memory_client.get_user_profile_block("me", agent_id="movie-recco")

    # Two distinct keys ⇒ two recalls. Different `args` payloads to the tool.
    assert len(tool.calls) == 2
    assert tool.calls[0] == {}
    assert tool.calls[1] == {"agent_id": "movie-recco"}


@pytest.mark.asyncio
async def test_ttl_expiry_triggers_refetch(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _FakeTool("recall_user_facts", [{"fact": "Hates cilantro"}])
    await _install_fake(monkeypatch, tool)

    await memory_client.get_user_profile_block("me")
    # Force expiry by reaching past the cached entry's expires_at.
    entry = memory_client._cache[("me", None)]
    entry.expires_at = time.time() - 1
    await memory_client.get_user_profile_block("me")
    assert len(tool.calls) == 2


@pytest.mark.asyncio
async def test_failure_returns_empty_block_and_short_negative_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Memory server unreachable → empty string, no exception, supervisor still runs.

    We DO cache the empty result briefly (``_NEGATIVE_TTL_SECONDS``) so a
    persistently-down server doesn't fire one recall per turn. After that
    short window expires, the next call must refetch — a transient blip
    should not lock the harness out of memory for a full minute.
    """

    class _BoomTool:
        name = "recall_user_facts"

        async def ainvoke(self, args: dict[str, Any]) -> Any:
            raise RuntimeError("memory server down")

    fake = _FakeClient([_BoomTool()])  # type: ignore[list-item]

    async def _fake_get_client() -> _FakeClient:
        return fake

    monkeypatch.setattr(memory_client, "_get_client", _fake_get_client)

    block = await memory_client.get_user_profile_block("me")
    assert block == ""

    # Cached negative — subsequent call within the short window must not refetch.
    block_2 = await memory_client.get_user_profile_block("me")
    assert block_2 == ""
    assert fake.tool_fetches == 1

    # After negative TTL expires the harness must re-probe.
    entry = memory_client._cache[("me", None)]
    entry.expires_at = time.time() - 1
    await memory_client.get_user_profile_block("me")
    assert fake.tool_fetches == 2


@pytest.mark.asyncio
async def test_missing_tool_returns_empty_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the memory server doesn't expose ``recall_user_facts``, fail soft.

    Guards against an old or wrong server being pointed at the URL.
    """
    fake = _FakeClient([_FakeTool("something_else", [])])

    async def _fake_get_client() -> _FakeClient:
        return fake

    monkeypatch.setattr(memory_client, "_get_client", _fake_get_client)

    block = await memory_client.get_user_profile_block("me")
    assert block == ""


def test_invalidate_clears_user_entries() -> None:
    memory_client._cache[("me", None)] = memory_client._CacheEntry(
        text="x", expires_at=time.time() + 100
    )
    memory_client._cache[("me", "movie-recco")] = memory_client._CacheEntry(
        text="y", expires_at=time.time() + 100
    )
    memory_client._cache[("other", None)] = memory_client._CacheEntry(
        text="z", expires_at=time.time() + 100
    )

    memory_client.invalidate("me")
    assert ("me", None) not in memory_client._cache
    assert ("me", "movie-recco") not in memory_client._cache
    assert ("other", None) in memory_client._cache

    memory_client.invalidate()
    assert memory_client._cache == {}
