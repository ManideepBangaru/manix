"""Builtin tool catalog.

Frontend lists tools by name (``GET /tools/builtin``); per-agent assignment
stores names in ``agent_builtin_tools.tool_name``. At subagent build time we
resolve names to LangChain tool instances via :func:`resolve_builtin_tools`.

The LLM-facing tool *description* (what the model sees in the function-calling
schema) is NOT hardcoded — it comes from the prompt registry (keys
``tool.<name>.description``) and is passed into each factory at build time. The
short ``BuiltinSpec.description`` here is the admin-form catalog blurb only.

Adding a new builtin tool: register it under a stable ``tool_name`` here, add a
``tool.<name>.description`` row to the prompt registry seed, and map the two in
:data:`BUILTIN_DESC_KEYS`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from harness.prompt_registry import get_prompt


@dataclass(frozen=True)
class BuiltinSpec:
    name: str
    description: str  # admin-form catalog blurb (NOT the LLM-facing description)
    factory: Callable[[dict[str, Any], str], BaseTool]


# Maps a builtin tool_name → its prompt-registry key for the LLM-facing
# description. Resolved per-owner at build time.
BUILTIN_DESC_KEYS: dict[str, str] = {
    "web_search": "tool.web_search.description",
    "python_exec": "tool.python_exec.description",
    "http_get": "tool.http_get.description",
}


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


class _WebSearchArgs(BaseModel):
    query: str = Field(..., description="Search query string")
    max_results: int = Field(5, description="Number of results to return")


def _web_search_factory(_config: dict[str, Any], description: str) -> BaseTool:
    """DuckDuckGo via langchain-community — no API key required."""

    def _run(query: str, max_results: int = 5) -> str:
        try:
            from langchain_community.tools import DuckDuckGoSearchResults

            tool = DuckDuckGoSearchResults(num_results=max_results)
            return tool.invoke(query)
        except Exception as e:  # pragma: no cover - network dependent
            return f"web_search failed: {e}"

    return StructuredTool.from_function(
        func=_run,
        name="web_search",
        description=description,
        args_schema=_WebSearchArgs,
    )


class _PythonExecArgs(BaseModel):
    code: str = Field(..., description="Python source code to execute. Stdout is captured.")


def _python_exec_factory(_config: dict[str, Any], description: str) -> BaseTool:
    """Sandbox-less local exec — same trust boundary as the rest of the agent.

    For v1 (solo mode, single-tenant) the agent already runs arbitrary code via
    MCP and tool calls; a separate sandbox would be theatre. Multi-tenant flip
    needs to swap this for a real sandbox (E2B / Modal / Daytona).
    """

    def _run(code: str) -> str:
        import contextlib
        import io

        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                exec(code, {"__name__": "__sandbox__"})  # noqa: S102
        except Exception as e:
            return f"{buf.getvalue()}\n[error] {type(e).__name__}: {e}"
        return buf.getvalue() or "(no output)"

    return StructuredTool.from_function(
        func=_run,
        name="python_exec",
        description=description,
        args_schema=_PythonExecArgs,
    )


class _HttpGetArgs(BaseModel):
    url: str = Field(..., description="HTTP(S) URL to fetch")


def _http_get_factory(_config: dict[str, Any], description: str) -> BaseTool:
    def _run(url: str) -> str:
        import httpx

        try:
            r = httpx.get(url, timeout=15.0, follow_redirects=True)
            r.raise_for_status()
            return r.text[:50_000]
        except Exception as e:
            return f"http_get failed: {e}"

    return StructuredTool.from_function(
        func=_run,
        name="http_get",
        description=description,
        args_schema=_HttpGetArgs,
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

REGISTRY: dict[str, BuiltinSpec] = {
    spec.name: spec
    for spec in [
        BuiltinSpec(
            name="web_search",
            description="DuckDuckGo web search (no key required).",
            factory=_web_search_factory,
        ),
        BuiltinSpec(
            name="python_exec",
            description="Execute Python code locally (solo mode only — not sandboxed).",
            factory=_python_exec_factory,
        ),
        BuiltinSpec(
            name="http_get",
            description="HTTP GET a URL and return body text.",
            factory=_http_get_factory,
        ),
    ]
}


def list_builtins() -> list[dict[str, str]]:
    return [{"name": s.name, "description": s.description} for s in REGISTRY.values()]


async def builtin_descriptions(
    tool_names: Iterable[str], owner_id: str
) -> dict[str, str]:
    """Resolve LLM-facing descriptions for the given builtins from the prompt
    registry (per-owner override falling back to the global default)."""
    out: dict[str, str] = {}
    for name in set(tool_names):
        key = BUILTIN_DESC_KEYS.get(name)
        if key is None:
            continue
        out[name] = await get_prompt(key, owner_id)
    return out


def resolve_builtin_tools(
    assignments: list[tuple[str, dict[str, Any]]],
    descriptions: dict[str, str],
) -> list[BaseTool]:
    """Build tool instances for the assigned builtins.

    ``descriptions`` maps tool_name → LLM-facing description (from the prompt
    registry). A tool whose description is missing is skipped with no crash —
    same defensive posture as an unknown tool name.
    """
    tools: list[BaseTool] = []
    for tool_name, config in assignments:
        spec = REGISTRY.get(tool_name)
        if spec is None:
            # Unknown tool name — skip with a warning rather than crash the agent.
            continue
        description = descriptions.get(tool_name)
        if description is None:
            continue
        tools.append(spec.factory(config, description))
    return tools
