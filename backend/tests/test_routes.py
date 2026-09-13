"""Happy-path smoke tests for every control-plane route.

CLAUDE.md mandates "at least one happy-path test per ... route". These run
against a real Postgres because the routes are SQL-shaped — mocking the DB
would test nothing useful. The whole module skips gracefully when Postgres
is unreachable so contributors without ``docker compose up -d postgres``
running can still ``uv run pytest`` and get green.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from tests.dbutil import requires_db

pytestmark = requires_db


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


_CATALOG_PROVIDER = "anthropic"
_CATALOG_MODEL = "claude-haiku-4-5-20251001"


@pytest.fixture(scope="module", autouse=True)
def _seed_catalog(client: TestClient) -> Iterator[None]:
    """Agent creation is hard-enforced against the models catalog (ADR-0009),
    so the model used by _agent_payload must exist + be enabled first."""
    r = client.post(
        "/models",
        json={"provider": _CATALOG_PROVIDER, "model": _CATALOG_MODEL, "api_key": "sk-test"},
    )
    mid = r.json().get("id") if r.status_code in (200, 201) else None
    yield
    if mid:
        client.delete(f"/models/{mid}")


def _agent_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "test-agent",
        "description": "smoke",
        "provider": _CATALOG_PROVIDER,
        "model": _CATALOG_MODEL,
        "system_prompt": "You are a smoke test.",
        "visibility": "private",
        "require_tool_approval": False,
        "subagent_enabled": True,
    }
    base.update(overrides)
    return base


def test_agent_create_rejects_offcatalog_model(client: TestClient) -> None:
    r = client.post(
        "/agents",
        json=_agent_payload(name="offcatalog", model="totally-not-in-catalog"),
    )
    assert r.status_code == 400
    assert "catalog" in r.json().get("error", "").lower()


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
    r = client.post(
        "/skills",
        json=_skill_payload(
            name="route-test-skill-crud",
            assets={"references/a.md": "alpha"},
        ),
    )
    assert r.status_code == 201, r.text
    created = r.json()
    sid = created["id"]
    assert created["name"] == "route-test-skill-crud"
    assert "folder_path" not in created  # storage is DB-only now (ADR-0011)
    assert created["assets"] == {"references/a.md": "alpha"}

    try:
        r = client.get(f"/skills/{sid}")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == sid
        assert "Test skill" in body["body"]
        assert body["assets"] == {"references/a.md": "alpha"}

        # PATCH without `assets` leaves existing assets untouched (wipe-guard).
        r = client.patch(
            f"/skills/{sid}",
            json={
                "name": "route-test-skill-crud",
                "description": "edited",
                "version": "1.0.0",
                "body": "# Test skill\n\nedited body",
            },
        )
        assert r.status_code == 200
        assert r.json()["description"] == "edited"
        after = client.get(f"/skills/{sid}").json()
        assert after["assets"] == {"references/a.md": "alpha"}, "body-only PATCH must keep assets"

        # PATCH with assets replaces them wholesale.
        r = client.patch(
            f"/skills/{sid}",
            json={
                "name": "route-test-skill-crud",
                "description": "edited",
                "version": "1.0.0",
                "body": "# Test skill\n\nedited body",
                "assets": {"references/b.md": "beta"},
            },
        )
        assert r.status_code == 200
        after = client.get(f"/skills/{sid}").json()
        assert after["assets"] == {"references/b.md": "beta"}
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


def test_sub_resource_attach_detach_bumps_version(client: TestClient) -> None:
    """Attaching/detaching a skill, MCP server, or builtin tool must bump version.

    These six routes change what the agent *is* — its instructions, its tool
    surface — exactly as much as a PATCH does. ``agent_configs.version`` is the
    signal ``subagent_dispatch._ensure_version_snapshot`` snapshots per thread
    and ``thread_agent_versions`` compares against to raise the config-drift
    banner. They previously dropped the subagent cache (so a running thread
    silently picked the change up on its next dispatch) without bumping the
    version, so no drift was ever reported.
    """
    r = client.post("/agents", json=_agent_payload(name="route-subresource-bump"))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]

    sid: str | None = None
    try:
        r = client.post("/skills", json=_skill_payload(name="route-subresource-skill"))
        assert r.status_code == 201, r.text
        sid = r.json()["id"]

        def version() -> int:
            return int(client.get(f"/agents/{aid}").json()["version"])

        # ---- skills ----
        before = version()
        r = client.post(
            f"/agents/{aid}/skills",
            json={"agent_id": aid, "skill_id": sid, "load_mode": "always"},
        )
        assert r.status_code == 200, r.text
        assert version() == before + 1, "attach_skill must bump version"

        before = version()
        r = client.delete(f"/agents/{aid}/skills/{sid}")
        assert r.status_code == 200, r.text
        assert version() == before + 1, "detach_skill must bump version"

        # ---- MCP servers ----
        before = version()
        r = client.post(
            f"/agents/{aid}/mcps",
            json={"name": "probe-mcp", "url": "http://example.invalid/mcp"},
        )
        assert r.status_code == 201, r.text
        mcp_id = r.json()["id"]
        assert version() == before + 1, "add_agent_mcp must bump version"

        before = version()
        r = client.delete(f"/agents/{aid}/mcps/{mcp_id}")
        assert r.status_code == 200, r.text
        assert version() == before + 1, "remove_agent_mcp must bump version"

        # ---- builtin tools ----
        before = version()
        r = client.post(
            f"/agents/{aid}/tools", json={"tool_name": "web_search", "config": {}}
        )
        assert r.status_code == 200, r.text
        assert version() == before + 1, "attach_tool must bump version"

        before = version()
        r = client.delete(f"/agents/{aid}/tools/web_search")
        assert r.status_code == 200, r.text
        assert version() == before + 1, "detach_tool must bump version"
    finally:
        if sid is not None:
            client.delete(f"/skills/{sid}")
        client.delete(f"/agents/{aid}")


# ---------------------------------------------------------------------------
# /generate — AI-assisted authoring (default model patched; no LLM key needed)
# ---------------------------------------------------------------------------


def _patch_generate_model(
    monkeypatch: pytest.MonkeyPatch, result: Any
) -> None:
    """Point the default-model resolution at a fake chat that returns `result`."""

    class _Structured:
        async def ainvoke(self, _messages: Any) -> Any:
            return result

    class _Chat:
        def with_structured_output(self, _schema: Any) -> Any:
            return _Structured()

    async def _fake_default(_uid: str) -> tuple[str, str]:
        return ("anthropic", "claude-x")

    async def _fake_build(*_a: Any, **_k: Any) -> Any:
        return _Chat()

    monkeypatch.setattr("harness.model_registry.default_provider_and_model", _fake_default)
    monkeypatch.setattr("harness.model_registry.build_chat_model", _fake_build)


def test_generate_agent_prompt_happy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.control_plane.generate import _AgentPromptDraft

    _patch_generate_model(
        monkeypatch,
        _AgentPromptDraft(
            description="Handles movie recommendations.",
            system_prompt="You are a movie expert.",
        ),
    )
    r = client.post(
        "/generate/agent-prompt",
        json={"name": "movie", "description": "recommends films based on taste"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["description"] == "Handles movie recommendations."
    assert body["system_prompt"] == "You are a movie expert."


def test_generate_skill_happy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.control_plane.generate import _SkillDraft

    _patch_generate_model(
        monkeypatch,
        _SkillDraft(
            name="movie-recommender",
            description="Use when the user wants film suggestions.",
            body="# Movie recommender\n\nSteps...",
        ),
    )
    r = client.post("/generate/skill", json={"description": "recommend movies"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "movie-recommender"
    assert "Movie recommender" in body["body"]


def test_generate_validates_empty_description(client: TestClient) -> None:
    # Missing field -> 422 from parse_body; blank string -> 422 from the guard.
    assert client.post("/generate/agent-prompt", json={}).status_code == 422
    r = client.post("/generate/skill", json={"description": "   "})
    assert r.status_code == 422


def test_generate_no_default_model_is_clear_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty catalog -> UnknownModelError -> a 400 the frontend can show."""
    from harness.model_registry import UnknownModelError

    async def _no_default(_uid: str) -> tuple[str, str]:
        raise UnknownModelError("no models configured")

    monkeypatch.setattr("harness.model_registry.default_provider_and_model", _no_default)
    r = client.post("/generate/agent-prompt", json={"description": "do a thing"})
    assert r.status_code == 400
    assert "default model" in r.json().get("error", "").lower()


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


