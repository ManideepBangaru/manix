"""LLM prompts + JSON schema for the extractor's single structured call.

Design (per ADR-0006 + advisor guidance):

  - One round-trip per source. The LLM gets the source text plus the
    user's current global facts (id + text) and returns BOTH new facts
    and a list of supersession judgments. No second pass.

  - The schema is closed (`additionalProperties: false`) so the OpenAI
    structured-output path will reject extras instead of silently letting
    the LLM invent fields.

  - Confidence is on a 0-1 scale. We only honour `supersedes` when
    `new.confidence > old.confidence` strictly — equal-or-lower confidence
    proposals get dropped, not appended. That's enforced server-side in
    the runner, not in the prompt; the model gets a single rule and the
    runner adjudicates.
"""

from __future__ import annotations

from typing import Any

# The system prompt is the contract. Edits here change extraction
# behaviour; keep it tight and concrete. We extract only durable
# user-global facts (preferences, identity, style, constraints). We
# explicitly reject transient state ("user just opened a PR"), opinions
# about the assistant, and anything inferred from a single ambiguous
# message.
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


def build_user_prompt(
    *,
    source_label: str,
    source_text: str,
    existing_facts: list[dict[str, Any]],
) -> str:
    """Render the per-call user message.

    `source_label` is a short tag the LLM sees so it knows what kind of
    text it's looking at ("document summary", "thread transcript slice").
    `source_text` is the actual content. `existing_facts` is the trimmed
    set of current user-global facts: `[{"id": "...", "fact": "...", "confidence": 0.x}]`.
    """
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
        "Return your extraction as JSON matching the schema."
    )


# OpenAI Structured Outputs schema. `additionalProperties: false` and
# `required` listing every property are mandatory for `strict: true`
# (per the OpenAI structured-outputs contract). Without strict, the API
# would accept partial / malformed responses and we'd handle them
# defensively at parse time — strict means we don't have to.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["new_facts", "supersedes"],
    "properties": {
        "new_facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["fact", "scope", "confidence"],
                "properties": {
                    "fact": {"type": "string"},
                    "scope": {"type": "string", "enum": ["global"]},
                    "confidence": {"type": "number"},
                },
            },
        },
        "supersedes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["old_fact_id", "new_fact_index", "reason"],
                "properties": {
                    "old_fact_id": {"type": "string"},
                    "new_fact_index": {"type": "integer"},
                    "reason": {"type": "string"},
                },
            },
        },
    },
}
