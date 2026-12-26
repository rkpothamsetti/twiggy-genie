"""What a user usually orders, read from their real orders, never from what an AI remembers."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dish, Order, OrderItem, Restaurant


async def usual_dishes(db: AsyncSession, user_id: uuid.UUID, limit: int = 3) -> list[dict]:
    """Most often ordered first. Cancelled orders do not count."""
    times = func.count()
    rows = await db.execute(
        select(Dish, Restaurant.name, times)
        .join(OrderItem, OrderItem.dish_id == Dish.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(Order.user_id == user_id, Order.cancelled_at.is_(None))
        .group_by(Dish.id, Restaurant.name)
        .order_by(times.desc(), func.max(Order.placed_at).desc())
        .limit(limit)
    )
    return [
        {
            "dish_id": dish.id,
            "name": dish.name,
            "restaurant": restaurant,
            "spice_level": dish.spice_level,
            "times_ordered": count,
        }
        for dish, restaurant, count in rows
    ]
