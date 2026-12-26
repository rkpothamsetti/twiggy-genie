"""Group orders: friends fill the host's cart together.

Everyone's diet and allergies apply to every dish, so all of it can be shared safely.
Only the host can preview and place, because the host pays and gives the address.
"""

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import GroupMember, GroupOrder, Profile
from app.errors import AppError
from app.services import carts
from app.services.guardrails import Eater

MAX_PEOPLE = 10
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L, which look alike


@dataclass(frozen=True)
class Table:
    """The people one cart is for. Without a group that is just the user."""

    host_id: uuid.UUID
    user_ids: list[uuid.UUID]
    group: GroupOrder | None


async def table_of(db: AsyncSession, user_id: uuid.UUID) -> Table:
    group = await db.scalar(
        select(GroupOrder)
        .join(GroupMember, GroupMember.group_id == GroupOrder.id)
        .where(GroupMember.user_id == user_id, GroupOrder.expires_at > func.now())
    )
    if group is None:
        return Table(user_id, [user_id], None)
    members = await db.scalars(select(GroupMember.user_id).where(GroupMember.group_id == group.id))
    return Table(group.host_id, sorted(members), group)


async def eater_of(
    db: AsyncSession, table: Table, extra_allergens: list[str] | None = None, lock: bool = False
) -> tuple[Profile, Eater]:
    """The host's profile, and one eater with the needs of everyone at the table."""
    query = select(Profile).where(Profile.user_id.in_(table.user_ids)).order_by(Profile.user_id)
    if lock:  # stops an allergy or address edit from slipping in midway
        query = query.with_for_update(read=True)
    profiles = {profile.user_id: profile for profile in await db.scalars(query)}
    host = profiles.pop(table.host_id)
    return host, Eater.of(host, extra_allergens).together_with(profiles.values())


async def lock_shared_cart(db: AsyncSession, user_id: uuid.UUID) -> Table:
    """Locks the cart this user is filling. Joining and leaving wait for the same lock."""
    table = await table_of(db, user_id)
    await carts.lock_cart(db, table.host_id)
    now = await table_of(db, user_id)
    if now.host_id != table.host_id:
        raise AppError("GROUP_CHANGED", "The group just changed. Please try again.", 409)
    return now


def only_host(table: Table, user_id: uuid.UUID) -> None:
    if table.host_id != user_id:
        raise AppError(
            "HOST_ONLY",
            "This is a group order. Only the person who started it can order. You can still add "
            "dishes.",
            status=403,
        )


async def start(db: AsyncSession, settings: Settings, user_id: uuid.UUID) -> None:
    await carts.lock_cart(db, user_id)
    if (await table_of(db, user_id)).group:
        raise AppError("IN_A_GROUP", "You are already in a group order.", status=409)
    await _forget_old(db, user_id)
    group = GroupOrder(
        id=uuid.uuid4(),
        host_id=user_id,
        code="".join(secrets.choice(LETTERS) for _ in range(8)),
        expires_at=datetime.now(UTC) + timedelta(hours=settings.group_hours),
    )
    db.add(group)
    await db.flush()
    db.add(GroupMember(user_id=user_id, group_id=group.id))
    await db.flush()


async def join(db: AsyncSession, user_id: uuid.UUID, code: str) -> None:
    if (await table_of(db, user_id)).group:
        raise AppError("IN_A_GROUP", "Leave your current group order first.", status=409)
    wanted = (GroupOrder.code == code.strip().upper(), GroupOrder.expires_at > func.now())
    host_id = await db.scalar(select(GroupOrder.host_id).where(*wanted))
    if host_id is not None:
        await carts.lock_cart(db, host_id)
    # Read again: it may have been closed while we waited for the lock.
    group = await db.scalar(select(GroupOrder).where(*wanted))
    if group is None:
        raise AppError("NOT_FOUND", "No open group has this code.", status=404)
    people = await db.scalar(
        select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id)
    )
    if people >= MAX_PEOPLE:
        raise AppError("GROUP_FULL", f"A group has at most {MAX_PEOPLE} people.", status=409)
    host, me = await db.get_one(Profile, group.host_id), await db.get_one(Profile, user_id)
    if host.city != me.city:
        raise AppError(
            "OUT_OF_DELIVERY_AREA", f"This group orders in {host.city}, not {me.city}.", status=409
        )
    await _forget_old(db, user_id)
    db.add(GroupMember(user_id=user_id, group_id=group.id))
    try:
        await db.flush()
    except IntegrityError as error:  # the same user joined twice at the same moment
        raise AppError("IN_A_GROUP", "You are already in a group order.", status=409) from error


async def leave(db: AsyncSession, user_id: uuid.UUID) -> None:
    """The host closes the group for everyone. Others only leave it."""
    table = await lock_shared_cart(db, user_id)
    if table.host_id == user_id:
        await close(db, user_id)
    else:
        await db.execute(delete(GroupMember).where(GroupMember.user_id == user_id))


async def close(db: AsyncSession, host_id: uuid.UUID) -> None:
    await db.execute(delete(GroupOrder).where(GroupOrder.host_id == host_id))


async def _forget_old(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Removes what is left of groups that expired."""
    await close(db, user_id)
    await db.execute(delete(GroupMember).where(GroupMember.user_id == user_id))
