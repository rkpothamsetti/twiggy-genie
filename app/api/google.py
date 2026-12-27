"""Continue with Google: out to Google, back again, and the food rules of a new user."""

from datetime import timedelta

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import DatabaseDep, LimiterDep, SettingsDep, client_ip, cookie_name
from app.api.routes import profile_out, start_session
from app.api.schemas import ProfileBody, ProfileOut
from app.errors import AppError
from app.services import accounts
from app.services.google import GoogleSignIn

router = APIRouter(tags=["account"])
MINUTES_AT_GOOGLE = 10
MINUTES_FOR_FOOD_RULES = 60


def google_of(request: Request) -> GoogleSignIn:
    return request.app.state.google


def ticket_cookie(settings: SettingsDep) -> str:
    return cookie_name(settings) + "_google"


@router.get("/api/auth/options")
async def options(request: Request) -> dict[str, bool]:
    """Which ways to log in work here."""
    return {"google": google_of(request).is_on}


@router.get("/api/auth/google", response_class=RedirectResponse)
async def go_to_google(
    request: Request, settings: SettingsDep, limiter: LimiterDep
) -> RedirectResponse:
    limiter.check(f"google:{client_ip(request)}", settings.login_per_minute_ip)
    ticket, address = google_of(request).start()
    response = RedirectResponse(address, 303)
    response.set_cookie(
        ticket_cookie(settings),
        ticket,
        max_age=MINUTES_AT_GOOGLE * 60,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/api/auth/google/callback", response_class=RedirectResponse)
async def back_from_google(
    request: Request,
    settings: SettingsDep,
    database: DatabaseDep,
    limiter: LimiterDep,
    code: str = "",
    state: str = "",
) -> RedirectResponse:
    """A person is looking at this answer, so problems go to our page and not to raw JSON."""
    ticket = request.cookies.get(ticket_cookie(settings), "")
    secret = None
    try:
        limiter.check(f"google-back:{client_ip(request)}", settings.login_per_minute_ip)
        if not code:
            raise AppError("GOOGLE_CANCELLED", "Google sign-in was cancelled.")
        person = await google_of(request).finish(ticket, state, code)
        async with database.transaction() as db:
            user_id, is_known = await accounts.google_user(db, person.google_id, person.email)
            kind, life = (
                ("web", timedelta(days=settings.web_session_days))
                if is_known
                else ("new", timedelta(minutes=MINUTES_FOR_FOOD_RULES))
            )
            secret = await accounts.issue_token(db, user_id, kind, life)
        page = "restaurants" if is_known else "food-rules"
    except AppError as error:
        page = {
            "GOOGLE_CANCELLED": "google-cancelled",
            "EMAIL_TAKEN": "google-email-taken",
        }.get(error.code, "google-failed")
    response = RedirectResponse(f"/#{page}", 303)
    response.delete_cookie(
        ticket_cookie(settings), path="/", secure=settings.is_production, httponly=True
    )
    if secret:
        start_session(response, settings, secret)
    return response


@router.post("/api/auth/google/profile", status_code=201)
async def first_food_rules(
    body: ProfileBody,
    request: Request,
    response: Response,
    settings: SettingsDep,
    database: DatabaseDep,
) -> ProfileOut:
    if "origin" not in request.headers:
        raise AppError("FORBIDDEN", "Missing Origin header.", status=403)
    limited = request.cookies.get(cookie_name(settings), "")
    async with database.transaction() as db:
        user_id = await accounts.finish_new_user(db, limited, body.to_input())
        life = timedelta(days=settings.web_session_days)
        secret = await accounts.issue_token(db, user_id, "web", life)
        await db.flush()
        profile = await accounts.get_profile(db, user_id)
    start_session(response, settings, secret)
    return profile_out(profile)
