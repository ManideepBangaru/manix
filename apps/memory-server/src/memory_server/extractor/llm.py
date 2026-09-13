"""OpenAI call site for the extractor.

We use the same AsyncOpenAI client cached in `embeddings.py` indirectly —
that one is hard-coded to the OpenAI embeddings client; we instantiate a
separate chat-completions client here. Both share `OPENAI_API_KEY` from
config so there's only one secret to manage.

Why we don't go through `langchain` or `init_chat_model`:
  ADR-0001 invariant — the memory server depends on the LLM provider SDK
  *directly*. The harness uses LangChain; the memory server stays a
  closed system that any MCP client (Claude Desktop, Inspector, future
  third-party agents) can spin up without LangChain on the call path.
"""

from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI

from ..config import Settings
from .prompts import RESPONSE_SCHEMA, SYSTEM_PROMPT, build_user_prompt

_OPENAI_TIMEOUT_S = 10.0

_client: AsyncOpenAI | None = None


def _get_client(settings: Settings) -> AsyncOpenAI:
    global _client
    if _client is None:
        if not settings.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. The extractor needs it to "
                "perform structured-output extraction. Set the key in "
                "apps/memory-server/.env or the container env."
            )
        # Bounded: an unanswered OpenAI call holds the MCP request open, and
        # with it the client-side session the harness is waiting on.
        _client = AsyncOpenAI(api_key=settings.openai_api_key, timeout=_OPENAI_TIMEOUT_S)
    return _client


def reset_client_for_tests() -> None:
    """Drop the cached AsyncOpenAI client. Test-only seam."""
    global _client
    _client = None


async def extract(
    *,
    settings: Settings,
    source_label: str,
    source_text: str,
    existing_facts: list[dict[str, Any]],
    model: str | None = None,
) -> dict[str, Any]:
    """One structured-output call. Returns the parsed dict (schema-matched).

    Raises if the OpenAI client is unconfigured or the response can't be
    parsed; the runner catches and logs so the original write/turn isn't
    affected.
    """
    client = _get_client(settings)
    chat_model = model or settings.extractor_model
    response = await client.chat.completions.create(
        model=chat_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": build_user_prompt(
                    source_label=source_label,
                    source_text=source_text,
                    existing_facts=existing_facts,
                ),
            },
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "fact_extraction",
                "schema": RESPONSE_SCHEMA,
                "strict": True,
            },
        },
        temperature=0.1,
    )
    payload_text = response.choices[0].message.content or "{}"
    payload = json.loads(payload_text)
    if not isinstance(payload, dict):
        raise ValueError(f"Extractor returned non-object payload: {payload!r}")
    # Backfill any missing top-level keys defensively. Strict mode
    # should guarantee both keys, but a future schema bump shouldn't
    # crash callers.
    payload.setdefault("new_facts", [])
    payload.setdefault("supersedes", [])
    return payload
