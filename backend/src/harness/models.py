"""Pydantic schemas (external API surface) + TypedDicts (LangGraph state).

External-facing data → Pydantic. Graph state → TypedDict (per LangGraph
convention). Keep these together so a future schema change is one file.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, TypedDict
from uuid import UUID

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Provider(StrEnum):
    anthropic = "anthropic"
    openai = "openai"
    google = "google"
    ollama = "ollama"


class Visibility(StrEnum):
    private = "private"
    unlisted = "unlisted"
    public = "public"


class SkillLoadMode(StrEnum):
    always = "always"
    discoverable = "discoverable"


class PublicationState(StrEnum):
    draft = "draft"
    published = "published"


class ClarificationMode(StrEnum):
    off = "off"
    when_needed = "when_needed"
    calibration_first = "calibration_first"
    always_confirm = "always_confirm"


# ---------------------------------------------------------------------------
# DB-shaped Pydantic models (read/write the control plane via these)
# ---------------------------------------------------------------------------


class AgentConfig(BaseModel):
    id: UUID
    owner_id: str
    name: str
    description: str = ""
    agent_kind: Literal["subagent"] = "subagent"
    provider: Provider
    model: str
    model_params: dict[str, Any] = Field(default_factory=dict)
    system_prompt: str = ""
    visibility: Visibility = Visibility.private
    require_tool_approval: bool = False
    ask_user_enabled: bool = True
    clarification_mode: ClarificationMode = ClarificationMode.when_needed
    subagent_enabled: bool = True
    publication_state: PublicationState = PublicationState.published
    published_version: int = 1
    published_at: datetime | None = None
    routing_profile: dict[str, Any] = Field(default_factory=dict)
    version: int = 1
    created_at: datetime
    updated_at: datetime


class AgentConfigCreate(BaseModel):
    name: str
    description: str = ""
    provider: Provider
    model: str
    model_params: dict[str, Any] = Field(default_factory=dict)
    system_prompt: str = ""
    visibility: Visibility = Visibility.private
    require_tool_approval: bool = False
    ask_user_enabled: bool = True
    clarification_mode: ClarificationMode = ClarificationMode.when_needed
    subagent_enabled: bool = True
    routing_profile: dict[str, Any] = Field(default_factory=dict)


class AgentConfigUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    provider: Provider | None = None
    model: str | None = None
    model_params: dict[str, Any] | None = None
    system_prompt: str | None = None
    visibility: Visibility | None = None
    require_tool_approval: bool | None = None
    ask_user_enabled: bool | None = None
    clarification_mode: ClarificationMode | None = None
    subagent_enabled: bool | None = None
    routing_profile: dict[str, Any] | None = None


class Skill(BaseModel):
    id: UUID
    owner_id: str
    name: str
    description: str
    version: str
    folder_path: str
    created_at: datetime
    updated_at: datetime


class SkillCreate(BaseModel):
    name: str
    description: str
    version: str = "1.0.0"
    body: str  # raw markdown body of SKILL.md (sans frontmatter)
    assets: dict[str, str] = Field(default_factory=dict)  # relative_path -> text content


class AgentSkillAssignment(BaseModel):
    agent_id: UUID
    skill_id: UUID
    load_mode: SkillLoadMode = SkillLoadMode.always


class AgentMcpServer(BaseModel):
    id: UUID
    agent_id: UUID
    name: str
    url: str
    auth_secret_ref: str | None = None
    enabled: bool = True


class AgentMcpServerCreate(BaseModel):
    name: str
    url: str
    auth_secret_ref: str | None = None
    enabled: bool = True


class AgentBuiltinTool(BaseModel):
    agent_id: UUID
    tool_name: str
    config: dict[str, Any] = Field(default_factory=dict)


class SubSubagentCreate(BaseModel):
    """User-defined deepagent helper attached to a parent agent.

    Tool names must resolve through ``harness.tools.builtin.REGISTRY`` (web_search,
    python_exec, http_get for v1.5). Unknown names are silently skipped at
    compile time — see ``resolve_builtin_tools``.
    """

    name: str
    description: str
    system_prompt: str
    tools: list[str] = Field(default_factory=list)


class SubSubagentPatch(BaseModel):
    description: str | None = None
    system_prompt: str | None = None
    tools: list[str] | None = None


class SubSubagent(BaseModel):
    agent_id: UUID
    name: str
    description: str
    system_prompt: str
    tools: list[str] = Field(default_factory=list)


class TestAgentRequest(BaseModel):
    """Payload for POST /agents/test — runs an unsaved config in isolation.

    If ``agent_id`` is set, the saved skills/MCPs/builtins for that agent are
    layered in; the four core fields below override whatever's persisted. If
    ``agent_id`` is null the run uses no attachments.
    """

    agent_id: UUID | None = None
    provider: Provider
    model: str
    model_params: dict[str, Any] = Field(default_factory=dict)
    system_prompt: str
    message: str


class RoutingPreviewRequest(BaseModel):
    """A dry-run of the Supervisor router for the agent builder preview."""

    agent_id: UUID | None = None
    message: str = Field(min_length=1, max_length=20_000)


class SupervisorSettings(BaseModel):
    user_id: str
    supervisor_model: str
    routing_prompt: str
    updated_at: datetime


# ---------------------------------------------------------------------------
# LangGraph state / config TypedDicts
# ---------------------------------------------------------------------------


class SupervisorState(TypedDict, total=False):
    """Supervisor v1.5 (Router-Plan-Dispatch + Activity Timeline + Typed inter-stage) graph state.

    - ``messages``: the only channel rendered as chat bubbles by the UI. Only
      ``chitchat`` and ``emit_final`` append here. Subagent internals never
      land here (they live under ``checkpoint_ns = sub:<agent>:<call_id>``).
    - ``plan``: serialized router decision. ``stages`` is a list of stages
      (sequential); each stage is a list of ``{agent_name, task, call_id,
      depends_on_stages}`` tasks (parallel within the stage). ``call_id`` is
      sealed at router time so HITL resume reuses the same subagent
      checkpoint namespace.
    - ``stage_index``: which stage is currently dispatching.
    - ``stage_results``: accumulates ``{agent_name, agent_id, content,
      call_id, stage, transcript}`` across all stages. Reducer = list
      concat. Read by ``emit_final`` to build the verbatim passthrough.
    - ``stage_outputs``: per-stage map ``{stage_index: [{agent_name, call_id,
      content}]}``. Populated by each ``run_subagent`` Send. Read by
      ``fan_out`` to splice upstream outputs into a downstream task at
      dispatch when its ``depends_on_stages`` is non-empty.
    - ``activity_log``: append-only structured timeline of how the team
      answered each turn. Rendered as a collapsible card under each
      assistant message. See ``ActivityEvent`` below.
    """

    messages: Annotated[list[BaseMessage], add_messages]
    plan: dict[str, Any] | None
    stage_index: int
    stage_results: list[dict[str, Any]]
    stage_outputs: dict[int, list[dict[str, Any]]]
    activity_log: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Activity log event shapes (rendered as collapsible cards in the chat UI)
# ---------------------------------------------------------------------------


class SerializedMessage(TypedDict, total=False):
    """Minimal message shape the activity timeline UI consumes.

    A LangChain ``BaseMessage`` projected down to what the frontend renders.
    Anything richer (additional_kwargs, response_metadata, usage_metadata)
    stays in the LangSmith trace.
    """

    role: Literal["human", "ai", "tool", "system"]
    content: str
    name: str | None
    tool_calls: list[dict[str, Any]] | None
    tool_call_id: str | None


class ActivityEventRouterDecided(TypedDict):
    kind: Literal["router_decided"]
    ts: str  # iso8601
    mode: Literal["chitchat", "delegate"]
    rationale: str
    stages: list[list[dict[str, Any]]]  # mirrors plan.stages


class ActivityEventStageStarted(TypedDict):
    kind: Literal["stage_started"]
    ts: str
    stage_index: int


class ActivityEventSubagentStarted(TypedDict):
    kind: Literal["subagent_started"]
    ts: str
    stage: int
    call_id: str
    agent_name: str
    agent_id: str
    task: str


class ActivityEventSubagentFinished(TypedDict, total=False):
    kind: Literal["subagent_finished"]
    ts: str
    stage: int
    call_id: str
    agent_name: str
    agent_id: str
    content: str
    transcript: list[SerializedMessage]
    transcript_truncated: bool
    duration_ms: int


class ActivityEventStageFinished(TypedDict):
    kind: Literal["stage_finished"]
    ts: str
    stage_index: int


class ActivityEventFinalEmitted(TypedDict):
    kind: Literal["final_emitted"]
    ts: str
    message_id: str
    mode: Literal["delegate"]
    source_agents: list[str]


class ActivityEventChitchatReplied(TypedDict):
    kind: Literal["chitchat_replied"]
    ts: str
    message_id: str
    mode: Literal["chitchat"]


class AskedQuestion(TypedDict):
    """One question inside an ask_user batch (ADR-0008)."""

    question: str
    options: list[dict[str, Any]]
    allow_other: bool
    multi_select: bool


class AnswerEntry(TypedDict, total=False):
    """One position-matched answer inside an ask_user resume payload."""

    selected: list[str]
    other: str | None


class ActivityEventAskedUser(TypedDict, total=False):
    """A subagent paused to ask a batch of chip-style clarifying questions.

    Emitted as a live custom event by the ``ask_user`` builtin tool (see
    ``harness.tools.ask_user``). One event per batch — a batch is one HITL
    pause-resume cycle (one ``interrupt(...)``, one ``Command(resume=...)``).
    The ask itself is also captured in the subagent's ``transcript`` (carried
    back inside ``subagent_finished``) so cold loads + time-travel render the
    Q&A the same as a live turn.

    Populated fields differ by lifecycle stage:
      - On interrupt: kind/ts/call_id/agent_*/request_id/questions/rationale
      - On resume (separate event): kind/ts/call_id/agent_*/request_id/answers
    """

    kind: Literal["subagent_asked_user", "subagent_user_responded"]
    ts: str
    call_id: str
    agent_name: str
    agent_id: str
    request_id: str
    questions: list[AskedQuestion]
    rationale: str
    answers: list[AnswerEntry]


class SupervisorConfigurable(TypedDict, total=False):
    user_id: str
    supervisor_model: str


class SubagentConfigurable(TypedDict, total=False):
    user_id: str
    agent_config_id: str
    agent_config_version: int
    require_tool_approval: bool
