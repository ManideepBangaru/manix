"""Router prompt + structured-output schemas for the supervisor.

The router LLM classifies the latest user turn into either ``chitchat``
(supervisor answers directly) or ``delegate`` (one or more subagents do the
work) and emits a typed ``Plan`` describing the stages of fan-out.

Stages are ordered:
  * Outer list  → sequential. Stage N starts after stage N-1 fully resolves.
  * Inner list  → parallel. Tasks within a stage run concurrently.

Cross-stage data dependencies are typed (v1.5): the router declares
``depends_on_stages`` on each task. The runtime splices upstream stages'
actual outputs into the downstream task at dispatch time (server-side
inlining), so stage B sees what A produced — not what A was expected to
produce.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Structured-output schemas (sent to the LLM via ``with_structured_output``)
# ---------------------------------------------------------------------------


class TaskSpecLLM(BaseModel):
    """A single subagent invocation, as produced by the router LLM.

    The router does not assign call_ids — those are filled in by the router
    node after the LLM call so they can be persisted into state and reused
    on HITL resume (deterministic ``checkpoint_ns``).
    """

    agent_name: str = Field(
        ..., description="Exact name of the subagent to invoke (from the registry)."
    )
    task: str = Field(
        ...,
        description=(
            "Self-contained task for the subagent. Restate any context the "
            "subagent will need — it does NOT see the conversation history. "
            "Do NOT restate what an earlier stage is expected to produce — "
            "declare the dependency via `depends_on_stages` instead and the "
            "runtime will splice the upstream stage's actual output into this "
            "task at dispatch."
        ),
    )
    depends_on_stages: list[int] = Field(
        default_factory=list,
        description=(
            "Zero-based indices of EARLIER stages whose outputs this task "
            "should read. The runtime splices each referenced stage's actual "
            "subagent output(s) into this task at dispatch, headed by "
            "`### <agent_name>` blocks. Use ONLY for true data dependencies "
            "(e.g. stage 1 reads stage 0). Self/forward references are dropped "
            "with a warning."
        ),
    )


class PlanLLM(BaseModel):
    """The full router decision."""

    mode: Literal["chitchat", "delegate"] = Field(
        ...,
        description=(
            "'chitchat' = answer directly without any subagent (greetings, "
            "meta questions, anything no specialist owns). 'delegate' = hand "
            "off to one or more subagents."
        ),
    )
    stages: list[list[TaskSpecLLM]] = Field(
        default_factory=list,
        description=(
            "Outer list = sequential stages. Inner list = parallel tasks in "
            "that stage. Empty for chitchat. For a single specialist, one "
            "stage with one task."
        ),
    )
    rationale: str = Field(
        default="",
        description="One-line reason for the chosen mode. Logged, not shown.",
    )


def build_router_system_prompt(
    template: str,
    routing_prompt_extra: str,
    registry: list[tuple[str, str] | tuple[str, str, dict[str, Any]]],
) -> str:
    """Assemble the final router system prompt.

    Args:
        routing_prompt_extra: per-user customization from
            ``user_supervisor_settings.routing_prompt``. Appended verbatim.
        registry: list of ``(agent_name, description[, routing_profile])``.
            Rendered into the "Available specialists" section.
    """
    if not registry:
        registry_block = "  (no specialists configured — always choose chitchat)"
    else:
        rendered: list[str] = []
        for entry in registry:
            name, desc = entry[0], entry[1]
            profile = entry[2] if len(entry) > 2 else {}
            line = f"  - {name}: {desc.strip() or 'no description'}"
            if isinstance(profile, dict):
                use_when = str(profile.get("use_when", "")).strip()
                avoid_when = str(profile.get("avoid_when", "")).strip()
                examples = profile.get("examples") or []
                if use_when:
                    line += f" | use when: {use_when}"
                if avoid_when:
                    line += f" | avoid when: {avoid_when}"
                if isinstance(examples, list) and examples:
                    line += f" | examples: {', '.join(str(e) for e in examples[:3])}"
            rendered.append(line)
        registry_block = "\n".join(rendered)
    base = template.format(registry=registry_block)
    if routing_prompt_extra.strip():
        return f"{base}\n\nAdditional guidance from the user:\n{routing_prompt_extra.strip()}"
    return base
