"""Reading and changing a cart. Each user has one cart, holding one restaurant's dishes."""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Cart, CartItem, Dish, Restaurant
from app.errors import AppError
from app.services.accounts import get_profile
from app.services.delivery import eta_minutes, travel_minutes
from app.services.guardrails import Eater, dish_problem, restaurant_problem, unverified_warning

MAX_QUANTITY = 50


@dataclass(frozen=True)
class CartLine:
    dish: Dish
    quantity: int

    @property
    def total(self) -> int:
        return self.dish.price * self.quantity


@dataclass(frozen=True)
class CartView:
    restaurant: Restaurant | None
    lines: list[CartLine]
    eta: int | None
    warnings: list[str]

    @property
    def total(self) -> int:
        return sum(line.total for line in self.lines)


async def lock_cart(db: AsyncSession, user_id: uuid.UUID) -> Cart:
    """Makes this user's other cart and order requests wait until this one is finished."""
    await db.execute(
        insert(Cart)
        .values(id=uuid.uuid4(), user_id=user_id, version=1)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    return (await db.scalars(select(Cart).where(Cart.user_id == user_id).with_for_update())).one()


async def read_lines(
    db: AsyncSession, user_id: uuid.UUID
) -> tuple[Restaurant | None, list[CartLine]]:
    rows = (
        await db.execute(
            select(Restaurant, Dish, CartItem.quantity)
            .select_from(Cart)
            .join(CartItem, CartItem.cart_id == Cart.id)
            .join(Dish, Dish.id == CartItem.dish_id)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Cart.user_id == user_id)
            .order_by(Dish.id)
        )
    ).all()
    return (rows[0][0] if rows else None), [CartLine(dish, n) for _, dish, n in rows]


async def clear(db: AsyncSession, cart: Cart) -> None:
    await db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.version += 1


async def view(
    db: AsyncSession,
    settings: Settings,
    user_id: uuid.UUID,
    extra_allergens: list[str] | None = None,
) -> CartView:
    restaurant, lines = await read_lines(db, user_id)
    if restaurant is None:
        return CartView(None, [], None, [])
    profile = await get_profile(db, user_id)
    eater = Eater.of(profile, extra_allergens)
    # The profile or the restaurant may have changed since the dish was added.
    problems = [restaurant_problem(eater, restaurant)]
    problems += [dish_problem(eater, line.dish) for line in lines]
    warnings = [problem.message for problem in problems if problem]
    if warning := unverified_warning(eater):
        warnings.append(warning)
    slowest = max(line.dish.prep_minutes for line in lines)
    eta = eta_minutes(slowest, travel_minutes(settings, profile, restaurant))
    return CartView(restaurant, lines, eta, warnings)


async def change_item(
    db: AsyncSession,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int,
    mode: Literal["add", "set"] = "add",
    replace_cart: bool = False,
    extra_allergens: list[str] | None = None,
) -> None:
    cart = await lock_cart(db, user_id)
    item = await db.get(CartItem, (cart.id, dish_id))
    if quantity == 0:
        if mode == "add":
            raise AppError("INVALID_INPUT", "Adding 0 changes nothing. Use mode=set to remove.")
        if item is None:
            raise AppError("NOT_FOUND", f"{dish_id} is not in the cart.", status=404)
        await _remove(db, cart, item)
        return

    dish = await db.get(Dish, dish_id)
    if dish is None:
        raise AppError("NOT_FOUND", f"No dish with ID {dish_id}.", status=404)
    restaurant = await db.get_one(Restaurant, dish.restaurant_id)
    eater = Eater.of(await get_profile(db, user_id), extra_allergens)
    if problem := restaurant_problem(eater, restaurant) or dish_problem(eater, dish):
        raise problem

    if cart.restaurant_id not in (None, dish.restaurant_id):
        if not replace_cart:
            raise AppError(
                "CART_RESTAURANT_CONFLICT",
                f"The cart holds food from restaurant {cart.restaurant_id}. Ask the user, then "
                "use replace_cart=true to empty it first.",
                status=409,
            )
        await clear(db, cart)

    new_quantity = quantity + (item.quantity if item and mode == "add" else 0)
    if new_quantity > MAX_QUANTITY:
        raise AppError("INVALID_INPUT", f"At most {MAX_QUANTITY} of one dish.")
    if item is None:
        db.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=new_quantity))
    else:
        item.quantity = new_quantity
    cart.restaurant_id = dish.restaurant_id
    cart.version += 1
    await db.flush()


async def _remove(db: AsyncSession, cart: Cart, item: CartItem) -> None:
    await db.delete(item)
    await db.flush()
    cart.version += 1
    left = await db.scalar(select(CartItem.dish_id).where(CartItem.cart_id == cart.id).limit(1))
    if left is None:
        cart.restaurant_id = None
    await db.flush()
