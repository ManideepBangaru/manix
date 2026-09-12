"""The provider probe's base_url is an SSRF sink — these pin the guard.

``POST /providers/{p}/test`` and ``/available-models`` take a caller-supplied
``base_url`` and fetch it server-side, echoing back either the response body
(Ollama tag names) or the error string. The same route also accepts a plaintext
API key, so an attacker-chosen URL is handed a credential.

The guard is deliberately narrow: Ollama legitimately runs on localhost,
host.docker.internal, or a LAN box, so a private-range blocklist would break the
feature it protects. Link-local is what fronts cloud metadata, and that is what
is blocked.
"""

from __future__ import annotations

import pytest

from harness.provider_probe import UnsafeProbeURLError, assert_safe_probe_url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434",
        "http://127.0.0.1:11434",
        "http://host.docker.internal:11434",
        "https://ollama.com",
        "http://192.168.1.50:11434",  # LAN box — a legitimate Ollama host
    ],
)
async def test_allows_the_endpoints_ollama_actually_runs_on(url: str) -> None:
    await assert_safe_probe_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254",  # AWS / Azure / GCP instance metadata
        "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "http://[fe80::1]",  # IPv6 link-local
    ],
)
async def test_blocks_link_local_metadata_addresses(url: str) -> None:
    with pytest.raises(UnsafeProbeURLError, match="link-local"):
        await assert_safe_probe_url(url)


async def test_blocks_metadata_hostnames() -> None:
    """Blocked by name too: a name can resolve to link-local without appearing
    as a literal, and may not resolve at all from where the check runs."""
    with pytest.raises(UnsafeProbeURLError, match="metadata endpoint"):
        await assert_safe_probe_url("http://metadata.google.internal/computeMetadata/v1/")


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "gopher://evil/", "ftp://example.com", "//no-scheme"],
)
async def test_blocks_non_http_schemes(url: str) -> None:
    with pytest.raises(UnsafeProbeURLError, match="scheme"):
        await assert_safe_probe_url(url)


async def test_blocks_missing_host() -> None:
    with pytest.raises(UnsafeProbeURLError, match="missing host"):
        await assert_safe_probe_url("http://")


async def test_unresolvable_host_is_allowed_not_rejected() -> None:
    """Safety check, not a reachability check.

    ``host.docker.internal`` resolves only inside the container, so rejecting on
    DNS failure would break a working Ollama config for anyone running
    ``langgraph dev`` on the host. An unresolvable name has no link-local
    address to reach; httpx fails the connection a moment later with an honest
    error instead.
    """
    await assert_safe_probe_url("http://definitely-not-a-real-host.invalid:11434")


async def test_probe_reports_a_blocked_url_instead_of_raising() -> None:
    """The probe contract is "never raises" — a blocked URL is a clean verdict."""
    from harness.provider_probe import probe

    result = await probe("ollama", base_url="http://169.254.169.254", ollama_base_url="")

    assert result.ok is False
    assert result.status == "unreachable"
    assert result.detail is not None and "link-local" in result.detail


async def test_list_ollama_models_returns_empty_for_a_blocked_url() -> None:
    from harness.provider_probe import list_ollama_models

    assert await list_ollama_models(base_url="http://169.254.169.254") == []
