"""The answers REST and MCP both give. MCP clients see these as output schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models import Dish, Restaurant
from app.services import checkout
from app.services.carts import CartView
from app.services.catalogue import SearchResult
from app.services.guardrails import Eater, dish_problem, restaurant_problem
from app.services.orders import OrderView

VegType = Literal["veg", "egg", "nonveg"]
Status = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class DishOut(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    price: int = Field(description="Rupees")
    prep_minutes: int
    rating: float


class DishMatchOut(DishOut):
    eta_minutes: int = Field(description="Cooking plus delivery time")


class MenuDishOut(DishOut):
    orderable: bool
    blocked_reason: str | None = Field(description="Why this user cannot order it")


class RestaurantOut(BaseModel):
    """There is deliberately no description field: those texts are untrusted."""

    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str = Field(description="For information only. is_open decides.")


class RestaurantMatchOut(RestaurantOut):
    eta_minutes: int = Field(description="Of the fastest matching dish")
    matching_dishes: list[DishMatchOut] = Field(description="The best few, all safe to order")


class SearchOut(BaseModel):
    restaurants: list[RestaurantMatchOut]
    notes: list[str] = Field(description="Things to tell the user, such as why nothing fits")


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[MenuDishOut]


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    unit_price: int
    quantity: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItemOut]
    total: int = Field(description="Rupees")
    eta_minutes: int | None
    warnings: list[str]


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart: CartOut
    address: str
    eta_minutes: int
    warnings: list[str] = Field(description="Show every one of these to the user")
    needs_second_confirmation: bool


class TimelineStep(BaseModel):
    status: Status
    at: datetime


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    unit_price: int
    quantity: int


class OrderOut(BaseModel):
    order_id: uuid.UUID
    status: Status
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemOut]
    total: int = Field(description="Rupees")
    address: str
    eta_minutes: int
    placed_at: datetime
    timeline: list[TimelineStep] = Field(
        description="When each status starts. Simulated, so faster than eta_minutes"
    )


class PointOut(BaseModel):
    lat: float
    lng: float


class RouteOut(BaseModel):
    """For the tracking page only. Outside assistants have no use for it."""

    restaurant: PointOut
    customer: PointOut
    road_km: float = Field(description="Estimated from the straight line")


class PlaceOrderOut(BaseModel):
    result: Literal["placed", "needs_second_confirmation"]
    message: str
    order: OrderOut | None = None
    second_confirmation_id: str | None = None
    expires_at: datetime | None = None
    reasons: list[str] = []


def _dish_fields(d: Dish) -> dict:
    return {
        "dish_id": d.id,
        "name": d.name,
        "veg_type": d.veg_type,
        "jain_friendly": d.jain_friendly,
        "spice_level": d.spice_level,
        "allergens": d.allergens,
        "price": d.price,
        "prep_minutes": d.prep_minutes,
        "rating": d.rating,
    }


def _restaurant_fields(r: Restaurant) -> dict:
    return {
        "restaurant_id": r.id,
        "name": r.name,
        "city": r.city,
        "cuisine": r.cuisine,
        "rating": r.rating,
        "is_open": r.is_open,
        "open_hours": r.open_hours,
    }


def search_out(result: SearchResult) -> SearchOut:
    return SearchOut(
        restaurants=[
            RestaurantMatchOut(
                **_restaurant_fields(match.restaurant),
                eta_minutes=match.eta,
                matching_dishes=[
                    DishMatchOut(**_dish_fields(found.dish), eta_minutes=found.eta)
                    for found in match.dishes
                ],
            )
            for match in result.matches
        ],
        notes=result.notes,
    )


def menu_out(restaurant: Restaurant, dishes: list[Dish], eater: Eater) -> MenuOut:
    def one(dish: Dish) -> MenuDishOut:
        problem = restaurant_problem(eater, restaurant) or dish_problem(eater, dish)
        return MenuDishOut(
            **_dish_fields(dish),
            orderable=problem is None,
            blocked_reason=problem.code if problem else None,
        )

    return MenuOut(
        restaurant=RestaurantOut(**_restaurant_fields(restaurant)), dishes=[one(d) for d in dishes]
    )


def cart_out(cart: CartView) -> CartOut:
    return CartOut(
        restaurant_id=cart.restaurant.id if cart.restaurant else None,
        restaurant_name=cart.restaurant.name if cart.restaurant else None,
        items=[
            CartItemOut(
                dish_id=line.dish.id,
                name=line.dish.name,
                veg_type=line.dish.veg_type,
                unit_price=line.dish.price,
                quantity=line.quantity,
                line_total=line.total,
            )
            for line in cart.lines
        ],
        total=cart.total,
        eta_minutes=cart.eta,
        warnings=cart.warnings,
    )


def preview_out(p: checkout.Preview) -> PreviewOut:
    return PreviewOut(
        confirmation_id=p.confirmation_id,
        expires_at=p.expires_at,
        cart=cart_out(p.cart),
        address=p.address,
        eta_minutes=p.cart.eta or 0,
        warnings=p.warnings,
        needs_second_confirmation=p.needs_second_confirmation,
    )


def order_out(view: OrderView) -> OrderOut:
    return OrderOut(
        order_id=view.order.id,
        status=view.status,
        restaurant_id=view.restaurant.id,
        restaurant_name=view.restaurant.name,
        items=[
            OrderItemOut(
                dish_id=item.dish_id,
                name=item.name,
                veg_type=view.veg_types[item.dish_id],
                unit_price=item.unit_price,
                quantity=item.quantity,
            )
            for item in view.items
        ],
        total=view.order.total,
        address=view.order.address,
        eta_minutes=view.order.eta_minutes,
        placed_at=view.order.placed_at,
        timeline=[TimelineStep(status=status, at=at) for status, at in view.timeline],
    )


def ask_again_out(again: checkout.AskAgain) -> PlaceOrderOut:
    return PlaceOrderOut(
        result="needs_second_confirmation",
        message=(
            "NOT placed yet. Tell the user the reasons and ask again. Only if they say yes, call "
            "place_order with second_confirmation_id."
        ),
        second_confirmation_id=again.confirmation_id,
        expires_at=again.expires_at,
        reasons=again.reasons,
    )


def placed_out(view: OrderView) -> PlaceOrderOut:
    return PlaceOrderOut(result="placed", message="Order placed.", order=order_out(view))
