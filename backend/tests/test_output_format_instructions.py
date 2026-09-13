"""The house output-format block, and the one rule it must not break.

Every subagent gets told what the chat surface can render. The block is a
default for agents nobody told, never a style imposed over the owner's own
instructions — so it must defer to them explicitly, and it must be last.
"""

from __future__ import annotations

from harness.subagent_factory import (
    DELEGATION_INSTRUCTIONS,
    OUTPUT_FORMAT_INSTRUCTIONS,
)


def test_block_defers_to_the_agents_own_prompt() -> None:
    """An agent authored to answer in one plain sentence must keep doing that."""
    assert "follow those" in OUTPUT_FORMAT_INSTRUCTIONS
    assert "they win" in OUTPUT_FORMAT_INSTRUCTIONS


def test_block_names_the_renderer_and_not_a_house_voice() -> None:
    # It tells the model what the surface can render. It must not prescribe
    # tone, length or content — that is the agent author's job.
    assert "markdown" in OUTPUT_FORMAT_INSTRUCTIONS.lower()
    assert "table" in OUTPUT_FORMAT_INSTRUCTIONS.lower()


def test_composition_order_puts_format_last() -> None:
    """Mirrors `build_subagent`'s assembly: own prompt, then the appended
    blocks, with formatting nearest the answer the model is about to write."""
    composed = "\n\n".join(
        [
            "You are a movie critic.",
            DELEGATION_INSTRUCTIONS,
            OUTPUT_FORMAT_INSTRUCTIONS,
        ]
    )
    assert composed.index("You are a movie critic.") < composed.index(
        "## Delegating to your sub-agents"
    )
    assert composed.index("## Delegating to your sub-agents") < composed.index(
        "## Formatting your answer"
    )
