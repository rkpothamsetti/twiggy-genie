"""REST routes for food and orders. The website uses these; the rules live in the services."""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, LimiterDep, SettingsDep
from app.db.session import DATABASE_TROUBLE
from app.errors import AppError
from app.services.carts import MAX_QUANTITY
from app.services.catalogue import SearchFilters
from app.services.shop import Shop
from app.shapes import CartOut, MenuOut, OrderOut, PlaceOrderOut, PreviewOut, RouteOut, SearchOut

router = APIRouter()

Word = Annotated[str, Field(max_length=100)]
Words = Annotated[list[Word], Field(max_length=20)]
Rupees = Annotated[int, Field(gt=0, le=1_000_000)]
RestaurantId = Annotated[str, Field(pattern=r"^R\d{3}$")]
DishId = Annotated[str, Field(pattern=r"^D\d{4}$")]


def shop_of(request: Request) -> Shop:
    return request.app.state.shop


def limited_user(user: CurrentUser, settings: SettingsDep, limiter: LimiterDep) -> uuid.UUID:
    limiter.check(f"user:{user.user_id}", settings.calls_per_minute_user)
    return user.user_id


ShopDep = Annotated[Shop, Depends(shop_of)]
UserId = Annotated[uuid.UUID, Depends(limited_user)]


class SearchQuery(BaseModel):
    query: Word | None = None
    cuisine: Word | None = None
    veg_only: bool = False
    max_price: Rupees | None = None
    min_spice: Annotated[int, Field(ge=0, le=5)] | None = None
    max_spice: Annotated[int, Field(ge=0, le=5)] | None = None
    min_rating: Annotated[float, Field(ge=0, le=5)] | None = None
    max_eta_minutes: Annotated[int, Field(gt=0, le=300)] | None = None
    exclude_allergens: Words = []
    limit: Annotated[int, Field(ge=1, le=20)] = 5


class CartChange(BaseModel):
    quantity: int = Field(ge=0, le=MAX_QUANTITY)
    mode: Literal["add", "set"] = "set"
    replace_cart: bool = False
    exclude_allergens: Words = []


class PreviewBody(BaseModel):
    max_total: Rupees | None = None
    exclude_allergens: Words = []


class PlaceBody(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=100)


@router.get("/api/restaurants", tags=["food"])
async def search(
    filters: Annotated[SearchQuery, Query()], user: UserId, shop: ShopDep
) -> SearchOut:
    return await shop.search(user, SearchFilters(**filters.model_dump()))


@router.get("/api/restaurants/{restaurant_id}/menu", tags=["food"])
async def menu(restaurant_id: RestaurantId, user: UserId, shop: ShopDep) -> MenuOut:
    return await shop.menu(user, restaurant_id)


@router.get("/api/cart", tags=["cart"])
async def view_cart(user: UserId, shop: ShopDep) -> CartOut:
    return await shop.cart(user)


@router.put("/api/cart/items/{dish_id}", tags=["cart"])
async def change_cart(dish_id: DishId, body: CartChange, user: UserId, shop: ShopDep) -> CartOut:
    """Quantity 0 with mode "set" removes the dish."""
    return await shop.change_cart(user, dish_id, **body.model_dump())


@router.post("/api/orders/preview", tags=["orders"])
async def preview(body: PreviewBody, user: UserId, shop: ShopDep) -> PreviewOut:
    return await shop.preview(user, body.max_total, body.exclude_allergens)


@router.post("/api/orders", tags=["orders"])
async def place(body: PlaceBody, user: UserId, shop: ShopDep) -> PlaceOrderOut:
    return await shop.place(user, body.confirmation_id)


@router.get("/api/orders", tags=["orders"])
async def history(user: UserId, shop: ShopDep) -> list[OrderOut]:
    """The user's latest 20 orders."""
    return await shop.history(user)


@router.get("/api/orders/{order_id}", tags=["orders"])
async def track(order_id: uuid.UUID, user: UserId, shop: ShopDep) -> OrderOut:
    return await shop.track(user, order_id)


@router.get("/api/orders/{order_id}/route", tags=["orders"])
async def route(order_id: uuid.UUID, user: UserId, shop: ShopDep) -> RouteOut:
    """The two ends of the ride, for the map."""
    return await shop.route(user, order_id)


@router.get("/api/orders/{order_id}/live", tags=["orders"], response_class=StreamingResponse)
async def live(
    order_id: uuid.UUID,
    user: UserId,
    shop: ShopDep,
    settings: SettingsDep,
    limiter: LimiterDep,
) -> StreamingResponse:
    """Server-sent events: one "order" event now and one at every change, until it is over."""
    limiter.check(f"live:{user}", 20)
    first = await shop.track(user, order_id)  # refuses before the stream starts

    async def events() -> AsyncIterator[str]:
        order, sent, quiet_since = first, None, time.monotonic()
        # Every order ends by itself, so no stream can stay open for ever.
        while True:
            if order.status != sent:
                yield f"event: order\ndata: {order.model_dump_json()}\n\n"
                sent, quiet_since = order.status, time.monotonic()
            elif time.monotonic() - quiet_since > 15:
                yield ": still here\n\n"  # stops proxies from closing a quiet connection
                quiet_since = time.monotonic()
            if order.status in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(settings.tracking_check_seconds)
            try:
                order = await shop.track(user, order_id)
            except (AppError, *DATABASE_TROUBLE):
                return  # the page connects again

    return StreamingResponse(events(), media_type="text/event-stream")


@router.post("/api/orders/{order_id}/cancel", tags=["orders"])
async def cancel(order_id: uuid.UUID, user: UserId, shop: ShopDep) -> OrderOut:
    return await shop.cancel(user, order_id)
