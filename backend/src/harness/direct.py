"""Direct-to-agent chat: talk to one deepagent with no supervisor in the way.

The second graph registered in ``langgraph.json``. The supervisor is **fully
bypassed** — no router LLM call, no chitchat node, no ``emit_final`` wrapper —
so a direct turn costs exactly one specialist dispatch.

Three nodes, and the shape is dictated by HITL rather than by taste:

  1. **begin** — seals a ``call_id`` into state and opens the Activity Panel
     turn. It exists so the call_id survives a pause: ``invoke_subagent``
     requires an id that is stable across replays (it *is* the subagent's
     ``checkpoint_ns``), and a node that re-runs on resume cannot mint one.
     This mirrors how the supervisor seals call_ids into its plan.
  2. **dispatch** — resolves ``configurable.agent_id`` and runs the agent
     through the same ``_run_guarded`` the supervisor uses, so the deadline,
     fault isolation and interrupt bridge behave identically here.
  3. **emit** — appends the answer verbatim as one ``AIMessage`` and schedules
     post-turn memory extraction.

Why a separate graph rather than a ``force_agent`` flag on the supervisor: the
supervisor's state is plan-shaped (stages, stage_outputs, dependency splicing)
and none of it applies, so a bypass would leave every one of those channels
carrying a meaningless value on every direct turn.

Why not one-graph-plus-N-assistants, the more native LangGraph answer: it needs
an assistant row lifecycle-synced per agent on every create, rename and delete.
A thin second graph has no such bookkeeping.
"""

from __future__ import annotations

import operator
import time
import uuid
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Checkpointer

from harness.app_config import current_app_config
from harness.logging_setup import get_logger
from harness.subagent_factory import build_subagent
from harness.supervisor import (
    _dispatch_start,
    _dispatch_started_at,
    _failure_result,
    _now,
    _run_guarded,
    _schedule_post_turn_extract,
    finished_event,
)

log = get_logger(__name__)


class _DirectState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    #: Sealed once per turn by ``begin`` so it survives a HITL pause.
    call_id: str | None
    #: This turn's dispatch result, handed to ``emit``.
    result: dict[str, Any] | None
    activity_log: Annotated[list[dict[str, Any]], operator.add]


def _latest_user_text(messages: list[BaseMessage]) -> str:
    """The task for this turn: the newest human message, flattened."""
    for m in reversed(messages):
        if getattr(m, "type", None) != "human":
            continue
        raw = getattr(m, "content", "")
        if isinstance(raw, list):
            return "".join(
                str(p.get("text", ""))
                for p in raw
                if isinstance(p, dict) and p.get("type", "text") == "text"
            )
        return str(raw or "")
    return ""


def _emit_live(evt: dict[str, Any]) -> None:
    """Mirror an event to the live custom-event channel (best effort)."""
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
        if writer is not None:
            writer(evt)
    except Exception:  # pragma: no cover - not inside a streaming context
        pass


