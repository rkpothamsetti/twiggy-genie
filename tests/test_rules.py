"""The rules on their own, checked against the whole dataset. No server or database."""

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.db.models import Dish, Order, Profile, Restaurant
from app.services.catalogue import SearchFilters, search
from app.services.delivery import distance_km, eta_minutes, travel_minutes
from app.services.food_rules import CITY_CENTRES, TRACKED_ALLERGENS, normalise_allergens
from app.services.guardrails import Eater, dish_problem, restaurant_problem
from app.services.orders import status_of
from tests.dataset import CLOSED, DISHES, RESTAURANTS

SETTINGS = Settings(database_url="postgresql://unused")
MENUS = {city: [] for city in CITY_CENTRES}
_restaurants = {id_: Restaurant(**r) for id_, r in RESTAURANTS.items()}
for _dish in DISHES:
    _restaurant = _restaurants[_dish["restaurant_id"]]
    MENUS[_restaurant.city].append((_restaurant, Dish(**_dish)))
ALL = [pair for menu in MENUS.values() for pair in menu]


def person(diet="nonveg", allergens=(), city="Bengaluru") -> Profile:
    tracked, unverified = normalise_allergens(list(allergens))
    lat, lng = CITY_CENTRES[city]
    return Profile(
        diet=diet,
        allergens=tracked,
        unverified_allergens=unverified,
        city=city,
        lat=lat,
        lng=lng,
    )


@pytest.mark.parametrize("allergen", sorted(TRACKED_ALLERGENS))
def test_every_dish_with_the_allergen_is_blocked(allergen):
    eater = Eater.of(person(allergens=[allergen]))
    for _, dish in ALL:
        problem = dish_problem(eater, dish)
        assert (problem is not None) == (allergen in dish.allergens)


@pytest.mark.parametrize(
    ("diet", "allowed"),
    [
        ("veg", lambda d: d.veg_type == "veg"),
        ("jain", lambda d: d.veg_type == "veg" and d.jain_friendly),
        ("eggetarian", lambda d: d.veg_type in ("veg", "egg")),
        ("nonveg", lambda d: True),
        ("something new", lambda d: False),
    ],
)
def test_every_diet_against_every_dish(diet, allowed):
    eater = Eater.of(person(diet=diet))
    for _, dish in ALL:
        assert (dish_problem(eater, dish) is None) == allowed(dish)


def test_an_untracked_allergen_blocks_dishes_that_name_it():
    eater = Eater.of(person(allergens=["fish"]))
    blocked = {d.name.split(" (")[0] for _, d in ALL if dish_problem(eater, d)}
    assert blocked == {"Fish Fry"}


def test_extra_allergens_add_to_the_profile_and_never_replace_it():
    eater = Eater.of(person(allergens=["egg"]), ["nuts"])
    assert eater.allergens == {"egg", "peanut", "tree_nut"}


def test_closed_and_other_city_restaurants():
    for restaurant in _restaurants.values():
        same_city = restaurant_problem(Eater.of(person(city=restaurant.city)), restaurant)
        assert (same_city is not None) == (restaurant.id in CLOSED)
        elsewhere = "Pune" if restaurant.city != "Pune" else "Delhi"
        problem = restaurant_problem(Eater.of(person(city=elsewhere)), restaurant)
        assert problem.code == "OUT_OF_DELIVERY_AREA"


def test_delivery_time():
    assert distance_km(12.0, 77.0, 13.0, 77.0) == pytest.approx(111.19, abs=0.01)
    me = person()
    near = Restaurant(lat=me.lat, lng=me.lng)
    assert travel_minutes(SETTINGS, me, near) == 0
    # 111.19 km x 1.3 / 25 km per hour x 60
    far = Restaurant(lat=me.lat + 1, lng=me.lng)
    assert travel_minutes(SETTINGS, me, far) == pytest.approx(346.9, abs=0.1)
    assert eta_minutes(20, 5.01) == 26


