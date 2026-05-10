"""Builtin tool registry — resolution, missing names, basic invocation."""

from __future__ import annotations

from harness.tools.builtin import REGISTRY, list_builtins, resolve_builtin_tools


def test_registry_lists_expected_tools() -> None:
    names = {t["name"] for t in list_builtins()}
    assert {"web_search", "python_exec", "http_get"}.issubset(names)


def test_resolve_known_and_unknown() -> None:
    tools = resolve_builtin_tools(
        [("web_search", {}), ("nope-doesnt-exist", {}), ("python_exec", {})]
    )
    assert [t.name for t in tools] == ["web_search", "python_exec"]


def test_python_exec_runs() -> None:
    tool = REGISTRY["python_exec"].factory({})
    out = tool.invoke({"code": "print(2 + 2)"})
    assert "4" in out
