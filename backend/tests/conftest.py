"""Pytest fixtures.

Shared DB helpers live in ``tests/dbutil.py`` (importable), fixtures here.

Tests that hit Postgres assume a local instance reachable via DATABASE_URL.
Start one with: ``docker compose up -d postgres``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

# ``langgraph_runtime`` is imported transitively by control-plane modules
# (e.g. ``threads.py``) and refuses to import without this env var set. In
# normal operation it is set by ``langgraph dev`` / ``langgraph build``;
# tests must set it before any harness import happens.
os.environ.setdefault("LANGGRAPH_RUNTIME_EDITION", "inmem")

# ``langgraph_runtime`` reads its DB config under the key ``DATABASE_URI``
# (not ``DATABASE_URL``) via Starlette's ``Config``. ``langgraph dev`` sets
# this; tests need it for routes that touch ``langgraph_runtime`` (threads).
os.environ.setdefault(
    "DATABASE_URI",
    os.environ.get("DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness"),
)
# Inmem edition doesn't connect to Redis but its config layer demands the
# env var be present. Dummy value is fine — never dialed.
os.environ.setdefault("REDIS_URI", "redis://localhost:6379")

# Secrets are encrypted at rest (ADR-0009). Tests need a valid Fernet key in
# the env before any harness import; there is no .env anymore. A fresh key per
# session is fine — the test DB is disposable.
if not os.environ.get("HARNESS_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["HARNESS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _reset_caches() -> Iterator[None]:
    """Bust in-process config/model caches so tests don't see stale rows."""
    from harness import model_registry
    from harness.app_config import invalidate_app_config

    model_registry.invalidate()
    invalidate_app_config()
    yield
    model_registry.invalidate()
    invalidate_app_config()


# ---------------------------------------------------------------------------
# Supervisor test harness
#
# Nothing imported ``build_supervisor`` before this fixture existed, so the
# graph's own wiring — the gather over agent builds, the router fallback, the
# dispatch error path — had no test coverage at all. This makes it reachable
# without a database or a provider key.
# ---------------------------------------------------------------------------


class FakeChatModel:
    """Stand-in for a chat model on the supervisor's router + chitchat paths.

    Deliberately **not** a pydantic model. ``model_registry.structured_output``
    looks for ``model_copy`` and degrades to a plain ``with_structured_output``
    bind when it is absent — the documented doubles branch. Giving this class a
    ``model_copy`` would route it into the ``disable_streaming`` path for no
    benefit and couple the fake to pydantic's surface.

    Implements only what the supervisor actually touches: ``with_structured_output``
    plus ``ainvoke`` for the router, and ``astream`` for chitchat. It has no
    ``tags`` and no ``bind_tools`` because the supervisor sets neither — that
    happens in ``subagent_factory._compile``, which this never reaches.
    """

    def __init__(self, plan: Any, reply: str = "hi there") -> None:
        self._plan = plan
        self._reply = reply

    def with_structured_output(self, _schema: Any, **_kw: Any) -> FakeChatModel:
        return self

    async def ainvoke(self, _messages: Any, _config: Any = None, **_kw: Any) -> Any:
        return self._plan

    async def astream(self, _messages: Any, _config: Any = None, **_kw: Any) -> Any:
        from langchain_core.messages import AIMessageChunk

        yield AIMessageChunk(id="fake-chitchat-1", content=self._reply)


@pytest.fixture
def supervisor_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Install fakes for every I/O boundary ``build_supervisor`` touches.

    Patch targets are not interchangeable. ``supervisor.py`` does
    ``from harness import model_registry`` and calls through the module, so
    ``build_model_for`` is patched at its home. Everything else is bound into
    the supervisor's namespace by ``from ... import``, so it must be patched as
    ``harness.supervisor.<name>`` — patching the defining module instead is a
    silent no-op that surfaces later as an unrelated-looking DB error.

    ``get_checkpointer`` is deliberately NOT stubbed: the compile path must stay
    honest about whether it needs Postgres.
    """
    from datetime import UTC, datetime

    from harness import model_registry, supervisor

    def _install(
        plan: Any,
        builds: list[Any] | None = None,
        reply: str = "hi there",
        model: Any | None = None,
    ) -> FakeChatModel:
        builds = builds or []
        supervisor.invalidate_supervisor()  # module-global cache, keyed per user
        fake = model if model is not None else FakeChatModel(plan, reply)
        by_id = {b.id: b for b in builds}

        async def _settings(_u: str) -> dict[str, Any]:
            # A real datetime: build_supervisor calls .isoformat() on it.
            return {
                "supervisor_model": "fake-model",
                "routing_prompt": "",
                "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
            }

        async def _agents(_u: str) -> list[str]:
            return [b.id for b in builds]

        async def _build(aid: Any) -> Any:
            return by_id[str(aid)]

        async def _model(_u: str, _m: str, _params: Any = None) -> Any:
            return fake

        async def _profile(_u: str) -> str:
            return ""

        async def _extract(**_kw: Any) -> dict[str, Any]:
            return {"skipped": True}

        monkeypatch.setattr(supervisor, "_load_supervisor_settings", _settings)
        monkeypatch.setattr(supervisor, "_list_visible_agents", _agents)
        monkeypatch.setattr(supervisor, "build_subagent", _build)
        monkeypatch.setattr(supervisor, "get_user_profile_block", _profile)
        monkeypatch.setattr(supervisor, "trigger_extract", _extract)
        monkeypatch.setattr(model_registry, "build_model_for", _model)
        return fake

    yield _install
    supervisor.invalidate_supervisor()
