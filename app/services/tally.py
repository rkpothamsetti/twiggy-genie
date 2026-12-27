"""Counts that every copy of the app must share, such as today's AI bill."""

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Tally
from app.db.session import Database
from app.errors import AppError


def _today() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


async def add(database: Database, name: str, starts_at: datetime, amount: float) -> float:
    """Adds in one step, so two copies adding at the same moment both count."""
    query = insert(Tally).values(name=name, starts_at=starts_at, amount=amount)
    query = query.on_conflict_do_update(
        index_elements=["name", "starts_at"], set_={"amount": Tally.amount + query.excluded.amount}
    ).returning(Tally.amount)
    async with database.transaction() as db:
        return (await db.scalars(query)).one()


async def spend(database: Database, dollars: float) -> None:
    await add(database, "genie", _today(), dollars)


async def spent_today(database: Database) -> float:
    query = select(Tally.amount).where(Tally.name == "genie", Tally.starts_at == _today())
    async with database.transaction() as db:
        return await db.scalar(query) or 0.0


async def check_login(database: Database, email: str, limit: int) -> None:
    """Counts the attempt before the password is checked, in its own transaction, so it stays."""
    now = datetime.now(UTC)
    name = "login:" + hashlib.sha256(email.lower().encode()).hexdigest()
    tries = await add(database, name, now.replace(second=0, microsecond=0), 1)
    if tries == 1:  # a new minute for this email: a good moment to clean up
        async with database.transaction() as db:
            old = now - timedelta(days=1)
            await db.execute(
                delete(Tally).where(Tally.name.startswith("login:"), Tally.starts_at < old)
            )
    if tries > limit:
        wait = 60 - now.second
        raise AppError(
            "RATE_LIMITED", f"Too many requests. Try again in {wait} seconds.", 429, wait
        )
