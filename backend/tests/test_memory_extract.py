"""harness.memory_extract — runs the extractor on the user's default model.

Pure unit tests: the default-model resolution + chat model are stubbed, so no
DB or network is touched.
"""

from __future__ import annotations

from typing import Any

from harness import memory_extract, model_registry
from harness.memory_extract import ExtractionOutput, NewFact


async def test_run_extraction_uses_default_model(monkeypatch) -> None:
    async def fake_default(owner: str) -> tuple[str, str]:
        assert owner == "me"
        return ("anthropic", "claude-x")

    class _Structured:
        async def ainvoke(self, messages: list[Any]) -> ExtractionOutput:
            joined = " ".join(getattr(m, "content", "") for m in messages)
            assert "durable" in joined  # system prompt present
            assert "I like strong coffee" in joined  # source text present
            return ExtractionOutput(
                new_facts=[NewFact(fact="The user likes strong coffee.", confidence=0.9)],
                supersedes=[],
            )

    class _Model:
        def with_structured_output(self, _schema: Any) -> _Structured:
            return _Structured()

    async def fake_build(owner: str, provider: str, model: str, params: Any = None) -> _Model:
        assert provider == "anthropic" and model == "claude-x"
        return _Model()

    monkeypatch.setattr(model_registry, "default_provider_and_model", fake_default)
    monkeypatch.setattr(model_registry, "build_chat_model", fake_build)

    out = await memory_extract.run_extraction(
        user_id="me",
        source_label="thread transcript slice",
        source_text="User: I like strong coffee",
        existing_facts=[],
    )
    assert out is not None
    assert out["new_facts"][0]["fact"] == "The user likes strong coffee."
    assert out["new_facts"][0]["scope"] == "global"
    assert out["supersedes"] == []


async def test_run_extraction_returns_none_without_default_model(monkeypatch) -> None:
    async def fake_default(owner: str) -> tuple[str, str]:
        raise model_registry.UnknownModelError("no models")

    monkeypatch.setattr(model_registry, "default_provider_and_model", fake_default)

    out = await memory_extract.run_extraction(
        user_id="me", source_label="x", source_text="y", existing_facts=[]
    )
    assert out is None


async def test_run_extraction_fails_soft_on_llm_error(monkeypatch) -> None:
    async def fake_default(owner: str) -> tuple[str, str]:
        return ("openai", "gpt-x")

    async def fake_build(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(model_registry, "default_provider_and_model", fake_default)
    monkeypatch.setattr(model_registry, "build_chat_model", fake_build)

    out = await memory_extract.run_extraction(
        user_id="me", source_label="x", source_text="y", existing_facts=[]
    )
    assert out is None  # never raises — a broken extractor can't break the turn
