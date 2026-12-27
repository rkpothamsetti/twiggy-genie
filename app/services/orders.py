"""Tracking and cancelling. The simulator works out the status from the time since placing."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Dish, Order, OrderItem, Restaurant
from app.errors import AppError


@dataclass(frozen=True)
class OrderView:
    order: Order
    restaurant: Restaurant
    items: list[OrderItem]
    veg_types: dict[str, str]  # by dish ID
    status: str
    timeline: list[tuple[str, datetime]]


def timeline_of(settings: Settings, placed_at: datetime) -> list[tuple[str, datetime]]:
    steps = (
        ("PLACED", 0),
        ("ACCEPTED", settings.accepted_after_seconds),
        ("PREPARING", settings.preparing_after_seconds),
        ("OUT_FOR_DELIVERY", settings.out_for_delivery_after_seconds),
        ("DELIVERED", settings.delivered_after_seconds),
    )
    return [(status, placed_at + timedelta(seconds=seconds)) for status, seconds in steps]


def status_of(settings: Settings, order: Order, now: datetime) -> str:
    """There is no background worker to crash: a restart loses nothing."""
    if order.cancelled_at is not None:
        return "CANCELLED"
    status = "PLACED"
    for name, starts_at in timeline_of(settings, order.placed_at):
        if now >= starts_at:
            status = name
    return status


async def _view(db: AsyncSession, settings: Settings, order: Order) -> OrderView:
    restaurant = await db.get_one(Restaurant, order.restaurant_id)
    found = await db.execute(
        select(OrderItem, Dish.veg_type)
        .join(Dish, Dish.id == OrderItem.dish_id)
        .where(OrderItem.order_id == order.id)
        .order_by(OrderItem.dish_id)
    )
    rows = found.all()
    veg_types = {item.dish_id: veg_type for item, veg_type in rows}
    timeline = timeline_of(settings, order.placed_at)
    if order.cancelled_at is not None:
        timeline = [step for step in timeline if step[1] <= order.cancelled_at]
        timeline.append(("CANCELLED", order.cancelled_at))
    status = status_of(settings, order, datetime.now(UTC))
    return OrderView(order, restaurant, [item for item, _ in rows], veg_types, status, timeline)


async def track(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, order_id: uuid.UUID | None = None
) -> OrderView:
    """Without an order_id, the user's latest order."""
    query = select(Order).where(Order.user_id == user_id)
    if order_id is not None:
        query = query.where(Order.id == order_id)
    order = await db.scalar(query.order_by(Order.placed_at.desc()).limit(1))
    if order is None:
        raise _not_found()
    return await _view(db, settings, order)


async def history(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, limit: int = 20
) -> list[OrderView]:
    found = await db.scalars(
        select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc()).limit(limit)
    )
    return [await _view(db, settings, order) for order in found.all()]


async def cancel(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, order_id: uuid.UUID
) -> OrderView:
    order = await db.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user_id).with_for_update()
    )
    if order is None:
        raise _not_found()
    now = datetime.now(UTC)
    status = status_of(settings, order, now)
    if status in ("PLACED", "ACCEPTED"):
        order.cancelled_at = now
        await db.flush()
    elif status != "CANCELLED":  # cancelling twice is harmless
        raise AppError(
            "CANNOT_CANCEL",
            f"The order is {status}. It can be cancelled only before the kitchen starts.",
            status=409,
        )
    return await _view(db, settings, order)


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "Order not found.", status=404)
