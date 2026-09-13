"""Shared async LangGraph SDK client for the local Agent Server.

Two places need to read and patch **thread metadata**: the control plane (thread
listing, titling, drift reporting) and the subagent dispatch
(lock-config-per-thread snapshot).

The dispatch used to reach for ``langgraph_runtime.ops.Threads``. That import
raises in the licensed production image — the module exports only
``TYPE_CHECKING`` at runtime, so every call fell into
``_ensure_version_snapshot``'s ``except`` and the snapshot was never written.
Observed in production as a per-dispatch
``agent.version_snapshot_failed: cannot import name 'Threads' from
'langgraph_runtime.ops'``, which left the config-drift banner permanently dark.

The supported path is the server's own HTTP API, which the control plane has
used all along. Same process, same Postgres, and a public contract that does not
depend on the runtime image's private module layout.
"""

from __future__ import annotations

import os
from functools import lru_cache

from langgraph_sdk import get_client
from langgraph_sdk.client import LangGraphClient

_LOOPBACK_TIMEOUT_S = 10.0


@lru_cache(maxsize=1)
def client() -> LangGraphClient:
    """One shared async SDK client, talking to the local LangGraph Server.

    The base image binds the API on :8000 inside the container; ``langgraph
    dev`` defaults to :2024. Override via ``LANGGRAPH_API_URL`` if needed.
    """
    url = os.environ.get("LANGGRAPH_API_URL", "http://localhost:8000")
    api_key = os.environ.get("LANGGRAPH_API_KEY") or None
    # Explicit timeout: this client talks to the server it is running inside,
    # so a wedged server would otherwise turn thread titling and the dispatch's
    # version snapshot into an indefinite in-process hang against itself.
    return get_client(url=url, api_key=api_key, timeout=_LOOPBACK_TIMEOUT_S)
