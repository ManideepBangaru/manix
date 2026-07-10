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
        "routing_profile": {
            "use_when": "Use for smoke-test requests.",
            "avoid_when": "Avoid unrelated work.",
            "examples": ["run a smoke test"],
        },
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


def test_test_agent_surfaces_batched_ask_user_interrupt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /agents/test catches GraphInterrupt and returns the batched
    ask_user payload (ADR-0008) so the Test panel can preview the card.

    Patches ``build_transient`` with a graph whose invocation raises a real
    ``GraphInterrupt`` carrying the V2 (questions[]) payload shape.
    """
    from langgraph.errors import GraphInterrupt
    from langgraph.types import Interrupt

    ask_payload: dict[str, Any] = {
        "type": "ask_user",
        "request_id": "abc123",
        "agent": "test-run",
        "agent_id": "test",
        "questions": [
            {
                "question": "Any genres you avoid?",
                "options": [
                    {"id": "horror", "label": "Horror", "value": "Horror"},
                    {"id": "musical", "label": "Musicals", "value": "Musicals"},
                ],
                "allow_other": True,
                "multi_select": True,
            },
            {
                "question": "Stretch tolerance tonight?",
                "options": [
                    {"id": "safe", "label": "Play it safe", "value": "Safe"},
                    {"id": "wild", "label": "Push me out", "value": "Wild"},
                ],
                "allow_other": False,
                "multi_select": False,
            },
        ],
        "rationale": "Quick calibration before I recommend.",
    }

    class _InterruptingGraph:
        async def ainvoke(
            self, _state: dict[str, Any], config: Any | None = None, **_kw: Any
        ) -> dict[str, Any]:
            raise GraphInterrupt((Interrupt(value=ask_payload),))

    async def _fake_build(_cfg: dict[str, Any]) -> Any:
        return _InterruptingGraph()

    monkeypatch.setattr("harness.control_plane.agents.build_transient", _fake_build)

    r = client.post(
        "/agents/test",
        json={
            "provider": "anthropic",
            "model": "claude-haiku-4-5-20251001",
            "system_prompt": "You are a smoke test.",
            "message": "recommend me something",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "ask_user"
    assert body["payload"]["type"] == "ask_user"
    assert [q["question"] for q in body["payload"]["questions"]] == [
        "Any genres you avoid?",
        "Stretch tolerance tonight?",
    ]
    assert isinstance(body["elapsed_ms"], int)


def test_agent_crud_roundtrip(client: TestClient) -> None:
    # CREATE
    r = client.post("/agents", json=_agent_payload(name="route-test-agent-crud"))
    assert r.status_code == 201, r.text
    created = r.json()
    aid = created["id"]
    assert created["name"] == "route-test-agent-crud"
    assert created["version"] == 1
    assert created["publication_state"] == "draft"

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
        assert r.json()["publication_state"] == "draft"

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


def test_agent_publish_requires_routing_profile(client: TestClient) -> None:
    r = client.post(
        "/agents",
        json=_agent_payload(
            name="route-test-publish-validation",
            routing_profile={"use_when": "", "avoid_when": ""},
        ),
    )
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    try:
        r = client.post(f"/agents/{aid}/publish")
        assert r.status_code == 422
        assert "routing_profile.use_when is required" in r.json()["details"]
    finally:
        client.delete(f"/agents/{aid}")


def test_agent_publish_and_unpublish(client: TestClient) -> None:
    r = client.post("/agents", json=_agent_payload(name="route-test-publish"))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    try:
        r = client.post(f"/agents/{aid}/publish")
        assert r.status_code == 200, r.text
        assert r.json()["publication_state"] == "published"
        assert r.json()["published_version"] == r.json()["version"]

        r = client.post(f"/agents/{aid}/unpublish")
        assert r.status_code == 200, r.text
        assert r.json()["publication_state"] == "draft"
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
    assert created["folder_path"]  # populated after second UPDATE inside create_skill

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
