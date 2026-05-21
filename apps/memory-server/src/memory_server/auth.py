"""Bearer-token auth + owner_user_id derivation.

ADR-0001: the server derives `owner_user_id` from the token, never from a
tool argument. In v1 (solo mode) one configured token maps to one owner. In
v2 this becomes a token→user lookup.
"""

from __future__ import annotations

import hmac
from contextvars import ContextVar

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

from .config import Settings

# Per-request owner_user_id, set by the auth middleware and read by tools and
# resources. ContextVar gives us request-scoped state without threading
# argument through every call site.
_current_owner: ContextVar[str | None] = ContextVar("current_owner", default=None)


def current_owner_user_id() -> str:
    owner = _current_owner.get()
    if owner is None:
        # If this ever fires it means a tool or resource ran outside the
        # bearer-auth wrapper — a server-side wiring bug, not a client error.
        raise RuntimeError(
            "current_owner_user_id() called outside an authenticated MCP request."
        )
    return owner


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Reject any request that does not present the configured bearer token.

    Health-check paths (`/healthz`) are allowed through unauthenticated so
    Docker / Kubernetes probes don't need the token.
    """

    UNAUTHENTICATED_PATHS = frozenset({"/healthz"})

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        if request.url.path in self.UNAUTHENTICATED_PATHS:
            return await call_next(request)

        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            token, self._settings.bearer_token
        ):
            return JSONResponse(
                {"error": "unauthorized", "detail": "Valid bearer token required."},
                status_code=401,
            )

        # v1 solo-mode mapping. Stash on the ContextVar so tool/resource code
        # can read it without an explicit argument.
        token_ctx = _current_owner.set(self._settings.owner_user_id)
        try:
            return await call_next(request)
        finally:
            _current_owner.reset(token_ctx)