def build_direct_graph(*, checkpointer: Checkpointer = None) -> Any:
    """Compile the direct-agent graph.

    Deliberately **not** memoised per agent: the graph is agent-agnostic — it
    resolves ``agent_id`` from run config inside the node — so there is one
    shape to compile and nothing to invalidate when an agent is edited. The
    per-agent work still goes through ``build_subagent`` and its version-keyed
    cache.
    """

    async def begin_node(state: _DirectState) -> dict[str, Any]:
        # Writes once per turn. Re-running on resume would mint a new call_id
        # and orphan the paused subagent's checkpoint namespace.
        if state.get("call_id"):
            return {}
        # The frontend reducer opens a turn ONLY on `router_decided`, so a
        # direct turn emits one too — mode "direct", which the panel renders
        # like a delegate turn minus the routing rationale.
        return {
            "call_id": uuid.uuid4().hex,
            "result": None,
            "activity_log": [
                {"kind": "router_decided", "ts": _now(), "mode": "direct", "rationale": ""}
            ],
        }

    async def dispatch_node(state: _DirectState) -> dict[str, Any]:
        from langgraph.config import get_config

        parent_cfg: RunnableConfig = get_config() or {}  # type: ignore[assignment]
        configurable = dict(parent_cfg.get("configurable") or {})
        agent_id = str(configurable.get("agent_id") or "")
        call_id = state.get("call_id") or uuid.uuid4().hex
        task = _latest_user_text(list(state.get("messages") or []))

        started_evt: dict[str, Any] = {
            "kind": "subagent_started",
            "ts": _now(),
            "stage": 0,
            "call_id": call_id,
            "agent_name": "",
            "agent_id": agent_id,
            "task": task,
        }

        def _fail(reason: str, error: str, name: str = "agent") -> dict[str, Any]:
            result = _failure_result(name, agent_id, call_id, reason=reason, error=error)
            return {
                "result": result,
                "activity_log": [started_evt, finished_event(result, 0, 0)],
            }

        if not agent_id:
            # Only reachable by invoking the graph without config — a wiring
            # error, not something a user can cause from the UI.
            log.error("direct.missing_agent_id")
            return _fail("missing", "no agent_id in run config")

        try:
            build = await build_subagent(agent_id)
        except Exception as exc:
            # Deleted agent, or one whose model left the enabled catalog —
            # `build_chat_model` raises UnknownModelError by design.
            log.error("direct.build_failed", agent_id=agent_id, error=str(exc))
            return _fail("missing", f"{type(exc).__name__}: {str(exc)[:200]}")

        started_evt["agent_name"] = build.name

        # Emit once per call_id, not once per leg — this node re-runs from the
        # top on every HITL resume (same rule as the supervisor's dispatch).
        first_leg = call_id not in _dispatch_started_at
        t0 = _dispatch_start(call_id)
        if first_leg:
            _emit_live(started_evt)

        result = await _run_guarded(build, task, parent_cfg, call_id)
        duration_ms = int((time.monotonic() - t0) * 1000)
        _dispatch_started_at.pop(call_id, None)
        return {
            "result": result,
            "activity_log": [started_evt, finished_event(result, 0, duration_ms)],
        }

    async def emit_node(state: _DirectState) -> dict[str, Any]:
        from langgraph.config import get_config

        result = state.get("result") or {}
        content = result.get("content") or "(no response)"
        agent_name = result.get("agent_name") or "agent"
        msg_id = f"direct-{uuid.uuid4().hex}"

        try:
            cfg = get_config() or {}
            thread_id = (cfg.get("configurable") or {}).get("thread_id") or ""
        except Exception:  # pragma: no cover - only outside a graph
            thread_id = ""
        # Without this a direct thread would silently stop learning: extraction
        # is scheduled from chitchat_node and emit_final_node, neither of which
        # runs in this graph.
        _schedule_post_turn_extract(
            user_id=current_app_config().owner_id,
            thread_id=str(thread_id),
            messages=list(state.get("messages") or []),
        )

        return {
            # Verbatim — the same no-re-polish rule `emit_final` enforces.
            "messages": [
                AIMessage(
                    id=msg_id,
                    content=content,
                    additional_kwargs={
                        "source": "direct_agent",
                        "source_agent": agent_name,
                    },
                )
            ],
            "activity_log": [
                {
                    "kind": "final_emitted",
                    "ts": _now(),
                    "message_id": msg_id,
                    "mode": "direct",
                    "source_agents": [agent_name],
                }
            ],
        }

    g: StateGraph = StateGraph(_DirectState)
    g.add_node("begin", begin_node)
    g.add_node("dispatch", dispatch_node)
    g.add_node("emit", emit_node)
    g.add_edge(START, "begin")
    g.add_edge("begin", "dispatch")
    g.add_edge("dispatch", "emit")
    g.add_edge("emit", END)
    return g.compile(checkpointer=checkpointer)


async def make_direct_graph() -> Any:
    """Factory referenced by ``langgraph.json``.

    Zero-arg like the supervisor's: the graph reads ``agent_id`` from run config
    at node time, so it needs no factory-injected config and stays one compiled
    shape rather than one per agent.
    """
    return build_direct_graph()


__all__ = ["build_direct_graph", "make_direct_graph"]
