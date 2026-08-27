"""OpenAI Responses-API transport + structured-output pinning.

Pure-function / payload-shape tests — no DB, no network. These pin the two
failure modes observed live against ``gpt-5.6-luna`` (changelog 2026-08-27):

1. Chat Completions rejects function tools on these models, so they must be
   routed to ``/v1/responses``.
2. On the Responses path, langchain-openai's *streaming* branch builds the
   strict JSON schema itself and omits ``additionalProperties: false`` on
   ``$defs`` entries — OpenAI 400s. Not streaming hands the Pydantic class to
   the SDK, whose conversion recurses correctly.
"""

from __future__ import annotations

from typing import Any

from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from harness.model_registry import _prefers_responses_api, structured_output


class _Inner(BaseModel):
    name: str
    # A defaulted field is the one strict mode must still mark required.
    tags: list[int] = Field(default_factory=list)


class _Outer(BaseModel):
    """Nested schema — the $defs entry is where the streaming branch breaks."""

    mode: str
    items: list[_Inner] = Field(default_factory=list)


def _model() -> ChatOpenAI:
    return ChatOpenAI(model="gpt-5.6-luna", api_key="sk-test", use_responses_api=True)


def test_dotted_gpt5_prefers_responses_api() -> None:
    assert _prefers_responses_api("gpt-5.6-luna")
    assert _prefers_responses_api("gpt-5.1")
    assert _prefers_responses_api("gpt-5-codex")


def test_plain_gpt5_and_o_series_stay_on_chat_completions() -> None:
    # These accept function tools on /v1/chat/completions; don't move them.
    assert not _prefers_responses_api("gpt-5")
    assert not _prefers_responses_api("gpt-5-mini")
    assert not _prefers_responses_api("gpt-5-nano")
    assert not _prefers_responses_api("o3-mini")


def test_streaming_responses_payload_is_the_schema_openai_rejects() -> None:
    """Characterizes the upstream bug this fix routes around.

    If a future langchain-openai fixes its streaming strict conversion, this
    test fails — at which point the pin below is merely redundant, not wrong.
    """
    payload: dict[str, Any] = _model()._get_request_payload(
        [{"role": "user", "content": "hi"}], stream=True, response_format=_Outer
    )
    schema = payload["text"]["format"]["schema"]
    inner = schema["$defs"]["_Inner"]
    assert inner.get("additionalProperties") is None
    assert "tags" not in inner["required"]


def test_structured_output_pins_streaming_off() -> None:
    model = _model()
    runnable = structured_output(model, _Outer)

    bound = runnable.first.bound  # type: ignore[attr-defined]
    assert bound._streaming_disabled() is True
    # The original stays streaming — the supervisor's chitchat path needs it.
    assert model._streaming_disabled() is False
    # And the copy shares the HTTP client rather than opening a second pool.
    assert bound.root_async_client is model.root_async_client


def test_non_streaming_payload_defers_strict_conversion_to_the_sdk() -> None:
    payload: dict[str, Any] = _model()._get_request_payload(
        [{"role": "user", "content": "hi"}], response_format=_Outer
    )
    # The class itself is passed through; the SDK builds a valid strict schema.
    assert payload["text_format"] is _Outer
    assert "text" not in payload

    from openai.lib._pydantic import to_strict_json_schema

    strict = to_strict_json_schema(_Outer)
    assert strict["additionalProperties"] is False
    inner = strict["$defs"]["_Inner"]
    assert inner["additionalProperties"] is False
    assert set(inner["required"]) == {"name", "tags"}


def test_structured_output_tolerates_a_model_without_model_copy() -> None:
    class _Structured:
        pass

    class _Double:
        def with_structured_output(self, _schema: Any) -> _Structured:
            return _Structured()

    assert isinstance(structured_output(_Double(), _Outer), _Structured)  # type: ignore[arg-type]
