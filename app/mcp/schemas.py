"""Typed answers of the 8 tools. MCP clients see these as output schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

VegType = Literal["veg", "egg", "nonveg"]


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


class RestaurantOut(BaseModel):
    """There is deliberately no description field: those texts are untrusted."""

    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str


class RestaurantMatch(RestaurantOut):
    eta_minutes: int
    matching_dishes: list[DishOut]


class SearchOut(BaseModel):
    restaurants: list[RestaurantMatch]


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None
    items: list[CartItemOut]
    total: int = Field(description="Rupees")


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart: CartOut
    address: str
    eta_minutes: int
    warnings: list[str]
    needs_second_confirmation: bool


class OrderOut(BaseModel):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    total: int
    eta_minutes: int
    placed_at: datetime


class PlaceOrderOut(BaseModel):
    result: Literal["placed", "needs_second_confirmation"]
    order: OrderOut | None = None
    second_confirmation_id: str | None = None
    message: str
