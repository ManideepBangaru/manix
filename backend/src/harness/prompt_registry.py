"""Prompt registry — single source of truth for all agent-shaping text.

Every prompt that used to be a Python constant now lives in the ``prompts``
table (seeded by ``migrations/004_prompt_registry.sql``). Running code reads
prompts ONLY through :func:`get_prompt`; no prompt text is hardcoded in ``.py``.

Resolution: a per-owner row (``owner_id = '<user>'``) overrides the global
default (``owner_id IS NULL``) of the same ``key``.

Caching: an in-process cache mirrors ``subagent_factory._cache`` — a short TTL
plus explicit :func:`invalidate_prompt` on write. The TTL is the multi-replica
safety net; instant propagation on the writing process comes from the
invalidation hook the ``/prompts`` PATCH handler calls. Cross-process instant
invalidation (LISTEN/NOTIFY) is deferred — see ``DEFERRED.md``.

See ``docs/adr/0009-prompt-registry-in-postgres.md``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from sqlalchemy import text

from harness.db import connection
from harness.logging_setup import get_logger

log = get_logger(__name__)

_TTL_SECONDS = 60

# Reserved owner sentinel for the global default in the cache key (the DB uses
# a real NULL; '' keeps the in-memory dict key hashable + distinct from a user).
_GLOBAL = ""


@dataclass
class _CacheEntry:
    body: str
    expires_at: float


_cache: dict[tuple[str, str], _CacheEntry] = {}


async def get_prompt(key: str, owner_id: str | None = None) -> str:
    """Resolve a prompt body: per-owner override if present, else global default.

    Raises ``LookupError`` if neither an owner override nor a global default
    exists for ``key`` — a missing seed is a bug, not a soft-fallback case.
    """
    cache_key = (key, owner_id or _GLOBAL)
    now = time.time()
    cached = _cache.get(cache_key)
    if cached is not None and cached.expires_at > now:
        return cached.body

    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    # Owner row (if any) sorts first; the global (NULL owner)
                    # is the fallback. LIMIT 1 picks the winner.
                    "SELECT body FROM prompts "
                    "WHERE key = :k AND (owner_id = :o OR owner_id IS NULL) "
                    "ORDER BY (owner_id IS NULL) ASC "
                    "LIMIT 1"
                ),
                {"k": key, "o": owner_id},
            )
        ).first()
    if row is None:
        raise LookupError(f"no prompt seeded for key={key!r} (owner={owner_id!r})")
    body = row[0]
    _cache[cache_key] = _CacheEntry(body=body, expires_at=now + _TTL_SECONDS)
    return body


def format_prompt(body: str, **kwargs: object) -> str:
    """``str.format`` a prompt body, used for templated prompts (e.g. ``{registry}``).

    Templated prompts escape literal braces as ``{{``/``}}`` in their seed; only
    the declared placeholders are substituted.
    """
    return body.format(**kwargs)


def invalidate_prompt(key: str, owner_id: str | None = None) -> None:
    """Drop the cached body for ``(key, owner)`` so the next read hits the DB.

    Called by the ``/prompts`` write handlers. Pass ``owner_id=None`` to drop
    the global slot. A per-owner edit also drops the owner slot here; the
    global slot is independent.
    """
    _cache.pop((key, owner_id or _GLOBAL), None)


def invalidate_all_prompts() -> None:
    """Clear the entire prompt cache (used in tests + bulk reseeds)."""
    _cache.clear()
