"""provider_probe — status classification + Ollama tag parsing (pure, no network)."""

from __future__ import annotations

from harness import provider_probe
from harness.provider_probe import _classify, _tag_names, resolve_ollama_base


def test_classify_valid() -> None:
    r = _classify(200)
    assert r.ok is True and r.status == "valid"


def test_classify_rejected() -> None:
    assert _classify(401).status == "rejected"
    assert _classify(403).status == "rejected"


def test_classify_google_400_is_rejected() -> None:
    assert _classify(400, google=True).status == "rejected"
    # non-google 400 is treated as a transient/unexpected condition
    assert _classify(400).status == "unreachable"


def test_classify_unreachable() -> None:
    assert _classify(500).status == "unreachable"
    assert _classify(0).status == "unreachable"


def test_tag_names_parses_models() -> None:
    payload = {"models": [{"name": "llama3.2:latest"}, {"name": "qwen2.5"}, {"other": "x"}]}
    assert _tag_names(payload) == ["llama3.2:latest", "qwen2.5"]


def test_tag_names_handles_garbage() -> None:
    assert _tag_names(None) == []
    assert _tag_names({}) == []
    assert _tag_names({"models": "nope"}) == []


def test_resolve_ollama_base_resolution() -> None:
    # local → the app_settings url; cloud → base_url or the hosted default.
    assert resolve_ollama_base("local", None, "http://host.docker.internal:11434") == "http://host.docker.internal:11434"
    assert resolve_ollama_base("cloud", None, "http://x") == provider_probe.OLLAMA_CLOUD_DEFAULT_URL
    assert resolve_ollama_base("cloud", "https://my-ollama.example.com/", "http://x") == "https://my-ollama.example.com"
