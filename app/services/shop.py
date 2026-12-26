"""One function per action. REST and MCP both call these, so both follow the same rules."""

import uuid

from app import shapes
from app.config import Settings
from app.db.session import Database
from app.services import accounts, carts, catalogue, checkout, orders
from app.services.guardrails import Eater


class Shop:
    def __init__(self, settings: Settings, database: Database):
        self._settings = settings
        self._database = database
        self._menus = catalogue.CityMenus(database, settings.catalogue_cache_seconds)

    async def search(
        self, user_id: uuid.UUID, filters: catalogue.SearchFilters
    ) -> shapes.SearchOut:
        async with self._database.transaction() as db:
            profile = await accounts.get_profile(db, user_id)
        # The connection is returned first, so waiting for the menus never blocks the pool.
        menus = await self._menus.get(profile.city)
        return shapes.search_out(catalogue.search(self._settings, profile, menus, filters))

    async def menu(self, user_id: uuid.UUID, restaurant_id: str) -> shapes.MenuOut:
        async with self._database.transaction() as db:
            restaurant, dishes = await catalogue.get_restaurant_menu(db, restaurant_id)
            eater = Eater.of(await accounts.get_profile(db, user_id))
        return shapes.menu_out(restaurant, dishes, eater)

    async def cart(self, user_id: uuid.UUID) -> shapes.CartOut:
        async with self._database.transaction() as db:
            return shapes.cart_out(await carts.view(db, self._settings, user_id))

    async def change_cart(
        self,
        user_id: uuid.UUID,
        dish_id: str,
        quantity: int,
        mode: str = "add",
        replace_cart: bool = False,
        exclude_allergens: list[str] | None = None,
    ) -> shapes.CartOut:
        async with self._database.transaction() as db:
            await carts.change_item(
                db, user_id, dish_id, quantity, mode, replace_cart, exclude_allergens
            )
            cart = await carts.view(db, self._settings, user_id, exclude_allergens)
        return shapes.cart_out(cart)

    async def preview(
        self,
        user_id: uuid.UUID,
        max_total: int | None = None,
        exclude_allergens: list[str] | None = None,
    ) -> shapes.PreviewOut:
        async with self._database.transaction() as db:
            made = await checkout.preview(db, self._settings, user_id, max_total, exclude_allergens)
        return shapes.preview_out(made)

    async def place(self, user_id: uuid.UUID, confirmation_id: str) -> shapes.PlaceOrderOut:
        async with self._database.transaction() as db:
            result = await checkout.place(db, self._settings, user_id, confirmation_id)
            if isinstance(result, checkout.AskAgain):
                return shapes.ask_again_out(result)
            view = await orders.track(db, self._settings, user_id, result.order.id)
        return shapes.placed_out(view)

    async def track(self, user_id: uuid.UUID, order_id: uuid.UUID | None) -> shapes.OrderOut:
        async with self._database.transaction() as db:
            return shapes.order_out(await orders.track(db, self._settings, user_id, order_id))

    async def history(self, user_id: uuid.UUID) -> list[shapes.OrderOut]:
        async with self._database.transaction() as db:
            views = await orders.history(db, self._settings, user_id)
        return [shapes.order_out(view) for view in views]

    async def cancel(self, user_id: uuid.UUID, order_id: uuid.UUID) -> shapes.OrderOut:
        async with self._database.transaction() as db:
            return shapes.order_out(await orders.cancel(db, self._settings, user_id, order_id))
