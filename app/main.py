"""Joins the parts into one app: REST routes, the home page and the MCP server."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.agent.genie import Genie
from app.agent.model import Model
from app.agent.providers import choose_model
from app.api.chat import router as chat_router
from app.api.food import router as food_router
from app.api.google import router as google_router
from app.api.group import router as group_router
from app.api.routes import router
from app.config import Settings, get_settings
from app.db.session import DATABASE_TROUBLE, Database
from app.errors import AppError
from app.mcp.server import build_mcp_app
from app.middleware import BusyWhenDatabaseIsDown, RequestGuard
from app.services.google import GoogleSignIn
from app.services.rate_limit import RateLimiter
from app.services.shop import Shop

log = logging.getLogger("twiggy")
WEB = Path(__file__).parent / "web"


def error_response(
    status: int, code: str, message: str, retry_after: int | None = None
) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers)


async def on_app_error(_: Request, error: AppError) -> JSONResponse:
    return error_response(error.status, error.code, error.message, error.retry_after)


async def on_invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
    # Name the field and the problem, but never repeat the value: it could be a password.
    problems = [
        f"{'.'.join(str(part) for part in problem['loc'][1:]) or 'body'}: {problem['msg']}"
        for problem in error.errors()
    ]
    return error_response(422, "INVALID_INPUT", "; ".join(problems))


async def on_database_trouble(_: Request, error: Exception) -> JSONResponse:
    log.error("database unavailable: %s", type(error).__name__)
    return error_response(503, "BUSY", "Twiggy is busy. Please try again.", retry_after=2)


def create_app(settings: Settings | None = None, model: Model | None = None) -> FastAPI:
    """Tests pass a scripted model. Otherwise the keys in the settings decide."""
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    database = Database(settings)
    limiter = RateLimiter()
    shop = Shop(settings, database)
    mcp_app = build_mcp_app(settings, database, limiter, shop)
    mcp_app.add_middleware(BusyWhenDatabaseIsDown)
    model = model or choose_model(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp_app.router.lifespan_context(mcp_app):
            yield
        await database.close()

    app = FastAPI(title="Twiggy", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.database = database
    app.state.limiter = limiter
    app.state.shop = shop
    app.state.google = GoogleSignIn(settings)
    app.state.genie = Genie(settings, database, mcp_app, model) if model else None
    app.add_middleware(
        RequestGuard,
        allowed_origin=settings.public_base_url,
        is_production=settings.is_production,
    )
    app.add_exception_handler(AppError, on_app_error)
    app.add_exception_handler(RequestValidationError, on_invalid_input)
    for trouble in DATABASE_TROUBLE:
        app.add_exception_handler(trouble, on_database_trouble)

    app.include_router(router)
    app.include_router(google_router)
    app.include_router(food_router)
    app.include_router(chat_router)
    app.include_router(group_router)

    @app.get("/", include_in_schema=False)
    async def home(request: Request) -> Response:
        # 127.0.0.1 is this computer too, but to a browser it is another website, so every login
        # there would be refused. Send people to the one address that works.
        same_computer = settings.public_base_url.replace("//localhost", "//127.0.0.1")
        opened = str(request.base_url).rstrip("/")
        if opened == same_computer != settings.public_base_url:
            return RedirectResponse(settings.public_base_url)
        return FileResponse(WEB / "index.html")

    app.mount("/static", StaticFiles(directory=WEB / "static"))

    # Last, because it receives every path that nothing above has claimed.
    app.mount("/", mcp_app)
    return app
