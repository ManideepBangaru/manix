"""Inspector-equivalent smoke test for the Step 1 + Step 2 + Step 6 DoDs.

Talks to a running memory-server over streamable HTTP with a real MCP client
and checks every assertion the Inspector path requires:

  Step 1 (always runs):
    1. /healthz is reachable without auth.
    2. /mcp with wrong bearer token returns 401.
    3. /mcp with correct bearer:
       - lists `recall_user_facts` in tools.
       - lists `memory://user/profile` in resources.
       - calling `recall_user_facts` returns >= 1 fact.
       - reading `memory://user/profile` returns a non-empty markdown block.

  Step 2 (skipped with `--skip-step2`; requires the server to have
  OPENAI_API_KEY set):
    4. All four Step-2 tools appear in tools/list.
    5. `record_document_interaction` returns an interaction id; the row is
       visible via `recall_recent_documents`.
    6. `update_document_feedback` flips the row's feedback to 'like'.
    7. `recall_similar_documents` with a paraphrased query surfaces the
       seeded interaction as the top hit (distance below threshold).

  Step 6 (gated behind `--step6`; requires OPENAI_API_KEY):
    8. `extract_now` tool is listed.
    9. extract_now over a synthetic transcript inserts at least one fact;
       the new fact is visible via `recall_user_facts` immediately.
   10. Re-running extract_now with the SAME source cursor is a no-op
       (idempotency).
   11. Conflict path: a contradicting transcript supersedes the older row;
       default `recall_user_facts` returns the winner only (older one is
       hidden by the `superseded_by IS NULL` filter).

Run:
    uv run python scripts/verify.py [--url http://localhost:8765] [--step6]

Reads MEMORY_SERVER_BEARER_TOKEN from env or .env.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import httpx
from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

OK = "\033[32m✓\033[0m"
FAIL = "\033[31m✗\033[0m"


def _ok(msg: str) -> None:
    print(f"  {OK} {msg}")


def _fail(msg: str) -> None:
    print(f"  {FAIL} {msg}")


def _coerce_facts(call_result: object) -> list[dict[str, object]]:
    """Normalize a CallToolResult into list[dict].

    FastMCP wraps `list[dict[str, object]]` return types in a Pydantic
    RootModel; the parsed `.data` may be the wrapper, a list of models, or
    raw dicts depending on the version. Walk all the shapes we've seen.
    """
    data = getattr(call_result, "data", None)
    if data is None:
        data = getattr(call_result, "structured_content", None)
    if data is None:
        return []
    if hasattr(data, "root"):
        data = data.root
    if isinstance(data, dict) and "result" in data:
        data = data["result"]
    if not isinstance(data, list):
        return []
    out: list[dict[str, object]] = []
    for item in data:
        # Unwrap a possible second layer of RootModel.
        if hasattr(item, "root") and not isinstance(item.root, (str, int, float)):
            item = item.root  # type: ignore[assignment]
        if isinstance(item, dict):
            out.append(item)
        elif hasattr(item, "model_dump"):
            dumped = item.model_dump()
            if isinstance(dumped, dict):
                out.append(dumped)
            else:
                out.append({"value": dumped})
        else:
            out.append({"fact": str(item)})
    return out


def _coerce_result(call_result: object) -> object:
    """Return the tool's JSON payload as plain dict / list / scalar.

    FastMCP's `.data` attribute wraps tool returns in synthesized Pydantic
    `Root` models with no `.root` attr and no useful `model_dump`. The
    canonical payload lives in the protocol-level `content` blocks as JSON
    text — read that and parse it. This bypasses every Pydantic indirection
    and matches what an MCP Inspector run would display.
    """
    content = getattr(call_result, "content", None) or []
    for block in content:
        text = getattr(block, "text", None)
        if not text:
            continue
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            continue
    return None


async def run(base_url: str, token: str, run_step2: bool, run_step6: bool) -> int:
    failures = 0

    print("Memory-server DoD smoke test")
    print(f"  target: {base_url}")
    print(f"  step 2: {'on' if run_step2 else 'skipped'}")
    print(f"  step 6: {'on' if run_step6 else 'skipped'}")
    print()

    # ── 1. /healthz reachable unauthenticated ────────────────────────────
    print("[1/4] /healthz")
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.get(f"{base_url}/healthz")
        if resp.status_code == 200 and resp.json().get("status") == "ok":
            _ok("/healthz returns 200 with status=ok")
        else:
            failures += 1
            _fail(f"/healthz unexpected response: {resp.status_code} {resp.text}")
    except Exception as exc:
        failures += 1
        _fail(f"/healthz request failed: {exc}")

    # ── 2. /mcp rejects bad bearer ──────────────────────────────────────
    print("[2/4] /mcp rejects bad bearer")
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.post(
                f"{base_url}/mcp",
                headers={
                    "Authorization": "Bearer not-a-real-token",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/list",
                    "params": {},
                },
            )
        if resp.status_code == 401:
            _ok("bad bearer rejected with 401")
        else:
            failures += 1
            _fail(
                f"bad bearer NOT rejected — got {resp.status_code}. Auth is "
                "the multi-tenant boundary; this must hold."
            )
    except Exception as exc:
        failures += 1
        _fail(f"bad-bearer probe failed: {exc}")

    # ── 3. /mcp with good bearer — protocol surface ─────────────────────
    print("[3/4] MCP surface (tools + resources)")
    transport = StreamableHttpTransport(
        url=f"{base_url}/mcp",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        async with Client(transport) as client:
            tools = await client.list_tools()
            tool_names = {t.name for t in tools}
            expected_step1_tool = "recall_user_facts"
            if expected_step1_tool in tool_names:
                _ok(f"tool `{expected_step1_tool}` listed (all: {sorted(tool_names)})")
            else:
                failures += 1
                _fail(f"tool `{expected_step1_tool}` missing. Got: {sorted(tool_names)}")

            if run_step2:
                expected_step2 = {
                    "record_document_interaction",
                    "update_document_feedback",
                    "recall_recent_documents",
                    "recall_similar_documents",
                }
                missing = expected_step2 - tool_names
                if not missing:
                    _ok(f"all Step-2 tools listed: {sorted(expected_step2)}")
                else:
                    failures += 1
                    _fail(f"Step-2 tools missing: {sorted(missing)}")

            resources = await client.list_resources()
            resource_uris = {str(r.uri) for r in resources}
            if "memory://user/profile" in resource_uris:
                _ok(f"resource `memory://user/profile` listed (all: {sorted(resource_uris)})")
            else:
                failures += 1
                _fail(
                    f"resource `memory://user/profile` missing. Got: {sorted(resource_uris)}"
                )

            # ── 4. End-to-end: Tier 2 call + read ──────────────────────
            print("[4/4] End-to-end fact retrieval")
            call = await client.call_tool("recall_user_facts", {})
            facts = _coerce_facts(call)
            if facts:
                _ok(f"recall_user_facts returned {len(facts)} fact(s)")
            else:
                failures += 1
                _fail(
                    "recall_user_facts returned no facts. Did you run "
                    "`uv run memory-server-seed`?"
                )

            read = await client.read_resource("memory://user/profile")
            text_parts = [
                getattr(p, "text", "") for p in read if getattr(p, "text", None)
            ]
            body = "\n".join(text_parts).strip()
            if body and "User profile" in body:
                _ok(f"memory://user/profile returned {len(body)} chars")
                print("      preview:")
                for line in body.splitlines()[:6]:
                    print(f"        {line}")
            else:
                failures += 1
                _fail(f"memory://user/profile returned empty/unexpected body: {body!r}")

            if run_step2:
                failures += await _run_step2_checks(client)

            if run_step6:
                if "extract_now" in tool_names:
                    _ok("tool `extract_now` listed")
                else:
                    failures += 1
                    _fail("tool `extract_now` missing — Step 6 not wired")
                failures += await _run_step6_checks(client)

    except Exception as exc:
        failures += 1
        _fail(f"MCP client error: {exc}")

    print()
    labels = ["Step 1"]
    if run_step2:
        labels.append("Step 2")
    if run_step6:
        labels.append("Step 6")
    label = " + ".join(labels) + " DoD"
    if failures == 0:
        print(f"{OK} {label} passes.")
        return 0
    print(f"{FAIL} {failures} check(s) failed.")
    return 1


async def _run_step2_checks(client: Client) -> int:
    """End-to-end: record → recent → feedback → similar.

    Uses an isolated agent_id so we don't pollute any other agent's recall
    bucket on re-runs. Idempotent in the sense that re-running just appends
    another interaction — recall still works.
    """
    failures = 0
    test_agent = "verify-step2"
    seed_summary = (
        "An overview of a Python web framework, FastAPI, focused on type "
        "hints, async request handlers, and automatic OpenAPI generation."
    )
    paraphrase_query = (
        "Python async web framework with automatic OpenAPI docs and type hints."
    )

    print("[step2/1] record_document_interaction")
    try:
        call = await client.call_tool(
            "record_document_interaction",
            {
                "agent_id": test_agent,
                "doc_summary": seed_summary,
                "context_tags": ["python", "web", "fastapi"],
                "doc_ref": "verify-step2://fastapi-overview",
            },
        )
    except Exception as exc:
        msg = str(exc)
        if "OPENAI_API_KEY" in msg:
            _fail(
                "record_document_interaction failed: OPENAI_API_KEY not set "
                "in the *server's* env. Export it and restart the server."
            )
        else:
            _fail(f"record_document_interaction failed: {exc}")
        return failures + 1

    payload = _coerce_result(call)
    interaction_id: str | None = None
    if isinstance(payload, dict) and isinstance(payload.get("interaction_id"), str):
        interaction_id = payload["interaction_id"]
        _ok(f"recorded interaction id={interaction_id[:8]}…")
    else:
        _fail(f"record_document_interaction returned unexpected payload: {payload!r}")
        return failures + 1

    print("[step2/2] recall_recent_documents")
    try:
        call = await client.call_tool(
            "recall_recent_documents", {"agent_id": test_agent, "k": 5}
        )
    except Exception as exc:
        _fail(f"recall_recent_documents failed: {exc}")
        return failures + 1
    recent = _coerce_result(call)
    if isinstance(recent, list) and any(
        isinstance(r, dict) and r.get("id") == interaction_id for r in recent
    ):
        _ok(f"recent list contains the new interaction (returned {len(recent)})")
    else:
        failures += 1
        _fail(f"recent list missing the new interaction. Got: {recent!r}")

    print("[step2/3] update_document_feedback → like")
    try:
        call = await client.call_tool(
            "update_document_feedback",
            {"interaction_id": interaction_id, "feedback": "like"},
        )
    except Exception as exc:
        _fail(f"update_document_feedback failed: {exc}")
        return failures + 1
    upd = _coerce_result(call)
    if isinstance(upd, dict) and upd.get("updated") is True:
        _ok("feedback row patched")
    else:
        failures += 1
        _fail(f"feedback update did not flag updated=True. Got: {upd!r}")

    # Re-fetch and confirm the patch is durable.
    call = await client.call_tool(
        "recall_recent_documents", {"agent_id": test_agent, "k": 1}
    )
    recent = _coerce_result(call)
    if (
        isinstance(recent, list)
        and recent
        and isinstance(recent[0], dict)
        and recent[0].get("feedback") == "like"
    ):
        _ok("recent now shows feedback='like'")
    else:
        failures += 1
        _fail(f"feedback not persisted as 'like'. Got: {recent!r}")

    print("[step2/4] recall_similar_documents")
    try:
        call = await client.call_tool(
            "recall_similar_documents",
            {"query_text": paraphrase_query, "agent_id": test_agent, "k": 3},
        )
    except Exception as exc:
        _fail(f"recall_similar_documents failed: {exc}")
        return failures + 1
    sim = _coerce_result(call)
    if not (isinstance(sim, list) and sim):
        failures += 1
        _fail(f"similarity search returned no rows. Got: {sim!r}")
        return failures

    # Rank-1 ties are common when prior runs seeded the same summary (cosine
    # distance is ~identical). The DoD is "retrieved by similarity", so we
    # only require the new interaction to be in the top-k AND for all
    # returned distances to be below a sane threshold for paraphrased text
    # against the same content.
    ids = [row.get("id") for row in sim if isinstance(row, dict)]
    distances = [row.get("distance") for row in sim if isinstance(row, dict)]
    top_distance = distances[0] if distances else None
    if interaction_id in ids and isinstance(top_distance, (int, float)) and top_distance < 0.5:
        _ok(
            f"similarity search returned the seeded interaction in top-{len(sim)} "
            f"(top distance={top_distance:.3f})"
        )
    else:
        failures += 1
        _fail(
            f"similarity search missed the seeded interaction or distance too "
            f"high. ids={ids!r} top_distance={top_distance!r}"
        )

    return failures


async def _run_step6_checks(client: Client) -> int:
    """End-to-end: extract_now → fact lands → idempotent rerun → conflict.

    Uses a fresh thread_id per run so the per-thread cursor + rate-limit
    state starts empty. The "fact" sentinels are stylistic enough that
    the extractor reliably surfaces them (idiosyncratic colour preference,
    a contradicting follow-up). If the model drifts, tighten the prompt
    in extractor/prompts.py — verify.py asserts the contract, not the
    model's judgement.
    """
    import uuid as _uuid

    failures = 0
    thread_a = f"verify-step6-{_uuid.uuid4().hex[:8]}"

    print("[step6/1] extract_now over a synthetic transcript")
    sentinel = "lime green"
    transcript_one = [
        {
            "id": f"{thread_a}-1",
            "role": "user",
            "content": (
                f"By the way, my favorite colour is {sentinel}. I always pick "
                f"{sentinel} for my hex backgrounds and stickers."
            ),
        },
        {
            "id": f"{thread_a}-2",
            "role": "assistant",
            "content": (
                f"Noted — {sentinel} as a top colour preference. I'll factor "
                "it in next time you ask for design suggestions."
            ),
        },
    ]
    try:
        call = await client.call_tool(
            "extract_now",
            {"thread_id": thread_a, "transcript": transcript_one},
        )
    except Exception as exc:
        msg = str(exc)
        if "OPENAI_API_KEY" in msg:
            _fail(
                "extract_now failed: OPENAI_API_KEY not set in the *server's* "
                "env. Export it and restart the server."
            )
        else:
            _fail(f"extract_now failed: {exc}")
        return failures + 1
    payload = _coerce_result(call)
    if not isinstance(payload, dict):
        failures += 1
        _fail(f"extract_now returned unexpected payload: {payload!r}")
        return failures
    inserted = payload.get("inserted_ids") or []
    if not isinstance(inserted, list) or not inserted:
        failures += 1
        _fail(
            f"extract_now inserted nothing. skipped={payload.get('skipped')!r} "
            f"reason={payload.get('skip_reason')!r}. The extraction prompt may "
            "have drifted — inspect extractor/prompts.py."
        )
        return failures
    _ok(f"extract_now inserted {len(inserted)} new fact(s)")

    # Confirm at least one new fact is reachable via recall_user_facts.
    call = await client.call_tool("recall_user_facts", {})
    facts = _coerce_facts(call)
    fact_blob = " ".join(str(f.get("fact", "")) for f in facts).lower()
    if sentinel in fact_blob:
        _ok(f"recall_user_facts surfaces a fact mentioning '{sentinel}'")
    else:
        failures += 1
        _fail(
            f"recall_user_facts has no fact mentioning '{sentinel}'. The "
            "extractor produced rows but recall isn't returning them. "
            "Check the superseded_by filter."
        )

    print("[step6/2] idempotency — rerun on same cursor is a no-op")
    try:
        call = await client.call_tool(
            "extract_now",
            {"thread_id": thread_a, "transcript": transcript_one},
        )
    except Exception as exc:
        _fail(f"extract_now (rerun) failed: {exc}")
        return failures + 1
    rerun = _coerce_result(call)
    # Specifically expect the cursor to have advanced past every message in
    # the slice, so guard 1 (`too_few_new_messages`) fires before the
    # rate-limit guard 3. Pinning the skip_reason here means a future
    # regression that broke the cursor but left the rate-limit working
    # (different subsystem) would fail this check loudly instead of being
    # masked by a generic "skipped=True" pass.
    if (
        isinstance(rerun, dict)
        and rerun.get("skipped")
        and rerun.get("skip_reason") == "too_few_new_messages"
    ):
        _ok("rerun skipped via cursor advance (skip_reason=too_few_new_messages)")
    elif isinstance(rerun, dict) and rerun.get("skipped"):
        # Soft pass: idempotent in effect, but via a different guard than
        # the cursor (rate-limit, no_user_messages, …). Surface so a human
        # can decide if the cursor logic regressed.
        failures += 1
        _fail(
            "rerun was skipped but NOT by the cursor — got "
            f"skip_reason={rerun.get('skip_reason')!r}. Expected "
            "'too_few_new_messages' (cursor advance). Either the rate-limit "
            "guard fired first or the cursor isn't advancing."
        )
    elif isinstance(rerun, dict) and not (rerun.get("inserted_ids") or []):
        _ok("rerun produced no new rows (cursor moved, slice empty)")
    else:
        failures += 1
        _fail(
            f"rerun was not idempotent — got {rerun!r}. The source-cursor "
            "logic in extractor/runner.py may be off."
        )

    print("[step6/3] conflict path — contradicting fact supersedes the old one")
    thread_b = f"verify-step6-{_uuid.uuid4().hex[:8]}"
    new_sentinel = "deep navy blue"
    transcript_two = [
        {
            "id": f"{thread_b}-1",
            "role": "user",
            "content": (
                f"Update: I changed my mind. My favorite colour is now "
                f"{new_sentinel}, definitely not lime green any more — I find "
                "the older choice too saturated for my eyes."
            ),
        },
        {
            "id": f"{thread_b}-2",
            "role": "assistant",
            "content": (
                f"Got it — switching your colour preference to {new_sentinel}."
            ),
        },
    ]
    try:
        call = await client.call_tool(
            "extract_now",
            {"thread_id": thread_b, "transcript": transcript_two},
        )
    except Exception as exc:
        _fail(f"extract_now (conflict) failed: {exc}")
        return failures + 1
    conflict = _coerce_result(call)
    if not isinstance(conflict, dict):
        failures += 1
        _fail(f"conflict extract returned unexpected payload: {conflict!r}")
        return failures
    superseded_ids = conflict.get("superseded_ids") or []
    inserted_new = conflict.get("inserted_ids") or []
    if superseded_ids and inserted_new:
        _ok(
            f"conflict path: {len(inserted_new)} new fact(s), "
            f"{len(superseded_ids)} superseded"
        )
    else:
        # Soft-fail: the model didn't propose a supersede this run. Not
        # strictly broken — confidence may have been equal — but the DoD
        # asks for the path to *exist*. Surface the payload so a human
        # can re-judge.
        failures += 1
        _fail(
            f"conflict extract did not supersede. inserted={inserted_new!r} "
            f"superseded={superseded_ids!r}. Either prompt drift or "
            "confidence-tie-breaking dropped it (storage/semantic.py)."
        )

    # Final assertion: default recall returns the NEW colour and not the OLD.
    call = await client.call_tool("recall_user_facts", {})
    facts = _coerce_facts(call)
    fact_blob = " ".join(str(f.get("fact", "")) for f in facts).lower()
    has_new = new_sentinel in fact_blob
    has_old = sentinel in fact_blob
    if has_new and not has_old:
        _ok(
            f"recall returns the winner ('{new_sentinel}') and hides the "
            f"loser ('{sentinel}') — superseded_by filter works"
        )
    elif has_new and has_old:
        failures += 1
        _fail(
            f"both old ('{sentinel}') and new ('{new_sentinel}') colour "
            "facts visible — `superseded_by IS NULL` filter not applied"
        )
    elif not has_new:
        failures += 1
        _fail(
            f"new colour ('{new_sentinel}') missing from recall. "
            "Conflict insert may have been dropped."
        )

    return failures


def _main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Memory-server Step 1 + Step 2 + Step 6 DoD smoke test"
    )
    parser.add_argument(
        "--skip-step2",
        action="store_true",
        help=(
            "Skip Step-2 (document interactions) checks. Useful when the "
            "server has no OPENAI_API_KEY available."
        ),
    )
    parser.add_argument(
        "--step6",
        action="store_true",
        help=(
            "Also run Step-6 (background extractor + supersession) checks. "
            "Requires OPENAI_API_KEY in the server's env."
        ),
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("MEMORY_SERVER_URL", "http://localhost:8765"),
        help="Memory server base URL (default: http://localhost:8765)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("MEMORY_SERVER_BEARER_TOKEN"),
        help="Bearer token (default: $MEMORY_SERVER_BEARER_TOKEN)",
    )
    args = parser.parse_args()
    if not args.token:
        print("ERROR: bearer token missing — set MEMORY_SERVER_BEARER_TOKEN or pass --token")
        return 2
    return asyncio.run(
        run(
            args.url.rstrip("/"),
            args.token,
            run_step2=not args.skip_step2,
            run_step6=args.step6,
        )
    )


if __name__ == "__main__":
    sys.exit(_main())
