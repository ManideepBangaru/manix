"""Fixed sub-sub-agent defaults for v1 (per ARCHITECTURE.md).

User-configurable sub-sub-agents are deferred to v1.5 (see DEFERRED.md). For
now every deepagent gets the same two helpers: ``research-agent`` and
``summarizer``. They're passed to ``create_deep_agent(subagents=...)``.
"""

from __future__ import annotations

from typing import Any

from harness.tools.builtin import _http_get_factory, _web_search_factory


def default_subagents(templates: dict[str, str]) -> list[dict[str, Any]]:
    """Spec list consumed by ``deepagents.create_deep_agent``.

    Each entry is a {name, description, prompt, tools} dict — the schema
    deepagents currently accepts. If deepagents shifts the schema, change
    here only (see ARCHITECTURE.md "Risks" section on deepagent stability).
    """
    web_search = _web_search_factory({})
    http_get = _http_get_factory({})

    return [
        {
            "name": "research-agent",
            "description": templates["subagent_research_description"],
            "system_prompt": templates["subagent_research_prompt"],
            "tools": [web_search, http_get],
        },
        {
            "name": "summarizer",
            "description": templates["subagent_summarizer_description"],
            "system_prompt": templates["subagent_summarizer_prompt"],
            "tools": [],
        },
    ]
