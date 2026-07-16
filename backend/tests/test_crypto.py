"""Fernet encryption helpers (ADR-0009)."""

from __future__ import annotations

import pytest

from harness import crypto


def test_roundtrip() -> None:
    token = crypto.encrypt("sk-super-secret")
    assert token != "sk-super-secret"
    assert crypto.decrypt(token) == "sk-super-secret"


def test_missing_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(crypto.ENV_KEY, raising=False)
    crypto.get_fernet.cache_clear()
    try:
        assert crypto.encryption_configured() is False
        with pytest.raises(crypto.EncryptionKeyError):
            crypto.encrypt("x")
    finally:
        crypto.get_fernet.cache_clear()


def test_malformed_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(crypto.ENV_KEY, "not-a-valid-fernet-key")
    crypto.get_fernet.cache_clear()
    try:
        with pytest.raises(crypto.EncryptionKeyError):
            crypto.get_fernet()
    finally:
        crypto.get_fernet.cache_clear()


def test_tampered_token_raises() -> None:
    token = crypto.encrypt("hello")
    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(tampered)


def test_generate_key_is_usable(monkeypatch: pytest.MonkeyPatch) -> None:
    key = crypto.generate_key()
    monkeypatch.setenv(crypto.ENV_KEY, key)
    crypto.get_fernet.cache_clear()
    try:
        assert crypto.decrypt(crypto.encrypt("v")) == "v"
    finally:
        crypto.get_fernet.cache_clear()