def test_list_providers_derived_from_models(client: TestClient) -> None:
    """The provider catalog is built from the models table (ADR-0009)."""
    r = client.post(
        "/models",
        json={"provider": "anthropic", "model": "claude-test-x", "api_key": "sk-x"},
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    try:
        r = client.get("/providers")
        assert r.status_code == 200
        catalog = r.json()
        anthropic = next((p for p in catalog if p["id"] == "anthropic"), None)
        assert anthropic is not None
        assert anthropic["configured"] is True  # has a key row
        assert "claude-test-x" in anthropic["models"]
    finally:
        client.delete(f"/models/{mid}")


def test_providers_report_reasoning_capability(client: TestClient) -> None:
    """The agent form gates its "Show reasoning" toggle on this flag.

    It must not drift from the mapping `_apply_reasoning` actually implements,
    or the form offers a switch the dispatch silently ignores — which is worse
    than not offering it, because the UI then claims a capability the run does
    not have (ADR-0015).
    """
    from harness.subagent_factory import REASONING_PROVIDERS

    r = client.post(
        "/models",
        json={"provider": "anthropic", "model": "claude-test-reasoning", "api_key": "sk-x"},
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    try:
        catalog = client.get("/providers").json()
        assert catalog, "expected at least the provider we just added"
        for entry in catalog:
            assert entry["supports_reasoning"] == (entry["id"] in REASONING_PROVIDERS), entry["id"]
    finally:
        client.delete(f"/models/{mid}")


def test_agent_reasoning_fields_round_trip(client: TestClient) -> None:
    """Off by default, settable, and readable back."""
    r = client.post(
        "/models",
        json={"provider": "anthropic", "model": "claude-test-rt", "api_key": "sk-x"},
    )
    mid = r.json()["id"]
    aid = None
    try:
        r = client.post(
            "/agents",
            json={
                "name": "reasoner",
                "provider": "anthropic",
                "model": "claude-test-rt",
            },
        )
        assert r.status_code == 201, r.text
        created = r.json()
        aid = created["id"]
        assert created["reasoning_enabled"] is False
        assert created["reasoning_budget"] is None

        r = client.patch(
            f"/agents/{aid}",
            json={"reasoning_enabled": True, "reasoning_budget": 2048},
        )
        assert r.status_code == 200, r.text
        assert r.json()["reasoning_enabled"] is True
        assert r.json()["reasoning_budget"] == 2048

        # Below Anthropic's floor — rejected by the schema, not at dispatch.
        r = client.patch(f"/agents/{aid}", json={"reasoning_budget": 16})
        assert r.status_code == 422, r.text
    finally:
        if aid:
            client.delete(f"/agents/{aid}")
        client.delete(f"/models/{mid}")


def test_list_builtin_tools(client: TestClient) -> None:
    r = client.get("/tools/builtin")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


# ---------------------------------------------------------------------------
# /models — CRUD + the key is never returned
# ---------------------------------------------------------------------------


def test_model_crud_key_never_returned(client: TestClient) -> None:
    r = client.post(
        "/models",
        json={"provider": "openai", "model": "gpt-test-y", "api_key": "sk-secret-123"},
    )
    assert r.status_code == 201, r.text
    created = r.json()
    mid = created["id"]
    try:
        assert created["has_key"] is True
        assert "api_key" not in created
        assert "api_key_encrypted" not in created
        assert "sk-secret-123" not in r.text

        # list never leaks the key either
        r = client.get("/models")
        assert r.status_code == 200
        assert "sk-secret-123" not in r.text
        row = next(m for m in r.json() if m["id"] == mid)
        assert row["has_key"] is True

        # toggling + default flag
        r = client.patch(f"/models/{mid}", json={"is_default": True})
        assert r.status_code == 200
        assert r.json()["is_default"] is True

        r = client.patch(f"/models/{mid}", json={"enabled": False})
        assert r.status_code == 200
        assert r.json()["enabled"] is False
    finally:
        r = client.delete(f"/models/{mid}")
        assert r.status_code == 200


def test_provider_key_fanout(client: TestClient) -> None:
    ids = []
    for model in ("g-test-1", "g-test-2"):
        r = client.post("/models", json={"provider": "google", "model": model})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    try:
        r = client.put("/providers/google/key", json={"api_key": "goog-key-abc"})
        assert r.status_code == 200
        assert r.json()["updated"] == 2
        assert "goog-key-abc" not in r.text
        rows = {m["id"]: m for m in client.get("/models").json()}
        assert all(rows[i]["has_key"] for i in ids)
    finally:
        for i in ids:
            client.delete(f"/models/{i}")


def test_supervisor_model_must_be_in_catalog(client: TestClient) -> None:
    r = client.patch(
        "/settings/supervisor",
        json={"supervisor_model": "definitely-not-a-real-model"},
    )
    assert r.status_code == 400


def test_model_create_carries_ollama_deployment(client: TestClient) -> None:
    r = client.post(
        "/models",
        json={
            "provider": "ollama",
            "model": "llama3.2",
            "deployment": "cloud",
            "base_url": "https://my-ollama.example.com",
        },
    )
    assert r.status_code == 201, r.text
    created = r.json()
    mid = created["id"]
    try:
        assert created["deployment"] == "cloud"
        assert created["base_url"] == "https://my-ollama.example.com"
        row = next(m for m in client.get("/models").json() if m["id"] == mid)
        assert row["deployment"] == "cloud"
    finally:
        client.delete(f"/models/{mid}")


def test_provider_test_route(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """POST /providers/{p}/test returns a ProbeResult; key never echoed back."""
    from harness import provider_probe
    from harness.provider_probe import ProbeResult

    async def _fake_probe(provider: str, **kwargs: Any) -> ProbeResult:
        assert kwargs.get("api_key") == "sk-secret-probe"
        return ProbeResult(ok=True, status="valid")

    monkeypatch.setattr(provider_probe, "probe", _fake_probe)
    r = client.post(
        "/providers/anthropic/test",
        json={"api_key": "sk-secret-probe", "model": "claude-x"},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "status": "valid", "detail": None}
    assert "sk-secret-probe" not in r.text
