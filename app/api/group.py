"""Group orders on the website."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

from app.api.deps import DatabaseDep, LimiterDep, SettingsDep
from app.api.food import UserId
from app.services import groups

router = APIRouter()


class JoinBody(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9]{8}$")]


class GroupOut(BaseModel):
    code: str
    you_are_host: bool
    people: int
    diets: list[str]
    allergens: list[str]
    expires_at: datetime


async def _show(database: DatabaseDep, user: UserId) -> GroupOut | None:
    async with database.transaction() as db:
        table = await groups.table_of(db, user)
        if table.group is None:
            return None
        _, eater = await groups.eater_of(db, table)
        return GroupOut(
            code=table.group.code,
            you_are_host=table.host_id == user,
            people=len(table.user_ids),
            diets=sorted(eater.diets),
            allergens=sorted(eater.allergens | eater.unverified),
            expires_at=table.group.expires_at,
        )


@router.get("/api/group", tags=["group"])
async def show(user: UserId, database: DatabaseDep) -> GroupOut | None:
    """The group order you are in, or null."""
    return await _show(database, user)


@router.post("/api/group", status_code=201, tags=["group"])
async def start(user: UserId, settings: SettingsDep, database: DatabaseDep) -> GroupOut | None:
    """Start a group order. Share the code: friends who join fill your cart with you."""
    async with database.transaction() as db:
        await groups.start(db, settings, user)
    return await _show(database, user)


@router.post("/api/group/join", tags=["group"])
async def join(
    body: JoinBody, user: UserId, limiter: LimiterDep, database: DatabaseDep
) -> GroupOut | None:
    """From now on your diet and allergies apply to every dish in this group's cart."""
    limiter.check(f"join:{user}", 10)
    async with database.transaction() as db:
        await groups.join(db, user, body.code)
    return await _show(database, user)


@router.delete("/api/group", status_code=204, tags=["group"])
async def leave(user: UserId, database: DatabaseDep) -> None:
    """Leave the group. If you started it, it closes for everyone."""
    async with database.transaction() as db:
        await groups.leave(db, user)
