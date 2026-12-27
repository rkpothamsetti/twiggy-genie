"""Preview, then place. No order can exist without a confirmation ID made by a preview."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Confirmation, Order, OrderItem, Profile, Restaurant
from app.errors import AppError
from app.services import carts, groups
from app.services.addresses import address_of
from app.services.carts import CartLine, CartView
from app.services.delivery import eta_minutes, travel_minutes
from app.services.guardrails import Eater, dish_problem, restaurant_problem, unverified_warning
from app.services.security import hash_secret, new_secret


@dataclass(frozen=True)
class Checkout:
    """Everything that decides an order, read from the database at one moment."""

    profile: Profile
    eater: Eater
    restaurant: Restaurant | None
    lines: list[CartLine]

    @property
    def total(self) -> int:
        return sum(line.total for line in self.lines)

    @property
    def address(self) -> str:
        return address_of(self.profile)

    def fingerprint(self) -> str:
        """Changes if anything the user agreed to changes."""
        facts = {
            "restaurant": self.restaurant.id if self.restaurant else None,
            "items": [[line.dish.id, line.quantity, line.dish.price] for line in self.lines],
            "address": [self.address, self.profile.lat, self.profile.lng],
            "diets": sorted(self.eater.diets),
            "allergens": sorted(self.eater.allergens),
            "unverified": sorted(self.eater.unverified),
        }
        return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()

    def refuse_if_unsafe(self) -> Restaurant:
        if self.restaurant is None:
            raise AppError("CART_EMPTY", "The cart is empty. Add a dish first.", status=409)
        problems = [restaurant_problem(self.eater, self.restaurant)]
        problems += [dish_problem(self.eater, line.dish) for line in self.lines]
        for problem in problems:
            if problem:
                raise problem
        return self.restaurant

    def reasons_to_ask_twice(self, settings: Settings) -> list[str]:
        reasons = []
        if self.total > settings.second_confirmation_above:
            reasons.append(
                f"The total of ₹{self.total} is above ₹{settings.second_confirmation_above}."
            )
        budget = self.profile.default_budget
        if budget is not None and self.total > budget:
            reasons.append(f"The total of ₹{self.total} is above the user's ₹{budget} budget.")
        if warning := unverified_warning(self.eater):
            reasons.append(warning)
        return reasons


@dataclass(frozen=True)
class Preview:
    confirmation_id: str
    expires_at: datetime
    cart: CartView
    address: str
    warnings: list[str]
    needs_second_confirmation: bool


@dataclass(frozen=True)
class Placed:
    order: Order


@dataclass(frozen=True)
class AskAgain:
    confirmation_id: str
    expires_at: datetime
    reasons: list[str]


async def _read(db: AsyncSession, user_id: uuid.UUID, extra_allergens: list[str]) -> Checkout:
    table = await groups.table_of(db, user_id)
    groups.only_host(table, user_id)
    profile, eater = await groups.eater_of(db, table, extra_allergens, lock=True)
    restaurant, lines = await carts.read_lines(db, user_id)
    return Checkout(profile, eater, restaurant, lines)


async def _issue(
    db: AsyncSession,
    settings: Settings,
    user_id: uuid.UUID,
    checkout: Checkout,
    extra_allergens: list[str],
    stage: int,
) -> tuple[str, datetime]:
    """Cancels this user's older unused IDs and returns a new one. Only its hash is saved."""
    now = datetime.now(UTC)
    await db.execute(
        update(Confirmation)
        .where(
            Confirmation.user_id == user_id,
            Confirmation.used_at.is_(None),
            Confirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    secret = new_secret()
    expires_at = now + timedelta(minutes=settings.confirmation_minutes)
    db.add(
        Confirmation(
            id_hash=hash_secret(secret),
            user_id=user_id,
            cart_fingerprint=checkout.fingerprint(),
            snapshot={"extra_allergens": extra_allergens},
            total=checkout.total,
            stage=stage,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return secret, expires_at


async def preview(
    db: AsyncSession,
    settings: Settings,
    user_id: uuid.UUID,
    max_total: int | None = None,
    extra_allergens: list[str] | None = None,
) -> Preview:
    extra = extra_allergens or []
    await carts.lock_cart(db, user_id)
    checkout = await _read(db, user_id, extra)
    restaurant = checkout.refuse_if_unsafe()
    if max_total is not None and checkout.total > max_total:
        raise AppError(
            "OVER_STATED_LIMIT",
            f"The cart costs ₹{checkout.total}, above the user's limit of ₹{max_total}. "
            "Change the cart.",
            status=409,
        )
    secret, expires_at = await _issue(db, settings, user_id, checkout, extra, stage=1)
    reasons = checkout.reasons_to_ask_twice(settings)
    warnings = list(reasons)
    if checkout.profile.address_text is None:
        warnings.append(
            f"No address is saved, so this goes to: {checkout.address}. "
            "The user can choose an address on the Twiggy website."
        )
    travel = travel_minutes(settings, checkout.profile, restaurant)
    eta = eta_minutes(max(line.dish.prep_minutes for line in checkout.lines), travel)
    cart = CartView(restaurant, checkout.lines, eta, [])
    return Preview(secret, expires_at, cart, checkout.address, warnings, bool(reasons))


async def place(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, confirmation_id: str
) -> Placed | AskAgain:
    # This lock makes two simultaneous calls run one after the other: the second sees "used".
    cart = await carts.lock_cart(db, user_id)
    confirmation = await db.scalar(
        select(Confirmation)
        .where(
            Confirmation.id_hash == hash_secret(confirmation_id), Confirmation.user_id == user_id
        )
        .with_for_update()
    )
    if confirmation is None:
        raise _invalid("This confirmation_id is not valid.")
    if confirmation.used_at is not None:
        order_id = await db.scalar(select(Order.id).where(Order.confirmation_id == confirmation.id))
        raise AppError(
            "CONFIRMATION_ALREADY_USED",
            f"This confirmation_id already placed order {order_id}. No new order was made.",
            status=409,
        )
    if confirmation.invalidated_at is not None:
        raise _invalid("A newer confirmation_id replaced this one.")
    now = datetime.now(UTC)
    if confirmation.expires_at <= now:
        raise AppError(
            "CONFIRMATION_EXPIRED",
            "This confirmation_id is too old. Call preview_order again.",
            status=409,
        )
    extra = confirmation.snapshot["extra_allergens"]
    checkout = await _read(db, user_id, extra)
    if checkout.fingerprint() != confirmation.cart_fingerprint:
        raise _invalid("The cart, a price or the profile changed after the preview.")
    restaurant = checkout.refuse_if_unsafe()

    reasons = checkout.reasons_to_ask_twice(settings)
    if reasons and confirmation.stage == 1:
        secret, expires_at = await _issue(db, settings, user_id, checkout, extra, stage=2)
        return AskAgain(secret, expires_at, reasons)

    travel = travel_minutes(settings, checkout.profile, restaurant)
    order = Order(
        id=uuid.uuid4(),
        user_id=user_id,
        restaurant_id=restaurant.id,
        confirmation_id=confirmation.id,
        total=checkout.total,
        address=checkout.address,
        eta_minutes=eta_minutes(max(line.dish.prep_minutes for line in checkout.lines), travel),
        placed_at=now,
    )
    db.add(order)
    await db.flush()
    db.add_all(
        OrderItem(
            order_id=order.id,
            dish_id=line.dish.id,
            name=line.dish.name,
            unit_price=line.dish.price,
            quantity=line.quantity,
        )
        for line in checkout.lines
    )
    confirmation.used_at = now
    await carts.clear(db, cart)
    await groups.close(db, user_id)
    await db.flush()
    return Placed(order)


def _invalid(why: str) -> AppError:
    return AppError(
        "CONFIRMATION_INVALID",
        f"{why} No order was made. Call preview_order and show the user the new preview.",
        status=409,
    )
