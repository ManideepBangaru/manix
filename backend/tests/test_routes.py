"""Happy-path smoke tests for every control-plane route.

CLAUDE.md mandates "at least one happy-path test per ... route". These run
against a real Postgres because the routes are SQL-shaped — mocking the DB
would test nothing useful. The whole module skips gracefully when Postgres
is unreachable so contributors without ``docker compose up -d postgres``
running can still ``uv run pytest`` and get green.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from starlette.testclient import TestClient


def _postgres_reachable() -> bool:
    url = os.environ.get(
        "DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness"
    )
    sync_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        with psycopg.connect(sync_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _postgres_reachable(),
    reason="Postgres unreachable — start it with `docker compose up -d postgres`",
)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    """Boot the Starlette app once per module. Lifespan applies migrations."""
    from harness.control_plane.app import app

    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# /health  (no DB)
# ---------------------------------------------------------------------------


def test_health(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# /agents — list + full CRUD round-trip
# ---------------------------------------------------------------------------


def _agent_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "test-agent",
        "description": "smoke",
        "provider": "anthropic",
        "model": "claude-haiku-4-5-20251001",
        "system_prompt": "You are a smoke test.",
        "visibility": "private",
        "require_tool_approval": False,
        "subagent_enabled": True,
    }
    base.update(overrides)
    return base


def test_list_agents(client: TestClient) -> None:
    r = client.get("/agents")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_test_agent_validates_payload(client: TestClient) -> None:
    """POST /agents/test rejects missing required fields with 422."""
    r = client.post("/agents/test", json={})
    assert r.status_code == 422


def test_test_agent_returns_final_message(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /agents/test compiles a transient agent and returns its reply.

    Patches ``build_transient`` to return a fake graph so the test doesn't
    require an LLM API key. Validates the route shape end-to-end: request
    parsing, hydration, invocation, and response packaging.
    """
    from langchain_core.messages import AIMessage

    class _FakeGraph:
        async def ainvoke(
            self, state: dict[str, Any], config: Any | None = None, **_kw: Any
        ) -> dict[str, Any]:
            return {"messages": [*state["messages"], AIMessage(content="ok-from-fake")]}

    async def _fake_build(_cfg: dict[str, Any]) -> Any:
        return _FakeGraph()

    monkeypatch.setattr("harness.control_plane.agents.build_transient", _fake_build)

    r = client.post(
        "/agents/test",
        json={
            "provider": "anthropic",
            "model": "claude-haiku-4-5-20251001",
            "system_prompt": "You are a smoke test.",
            "message": "hi",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "content"
    assert body["content"] == "ok-from-fake"
    assert isinstance(body["elapsed_ms"], int)
    assert body["elapsed_ms"] >= 0


def test_test_agent_returns_batched_ask_user_interrupt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /agents/test surfaces a batched ask_user GraphInterrupt as
    ``{kind: "ask_user", payload: {...questions: [...]}, elapsed_ms}``.

    Without this coverage the V2 payload-shape change from ADR-0008 could
    silently break the test-panel preview — the route dispatches on
    ``payload.get("type") == "ask_user"`` which works for either shape,
    but a regression that drops the `questions[]` array would only show
    up in the UI, not in CI.
    """

    # Construct a fake exception that satisfies _maybe_interrupt_payload's
    # duck-typing: it checks type(exc).__name__ == "GraphInterrupt" and
    # then plucks the payload from args[0] (a tuple of objects with .value).
    class _FakeInterruptValue:
        def __init__(self, value: dict[str, Any]) -> None:
            self.value = value

    class GraphInterrupt(BaseException):
        pass

    batched_payload = {
        "type": "ask_user",
        "request_id": "fake-batch-hash",
        "agent": "movie-recommender",
        "agent_id": "fake-agent-id",
        "questions": [
            {
                "question": "Any genres to avoid?",
                "options": [
                    {"id": "horror", "label": "Horror", "value": "Horror"},
                    {"id": "musical", "label": "Musicals", "value": "Musicals"},
                ],
                "allow_other": True,
                "multi_select": True,
            },
            {
                "question": "Stretch tonight?",
                "options": [
                    {"id": "safe", "label": "Safe", "value": "Safe"},
                    {"id": "wild", "label": "Wild", "value": "Wild"},
                ],
                "allow_other": False,
                "multi_select": False,
            },
        ],
        "rationale": "Quick calibration before I recommend.",
    }

    class _RaisingGraph:
        async def ainvoke(
            self, _state: dict[str, Any], _config: Any | None = None, **_kw: Any
        ) -> dict[str, Any]:
            raise GraphInterrupt((_FakeInterruptValue(batched_payload),))

    async def _fake_build(_cfg: dict[str, Any]) -> Any:
        return _RaisingGraph()

    monkeypatch.setattr("harness.control_plane.agents.build_transient", _fake_build)

    r = client.post(
        "/agents/test",
        json={
            "provider": "anthropic",
            "model": "claude-haiku-4-5-20251001",
            "system_prompt": "You are a smoke test.",
            "message": "recommend me a movie",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "ask_user"
    payload = body["payload"]
    assert payload["type"] == "ask_user"
    # The shape-critical assertion: batched questions[] is preserved end-to-end.
    assert isinstance(payload["questions"], list)
    assert len(payload["questions"]) == 2
    assert payload["questions"][0]["question"] == "Any genres to avoid?"
    assert payload["questions"][0]["multi_select"] is True
    assert payload["questions"][1]["multi_select"] is False
    assert payload["rationale"].startswith("Quick calibration")
    # Old single-question fields must NOT leak into the V2 payload.
    assert "question" not in payload
    assert "options" not in payload
    assert isinstance(body["elapsed_ms"], int)


def test_agent_crud_roundtrip(client: TestClient) -> None:
    # CREATE
    r = client.post("/agents", json=_agent_payload(name="route-test-agent-crud"))
    assert r.status_code == 201, r.text
    created = r.json()
    aid = created["id"]
    assert created["name"] == "route-test-agent-crud"
    assert created["version"] == 1

    try:
        # GET
        r = client.get(f"/agents/{aid}")
        assert r.status_code == 200
        assert r.json()["id"] == aid

        # PATCH bumps version
        r = client.patch(f"/agents/{aid}", json={"description": "edited"})
        assert r.status_code == 200
        assert r.json()["description"] == "edited"
        assert r.json()["version"] == 2

        # Sub-resource lists return 200 with empty arrays
        for sub in ("skills", "mcps", "tools"):
            r = client.get(f"/agents/{aid}/{sub}")
            assert r.status_code == 200, f"GET /agents/{{id}}/{sub}"
            assert r.json() == []
    finally:
        # DELETE — always run, even on assertion failure
        r = client.delete(f"/agents/{aid}")
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# /agents/{id}/sub-subagents — CRUD + version-bump invariant
# ---------------------------------------------------------------------------


def test_sub_subagent_crud_bumps_version(client: TestClient) -> None:
    """Mutations on /agents/{id}/sub-subagents must bump the parent's version.

    The lock-config-per-thread snapshot logic treats version bumps as the
    signal that an agent's behaviour changed — sub-sub-agents are part of
    that surface, so create/update/delete here must increment, matching the
    contract that skills/MCPs/tools mutations also bump version.
    """
    r = client.post("/agents", json=_agent_payload(name="route-test-sub-subagent"))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    assert r.json()["version"] == 1

    try:
        r = client.get(f"/agents/{aid}/sub-subagents")
        assert r.status_code == 200
        assert r.json() == []

        r = client.post(
            f"/agents/{aid}/sub-subagents",
            json={
                "name": "letterboxd-helper",
                "description": "Scrape Letterboxd.",
                "system_prompt": "You scrape Letterboxd pages.",
                "tools": ["web_search", "http_get"],
            },
        )
        assert r.status_code == 201, r.text
        assert r.json()["name"] == "letterboxd-helper"

        r = client.get(f"/agents/{aid}")
        assert r.json()["version"] == 2

        r = client.get(f"/agents/{aid}/sub-subagents")
        assert r.status_code == 200
        assert len(r.json()) == 1
        assert r.json()[0]["tools"] == ["web_search", "http_get"]

        r = client.patch(
            f"/agents/{aid}/sub-subagents/letterboxd-helper",
            json={"description": "Updated."},
        )
        assert r.status_code == 200
        r = client.get(f"/agents/{aid}")
        assert r.json()["version"] == 3

        r = client.delete(f"/agents/{aid}/sub-subagents/letterboxd-helper")
        assert r.status_code == 200
        r = client.get(f"/agents/{aid}")
        assert r.json()["version"] == 4
    finally:
        client.delete(f"/agents/{aid}")


# ---------------------------------------------------------------------------
# /skills — list + full CRUD round-trip
# ---------------------------------------------------------------------------


def _skill_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "route-test-skill",
        "description": "smoke skill",
        "version": "1.0.0",
        "body": "# Test skill\n\nThis is a smoke-test skill body.",
        "assets": {},
    }
    base.update(overrides)
    return base


def test_list_skills(client: TestClient) -> None:
    r = client.get("/skills")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_skill_crud_roundtrip(client: TestClient) -> None:
    r = client.post("/skills", json=_skill_payload(name="route-test-skill-crud"))
    assert r.status_code == 201, r.text
    created = r.json()
    sid = created["id"]
    assert created["name"] == "route-test-skill-crud"
    # Body lives in Postgres now (ADR-0010) — returned inline, no folder_path.
    assert "Test skill" in created["body"]

    try:
        r = client.get(f"/skills/{sid}")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == sid
        assert "Test skill" in body["body"]

        r = client.patch(
            f"/skills/{sid}",
            json=_skill_payload(name="route-test-skill-crud", description="edited"),
        )
        assert r.status_code == 200
        assert r.json()["description"] == "edited"
    finally:
        r = client.delete(f"/skills/{sid}")
        assert r.status_code == 200


def test_skill_update_bumps_attached_agent_version(client: TestClient) -> None:
    """PATCH /skills/{id} must bump version on every agent that attaches it.

    Skill body is baked into the deepagent system prompt at compile time, so
    a body edit changes agent behaviour. Without the bump, the subagent
    factory cache (keyed on agent_id + version) would serve a stale graph.
    """
    r = client.post("/agents", json=_agent_payload(name="route-skill-bump-agent"))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    assert r.json()["version"] == 1

    sid: str | None = None
    try:
        r = client.post("/skills", json=_skill_payload(name="route-skill-bump-skill"))
        assert r.status_code == 201, r.text
        sid = r.json()["id"]

        r = client.post(
            f"/agents/{aid}/skills",
            json={"agent_id": aid, "skill_id": sid, "load_mode": "always"},
        )
        assert r.status_code == 200, r.text

        baseline = client.get(f"/agents/{aid}").json()["version"]

        r = client.patch(
            f"/skills/{sid}",
            json=_skill_payload(
                name="route-skill-bump-skill",
                body="# Test skill\n\nEdited body — should bump attached agents.",
            ),
        )
        assert r.status_code == 200, r.text

        bumped = client.get(f"/agents/{aid}").json()["version"]
        assert bumped == baseline + 1, (
            f"agent version should bump after attached skill PATCH "
            f"(was {baseline}, got {bumped})"
        )
    finally:
        if sid is not None:
            client.delete(f"/skills/{sid}")
        client.delete(f"/agents/{aid}")


# ---------------------------------------------------------------------------
# /threads — list (forks/history/title need an actual graph run; out of scope
# for a route-shape smoke test).
# ---------------------------------------------------------------------------


def test_list_threads(client: TestClient) -> None:
    r = client.get("/harness/threads")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_delete_thread_invalid_id(client: TestClient) -> None:
    r = client.delete("/harness/threads/not-a-uuid")
    assert r.status_code == 400


def test_delete_thread_not_found(client: TestClient) -> None:
    r = client.delete("/harness/threads/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


def test_thread_siblings_invalid_id(client: TestClient) -> None:
    r = client.get("/harness/threads/not-a-uuid/siblings")
    assert r.status_code == 400


def test_thread_siblings_unknown(client: TestClient) -> None:
    # Unknown thread -> the runtime's own 404 propagates; either 404 or a
    # 200 with [] is acceptable depending on the runtime edition.
    r = client.get("/harness/threads/00000000-0000-0000-0000-000000000000/siblings")
    assert r.status_code in (200, 404)


# ---------------------------------------------------------------------------
# /settings — supervisor + providers + tools/builtin
# ---------------------------------------------------------------------------


def test_get_supervisor_settings(client: TestClient) -> None:
    r = client.get("/settings/supervisor")
    assert r.status_code == 200
    body = r.json()
    assert body["user_id"]
    assert body["supervisor_model"]
    assert body["routing_prompt"]


def test_list_providers(client: TestClient) -> None:
    r = client.get("/providers")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body, list)
    ids = {p["id"] for p in body}
    assert {"anthropic", "openai", "google", "ollama"}.issubset(ids)


def test_list_builtin_tools(client: TestClient) -> None:
    r = client.get("/tools/builtin")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


# ---------------------------------------------------------------------------
# /prompts — prompt registry CRUD (ADR-0009)
# ---------------------------------------------------------------------------


def test_list_prompts_includes_seeded_keys(client: TestClient) -> None:
    r = client.get("/prompts")
    assert r.status_code == 200
    by_key = {p["key"]: p for p in r.json()}
    # A representative key from each category should be seeded.
    for key in (
        "supervisor.router_base",
        "supervisor.chitchat",
        "thread.title",
        "tool.ask_user.instruction",
        "tool.web_search.description",
        "schema.plan.mode",
    ):
        assert key in by_key, f"missing seeded prompt {key}"
    assert by_key["supervisor.chitchat"]["is_override"] is False


def test_prompt_override_save_and_revert(client: TestClient) -> None:
    key = "supervisor.chitchat"
    custom = "You are a custom front for the team. Be terse."
    # Save an override.
    r = client.patch(f"/prompts/{key}", json={"body": custom})
    assert r.status_code == 200, r.text
    assert r.json()["is_override"] is True
    try:
        got = client.get(f"/prompts/{key}").json()
        assert got["body"] == custom
        assert got["is_override"] is True
        assert got["default_body"] != custom  # default still preserved
    finally:
        r = client.delete(f"/prompts/{key}")
        assert r.status_code == 200
        assert r.json()["is_override"] is False
    # After revert, the resolved body is the default again.
    assert client.get(f"/prompts/{key}").json()["is_override"] is False


def test_prompt_empty_body_rejected(client: TestClient) -> None:
    r = client.patch("/prompts/thread.title", json={"body": "   "})
    assert r.status_code == 400


def test_prompt_unknown_key_404(client: TestClient) -> None:
    assert client.get("/prompts/does.not.exist").status_code == 404
    assert client.patch("/prompts/does.not.exist", json={"body": "x"}).status_code == 404


# ---------------------------------------------------------------------------
# Build path — exercises subagent_factory._compile end to end (ADR-0009/0010).
# This is the one path CRUD/unit tests don't reach: get_prompt fan-out
# (ask_user instruction + description, default sub-sub-agent prompts), builtin
# descriptions, default_subagents factory arity, the skills JOIN, and the
# JSONB assets round-trip. Uses provider 'ollama' so construction +
# create_deep_agent stay offline (no API key needed; never invokes the model).
# ---------------------------------------------------------------------------


async def test_build_subagent_smoke(client: TestClient) -> None:
    from harness.db import get_engine
    from harness.subagent_factory import build_subagent, invalidate_subagent

    aid = client.post(
        "/agents",
        json=_agent_payload(name="build-smoke", provider="ollama", model="llama3.2"),
    ).json()["id"]
    sid = client.post(
        "/skills",
        json=_skill_payload(
            name="build-smoke-skill",
            assets={"refs/notes.md": "# Notes\n- remember this"},
        ),
    ).json()["id"]
    try:
        r = client.post(
            f"/agents/{aid}/skills",
            json={"agent_id": aid, "skill_id": sid, "load_mode": "always"},
        )
        assert r.status_code in (200, 201), r.text
        r = client.post(f"/agents/{aid}/tools", json={"tool_name": "web_search"})
        assert r.status_code in (200, 201), r.text

        invalidate_subagent(aid)
        # The sync TestClient bound the lru-cached async engine to its portal
        # loop; rebind it to THIS test's loop so build_subagent's reads run on
        # the same loop (otherwise: "Future attached to a different loop").
        get_engine.cache_clear()
        build = await build_subagent(aid)
        assert build.graph is not None
        assert build.name == "build-smoke"
    finally:
        invalidate_subagent(aid)
        get_engine.cache_clear()  # let the portal-loop client calls rebind
        client.delete(f"/agents/{aid}")
        client.delete(f"/skills/{sid}")
