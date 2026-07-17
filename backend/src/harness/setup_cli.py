"""One-off setup CLI — writes install config into Postgres (ADR-0010).

Run inside the backend container by ``scripts/setup.sh`` after migrations:

    python -m harness.setup_cli status              # JSON of what's configured
    echo '<json>' | python -m harness.setup_cli apply

``apply`` reads its payload as JSON on **stdin** (never argv/env) so API keys
never land in ``docker inspect`` or a process list. All writes are idempotent
upserts, so re-running setup.sh never duplicates rows. Encryption happens here
(Python), keyed by ``HARNESS_ENCRYPTION_KEY``.
"""

from __future__ import annotations

import asyncio
import json
import sys

from pydantic import BaseModel, Field
from sqlalchemy import text

from harness.crypto import encrypt
from harness.db import transaction
from harness.logging_setup import configure_logging, get_logger

log = get_logger(__name__)

# Fallback routing prompt, used only when creating a supervisor-settings row
# for a non-default owner (the 'me' row is seeded by migration 001 with the
# full prompt, which ON CONFLICT preserves).
_FALLBACK_ROUTING_PROMPT = (
    "You are the routing supervisor for a personal agent harness. Delegate the "
    "user's request to the most appropriate transfer_to_<name> subagent tool(s) "
    "and relay their output verbatim. If no subagent fits, say so."
)


class ModelSpec(BaseModel):
    provider: str
    model: str
    enabled: bool = True


class SetupPayload(BaseModel):
    owner_id: str = "me"
    api_keys: dict[str, str] = Field(default_factory=dict)  # provider -> plaintext key
    models: list[ModelSpec] = Field(default_factory=list)
    supervisor_model: str
    ollama_base_url: str | None = None
    memory_server_url: str | None = None
    memory_bearer_token: str | None = None
    autoseed_agent: bool | None = None
    autoseed_skill: bool | None = None


def _supervisor_provider(payload: SetupPayload) -> str | None:
    for m in payload.models:
        if m.model == payload.supervisor_model:
            return m.provider
    return None


async def apply(payload: SetupPayload) -> None:
    owner = payload.owner_id
    async with transaction() as conn:
        # 1. Owner + supervisor settings rows exist.
        await conn.execute(
            text("INSERT INTO users (id) VALUES (:o) ON CONFLICT (id) DO NOTHING"),
            {"o": owner},
        )
        await conn.execute(
            text(
                "INSERT INTO user_supervisor_settings (user_id, supervisor_model, routing_prompt) "
                "VALUES (:o, :sm, :rp) "
                "ON CONFLICT (user_id) DO UPDATE SET supervisor_model = EXCLUDED.supervisor_model"
            ),
            {"o": owner, "sm": payload.supervisor_model, "rp": _FALLBACK_ROUTING_PROMPT},
        )

        # 2. Models catalog (encrypt each provider's key).
        for spec in payload.models:
            plaintext = payload.api_keys.get(spec.provider)
            enc = encrypt(plaintext) if plaintext else None
            await conn.execute(
                text(
                    "INSERT INTO models (owner_id, provider, model, api_key_encrypted, enabled) "
                    "VALUES (:o, :p, :m, :k, :e) "
                    "ON CONFLICT (owner_id, provider, model) DO UPDATE SET "
                    "  api_key_encrypted = COALESCE(EXCLUDED.api_key_encrypted, models.api_key_encrypted), "
                    "  enabled = EXCLUDED.enabled, updated_at = NOW()"
                ),
                {"o": owner, "p": spec.provider, "m": spec.model, "k": enc, "e": spec.enabled},
            )

        # 3. Mark the supervisor model's row as the install default.
        sp = _supervisor_provider(payload)
        if sp is not None:
            await conn.execute(
                text("UPDATE models SET is_default = FALSE WHERE owner_id = :o"),
                {"o": owner},
            )
            await conn.execute(
                text(
                    "UPDATE models SET is_default = TRUE "
                    "WHERE owner_id = :o AND provider = :p AND model = :m"
                ),
                {"o": owner, "p": sp, "m": payload.supervisor_model},
            )

        # 4. App settings (memory token encrypted).
        settings: list[tuple[str, str | None, bool]] = [
            ("owner_id", owner, False),
            ("ollama_base_url", payload.ollama_base_url, False),
            ("memory_server_url", payload.memory_server_url, False),
            (
                "autoseed_agent",
                None if payload.autoseed_agent is None else str(payload.autoseed_agent).lower(),
                False,
            ),
            (
                "autoseed_skill",
                None if payload.autoseed_skill is None else str(payload.autoseed_skill).lower(),
                False,
            ),
            ("memory_server_bearer_token", payload.memory_bearer_token, True),
        ]
        for key, value, is_encrypted in settings:
            if value is None:
                continue
            stored = encrypt(value) if is_encrypted else value
            await conn.execute(
                text(
                    "INSERT INTO app_settings (key, value, is_encrypted) VALUES (:k, :v, :e) "
                    "ON CONFLICT (key) DO UPDATE SET value = :v, is_encrypted = :e"
                ),
                {"k": key, "v": stored, "e": is_encrypted},
            )

    log.info(
        "setup_cli.applied",
        owner=owner,
        models=len(payload.models),
        supervisor_model=payload.supervisor_model,
    )


async def status(owner_id: str = "me") -> dict[str, object]:
    async with transaction() as conn:
        providers = (
            await conn.execute(
                text(
                    "SELECT DISTINCT provider FROM models "
                    "WHERE owner_id = :o AND enabled AND api_key_encrypted IS NOT NULL"
                ),
                {"o": owner_id},
            )
        ).scalars().all()
        model_count = (
            await conn.execute(
                text("SELECT COUNT(*) FROM models WHERE owner_id = :o"),
                {"o": owner_id},
            )
        ).scalar_one()
        supervisor_model = (
            await conn.execute(
                text("SELECT supervisor_model FROM user_supervisor_settings WHERE user_id = :o"),
                {"o": owner_id},
            )
        ).scalar_one_or_none()
    return {
        "configured_providers": sorted(providers),
        "model_count": int(model_count),
        "supervisor_model": supervisor_model,
    }


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m harness.setup_cli {apply|status}", file=sys.stderr)
        return 2
    command = args[0]
    if command == "apply":
        raw = sys.stdin.read()
        payload = SetupPayload.model_validate_json(raw)
        asyncio.run(apply(payload))
        return 0
    if command == "status":
        result = asyncio.run(status())
        print(json.dumps(result))
        return 0
    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