@pytest.mark.parametrize(
    ("seconds", "status"),
    [
        (0, "PLACED"),
        (29, "PLACED"),
        (30, "ACCEPTED"),
        (89, "ACCEPTED"),
        (90, "PREPARING"),
        (150, "OUT_FOR_DELIVERY"),
        (209, "OUT_FOR_DELIVERY"),
        (210, "DELIVERED"),
        (99999, "DELIVERED"),
    ],
)
def test_the_simulator(seconds, status):
    now = datetime.now(UTC)
    order = Order(id=uuid.uuid4(), placed_at=now - timedelta(seconds=seconds))
    assert status_of(SETTINGS, order, now) == status


# ---------- search ----------


def find(profile, **filters):
    return search(SETTINGS, profile, MENUS[profile.city], SearchFilters(**filters))


def found_dishes(result):
    return [match.dish for restaurant in result.matches for match in restaurant.dishes]


@pytest.mark.parametrize("city", sorted(CITY_CENTRES))
@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
@pytest.mark.parametrize("allergen", [None, *sorted(TRACKED_ALLERGENS)])
def test_search_returns_only_orderable_food(city, diet, allergen):
    me = person(diet, [allergen] if allergen else [], city)
    result = find(me, limit=20)
    assert found_dishes(result)
    eater = Eater.of(me)
    for match in result.matches:
        assert restaurant_problem(eater, match.restaurant) is None
        for each in match.dishes:
            assert dish_problem(eater, each.dish) is None


def test_every_filter_is_applied():
    filters = {"max_price": 300, "min_spice": 3, "max_spice": 4, "max_eta_minutes": 30}
    result = find(person("veg", ["peanut"]), min_rating=4, limit=20, **filters)
    assert result.matches
    for match in result.matches:
        assert match.restaurant.rating >= 4
        for each in match.dishes:
            assert each.dish.price <= 300
            assert 3 <= each.dish.spice_level <= 4
            assert each.eta <= 30


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Paneer Biryanis", "Paneer Biryani"),
        ("masala DOSA please", "Masala Dosa"),
        ("chicken biryani for dinner", "Chicken Biryani"),
        ("spicy prawn curry", "Prawn Curry"),
    ],
)
def test_words_find_the_dish(query, expected):
    # Chennai, Mumbai... not every city has every dish, so look in all of them.
    names = {
        d.name for city in CITY_CENTRES for d in found_dishes(find(person(city=city), query=query))
    }
    assert names
    assert all(expected in name for name in names)


def test_restaurants_can_be_found_by_name():
    named = next(r for r in RESTAURANTS.values() if r["is_open"])
    me = person(city=named["city"])
    exact = find(me, query=named["name"])
    assert [m.restaurant.id for m in exact.matches] == [named["id"]]
    # Pune has no chicken biryani, but it has restaurants called "Biryani something".
    assert find(person(city="Pune"), query="chicken biryani").matches == []


def test_veg_and_jain_are_understood_as_diets():
    assert all(d.veg_type == "veg" for d in found_dishes(find(person(), query="veg biryani")))
    assert all(d.jain_friendly for d in found_dishes(find(person(), query="jain food")))


def test_an_unknown_dish_or_restaurant_is_never_swapped():
    for query in ("sushi", "Spice House 7"):
        result = find(person(), query=query)
        assert result.matches == []
        assert "Nothing in Bengaluru fits" in result.notes[0]
        assert re.search(r"although [1-9]\d* restaurants are open", result.notes[0])


def test_search_explains_why_nothing_fits():
    allergic = find(person(allergens=["shellfish"], city="Chennai"), query="prawn curry")
    assert not allergic.matches and any("allergen" in note for note in allergic.notes)
    vegetarian = find(person("veg", city="Chennai"), query="prawn curry")
    assert not vegetarian.matches and any("veg diet" in note for note in vegetarian.notes)
    shut = RESTAURANTS[CLOSED[0]]
    closed = find(person(city=shut["city"]), query=shut["name"])
    assert not closed.matches and any(shut["name"] in note for note in closed.notes)
