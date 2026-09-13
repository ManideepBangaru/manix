"""Pydantic schemas (external API surface) + TypedDicts (LangGraph state).

External-facing data → Pydantic. Graph state → TypedDict (per LangGraph
convention). Keep these together so a future schema change is one file.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal, TypedDict
from uuid import UUID

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Provider(str, Enum):
    anthropic = "anthropic"
    openai = "openai"
    google = "google"
    ollama = "ollama"


class Visibility(str, Enum):
    private = "private"
    unlisted = "unlisted"
    public = "public"


class SkillLoadMode(str, Enum):
    always = "always"
    discoverable = "discoverable"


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
    subagent_enabled: bool = True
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
    subagent_enabled: bool = True
    #: Extended thinking (ADR-0015). Off unless asked for: most catalog models
    #: cannot produce reasoning, and those that can pay latency and tokens for
    #: it on every call. `reasoning_budget` is the provider's thinking-token
    #: budget; None means "enabled, provider default".
    reasoning_enabled: bool = False
    reasoning_budget: int | None = Field(default=None, ge=1024)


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
    subagent_enabled: bool | None = None
    reasoning_enabled: bool | None = None
    reasoning_budget: int | None = Field(default=None, ge=1024)


class Skill(BaseModel):
    id: UUID
    owner_id: str
    name: str
    description: str
    version: str
    body: str = ""  # markdown body of SKILL.md (sans frontmatter); omitted from list
    created_at: datetime
    updated_at: datetime


class SkillCreate(BaseModel):
    name: str
    description: str
    version: str = "1.0.0"
    body: str  # raw markdown body of SKILL.md (sans frontmatter)
    assets: dict[str, str] = Field(default_factory=dict)  # relative_path -> text content


class SkillUpdate(BaseModel):
    name: str
    description: str
    version: str = "1.0.0"
    body: str
    # None = leave assets untouched (e.g. a body-only save from the editor);
    # {} = clear all assets; a dict = full replace. See ADR-0011 / skills.py.
    assets: dict[str, str] | None = None


class AgentSkillAssignment(BaseModel):
    agent_id: UUID
    skill_id: UUID
    load_mode: SkillLoadMode = SkillLoadMode.always


class AgentMcpServer(BaseModel):
    id: UUID
    agent_id: UUID
    name: str
    url: str
    has_auth_token: bool = False
    enabled: bool = True


class AgentMcpServerCreate(BaseModel):
    name: str
    url: str
    auth_token: str | None = None  # write-only; encrypted at rest (ADR-0009)
    enabled: bool = True


# ---------------------------------------------------------------------------
# Model catalog (the `models` table) — API payloads
# ---------------------------------------------------------------------------


class ModelCreate(BaseModel):
    provider: Provider
    model: str
    api_key: str | None = None  # write-only; encrypted at rest
    enabled: bool = True
    deployment: str | None = None  # 'local' | 'cloud' (Ollama)
    base_url: str | None = None  # cloud / custom endpoint (not a secret)


class ModelUpdate(BaseModel):
    enabled: bool | None = None
    api_key: str | None = None  # write-only
    is_default: bool | None = None
    deployment: str | None = None
    base_url: str | None = None


class ProviderKeyUpdate(BaseModel):
    api_key: str  # write-only; fans out to all of the provider's models


class ProviderTestRequest(BaseModel):
    api_key: str | None = None
    model: str | None = None
    deployment: str | None = None  # 'local' | 'cloud' (Ollama)
    base_url: str | None = None


class ProviderModelsRequest(BaseModel):
    deployment: str | None = None
    base_url: str | None = None
    api_key: str | None = None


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


class GenerateAgentPromptRequest(BaseModel):
    """Payload for POST /generate/agent-prompt.

    Takes the rough description the user typed and asks the owner's DEFAULT
    catalog model to draft a routing description + a full system prompt.
    """

    name: str = ""
    description: str


class GenerateSkillRequest(BaseModel):
    """Payload for POST /generate/skill — draft a whole SKILL.md from a hint."""

    description: str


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

    Written in **two** places, with different lifetimes:

    1. As a live custom event by the ``ask_user`` builtin tool (see
       ``harness.tools.ask_user``) — twice per batch, once on interrupt with
       ``questions``/``rationale`` and once on resume with ``answers``. These
       drive the panel *during* the run and die with the browser session.
    2. As a durable ``activity_log`` entry by ``_dispatch_return``, once per
       batch, carrying ``questions`` **and** ``answers`` together. This is what
       makes a past turn still show what was asked and what was picked.

    A batch is one HITL pause-resume cycle (one ``interrupt(...)``, one
    ``Command(resume=...)``); ``ASK_USER_BATCH_CAP`` allows one per dispatch.

    The subagent ``transcript`` cannot stand in for (2), despite what
    DEFERRED.md's original plan assumed: ``_project_message`` strips message
    content (so no answers) and ``_cap_args`` truncates tool args to 200 chars,
    which an ask_user payload always exceeds (so no questions either).

    ``answers`` is ``None`` when the resume payload was not an answer set at
    all — distinct from an empty list, which means "answered nothing".
    """

    kind: Literal["subagent_asked_user", "subagent_user_responded"]
    ts: str
    call_id: str
    agent_name: str
    agent_id: str
    request_id: str
    questions: list[AskedQuestion]
    rationale: str
    answers: list[AnswerEntry] | None


class ActivityEventReasoning(TypedDict, total=False):
    """A subagent's extended-thinking blocks for one dispatch (ADR-0015).

    Written once per dispatch by ``_dispatch_return``, only when the agent has
    ``reasoning_enabled`` and the provider actually returned reasoning.

    **Not a live stream.** ``nostream`` gates the model-level callbacks, so no
    token deltas leave a subagent; what reaches the dispatch is the finished
    ``AIMessage`` emitted when the node ends, and its ``content_blocks``. So
    these are whole thoughts, captured after the fact — which is the shape the
    panel renders anyway. See ``tests/test_nostream_reasoning_reach.py``.

    ``blocks`` is capped at 4 KB per dispatch, head-retained with a ``…``
    marker: ``activity_log`` is cumulative for the life of the thread and
    re-sent on every ``values`` event. LangSmith keeps the unabridged trace.
    """

    kind: Literal["subagent_reasoning"]
    ts: str
    call_id: str
    agent_name: str
    agent_id: str
    blocks: list[str]


class SupervisorConfigurable(TypedDict, total=False):
    user_id: str
    supervisor_model: str


class SubagentConfigurable(TypedDict, total=False):
    user_id: str
    agent_config_id: str
    agent_config_version: int
    require_tool_approval: bool
