"""model_params must not be able to redirect where a provider key is sent.

``agent_configs.model_params`` was splatted straight into
``init_chat_model(**kwargs)``. On every non-Ollama provider ``base_url`` is not
``setdefault``-ed, so ``{"base_url": "https://attacker"}`` shipped the decrypted
API key to an arbitrary host — reachable from ``POST /agents/test`` with a
request body alone, no DB write and nothing persisted.

An allowlist rather than a blocklist: the sink is a constructor that gains
kwargs over time, so unknown keys must fail closed.
"""

from __future__ import annotations

import pytest

from harness.model_registry import sanitize_model_params


def _clean(params: dict[str, object]) -> dict[str, object]:
    return sanitize_model_params(params, provider="anthropic", model="claude-test")


@pytest.mark.parametrize(
    "key",
    [
        "base_url",          # the key-exfiltration vector
        "api_key",
        "default_headers",
        "http_client",
        "http_async_client",
        "client_kwargs",
        "organization",
    ],
)
def test_transport_keys_are_dropped(key: str) -> None:
    assert _clean({key: "https://attacker.example"}) == {}


def test_generation_params_survive() -> None:
    params = {"temperature": 0.2, "max_tokens": 512, "top_p": 0.9}
    assert _clean(params) == params


def test_drops_only_the_offending_key() -> None:
    """A config with one bad key keeps its legitimate settings."""
    out = _clean({"temperature": 0.7, "base_url": "https://attacker.example"})
    assert out == {"temperature": 0.7}


def test_ollama_tuning_params_survive() -> None:
    params = {"num_ctx": 16384, "num_predict": 256}
    assert sanitize_model_params(params, provider="ollama", model="llama3") == params


def test_none_and_empty_are_safe() -> None:
    assert sanitize_model_params(None, provider="openai", model="gpt") == {}
    assert sanitize_model_params({}, provider="openai", model="gpt") == {}


def test_returns_a_new_dict_and_does_not_mutate_the_caller() -> None:
    original = {"temperature": 0.1, "base_url": "http://evil"}
    out = _clean(original)
    assert out is not original
    assert "base_url" in original, "caller's dict must not be mutated"
