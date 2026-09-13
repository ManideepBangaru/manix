"""Live provider validation + model listing for the Settings "Test" button.

Ports the bash validators from ``scripts/setup.sh`` (check_http_auth /
validate_*) to async Python. Used by the ``/providers/{provider}/test`` and
``/providers/{provider}/available-models`` routes so the user can verify a
model + key BEFORE it is saved into the ``models`` table (ADR-0009).

All functions fail soft — a network error is reported as ``unreachable``,
never raised — so the UI always gets a clean result.
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel

from harness.logging_setup import get_logger

log = get_logger(__name__)

# Blank-cloud default. The exact hosted Ollama endpoint can't be verified
# offline; users can always paste their own base_url, so this is a convenience.
OLLAMA_CLOUD_DEFAULT_URL = "https://ollama.com"

_TIMEOUT = 12.0

# Hostnames that front cloud instance-metadata services. Blocked by name as
# well as by address because a name can resolve to the link-local address
# without ever appearing as a literal in the URL.
_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
    }
)


class UnsafeProbeURLError(ValueError):
    """Raised when a caller-supplied base_url is not safe to fetch."""


async def assert_safe_probe_url(url: str) -> None:
    """Reject caller-supplied URLs that could reach instance metadata.

    ``base_url`` arrives from the Settings UI and is fetched server-side, so it
    is an SSRF sink: the response body (Ollama tag names) and the error string
    are both echoed back to the caller.

    Deliberately **not** a private-range blocklist. Ollama's whole point is that
    it runs on ``localhost``, ``host.docker.internal`` or a machine on the LAN,
    so blocking RFC1918 and loopback would break the feature it protects. What
    is blocked is the link-local range (``169.254.0.0/16``, ``fe80::/10``) that
    fronts every cloud metadata service, plus the well-known metadata
    hostnames, plus any non-HTTP scheme.

    Callers must also disable redirects — otherwise an allowed host can 302 to
    ``169.254.169.254`` after this check has passed.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeProbeURLError(f"unsupported scheme {parsed.scheme!r} (use http or https)")
    host = parsed.hostname
    if not host:
        raise UnsafeProbeURLError("missing host")
    if host.lower().rstrip(".") in _METADATA_HOSTS:
        raise UnsafeProbeURLError(f"host {host!r} is a metadata endpoint")

    # Resolve and check every address the name maps to, so a hostname pointing
    # at link-local is caught as well as a bare IP literal.
    #
    # Resolution failure is NOT a rejection. This is a safety check, not a
    # reachability check: `host.docker.internal` only resolves inside the
    # container, and a dev box running `langgraph dev` would otherwise have a
    # working Ollama config rejected outright. An unresolvable name has no
    # link-local address to reach, and httpx will fail the connection a moment
    # later with an honest error.
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80)
        )
    except OSError:
        return

    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:  # pragma: no cover - getaddrinfo returned a non-IP
            continue
        if ip.is_link_local:
            raise UnsafeProbeURLError(f"host {host!r} resolves to link-local {addr}")


class ProbeResult(BaseModel):
    ok: bool
    status: Literal["valid", "rejected", "unreachable"]
    detail: str | None = None


def _classify(code: int, *, google: bool = False) -> ProbeResult:
    """Map an HTTP status to a probe verdict.

    200 → valid; 401/403 (and 400 for Google, which returns it on a bad key)
    → rejected; anything else → unreachable (network/quota/server issue).
    """
    if code == 200:
        return ProbeResult(ok=True, status="valid")
    rejected = {401, 403} | ({400} if google else set())
    if code in rejected:
        return ProbeResult(ok=False, status="rejected", detail=f"HTTP {code}")
    return ProbeResult(ok=False, status="unreachable", detail=f"HTTP {code}")


def resolve_ollama_base(deployment: str | None, base_url: str | None, ollama_base_url: str) -> str:
    if deployment == "cloud":
        return (base_url or OLLAMA_CLOUD_DEFAULT_URL).rstrip("/")
    return (base_url or ollama_base_url).rstrip("/")


async def probe(
    provider: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    deployment: str | None = None,
    base_url: str | None = None,
    ollama_base_url: str = "",
) -> ProbeResult:
    """Live-ping a provider with the supplied credentials. Never raises."""
    try:
        # follow_redirects=False: an allowed host must not be able to 302 us
        # onto a metadata endpoint after assert_safe_probe_url has passed.
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
            if provider == "anthropic":
                r = await client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={"x-api-key": api_key or "", "anthropic-version": "2023-06-01"},
                )
                return _classify(r.status_code)

            if provider == "openai":
                r = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {api_key or ''}"},
                )
                return _classify(r.status_code)

            if provider == "google":
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": api_key or ""},
                )
                return _classify(r.status_code, google=True)

            if provider == "ollama":
                base = resolve_ollama_base(deployment, base_url, ollama_base_url)
                await assert_safe_probe_url(base)
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                r = await client.get(f"{base}/api/tags", headers=headers)
                if r.status_code != 200:
                    return _classify(r.status_code)
                if model:
                    names = _tag_names(r.json())
                    # Ollama tags carry a ":latest" suffix; match loosely.
                    if not any(n == model or n.split(":")[0] == model.split(":")[0] for n in names):
                        return ProbeResult(
                            ok=False,
                            status="rejected",
                            detail=f"model '{model}' not found at {base}",
                        )
                return ProbeResult(ok=True, status="valid")

            return ProbeResult(ok=False, status="unreachable", detail=f"unknown provider {provider!r}")
    except Exception as exc:  # noqa: BLE001 — probe must never raise
        log.info("provider_probe.error", provider=provider, error=str(exc))
        return ProbeResult(ok=False, status="unreachable", detail=str(exc))


def _tag_names(payload: Any) -> list[str]:
    """Extract model names from an Ollama /api/tags response."""
    if not isinstance(payload, dict):
        return []
    models = payload.get("models")
    if not isinstance(models, list):
        return []
    names: list[str] = []
    for m in models:
        if isinstance(m, dict) and isinstance(m.get("name"), str):
            names.append(m["name"])
    return names


async def list_ollama_models(*, base_url: str, api_key: str | None = None) -> list[str]:
    """Return the model names an Ollama endpoint reports. Empty list on failure."""
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        await assert_safe_probe_url(base)
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
            r = await client.get(f"{base}/api/tags", headers=headers)
            if r.status_code != 200:
                return []
            return _tag_names(r.json())
    except Exception as exc:  # noqa: BLE001 — fail soft
        log.info("provider_probe.list_error", base=base, error=str(exc))
        return []
