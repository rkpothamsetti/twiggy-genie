"""Users, profiles and tokens."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuthToken, Profile, User
from app.errors import AppError
from app.services.food_rules import CITY_CENTRES, normalise_allergens, normalise_city
from app.services.security import hash_password, hash_secret, new_secret, password_matches


@dataclass(frozen=True)
class ProfileInput:
    diet: str
    allergens: list[str]
    city: str
    budget: int | None = None
    address_text: str | None = None
    lat: float | None = None
    lng: float | None = None


@dataclass(frozen=True)
class Identity:
    user_id: uuid.UUID
    token_id: uuid.UUID
    kind: str
    expires_at: datetime


def apply_profile(profile: Profile, data: ProfileInput) -> Profile:
    city = normalise_city(data.city)
    tracked, unverified = normalise_allergens(data.allergens)
    centre_lat, centre_lng = CITY_CENTRES[city]
    profile.diet = data.diet
    profile.allergens = tracked
    profile.unverified_allergens = unverified
    profile.city = city
    profile.address_text = data.address_text
    profile.lat = centre_lat if data.lat is None else data.lat
    profile.lng = centre_lng if data.lng is None else data.lng
    if abs(profile.lat - centre_lat) > 0.5 or abs(profile.lng - centre_lng) > 0.5:
        raise AppError("INVALID_INPUT", f"That location is not in {city}.", status=422)
    profile.default_budget = data.budget
    return profile


async def sign_up(db: AsyncSession, email: str, password: str, data: ProfileInput) -> uuid.UUID:
    user = User(id=uuid.uuid4(), email=email.lower(), password_hash=await hash_password(password))
    profile = apply_profile(Profile(user_id=user.id), data)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        raise AppError("EMAIL_TAKEN", "An account with this email exists.", status=409) from error
    db.add(profile)
    return user.id


async def log_in(db: AsyncSession, email: str, password: str) -> uuid.UUID:
    user = await db.scalar(select(User).where(User.email == email.lower()))
    if not await password_matches(password, user.password_hash if user else None) or user is None:
        raise AppError("UNAUTHENTICATED", "Wrong email or password.", status=401)
    return user.id


async def google_user(db: AsyncSession, google_id: str, email: str) -> tuple[uuid.UUID, bool]:
    """Finds or creates the user. The second value says whether their food rules are known."""
    user = await db.scalar(select(User).where(User.google_id == google_id))
    if user is not None:
        return user.id, await db.get(Profile, user.id) is not None
    # Never join an account that has a password: we do not check email addresses at sign-up, so
    # a stranger may have made it and would still know that password.
    user = User(id=uuid.uuid4(), email=email, google_id=google_id)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        raise AppError("EMAIL_TAKEN", "An account with this email exists.", status=409) from error
    return user.id, False


async def finish_new_user(db: AsyncSession, secret: str, data: ProfileInput) -> uuid.UUID:
    """Saves the first food rules of a Google user. Their limited session works only once."""
    user_id = await db.scalar(
        update(AuthToken)
        .where(
            AuthToken.token_hash == hash_secret(secret),
            AuthToken.kind == "new",
            AuthToken.revoked_at.is_(None),
            AuthToken.expires_at > func.now(),
        )
        .values(revoked_at=func.now())
        .returning(AuthToken.user_id)
    )
    if user_id is None:
        raise AppError("UNAUTHENTICATED", "Please continue with Google again.", status=401)
    # Two tabs may both be here. The second one only changes the rules.
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    profile = await db.get(Profile, user_id) or Profile(user_id=user_id)
    db.add(apply_profile(profile, data))
    return user_id


async def create_eval_user(db: AsyncSession, data: ProfileInput) -> uuid.UUID:
    user = User(id=uuid.uuid4(), is_eval=True)
    profile = apply_profile(Profile(user_id=user.id), data)
    db.add(user)
    await db.flush()
    db.add(profile)
    return user.id


async def issue_token(db: AsyncSession, user_id: uuid.UUID, kind: str, life: timedelta) -> str:
    """Returns the secret once. Only its hash is saved."""
    secret = new_secret()
    db.add(
        AuthToken(
            token_hash=hash_secret(secret),
            user_id=user_id,
            kind=kind,
            expires_at=datetime.now(UTC) + life,
        )
    )
    return secret


async def identify(db: AsyncSession, secret: str) -> Identity | None:
    row = await db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_secret(secret),
            AuthToken.kind != "new",  # no food rules yet, so nothing may be ordered
            AuthToken.revoked_at.is_(None),
            AuthToken.expires_at > func.now(),
        )
    )
    return Identity(row.user_id, row.id, row.kind, row.expires_at) if row else None


async def list_tokens(db: AsyncSession, user_id: uuid.UUID) -> list[AuthToken]:
    query = (
        select(AuthToken)
        .where(
            AuthToken.user_id == user_id,
            AuthToken.kind == "mcp",
            AuthToken.revoked_at.is_(None),
            AuthToken.expires_at > func.now(),
        )
        .order_by(AuthToken.created_at.desc())
        .limit(100)
    )
    return list(await db.scalars(query))


async def revoke_token(db: AsyncSession, user_id: uuid.UUID, token_id: uuid.UUID) -> None:
    """The user_id condition means nobody can revoke, or even detect, another user's token."""
    result = await db.execute(
        update(AuthToken)
        .where(
            AuthToken.id == token_id,
            AuthToken.user_id == user_id,
            AuthToken.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
    if result.rowcount == 0:
        raise AppError("NOT_FOUND", "Token not found.", status=404)


async def get_profile(db: AsyncSession, user_id: uuid.UUID) -> Profile:
    profile = await db.get(Profile, user_id)
    if profile is None:
        raise AppError("NOT_FOUND", "Profile not found.", status=404)
    return profile
