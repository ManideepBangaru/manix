"""Build ``MultiServerMCPClient`` connection dicts with deadlines attached.

Two call sites need this — per-agent MCP servers (``subagent_factory``) and the
memory server (``memory_client``) — and both previously carried their own copy
of ``_detect_transport`` and neither set a timeout at all. Without one the MCP
SDK's default read timeout is **300 seconds**, so a hung server holds a turn for
five minutes and looks identical to a dead one from the user's chair.

The typing trap this centralises: ``streamable_http`` declares its timeouts as
``timedelta`` while ``sse`` declares them as ``float``
(``langchain_mcp_adapters.sessions``). Passing the wrong shape is not a type
error at runtime, it is a broken connection later.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any


def detect_transport(url: str) -> str:
    """SSE iff the URL ends in ``/sse``; streamable HTTP otherwise."""
    return "sse" if url.rstrip("/").endswith("/sse") else "streamable_http"


def build_connection(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float,
    read_timeout_s: float,
) -> dict[str, Any]:
    """One server's connection entry, with per-transport timeout types.

    ``timeout_s`` bounds establishing the connection; ``read_timeout_s`` bounds
    waiting for data on an open stream — that is the one that matters for a
    server which accepts the connection and then stalls.
    """
    transport = detect_transport(url)
    entry: dict[str, Any] = {"url": url, "transport": transport}
    if headers:
        entry["headers"] = headers
    if transport == "streamable_http":
        entry["timeout"] = timedelta(seconds=timeout_s)
        entry["sse_read_timeout"] = timedelta(seconds=read_timeout_s)
    else:
        entry["timeout"] = float(timeout_s)
        entry["sse_read_timeout"] = float(read_timeout_s)
    return entry
