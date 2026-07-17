"""Application config sourced from the ``app_settings`` table (ADR-0010).

Everything that used to be read from ``.env`` (owner id, ollama base url,
memory server url + bearer token, autoseed flags) now lives in Postgres. This
module loads those rows, decrypts the encrypted ones, and exposes them as a
typed :class:`AppConfig`.

Access patterns:
  - ``await load_app_config()`` — async, cached (60s TTL). Use from any async
    path. The lifespan primes it once at boot.
  - ``current_app_config()`` — sync accessor for hot paths that can't await
    (e.g. ``current_user_id``). Returns the last loaded config, or safe
    defaults if load hasn't run yet (solo mode → owner "me").
"""

from __future__ import annotations

import os
import time

from pydantic import BaseModel
from sqlalchemy import text

from harness.crypto import DecryptionError, decrypt
from harness.db import connection, transaction
from harness.logging_setup import get_logger

log = get_logger(__name__)

_TTL_SECONDS = 60.0

# Fallback values — mirror the seeds in migration 004 so a not-yet-loaded or
# empty table still yields a usable config in solo mode.
_DEFAULTS: dict[str, str] = {
    "owner_id": "me",
    "ollama_base_url": "http://host.docker.internal:11434",
    "memory_server_url": "http://memory-server:8765/mcp",
    "memory_server_bearer_token": "",
    "autoseed_agent": "true",
    "autoseed_skill": "true",
}


class AppConfig(BaseModel):
    owner_id: str
    ollama_base_url: str
    memory_server_url: str
    memory_server_bearer_token: str
    autoseed_agent: bool
    autoseed_skill: bool


_cached: AppConfig | None = None
_expires_at: float = 0.0


def _as_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _defaults_config() -> AppConfig:
    return AppConfig(
        owner_id=_DEFAULTS["owner_id"],
        ollama_base_url=_DEFAULTS["ollama_base_url"],
        memory_server_url=_DEFAULTS["memory_server_url"],
        memory_server_bearer_token=_DEFAULTS["memory_server_bearer_token"],
        autoseed_agent=_as_bool(_DEFAULTS["autoseed_agent"]),
        autoseed_skill=_as_bool(_DEFAULTS["autoseed_skill"]),
    )


async def load_app_config(*, force: bool = False) -> AppConfig:
    """Load (or return cached) app config from ``app_settings``.

    Decrypts encrypted values; on a decryption failure logs and falls back to
    the default for that key so a bad token never crashes boot.
    """
    global _cached, _expires_at
    now = time.time()
    if _cached is not None and not force and _expires_at > now:
        return _cached

    raw: dict[str, str] = {}
    async with connection() as conn:
        rows = (
            await conn.execute(
                text("SELECT key, value, is_encrypted FROM app_settings")
            )
        ).mappings().all()
    for r in rows:
        value = r["value"]
        if r["is_encrypted"] and value:
            try:
                value = decrypt(value)
            except DecryptionError:
                log.warning("app_config.decrypt_failed", key=r["key"])
                value = _DEFAULTS.get(r["key"], "")
        raw[r["key"]] = value

    # The memory-server URL + bearer token are boot-only infra shared with a
    # separate process (ADR-0010): the memory-server reads them from env, and
    # so must the backend, so the two agree. Prefer env over the DB copy (which
    # setup.sh no longer writes) so a single override value configures both.
    mem_url = (
        os.environ.get("MEMORY_SERVER_URL")
        or raw.get("memory_server_url")
        or _DEFAULTS["memory_server_url"]
    )
    mem_token = (
        os.environ.get("MEMORY_SERVER_BEARER_TOKEN")
        or raw.get("memory_server_bearer_token")
        or ""
    )

    cfg = AppConfig(
        owner_id=raw.get("owner_id", _DEFAULTS["owner_id"]),
        ollama_base_url=raw.get("ollama_base_url", _DEFAULTS["ollama_base_url"]),
        memory_server_url=mem_url,
        memory_server_bearer_token=mem_token,
        autoseed_agent=_as_bool(raw.get("autoseed_agent", _DEFAULTS["autoseed_agent"])),
        autoseed_skill=_as_bool(raw.get("autoseed_skill", _DEFAULTS["autoseed_skill"])),
    )
    _cached = cfg
    _expires_at = now + _TTL_SECONDS
    return cfg


def current_app_config() -> AppConfig:
    """Sync accessor. Returns the last-loaded config, or defaults if unloaded."""
    return _cached if _cached is not None else _defaults_config()


def invalidate_app_config() -> None:
    global _cached, _expires_at
    _cached = None
    _expires_at = 0.0


async def set_app_setting(key: str, value: str, *, encrypted: bool = False) -> None:
    """Upsert a single app_settings row (used by the setup CLI / control plane)."""
    from harness.crypto import encrypt

    stored = encrypt(value) if encrypted else value
    async with transaction() as conn:
        await conn.execute(
            text(
                "INSERT INTO app_settings (key, value, is_encrypted) "
                "VALUES (:k, :v, :e) "
                "ON CONFLICT (key) DO UPDATE SET value = :v, is_encrypted = :e"
            ),
            {"k": key, "v": stored, "e": encrypted},
        )
    invalidate_app_config()
