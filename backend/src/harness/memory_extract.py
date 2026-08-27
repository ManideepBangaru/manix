"""Harness-side memory extraction LLM call (ADR-0006 amendment, v1.9).

The memory server used to run the extractor on OpenAI directly. After the
DB-first refactor, API keys live in the harness `models` table and the user
picks a default model of any provider — so the extraction LLM call moved here,
using ``model_registry`` exactly like the supervisor/subagents. The memory
server still owns storage, dedup, supersede, and cursors (via its
``prepare_extraction`` / ``apply_extraction`` tools).

The prompt + schema below are the extraction contract (kept in sync with the
memory server's own copy, which still serves the deferred document path).
"""

from __future__ import annotations

from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from harness import model_registry
from harness.logging_setup import get_logger
from harness.model_registry import UnknownModelError

log = get_logger(__name__)

SYSTEM_PROMPT = """You extract durable, user-global facts from a short snippet of conversation or document text. You write to the memory of a personal AI assistant; the user is the only person whose facts matter.

A fact qualifies ONLY if all hold:
- It describes the user (their identity, preferences, constraints, recurring choices, or stable beliefs).
- It will plausibly still be true in 30 days.
- It is supported by an explicit user statement in the source, not inferred from one ambiguous line.
- It would help a different assistant give a better answer next month.

REJECT:
- Transient state ("user is debugging X right now", "user is in a meeting").
- Things about the assistant or the conversation itself ("user thanked me").
- Inferences from a single ambiguous message ("user might be a vegan because they mentioned tofu once").
- Restatements of facts already present in the EXISTING FACTS block — unless you are explicitly superseding one.

For each new fact:
- Write it as a single complete sentence in the third person ("The user prefers …").
- Set `scope` to "global" (agent-scoped facts are not in scope for this extractor in v1).
- Pick `confidence` in [0, 1]. Direct statement of identity or strong preference → 0.85–0.95. Stated preference with mild hedging → 0.65–0.80. A single mention with no reinforcement → 0.50–0.65. Do not exceed 0.95.

For supersession:
- Use it only when the new statement DIRECTLY contradicts an existing fact ("I used to prefer vim, now I use Helix" → supersede the vim fact).
- `new_fact_index` points at the new fact in your `new_facts` list (0-indexed) that REPLACES the existing one.
- Set confidence on the new fact higher than the old fact's confidence; we only apply supersedes when strictly higher.
- A single statement can supersede at most one existing fact. If you have a more complex revision, split it into multiple new_facts.

If nothing in the source qualifies, return empty arrays. Empty output is a valid, common outcome — do not invent facts to fill the response."""


class NewFact(BaseModel):
    fact: str = Field(description="A single third-person sentence about the user.")
    confidence: float = Field(description="0-1; see the rubric.")
    scope: Literal["global"] = "global"


class Supersede(BaseModel):
    old_fact_id: str = Field(description="id of the existing fact this replaces.")
    new_fact_index: int = Field(description="0-based index into new_facts that replaces it.")


class ExtractionOutput(BaseModel):
    new_facts: list[NewFact] = Field(default_factory=list)
    supersedes: list[Supersede] = Field(default_factory=list)


def _build_user_prompt(
    *, source_label: str, source_text: str, existing_facts: list[dict[str, Any]]
) -> str:
    existing_block = (
        "\n".join(
            f"- (id={f['id']}, confidence={f.get('confidence')}) {f['fact']}"
            for f in existing_facts
        )
        if existing_facts
        else "(none)"
    )
    return (
        f"SOURCE TYPE: {source_label}\n\n"
        f"SOURCE TEXT:\n{source_text}\n\n"
        f"EXISTING FACTS (current truth, do not restate):\n{existing_block}\n\n"
        "Return your extraction as structured output."
    )


async def run_extraction(
    *,
    user_id: str,
    source_label: str,
    source_text: str,
    existing_facts: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]] | None:
    """Run the extractor LLM on the user's DEFAULT catalog model.

    Returns ``{"new_facts": [...], "supersedes": [...]}`` (dicts ready for the
    memory server's ``apply_extraction``), or ``None`` when no default model is
    configured / the call fails — the caller then skips apply (fail-soft; a
    broken extractor never breaks the reply path, ADR-0004).
    """
    try:
        provider, model = await model_registry.default_provider_and_model(user_id)
    except UnknownModelError:
        log.info("memory_extract.no_default_model", user_id=user_id)
        return None

    try:
        chat = await model_registry.build_chat_model(user_id, provider, model, {"temperature": 0.1})
        structured = model_registry.structured_output(chat, ExtractionOutput)
        result: Any = await structured.ainvoke(
            [
                SystemMessage(content=SYSTEM_PROMPT),
                HumanMessage(
                    content=_build_user_prompt(
                        source_label=source_label,
                        source_text=source_text,
                        existing_facts=existing_facts,
                    )
                ),
            ]
        )
        if not isinstance(result, ExtractionOutput):
            result = ExtractionOutput.model_validate(result)
        return {
            "new_facts": [f.model_dump() for f in result.new_facts],
            "supersedes": [s.model_dump() for s in result.supersedes],
        }
    except Exception as exc:  # noqa: BLE001 — fail soft; never break the turn
        log.warning("memory_extract.failed", user_id=user_id, provider=provider, model=model, error=str(exc))
        return None
