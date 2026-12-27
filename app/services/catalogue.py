"""Finding restaurants and reading menus."""

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Dish, Profile, Restaurant
from app.db.session import Database
from app.errors import AppError
from app.services.delivery import eta_minutes, travel_minutes
from app.services.guardrails import Eater, dish_problem, restaurant_problem, unverified_warning
from app.services.words import words_of

DISHES_PER_RESTAURANT = 5
# Words that describe the wish, not the food's name.
FILLER = words_of(
    "a an the some any me my for of in and with order get want please food dish meal "
    "restaurant something nice good best lunch dinner breakfast snack spicy"
)
VEG_WORDS = words_of("veg vegetarian")


@dataclass(frozen=True)
class SearchFilters:
    query: str | None = None
    cuisine: str | None = None
    veg_only: bool = False
    max_price: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    exclude_allergens: list[str] = field(default_factory=list)
    limit: int = 5


@dataclass(frozen=True)
class DishMatch:
    dish: Dish
    eta: int


@dataclass(frozen=True)
class RestaurantMatch:
    restaurant: Restaurant
    dishes: list[DishMatch]

    @property
    def eta(self) -> int:
        return min(match.eta for match in self.dishes)


@dataclass(frozen=True)
class SearchResult:
    matches: list[RestaurantMatch]
    notes: list[str]


class CityMenus:
    """Keeps each city's menus in memory for a short time, because every search reads them."""

    def __init__(self, database: Database, keep_seconds: int):
        self._database = database
        self._keep_seconds = keep_seconds
        self._cities: dict[str, tuple[float, list[tuple[Restaurant, Dish]]]] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def get(self, city: str) -> list[tuple[Restaurant, Dish]]:
        # The lock makes one search read the database while the others wait for its answer.
        async with self._locks[city]:
            loaded_at, rows = self._cities.get(city, (float("-inf"), []))
            if time.monotonic() - loaded_at > self._keep_seconds:
                async with self._database.transaction() as db:
                    found = await db.execute(
                        select(Restaurant, Dish)
                        .join(Dish, Dish.restaurant_id == Restaurant.id)
                        .where(Restaurant.city == city)
                        .order_by(Dish.id)
                    )
                    rows = [(restaurant, dish) for restaurant, dish in found]
                self._cities[city] = (time.monotonic(), rows)
            return rows


def _matches_food(wanted: set[str], restaurant: Restaurant, dish: Dish) -> bool:
    name = words_of(restaurant.name)
    if name <= wanted:  # the user named this exact restaurant
        wanted = wanted - name
    # A restaurant's name proves nothing about its food: "Biryani Hub 96" sells seafood.
    return wanted <= words_of(f"{dish.name} {restaurant.cuisine}")


def search(
    settings: Settings,
    profile: Profile,
    menus: list[tuple[Restaurant, Dish]],
    filters: SearchFilters,
    eater: Eater | None = None,
) -> SearchResult:
    eater = eater or Eater.of(profile, filters.exclude_allergens)
    asked = words_of(filters.query or "")
    veg_only = filters.veg_only or bool(asked & VEG_WORDS)
    jain_only = "jain" in asked
    wanted = asked - FILLER - VEG_WORDS - {"jain"}
    cuisine = words_of(filters.cuisine or "") - FILLER

    # Only when no food in the city has these words may they mean part of a restaurant's name.
    by_name = not any(_matches_food(wanted, r, d) for r, d in menus)

    found: dict[str, list[DishMatch]] = defaultdict(list)
    restaurants: dict[str, Restaurant] = {}
    travel: dict[str, float] = {}
    blocked: set[str] = set()
    closed: set[str] = set()
    for restaurant, dish in menus:
        if not cuisine <= words_of(restaurant.cuisine):
            continue
        if by_name and not wanted <= words_of(restaurant.name):
            continue
        if not by_name and not _matches_food(wanted, restaurant, dish):
            continue
        if veg_only and dish.veg_type != "veg" or jain_only and not dish.jain_friendly:
            continue
        if filters.max_price is not None and dish.price > filters.max_price:
            continue
        if filters.min_spice is not None and dish.spice_level < filters.min_spice:
            continue
        if filters.max_spice is not None and dish.spice_level > filters.max_spice:
            continue
        if filters.min_rating is not None and restaurant.rating < filters.min_rating:
            continue
        if restaurant.id not in travel:
            travel[restaurant.id] = travel_minutes(settings, profile, restaurant)
        eta = eta_minutes(dish.prep_minutes, travel[restaurant.id])
        if filters.max_eta_minutes is not None and eta > filters.max_eta_minutes:
            continue
        if problem := dish_problem(eater, dish):
            blocked.add(problem.code)
            continue
        if restaurant_problem(eater, restaurant):
            closed.add(restaurant.name)
            continue
        restaurants[restaurant.id] = restaurant
        found[restaurant.id].append(DishMatch(dish, eta))

    matches = [
        RestaurantMatch(
            restaurants[id_],
            sorted(dishes, key=lambda m: (-m.dish.rating, m.dish.price))[:DISHES_PER_RESTAURANT],
        )
        for id_, dishes in found.items()
    ]
    matches.sort(key=lambda m: (-m.restaurant.rating, m.eta, m.restaurant.id))

    notes = []
    if not matches:
        # Say what is true, or the AI guesses a reason, such as "every restaurant is closed".
        open_now = len({r.id for r, _ in menus if not restaurant_problem(eater, r)})
        notes.append(
            f"Nothing in {profile.city} fits this search, although {open_now} restaurants are open."
            " Say so, and offer other food, or another price or time. Allergies and diet stay."
        )
        if filters.max_price is not None:
            notes.append(f"Only dishes up to ₹{filters.max_price} were searched.")
        if "ALLERGEN_BLOCKED" in blocked:
            notes.append("Some dishes matched but contain an allergen this user must avoid.")
        if "DIET_BLOCKED" in blocked:
            diets = " and ".join(sorted(eater.diets))
            notes.append(f"Some dishes matched but do not fit the {diets} diet.")
        if closed:
            notes.append(f"Closed now: {', '.join(sorted(closed))}.")
    elif by_name:
        notes.append("These match by restaurant name only. No dish has that name here.")
    if "spicy" in asked and filters.min_spice is None and filters.max_spice is None:
        notes.append("Use min_spice or max_spice to choose how spicy the food is.")
    if warning := unverified_warning(eater):
        notes.append(warning)
    return SearchResult(matches[: filters.limit], notes)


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
