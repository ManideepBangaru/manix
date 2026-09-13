"""Shared helpers for the Starlette routes."""

from __future__ import annotations

import json
import os
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from harness.app_config import current_app_config


def current_user_id(request: Request) -> str:
    """v1: solo mode — owner from app_settings. v2: NextAuth session lookup.

    ``X-Harness-User`` is honoured only when ``HARNESS_TRUST_USER_HEADER`` is
    set. It is a plain request header with nothing behind it, so while it was
    trusted unconditionally any page open in the browser could address another
    tenant's data simply by setting it — and every ownership check in the
    control plane, including the ten routes that just gained one, is only as
    strong as this function.

    The flag keeps the header available for local multi-user testing without
    leaving impersonation on by default. Real identity arrives with auth; this
    is a stopgap that fails closed.
    """
    if _trust_user_header():
        header = request.headers.get("X-Harness-User")
        if header:
            return header
    return current_app_config().owner_id


def _trust_user_header() -> bool:
    return os.environ.get("HARNESS_TRUST_USER_HEADER", "").lower() in ("1", "true", "yes")


class _Encoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        if isinstance(o, UUID):
            return str(o)
        if isinstance(o, datetime):
            return o.isoformat()
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, BaseModel):
            return o.model_dump(mode="json")
        return super().default(o)


def ok(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(json.loads(json.dumps(data, cls=_Encoder)), status_code=status)


def err(message: str, status: int = 400, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": message, **extra}, status_code=status)


async def parse_body(request: Request, model: type[BaseModel]) -> BaseModel | JSONResponse:
    try:
        raw = await request.json()
    except Exception:
        return err("invalid JSON body", 400)
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        return err("validation failed", 422, details=e.errors())
