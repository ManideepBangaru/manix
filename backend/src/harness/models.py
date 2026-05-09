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
    subagent_enabled: bool = True


class AgentConfigUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    provider: Provider | None = None
    model: str | None = None
    model_params: dict[str, Any] | None = None
    system_prompt: str | None = None
    visibility: Visibility | None = None
    require_tool_approval: bool | None = None
    subagent_enabled: bool | None = None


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


class SupervisorSettings(BaseModel):
    user_id: str
    supervisor_model: str
    routing_prompt: str
    updated_at: datetime


# ---------------------------------------------------------------------------
# LangGraph state / config TypedDicts
# ---------------------------------------------------------------------------


class SupervisorState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    pending_tool_calls: list[dict[str, Any]] | None


class SupervisorConfigurable(TypedDict, total=False):
    user_id: str
    supervisor_model: str


class SubagentConfigurable(TypedDict, total=False):
    user_id: str
    agent_config_id: str
    agent_config_version: int
    require_tool_approval: bool
