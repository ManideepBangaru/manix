"""Shared helpers for the Starlette routes."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from harness.app_config import current_app_config


def current_user_id(request: Request) -> str:
    """v1: solo mode — owner from app_settings. v2: NextAuth session lookup."""
    return request.headers.get("X-Harness-User") or current_app_config().owner_id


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
