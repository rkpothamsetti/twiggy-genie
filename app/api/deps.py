"""Shared steps that run before a route: find the settings, the database and the user."""

from typing import Annotated

from fastapi import Depends, Request

from app.config import Settings
from app.db.session import Database
from app.errors import AppError
from app.services.accounts import Identity, identify
from app.services.rate_limit import RateLimiter


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def database_of(request: Request) -> Database:
    return request.app.state.database


def limiter_of(request: Request) -> RateLimiter:
    return request.app.state.limiter


SettingsDep = Annotated[Settings, Depends(settings_of)]
DatabaseDep = Annotated[Database, Depends(database_of)]
LimiterDep = Annotated[RateLimiter, Depends(limiter_of)]


def cookie_name(settings: Settings) -> str:
    # Browsers refuse a __Host- cookie unless it is Secure and belongs to this exact site.
    return "__Host-twiggy" if settings.is_production else "twiggy_session"


def client_ip(request: Request) -> str:
    # Vercel writes this header itself, so a caller cannot fake it. Elsewhere anybody could.
    if request.app.state.settings.vercel and (ip := request.headers.get("x-real-ip")):
        return ip
    return request.client.host if request.client else "unknown"


async def current_identity(
    request: Request, settings: SettingsDep, database: DatabaseDep
) -> Identity:
    scheme, _, secret = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not secret:
        secret = request.cookies.get(cookie_name(settings), "")
        # Browsers attach cookies automatically, so prove the request came from our own page.
        if secret and request.method not in ("GET", "HEAD") and "origin" not in request.headers:
            raise AppError("FORBIDDEN", "Missing Origin header.", status=403)
    identity = None
    if secret:
        async with database.transaction() as db:
            identity = await identify(db, secret.strip())
    if identity is None:
        raise AppError("UNAUTHENTICATED", "Please log in.", status=401)
    return identity


CurrentUser = Annotated[Identity, Depends(current_identity)]


async def web_identity(identity: CurrentUser) -> Identity:
    """For account management: an assistant's token must not be able to create more tokens."""
    if identity.kind != "web":
        raise AppError("FORBIDDEN", "Log in on the website to do this.", status=403)
    return identity


WebUser = Annotated[Identity, Depends(web_identity)]


async def page_identity(identity: CurrentUser) -> Identity:
    """Members and test users on the website. An assistant must not redirect somebody's food."""
    if identity.kind == "mcp":
        raise AppError("FORBIDDEN", "Change the address on the Twiggy website.", status=403)
    return identity


PageUser = Annotated[Identity, Depends(page_identity)]
