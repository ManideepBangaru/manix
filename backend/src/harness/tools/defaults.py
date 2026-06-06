"""Fixed sub-sub-agent defaults for v1 (per ARCHITECTURE.md).

User-configurable sub-sub-agents are deferred to v1.5 (see DEFERRED.md). For
now every deepagent gets the same two helpers: ``research-agent`` and
``summarizer``. They're passed to ``create_deep_agent(subagents=...)``.

Their prompts/descriptions and the builtin tool descriptions they use are NOT
hardcoded — they come from the prompt registry (ADR-0009) and are passed in by
``subagent_factory._compile``. The registry keys are listed in
:data:`DEFAULT_SUBSUBAGENT_PROMPT_KEYS`.
"""

from __future__ import annotations

from typing import Any

from harness.tools.builtin import _http_get_factory, _web_search_factory

# Registry keys for the default sub-sub-agents' descriptions + system prompts.
DEFAULT_SUBSUBAGENT_PROMPT_KEYS: tuple[str, ...] = (
    "subsubagent.research_agent.description",
    "subsubagent.research_agent.system_prompt",
    "subsubagent.summarizer.description",
    "subsubagent.summarizer.system_prompt",
)

# Builtin tools the default sub-sub-agents wire in (their descriptions must be
# resolved from the registry alongside the agent's own builtins).
DEFAULT_SUBSUBAGENT_TOOLS: tuple[str, ...] = ("web_search", "http_get")


def default_subagents(
    tool_descriptions: dict[str, str],
    prompts: dict[str, str],
) -> list[dict[str, Any]]:
    """Spec list consumed by ``deepagents.create_deep_agent``.

    Args:
        tool_descriptions: registry-sourced LLM-facing descriptions, must cover
            :data:`DEFAULT_SUBSUBAGENT_TOOLS`.
        prompts: registry-sourced bodies for :data:`DEFAULT_SUBSUBAGENT_PROMPT_KEYS`.

    Each entry is a {name, description, system_prompt, tools} dict — the schema
    deepagents currently accepts. If deepagents shifts the schema, change here
    only (see ARCHITECTURE.md "Risks" section on deepagent stability).
    """
    web_search = _web_search_factory({}, tool_descriptions["web_search"])
    http_get = _http_get_factory({}, tool_descriptions["http_get"])

    return [
        {
            "name": "research-agent",
            "description": prompts["subsubagent.research_agent.description"],
            "system_prompt": prompts["subsubagent.research_agent.system_prompt"],
            "tools": [web_search, http_get],
        },
        {
            "name": "summarizer",
            "description": prompts["subsubagent.summarizer.description"],
            "system_prompt": prompts["subsubagent.summarizer.system_prompt"],
            "tools": [],
        },
    ]
