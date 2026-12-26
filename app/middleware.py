"""Runs around every request: ID, size limit, origin check, security headers, one log line."""

import logging
import time
import uuid

from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("twiggy.requests")
MAX_API_BODY_BYTES = 64 * 1024
DOCS_PATHS = ("/docs", "/redoc")
DATABASE_TROUBLE = (DBAPIError, PoolTimeout, OSError)


class RequestGuard:
    def __init__(self, app: ASGIApp, allowed_origin: str, is_production: bool):
        self.app = app
        self.allowed_origin = allowed_origin
        self.is_production = is_production

    def _refusal(self, scope: Scope) -> JSONResponse | None:
        # /mcp has its own size and origin checks inside the MCP SDK.
        if not scope["path"].startswith("/api") or scope["method"] in ("GET", "HEAD"):
            return None
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is not None and origin != self.allowed_origin:
            return _error(403, "FORBIDDEN", "This website may not call Twiggy.")
        if "transfer-encoding" in headers:
            return _error(411, "INVALID_INPUT", "Content-Length is required.")
        length = headers.get("content-length", "0")
        if not length.isdecimal() or int(length) > MAX_API_BODY_BYTES:
            return _error(413, "INVALID_INPUT", "The request is too large.")
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:12]
        started = time.perf_counter()
        status = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Frame-Options"] = "DENY"
                if not scope["path"].startswith(DOCS_PATHS):
                    headers["Content-Security-Policy"] = (
                        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
                    )
                if scope["path"].startswith("/api"):
                    headers["Cache-Control"] = "no-store"
                if self.is_production:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        try:
            refusal = self._refusal(scope)
            await (refusal or self.app)(scope, receive, send_with_headers)
        finally:
            # Path only: no query string, headers or body, so no secrets reach the logs.
            log.info(
                "request_id=%s method=%s path=%r status=%s ms=%.0f",
                request_id,
                scope["method"],
                scope["path"],
                status,
                (time.perf_counter() - started) * 1000,
            )


class BusyWhenDatabaseIsDown:
    """/mcp checks tokens before any tool runs. If that check cannot reach the database, say so."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = False

        async def watch(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except DATABASE_TROUBLE as error:
            if started:
                raise
            log.error("database unavailable: %s", type(error).__name__)
            response = _error(503, "BUSY", "Twiggy is busy. Please try again.")
            response.headers["Retry-After"] = "2"
            await response(scope, receive, send)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
