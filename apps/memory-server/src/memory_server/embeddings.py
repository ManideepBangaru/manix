"""OpenAI embeddings — text-embedding-3-small (1536 dims).

The embedding dimension is hard-coded everywhere the schema cares about it
(VECTOR(1536) in migration 002); the model name is the only knob and lives
on `Settings.embedding_model` so a future test can pin a smaller model.
Changing the dim is a new migration, not a config change.

The server reaches OpenAI directly — clients never pass embeddings; per
plan §3.1 "server embeds; lands in Step 2".
"""

from __future__ import annotations

from openai import AsyncOpenAI

from .config import Settings

# Expected output dimensions for text-embedding-3-small. Asserted on every
# call so a misconfigured model name (e.g. text-embedding-3-large at 3072)
# fails loudly at write time instead of silently corrupting recall.
EMBEDDING_DIM = 1536

_OPENAI_TIMEOUT_S = 10.0

_client: AsyncOpenAI | None = None


def _get_client(settings: Settings) -> AsyncOpenAI:
    global _client
    if _client is None:
        if not settings.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. The memory server embeds document "
                "summaries on write and query text on similarity search; set "
                "the key in apps/memory-server/.env or your shell env."
            )
        # Bounded: an unanswered OpenAI call holds the MCP request open, and
        # with it the client-side session the harness is waiting on.
        _client = AsyncOpenAI(api_key=settings.openai_api_key, timeout=_OPENAI_TIMEOUT_S)
    return _client


async def embed_text(text: str, *, settings: Settings) -> list[float]:
    """Return a 1536-dim embedding for the given text.

    Used by `record_document_interaction` (embeds the summary) and
    `recall_similar_documents` (embeds the query). One call, one round-trip;
    no batching surface in v1 because the workload is one embedding per
    user action.
    """
    if not text or not text.strip():
        raise ValueError("Cannot embed empty text.")
    client = _get_client(settings)
    response = await client.embeddings.create(
        model=settings.embedding_model,
        input=text,
    )
    vector = response.data[0].embedding
    if len(vector) != EMBEDDING_DIM:
        raise RuntimeError(
            f"Embedding model {settings.embedding_model!r} returned "
            f"{len(vector)} dims, expected {EMBEDDING_DIM}. The vector column "
            "is locked at 1536; swap the model back or run a migration."
        )
    return list(vector)


def reset_client_for_tests() -> None:
    """Drop the cached AsyncOpenAI client. Test-only escape hatch."""
    global _client
    _client = None
