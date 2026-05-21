"""Inspector-equivalent smoke test for the Step 1 DoD.

Talks to a running memory-server over streamable HTTP with a real MCP client
and checks every assertion the Inspector path requires:

  1. /healthz is reachable without auth.
  2. /mcp with wrong bearer token returns 401.
  3. /mcp with correct bearer:
     - lists `recall_user_facts` in tools.
     - lists `memory://user/profile` in resources.
     - calling `recall_user_facts` returns >= 1 fact.
     - reading `memory://user/profile` returns a non-empty markdown block.

Run:
    uv run python scripts/verify.py [--url http://localhost:8765]

Reads MEMORY_SERVER_BEARER_TOKEN from env or .env.
"""

from __future__ import annotations

import argparse
import asyncio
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


async def run(base_url: str, token: str) -> int:
    failures = 0

    print("Step 1 DoD smoke test")
    print(f"  target: {base_url}")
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
            if "recall_user_facts" in tool_names:
                _ok(f"tool `recall_user_facts` listed (all: {sorted(tool_names)})")
            else:
                failures += 1
                _fail(f"tool `recall_user_facts` missing. Got: {sorted(tool_names)}")

            resources = await client.list_resources()
            resource_uris = {str(r.uri) for r in resources}
            if "memory://user/profile" in resource_uris:
                _ok(f"resource `memory://user/profile` listed (all: {sorted(resource_uris)})")
            else:
                failures += 1
                _fail(
                    f"resource `memory://user/profile` missing. Got: {sorted(resource_uris)}"
                )

            # ── 4. End-to-end: call + read ─────────────────────────────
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

    except Exception as exc:
        failures += 1
        _fail(f"MCP client error: {exc}")

    print()
    if failures == 0:
        print(f"{OK} Step 1 DoD passes.")
        return 0
    print(f"{FAIL} {failures} check(s) failed.")
    return 1


def _main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Memory-server Step 1 DoD smoke test")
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
    return asyncio.run(run(args.url.rstrip("/"), args.token))


if __name__ == "__main__":
    sys.exit(_main())
