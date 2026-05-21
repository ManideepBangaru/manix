# ADR-0005: Per-turn vs cumulative supervisor state channels

**Status:** accepted (amends v1.5 state model — `CLAUDE.md` v1.0 locked decisions)

## Context

The v1.5 supervisor (`backend/src/harness/supervisor.py`) is a custom `StateGraph` with a `_SupervisorState` TypedDict that exposes several channels:

| channel | original reducer | intent |
|---|---|---|
| `messages` | `add_messages` | conversation transcript (cumulative) |
| `plan` | overwrite | router's plan for the current turn |
| `stage_index` | overwrite | which stage the current turn is on |
| `stage_results` | `operator.add` | each `run_subagent` Send's result, used by `emit_final` |
| `stage_outputs` | `_merge_stage_outputs` (concat) | typed inter-stage outputs spliced into dependent stage tasks |
| `activity_log` | `operator.add` | append-only log feeding the frontend Activity Panel |

`operator.add` is append-only and has no reset path. The supervisor and all subagents share one `PostgresSaver` thread, so every channel survives across turns. That's correct for `messages` (the conversation history) but wrong for `stage_results` and `stage_outputs`, which are *per-turn working state*. The router's `stage_runner` → `run_subagent` → `emit_final` pipeline reads them as if they were freshly initialised each turn.

A bug surfaced in dogfooding: a turn-2 follow-up question after a turn-1 subagent delegation produced an assistant bubble containing both responses concatenated under `## <agent_name>` headers. Trace:

```
turn 1 ends → checkpoint persists stage_results = [r_turn1]
turn 2 starts → state rehydrates with [r_turn1]
router_node returns {"stage_results": []}   # operator.add: [r1] + [] = [r1] (no reset)
run_subagent_node returns {"stage_results": [r_turn2]}   # → [r1, r2]
emit_final_node sees 2 results → multi-section render (the bug)
```

A secondary bug — a prior-turn subagent row briefly appearing in the next turn's activity panel — came from the same modeling pattern bleeding into the frontend. `useActivityStream`'s custom-event buffer is deliberately never cleared (to preserve in-flight tool-call chips arriving before their `subagent_started` row), and the reducer only checked whether a `subagent_started` event's `call_id` already existed *in the live turn*. Residual events from a prior turn — whose `call_id` was already partitioned into the prior turn's draft — slipped past that check and created ghost rows in the new live turn.

## Decision

Split `_SupervisorState` channels explicitly into **per-turn** and **cumulative**:

- **Per-turn** (`stage_results`, `stage_outputs`): use a custom reducer that treats `None` on the right as a reset-to-empty signal. `router_node` is the single point that emits `None` for these channels at the start of every supervisor turn.
- **Cumulative** (`messages`, `activity_log`): keep append/merge semantics. They must survive page reload / time-travel / branch switch so the conversation transcript and prior turns' activity panels stay intact.

Concretely:

```python
def _reset_or_extend(left, right):
    if right is None:
        return []
    return [*(left or []), *right]

def _merge_stage_outputs(left, right):
    if right is None:
        return {}
    out = dict(left or {})
    for k, v in right.items():
        out[k] = [*(out.get(k, [])), *v]
    return out
```

```python
class _SupervisorState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    plan: dict[str, Any] | None
    stage_index: int
    stage_results: Annotated[list[dict[str, Any]] | None, _reset_or_extend]
    stage_outputs: Annotated[dict[int, list[dict[str, Any]]] | None, _merge_stage_outputs]
    activity_log: Annotated[list[dict[str, Any]], operator.add]
```

`router_node` returns `"stage_results": None, "stage_outputs": None` at the start of every turn.

Frontend (`activityReducer.ts`): the residual-events guard is widened from "is this call_id in the live turn?" to "is this call_id in *any* draft turn?" — `subagent_started` events whose call_id already belongs to a collapsed prior-turn draft are skipped, killing the ghost without losing in-flight tool-call coverage.

## Considered alternatives

- **Filter in `emit_final_node` only** (the surgical 1-line fix). Add `results = [r for r in results if r["call_id"] in order_key]` where `order_key` is already built from the current plan's call_ids. Fixes the user-visible concatenated bubble immediately. Rejected as the only fix because (a) `stage_results` and `stage_outputs` still grow unboundedly in every checkpoint across long threads, wasting storage and risking serialization size limits; (b) it doesn't address the ghost-row symptom; (c) future per-turn channels would inherit the same trap.
- **Use a sentinel object** (`_RESET = object()`) instead of `None` for the reset signal. Avoids overloading `None`, but breaks the TypedDict typing (`object` is not assignable to `list[...]`), forcing `# type: ignore` at every reset return site. Rejected — `| None` is the natural Pythonic widening and `None`-on-right was already a defined input to `_merge_stage_outputs`.
- **Make `activity_log` per-turn too.** Symmetric, but breaks cold-load: refreshing the chat would erase prior turns' activity panels because the channel only carries the current turn. The frontend reducer already partitions cumulative log entries on `router_decided` boundaries, so keeping `activity_log` cumulative is both correct and cheaper than designing a separate "prior-turns activity history" channel.
- **Clear `useActivityStream`'s `eventsRef` on the `isLoading` trailing edge.** Rejected by the existing comment in `useActivityStream.ts` — it loses tool-call chips whose `subagent_started` row arrives late. The reducer-level global call-id guard achieves the same effect (skipping stale residue) without dropping in-flight chips.

## Consequences

- The shape of working-state channels in the supervisor is now explicit: per-turn channels carry `| None` in their annotation; cumulative channels do not. Future channels added to `_SupervisorState` must choose deliberately. Adding a per-turn channel without wiring `router_node` to reset it will re-introduce the same class of bug.
- Checkpoint size grows only with `messages` and `activity_log`, not with subagent invocation count per turn — long threads no longer accumulate `stage_results` indefinitely.
- The frontend reducer's global call-id guard means a custom-event arriving genuinely-new (durable log not yet caught up) still creates a live row, but a custom-event whose call_id was already seen — *in any turn* — is treated as stale and ignored. That's strictly safe given that call_ids are `uuid4().hex` (collision-free).
- Tests: `_reset_or_extend` and the updated `_merge_stage_outputs` semantic are pinned by unit tests in `backend/tests/test_supervisor_query.py`. The ghost-row prevention path is pinned by `frontend/components/chat/__tests__/activityReducer.test.ts`.
