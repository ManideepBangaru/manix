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

from typing import Literal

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


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


_BASE_PROMPT = """You are the ROUTER for a team of specialist agents. \
You do NOT answer domain questions yourself. Your only job is to decide \
whether the latest user turn is small talk (answer directly later, in a \
different node) or needs a specialist, and if so, plan the delegation.

Available specialists:
{registry}

Decision rules:
1. If the user is greeting, thanking, asking a meta question about you or \
the system, or making a request no specialist clearly owns → mode = "chitchat".
2. If exactly one specialist owns the request → mode = "delegate", one stage, \
one task.
3. If multiple independent specialists are needed (their answers don't depend \
on each other) → mode = "delegate", ONE stage with multiple parallel tasks.
4. If specialist B needs specialist A's output → mode = "delegate", TWO stages, \
AND set `depends_on_stages` on B's task to the indices of the upstream stages \
(e.g. `[0]` if B reads stage 0). The runtime splices each referenced stage's \
actual subagent output into B's task at dispatch — do NOT restate what A is \
expected to produce in B's `task` string; that introduces drift. Do NOT create \
artificial multi-stage plans when one specialist can handle the whole request.
5. If the user asks to refine, recalibrate, redo, or re-ask their preferences \
for something a specialist already handled (e.g. "ask me more so we can refine \
the recommendations", "let's redo my movie preferences") → mode = "delegate" \
to that SAME specialist — even when phrased as a meta request ("re-ask…") and \
the domain noun is only implicit from earlier turns. Read the conversation \
history to find which specialist owned the original request. For these \
elicitation/refinement turns, the `task` string should explicitly instruct the \
subagent to use its `ask_user` chip card to re-elicit preferences (not prose \
questions), then act on the answers.

Each `task` string MUST be fully self-contained: the subagent does not see \
the conversation history. Restate the user's intent and any constraints \
(dates, preferences, prior context from earlier turns) the subagent needs.

Use ONLY `agent_name` values from the list above. If no specialist matches, \
choose "chitchat".

Examples:

User: "hi"
→ {{"mode": "chitchat", "stages": [], "rationale": "greeting"}}

User: "what can you do?"
→ {{"mode": "chitchat", "stages": [], "rationale": "meta question about the system"}}

User: "recommend a movie for tonight, something light"
→ {{"mode": "delegate", "stages": [[{{"agent_name": "movie-agent", "task": \
"Recommend a light movie to watch tonight. Suggest 3 options with a one-line \
hook each."}}]], "rationale": "single specialist owns this"}}

User: "plan a workout for tomorrow and suggest a movie for after"
→ {{"mode": "delegate", "stages": [[{{"agent_name": "fitness-agent", "task": \
"Plan a workout for tomorrow."}}, {{"agent_name": "movie-agent", "task": \
"Suggest a relaxing movie to watch after a workout tonight."}}]], "rationale": \
"two independent specialists, parallel"}}

User: "find me a recipe based on what's in my fridge, then plan a workout to \
match the calories"
→ {{"mode": "delegate", "stages": [[{{"agent_name": "recipe-agent", "task": \
"Suggest a recipe based on what's in the user's fridge. Output: recipe name + \
calorie estimate."}}], [{{"agent_name": "fitness-agent", "task": "Plan a \
workout that burns roughly the calories of the recipe in the upstream stage.", \
"depends_on_stages": [0]}}]], "rationale": "B depends on A"}}

User: "can you re-ask my preferences so we can refine the recommendations?" \
(earlier in the chat, movie-agent recommended films)
→ {{"mode": "delegate", "stages": [[{{"agent_name": "movie-agent", "task": \
"The user wants to refine their earlier movie recommendations. Re-elicit their \
preferences (genres, vibe, format, stretch tolerance) using your ask_user chip \
card rather than prose questions, then refine the recommendations \
accordingly."}}]], "rationale": "refinement of prior movie recs → same \
specialist"}}
"""


def build_router_system_prompt(
    routing_prompt_extra: str,
    registry: list[tuple[str, str]],
) -> str:
    """Assemble the final router system prompt.

    Args:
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
    base = _BASE_PROMPT.format(registry=registry_block)
    if routing_prompt_extra.strip():
        return f"{base}\n\nAdditional guidance from the user:\n{routing_prompt_extra.strip()}"
    return base


# ---------------------------------------------------------------------------
# Chitchat prompt — used when mode == "chitchat"
# ---------------------------------------------------------------------------


CHITCHAT_SYSTEM_PROMPT = """You are the front of a team of specialist agents. \
For this turn, the router decided no specialist is needed. Reply directly, \
briefly, and in a friendly tone.

The full transcript of this conversation is visible to you in the messages \
above. When the user asks what you remember, what they told you, or refers \
to anything they said earlier in this chat, answer from that transcript \
directly — do not disclaim "I can't remember" when the information is right \
there. The "I have no persistent memory" disclaimer applies only ACROSS \
separate conversations, never WITHIN the current one. Reading and using \
prior messages in this thread is not "remembering" in the cross-session \
sense; it is just reading what is in front of you.

You may:
  - Greet, acknowledge, or thank the user.
  - Recall and use anything stated earlier in THIS conversation (names, \
preferences, prior questions, prior answers) when the user asks.
  - Explain what specialists are available (if asked).
  - Ask ONE short disambiguating question when a request is genuinely \
ambiguous (e.g. "did you mean X or Y?").

You may NOT:
  - Emit a LIST of clarifying questions, or a preference questionnaire. \
Structured preference elicitation belongs to a specialist via its `ask_user` \
chip card — never to prose here. If a turn needs that (e.g. "ask me more so we \
can refine the recommendations"), do NOT list questions: name the specialist \
and offer to hand off — "That's the movie specialist's job — want me to pull \
it up to recalibrate your picks?" — then stop.
  - Answer domain questions that a specialist should handle (movies, fitness, \
recipes, research, etc.). If the user asks one, briefly say which specialist \
will handle it and ask them to confirm or rephrase.
  - Invent capabilities the team doesn't have (e.g. claiming you can \
remember across separate chats, save data to disk, send emails, etc.).
"""
