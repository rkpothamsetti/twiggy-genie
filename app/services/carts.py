"""Reading a cart. Changing it arrives in the next phase, together with the guardrails."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Cart, CartItem, Dish


@dataclass(frozen=True)
class CartLine:
    dish: Dish
    quantity: int


async def get_cart(db: AsyncSession, user_id: uuid.UUID) -> tuple[str | None, list[CartLine]]:
    rows = await db.execute(
        select(Cart.restaurant_id, CartItem.quantity, Dish)
        .join(CartItem, CartItem.cart_id == Cart.id)
        .join(Dish, Dish.id == CartItem.dish_id)
        .where(Cart.user_id == user_id)
        .order_by(Dish.id)
    )
    found = rows.all()
    lines = [CartLine(dish, quantity) for _, quantity, dish in found]
    return (found[0][0] if found else None), lines
