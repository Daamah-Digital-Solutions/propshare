"""Consistent error envelope: {"error": {"code", "message", "details"}}.

This is the contract every later phase's endpoint returns on failure.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Domain error carrying a stable string code + HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        # an audit row to keep although the request fails (its own transaction): the keyword
        # arguments of ``write_audit``; never sent to the client
        self.audit: dict[str, Any] | None = None

    def __reduce__(self) -> tuple[Any, ...]:
        # rebuilt whole when it crosses to another process (a background download)
        return (_rebuild, (self.code, self.message, self.status_code, self.details, self.audit))


def _rebuild(
    code: str,
    message: str,
    status_code: int,
    details: dict[str, Any],
    audit: dict[str, Any] | None,
) -> AppError:
    err = AppError(code, message, status_code=status_code, details=details)
    err.audit = audit
    return err


def _envelope(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details or {}}}


async def _keep_audit(request: Request, row: dict[str, Any]) -> None:
    """Write a refused action's audit row in a transaction of its own (the request's own is
    rolled back). A failure here never changes the error the client gets."""
    from app.core.audit import write_audit
    from app.core.db import session_scope

    ip = request.client.host if request.client else None
    try:
        async with session_scope() as session:
            await write_audit(session, ip=ip, **row)
    except Exception:  # noqa: BLE001 - logged, the refusal still stands
        logger.exception("could not keep the audit row of a refused action")


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        if exc.audit is not None:
            await _keep_audit(request, exc.audit)
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope("HTTP_ERROR", str(exc.detail)),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # encoded first: a schema's own validator reports its ValueError inside the error's
        # context, which plain JSON cannot carry (the response would be a 500, not a 422)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_envelope(
                "VALIDATION_ERROR", "Request validation failed", jsonable_encoder(exc.errors())
            ),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # Never leak internals; later phases wire Sentry here.
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_envelope("INTERNAL_ERROR", "An unexpected error occurred"),
        )
