"""Builtin tool registry — resolution, missing names, basic invocation.

LLM-facing descriptions come from the prompt registry (ADR-0009) and are passed
in at build time, so these tests supply descriptions explicitly.
"""

from __future__ import annotations

from harness.tools.builtin import REGISTRY, list_builtins, resolve_builtin_tools

_DESCS = {
    "web_search": "search the web",
    "python_exec": "run python",
    "http_get": "fetch a url",
}


def test_registry_lists_expected_tools() -> None:
    names = {t["name"] for t in list_builtins()}
    assert {"web_search", "python_exec", "http_get"}.issubset(names)


def test_resolve_known_and_unknown() -> None:
    tools = resolve_builtin_tools(
        [("web_search", {}), ("nope-doesnt-exist", {}), ("python_exec", {})],
        _DESCS,
    )
    assert [t.name for t in tools] == ["web_search", "python_exec"]


def test_resolve_passes_description_through() -> None:
    tools = resolve_builtin_tools([("web_search", {})], _DESCS)
    assert tools[0].description == "search the web"


def test_missing_description_skips_tool() -> None:
    # A tool with no resolved description is skipped, not crashed.
    tools = resolve_builtin_tools([("web_search", {})], {})
    assert tools == []


def test_python_exec_runs() -> None:
    tool = REGISTRY["python_exec"].factory({}, "run python")
    out = tool.invoke({"code": "print(2 + 2)"})
    assert "4" in out


def test_default_subagents_wire_registry_text() -> None:
    """default_subagents() must accept registry-sourced descriptions + prompts
    and pass tool descriptions through to the factories (guards the factory
    signature contract)."""
    from harness.tools.defaults import (
        DEFAULT_SUBSUBAGENT_PROMPT_KEYS,
        default_subagents,
    )

    tool_descs = {"web_search": "search", "http_get": "fetch"}
    prompts = {k: f"body for {k}" for k in DEFAULT_SUBSUBAGENT_PROMPT_KEYS}
    subs = default_subagents(tool_descs, prompts)

    names = {s["name"] for s in subs}
    assert names == {"research-agent", "summarizer"}
    research = next(s for s in subs if s["name"] == "research-agent")
    assert research["system_prompt"] == "body for subsubagent.research_agent.system_prompt"
    # research-agent wires web_search + http_get with the supplied descriptions.
    assert {t.name for t in research["tools"]} == {"web_search", "http_get"}
    assert next(t for t in research["tools"] if t.name == "web_search").description == "search"
