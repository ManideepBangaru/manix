"""Router structured-output schemas + prompt assembly for the supervisor.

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

No prompt text lives in this module. The router base prompt, the chitchat
prompt, and the structured-output field descriptions all live in the prompt
registry (Postgres) and are stitched in at supervisor build time. See
``docs/adr/0009-prompt-registry-in-postgres.md``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, create_model

# ---------------------------------------------------------------------------
# Structured-output schemas (sent to the LLM via ``with_structured_output``)
#
# The field *types* live here; the field *descriptions* are prompt text and
# live in the prompt registry (keys ``schema.plan.*`` / ``schema.taskspec.*``).
# :func:`build_plan_schema` stitches descriptions onto the types at supervisor
# build time. The bare classes below carry no descriptions and exist only as
# import-stable structural types for annotations.
# ---------------------------------------------------------------------------


class TaskSpecLLM(BaseModel):
    """A single subagent invocation, as produced by the router LLM.

    The router does not assign call_ids — those are filled in by the router
    node after the LLM call so they can be persisted into state and reused
    on HITL resume (deterministic ``checkpoint_ns``).
    """

    agent_name: str
    task: str
    depends_on_stages: list[int] = Field(default_factory=list)


class PlanLLM(BaseModel):
    """The full router decision (structural type; descriptions added at build)."""

    mode: Literal["chitchat", "delegate"]
    stages: list[list[TaskSpecLLM]] = Field(default_factory=list)
    rationale: str = ""


# Registry keys for the structured-output field descriptions.
PLAN_SCHEMA_PROMPT_KEYS: tuple[str, ...] = (
    "schema.plan.mode",
    "schema.plan.stages",
    "schema.plan.rationale",
    "schema.taskspec.agent_name",
    "schema.taskspec.task",
    "schema.taskspec.depends_on_stages",
)


def build_plan_schema(descriptions: dict[str, str]) -> type[BaseModel]:
    """Build the router's structured-output schema with descriptions from the
    prompt registry.

    Args:
        descriptions: mapping of the keys in :data:`PLAN_SCHEMA_PROMPT_KEYS` to
            their resolved prompt bodies.

    Returns a fresh ``PlanLLM``-shaped Pydantic model whose field descriptions
    are the registry values. Field names/types match :class:`PlanLLM` so all
    downstream attribute access (``.mode``, ``.stages``, ``t.agent_name``) is
    unchanged.
    """
    task_spec: type[BaseModel] = create_model(
        "TaskSpecLLM",
        agent_name=(str, Field(..., description=descriptions["schema.taskspec.agent_name"])),
        task=(str, Field(..., description=descriptions["schema.taskspec.task"])),
        depends_on_stages=(
            list[int],
            Field(
                default_factory=list,
                description=descriptions["schema.taskspec.depends_on_stages"],
            ),
        ),
    )
    plan: type[BaseModel] = create_model(
        "PlanLLM",
        mode=(
            Literal["chitchat", "delegate"],
            Field(..., description=descriptions["schema.plan.mode"]),
        ),
        stages=(
            list[list[task_spec]],  # type: ignore[valid-type]
            Field(default_factory=list, description=descriptions["schema.plan.stages"]),
        ),
        rationale=(str, Field(default="", description=descriptions["schema.plan.rationale"])),
    )
    return plan


# ---------------------------------------------------------------------------
# Prompt assembly
# ---------------------------------------------------------------------------


def build_router_system_prompt(
    base: str,
    routing_prompt_extra: str,
    registry: list[tuple[str, str]],
) -> str:
    """Assemble the final router system prompt.

    Args:
        base: the ``supervisor.router_base`` prompt body from the registry. It
            contains a ``{registry}`` placeholder (and ``{{``/``}}`` literal
            braces in the JSON examples).
        routing_prompt_extra: per-user customization from
            ``user_supervisor_settings.routing_prompt``. Appended verbatim.
        registry: list of ``(agent_name, description)``. Rendered into the
            "Available specialists" section.
    """
    if not registry:
        registry_block = "  (no specialists configured — always choose chitchat)"
    else:
        registry_block = "\n".join(
            f"  - {name}: {desc.strip() or 'no description'}" for name, desc in registry
        )
    rendered = base.format(registry=registry_block)
    if routing_prompt_extra.strip():
        return f"{rendered}\n\nAdditional guidance from the user:\n{routing_prompt_extra.strip()}"
    return rendered
