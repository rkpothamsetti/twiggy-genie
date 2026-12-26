"""Reading restaurants and menus. Search arrives in the next phase."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dish, Restaurant
from app.errors import AppError


async def get_restaurant_menu(
    db: AsyncSession, restaurant_id: str
) -> tuple[Restaurant, list[Dish]]:
    restaurant = await db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise AppError("NOT_FOUND", f"No restaurant with ID {restaurant_id}.", status=404)
    dishes = await db.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    )
    return restaurant, list(dishes)
