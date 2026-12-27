"""REST routes. Each one checks limits, calls a service, and shapes the answer."""

import uuid
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.api.deps import (
    CurrentUser,
    DatabaseDep,
    LimiterDep,
    PageUser,
    SettingsDep,
    WebUser,
    client_ip,
    cookie_name,
)
from app.api.schemas import (
    AddressBody,
    AddressOut,
    EvalProfile,
    LoginBody,
    ProfileBody,
    ProfileOut,
    SignupBody,
    SpotOut,
    TokenInfo,
    TokenOut,
)
from app.config import Settings
from app.db.models import Profile
from app.services import accounts, addresses, tally

router = APIRouter()


def start_session(response: Response, settings: Settings, secret: str) -> None:
    response.set_cookie(
        cookie_name(settings),
        secret,
        max_age=settings.web_session_days * 86400,
        httponly=True,  # page scripts cannot read it
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )


def profile_out(profile: Profile) -> ProfileOut:
    return ProfileOut(
        diet=profile.diet,
        allergens=profile.allergens,
        unverified_allergens=profile.unverified_allergens,
        city=profile.city,
        address=profile.address_text,
        lat=profile.lat,
        lng=profile.lng,
        budget=profile.default_budget,
    )


def address_out(profile: Profile) -> AddressOut:
    spot = addresses.spot_of(profile)
    return AddressOut(
        city=profile.city,
        address=profile.address_text,
        spot=spot.id if spot else None,
        details=addresses.details_of(profile),
        spots=[SpotOut(id=s.id, name=s.name, area=s.area) for s in addresses.SPOTS[profile.city]],
    )


@router.get("/health", tags=["system"])
async def health(database: DatabaseDep) -> dict[str, str]:
    async with database.transaction() as db:
        await db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.post("/api/auth/signup", status_code=201, tags=["account"])
async def signup(
    body: SignupBody,
    request: Request,
    response: Response,
    settings: SettingsDep,
    database: DatabaseDep,
    limiter: LimiterDep,
) -> ProfileOut:
    limiter.check(f"signup:{client_ip(request)}", settings.signup_per_minute_ip)
    async with database.transaction() as db:
        user_id = await accounts.sign_up(
            db, body.email, body.password.get_secret_value(), body.profile.to_input()
        )
        life = timedelta(days=settings.web_session_days)
        secret = await accounts.issue_token(db, user_id, "web", life)
        await db.flush()
        profile = await accounts.get_profile(db, user_id)
    start_session(response, settings, secret)
    return profile_out(profile)


@router.post("/api/auth/login", status_code=204, tags=["account"])
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    settings: SettingsDep,
    database: DatabaseDep,
    limiter: LimiterDep,
) -> None:
    limiter.check(f"login-ip:{client_ip(request)}", settings.login_per_minute_ip)
    await tally.check_login(database, body.email, settings.login_per_minute_email)
    async with database.transaction() as db:
        user_id = await accounts.log_in(db, body.email, body.password.get_secret_value())
        life = timedelta(days=settings.web_session_days)
        secret = await accounts.issue_token(db, user_id, "web", life)
    start_session(response, settings, secret)


@router.post("/api/auth/logout", status_code=204, tags=["account"])
async def logout(
    user: WebUser, response: Response, settings: SettingsDep, database: DatabaseDep
) -> None:
    async with database.transaction() as db:
        await accounts.revoke_token(db, user.user_id, user.token_id)
    response.delete_cookie(
        cookie_name(settings), path="/", secure=settings.is_production, httponly=True
    )


@router.get("/api/profile", tags=["account"])
async def read_profile(user: CurrentUser, database: DatabaseDep) -> ProfileOut:
    async with database.transaction() as db:
        return profile_out(await accounts.get_profile(db, user.user_id))


@router.put("/api/profile", tags=["account"])
async def change_profile(body: ProfileBody, user: WebUser, database: DatabaseDep) -> ProfileOut:
    async with database.transaction() as db:
        profile = await accounts.get_profile(db, user.user_id)
        return profile_out(accounts.apply_profile(profile, body.to_input()))


@router.get("/api/address", tags=["account"])
async def read_address(user: PageUser, database: DatabaseDep) -> AddressOut:
    """The saved address, and the spots to choose from in the user's city."""
    async with database.transaction() as db:
        return address_out(await accounts.get_profile(db, user.user_id))


@router.put("/api/address", tags=["account"])
async def change_address(body: AddressBody, user: PageUser, database: DatabaseDep) -> AddressOut:
    async with database.transaction() as db:
        profile = await accounts.get_profile(db, user.user_id)
        addresses.save(profile, body.spot, body.details)
        return address_out(profile)


@router.post("/api/tokens", status_code=201, tags=["tokens"])
async def create_mcp_token(user: WebUser, settings: SettingsDep, database: DatabaseDep) -> TokenOut:
    """Create a token for Claude, Cursor or another MCP client. It is shown only once."""
    async with database.transaction() as db:
        life = timedelta(days=settings.mcp_token_days)
        return TokenOut(token=await accounts.issue_token(db, user.user_id, "mcp", life))


@router.get("/api/tokens", tags=["tokens"])
async def list_mcp_tokens(user: WebUser, database: DatabaseDep) -> list[TokenInfo]:
    async with database.transaction() as db:
        return [
            TokenInfo(id=t.id, created_at=t.created_at, expires_at=t.expires_at)
            for t in await accounts.list_tokens(db, user.user_id)
        ]


@router.delete("/api/tokens/{token_id}", status_code=204, tags=["tokens"])
async def revoke_mcp_token(token_id: uuid.UUID, user: WebUser, database: DatabaseDep) -> None:
    async with database.transaction() as db:
        await accounts.revoke_token(db, user.user_id, token_id)


@router.post("/api/eval/token", tags=["evaluation"])
async def eval_token(
    body: EvalProfile,
    request: Request,
    settings: SettingsDep,
    database: DatabaseDep,
    limiter: LimiterDep,
) -> TokenOut:
    """Create a fresh test user with this profile and return their MCP bearer token."""
    limiter.check(f"eval:{client_ip(request)}", settings.eval_token_per_minute_ip)
    async with database.transaction() as db:
        user_id = await accounts.create_eval_user(db, body.to_input())
        life = timedelta(days=settings.eval_token_days)
        return TokenOut(token=await accounts.issue_token(db, user_id, "eval", life))
