"""Builtin tool catalog.

Frontend lists tools by name (``GET /tools/builtin``); per-agent assignment
stores names in ``agent_builtin_tools.tool_name``. At subagent build time we
resolve names to LangChain tool instances via :func:`resolve_builtin_tools`.

Adding a new builtin tool: register it under a stable ``tool_name`` here and
nothing else has to change — the form picks it up automatically.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field


@dataclass(frozen=True)
class BuiltinSpec:
    name: str
    description: str
    factory: Callable[[dict[str, Any]], BaseTool]


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


class _WebSearchArgs(BaseModel):
    query: str = Field(..., description="Search query string")
    max_results: int = Field(5, description="Number of results to return")


def _web_search_factory(_config: dict[str, Any]) -> BaseTool:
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
        description="Search the web. Returns a list of result snippets with URLs.",
        args_schema=_WebSearchArgs,
    )


class _PythonExecArgs(BaseModel):
    code: str = Field(..., description="Python source code to execute. Stdout is captured.")


def _python_exec_factory(_config: dict[str, Any]) -> BaseTool:
    """Sandbox-less local exec — same trust boundary as the rest of the agent.

    For v1 (solo mode, single-tenant) the agent already runs arbitrary code via
    MCP and tool calls; a separate sandbox would be theatre. Multi-tenant flip
    needs to swap this for a real sandbox (E2B / Modal / Daytona).
    """

    def _run(code: str) -> str:
        import io
        import contextlib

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
        description="Execute Python code locally. Captures stdout/stderr.",
        args_schema=_PythonExecArgs,
    )


class _HttpGetArgs(BaseModel):
    url: str = Field(..., description="HTTP(S) URL to fetch")


def _http_get_factory(_config: dict[str, Any]) -> BaseTool:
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
        description="Fetch a URL with HTTP GET. Returns up to 50k characters of body text.",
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


def resolve_builtin_tools(
    assignments: list[tuple[str, dict[str, Any]]],
) -> list[BaseTool]:
    tools: list[BaseTool] = []
    for tool_name, config in assignments:
        spec = REGISTRY.get(tool_name)
        if spec is None:
            # Unknown tool name — skip with a warning rather than crash the agent.
            continue
        tools.append(spec.factory(config))
    return tools
