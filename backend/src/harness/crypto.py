"""Symmetric encryption for secrets stored in Postgres (ADR-0009).

API keys and MCP auth tokens are stored as Fernet tokens, never plaintext.
The key comes from the ``HARNESS_ENCRYPTION_KEY`` process env var, generated
once by ``scripts/setup.sh`` and injected via the gitignored
``docker-compose.override.yml``. The key can't itself come from the DB (it's
what decrypts the DB), so it stays env — see ADR-0010.

Fernet was chosen for being symmetric, authenticated (tamper-evident), and
dependency-light. Key rotation / envelope encryption is deferred (DEFERRED.md).
"""

from __future__ import annotations

import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

ENV_KEY = "HARNESS_ENCRYPTION_KEY"


class EncryptionKeyError(RuntimeError):
    """Raised when HARNESS_ENCRYPTION_KEY is absent or malformed."""


class DecryptionError(RuntimeError):
    """Raised when a stored token can't be decrypted (wrong key / tampered)."""


@lru_cache(maxsize=1)
def get_fernet() -> Fernet:
    """Return the process-wide Fernet built from ``HARNESS_ENCRYPTION_KEY``.

    Raises :class:`EncryptionKeyError` if the env var is absent or is not a
    valid urlsafe-base64 32-byte key. Cached — call ``get_fernet.cache_clear()``
    in tests after mutating the env var.
    """
    raw = os.environ.get(ENV_KEY, "").strip()
    if not raw:
        raise EncryptionKeyError(
            f"{ENV_KEY} is not set. Run scripts/setup.sh to provision it."
        )
    try:
        return Fernet(raw.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise EncryptionKeyError(
            f"{ENV_KEY} is not a valid Fernet key (urlsafe-base64, 32 bytes): {exc}"
        ) from exc


def encryption_configured() -> bool:
    """True when a usable encryption key is present (no exception on build)."""
    try:
        get_fernet()
        return True
    except EncryptionKeyError:
        return False


def encrypt(plaintext: str) -> str:
    """Encrypt a UTF-8 string, returning a Fernet token (str)."""
    return get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    """Decrypt a Fernet token back to its plaintext string.

    Raises :class:`DecryptionError` if the token was produced with a different
    key or has been tampered with.
    """
    try:
        return get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise DecryptionError(
            "stored secret could not be decrypted — wrong HARNESS_ENCRYPTION_KEY "
            "or the value was tampered with"
        ) from exc


def generate_key() -> str:
    """Generate a fresh urlsafe-base64 Fernet key (used by setup tooling/tests)."""
    return Fernet.generate_key().decode("ascii")
