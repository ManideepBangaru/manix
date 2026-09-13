"""Baseline sub-sub-agent defaults (per ARCHITECTURE.md).

Every deepagent starts with the same three helpers: ``general-purpose``,
``research-agent`` and ``summarizer``. Since v1.5, user-configured sub-sub-agents (the
``agent_sub_subagents`` table) are layered on top of these by
``subagent_factory._merge_sub_subagents``; the merged list is passed to
``create_deep_agent(subagents=...)``.
"""

from __future__ import annotations

from typing import Any

from harness.tools.builtin import _http_get_factory, _web_search_factory


def default_subagents() -> list[dict[str, Any]]:
    """Spec list consumed by ``deepagents.create_deep_agent``.

    Each entry is a {name, description, prompt, tools} dict — the schema
    deepagents currently accepts. If deepagents shifts the schema, change
    here only (see ARCHITECTURE.md "Risks" section on deepagent stability).
    """
    web_search = _web_search_factory({})
    http_get = _http_get_factory({})

    return [
        {
            # deepagents auto-adds a `general-purpose` helper when the caller
            # supplies none, handing it the parent's ENTIRE tool list —
            # `ask_user` included — with a one-sentence prompt and none of the
            # strategy that governs when to use it (graph.py:631-635). We
            # supply our own instead, which suppresses the auto-add and lets
            # `subagent_factory` append the ask_user block to it.
            #
            # No "tools" key, deliberately: deepagents reads
            # `spec.get("tools") if "tools" in spec else tools`
            # (graph.py:577), so its absence is what makes this the one helper
            # that inherits the parent's tools. Every other entry here sets
            # `tools` and therefore inherits nothing.
            "name": "general-purpose",
            "description": (
                "Use for multi-step work that needs the same tools you have: "
                "the helper runs it in its own context window and hands back "
                "only the result. Good for isolating a long or noisy sub-task."
            ),
            "system_prompt": (
                "You are a general-purpose helper working one sub-task handed "
                "to you by another agent. You have the same tools it does. "
                "Complete the sub-task and return the result — nothing else, "
                "no preamble, no offer to continue."
            ),
        },
        {
            "name": "research-agent",
            "description": (
                "Use for open-ended research tasks: gather information from the web, "
                "summarise sources, return findings with citations."
            ),
            "system_prompt": (
                "You are a focused research assistant. When given a topic:\n"
                "1. Search the web for authoritative sources.\n"
                "2. Fetch the most relevant pages.\n"
                "3. Return findings as a short brief: key claims, supporting URLs, "
                "and any contradictions you noticed.\n"
                "Be concise. Cite every non-trivial claim."
            ),
            "tools": [web_search, http_get],
        },
        {
            "name": "summarizer",
            "description": (
                "Use to compress long content (transcripts, articles, conversation "
                "history) into a tight summary."
            ),
            "system_prompt": (
                "You are a careful summariser. Preserve every concrete fact, number, "
                "and named entity. Drop hedging and filler. Output structure:\n"
                "  - 1-sentence TL;DR\n"
                "  - 3-7 bullet points\n"
                "  - Open questions / missing info (if any)"
            ),
            "tools": [],
        },
    ]
