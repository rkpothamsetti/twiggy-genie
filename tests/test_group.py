"""Group orders, live tracking and the weather."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import httpx2
import pytest

from app.services import moment
from app.services.moment import Weather
from tests.dataset import dishes

CITY = "Bengaluru"
JAIN = min(dishes(CITY, allergens=[], veg_type="veg", jain_friendly=True), key=lambda d: d["price"])
SAME = JAIN["restaurant_id"]


class Person:
    def __init__(self, base_url, token):
        self.token = token
        self.http = httpx.Client(
            base_url=base_url, headers={"Authorization": f"Bearer {token}"}, timeout=20
        )

    def call(self, method, path, expect=200, **body):
        response = self.http.request(method, path, json=body or None)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None

    def add(self, dish, expect=200, **more):
        return self.call(
            "PUT", f"/api/cart/items/{dish['id']}", expect, quantity=1, mode="add", **more
        )

    def preview(self, expect=200):
        return self.call("POST", "/api/orders/preview", expect, max_total=100_000)

    def place(self, preview, expect=200):
        return self.call("POST", "/api/orders", expect, confirmation_id=preview["confirmation_id"])


@pytest.fixture
def person(base_url, eval_token):
    def make(**profile):
        defaults = {"diet": "nonveg", "allergens": [], "budget": None}
        return Person(base_url, eval_token(**(defaults | profile)))

    return make


def code_of(body):
    return body["error"]["code"]


def test_everyone_fills_one_cart_and_everyones_needs_count(person):
    host, friend = person(), person(diet="jain", allergens=["peanut"])
    group = host.call("POST", "/api/group", 201)
    assert group["you_are_host"] and group["people"] == 1
    joined = friend.call("POST", "/api/group/join", code=group["code"].lower())
    assert joined["diets"] == ["jain", "nonveg"] and joined["allergens"] == ["peanut"]
    assert not joined["you_are_host"] and joined["people"] == 2

    friend.add(JAIN)
    assert host.add(JAIN)["items"][0]["quantity"] == 2
    assert friend.call("GET", "/api/cart")["total"] == 2 * JAIN["price"]

    # The host eats everything, but this food is shared.
    meat = next(d for d in dishes(CITY, veg_type="nonveg") if "peanut" not in d["allergens"])
    nuts = next(d for d in dishes(CITY) if "peanut" in d["allergens"])
    assert code_of(host.add(meat, 409, replace_cart=True)) == "DIET_BLOCKED"
    assert code_of(host.add(nuts, 409, replace_cart=True)) == "ALLERGEN_BLOCKED"
    found = host.call("GET", "/api/restaurants?limit=20")["restaurants"]
    assert all(d["jain_friendly"] for r in found for d in r["matching_dishes"])


def test_only_the_host_orders_and_that_closes_the_group(person):
    host, friend = person(), person()
    friend.call("POST", "/api/group/join", code=host.call("POST", "/api/group", 201)["code"])
    friend.add(JAIN)
    assert code_of(friend.preview(403)) == "HOST_ONLY"
    preview = host.preview()
    assert code_of(friend.place(preview, 409)) == "CONFIRMATION_INVALID"
    assert host.place(preview)["result"] == "placed"
    assert host.call("GET", "/api/group") is None and friend.call("GET", "/api/group") is None


def test_a_yes_stops_counting_when_someone_joins(person):
    host, friend = person(), person(allergens=["sesame"])
    code = host.call("POST", "/api/group", 201)["code"]
    host.add(JAIN)
    preview = host.preview()
    friend.call("POST", "/api/group/join", code=code)
    assert code_of(host.place(preview, 409)) == "CONFIRMATION_INVALID"


def test_food_already_in_the_cart_is_checked_for_a_newcomer(person):
    host, friend = person(), person(diet="veg")
    code = host.call("POST", "/api/group", 201)["code"]
    host.add(next(d for d in dishes(CITY, veg_type="nonveg")))
    friend.call("POST", "/api/group/join", code=code)
    assert host.call("GET", "/api/cart")["warnings"]
    assert code_of(host.preview(409)) == "DIET_BLOCKED"


def test_joining_and_leaving(person):
    host, friend, far = person(), person(), person(city="Pune")
    code = host.call("POST", "/api/group", 201)["code"]
    assert code_of(host.call("POST", "/api/group", 409)) == "IN_A_GROUP"
    assert code_of(far.call("POST", "/api/group/join", 409, code=code)) == "OUT_OF_DELIVERY_AREA"
    assert code_of(friend.call("POST", "/api/group/join", 404, code="AAAAAAAA")) == "NOT_FOUND"
    friend.add(JAIN)  # their own cart, from before
    friend.call("POST", "/api/group/join", code=code)
    assert friend.call("GET", "/api/cart")["items"] == []
    friend.call("DELETE", "/api/group", 204)
    assert friend.call("GET", "/api/cart")["total"] == JAIN["price"]
    assert host.call("GET", "/api/group")["people"] == 1
    host.call("DELETE", "/api/group", 204)
    assert code_of(friend.call("POST", "/api/group/join", 404, code=code)) == "NOT_FOUND"


def test_an_expired_group_no_longer_counts(person, run_sql):
    host, friend = person(), person(diet="jain")
    code = host.call("POST", "/api/group", 201)["code"]
    friend.call("POST", "/api/group/join", code=code)
    run_sql("UPDATE group_orders SET expires_at = now() WHERE code = $1", code)
    assert host.call("GET", "/api/group") is None
    host.add(next(d for d in dishes(CITY, veg_type="nonveg")))
    assert friend.call("POST", "/api/group", 201)["people"] == 1


def test_many_people_join_at_once_and_the_limit_holds(person):
    host, friends = person(), [person() for _ in range(12)]
    code = host.call("POST", "/api/group", 201)["code"]

    def join(friend):
        return friend.http.post("/api/group/join", json={"code": code}).status_code

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(join, friends))
    assert (results.count(200), results.count(409)) == (9, 3)
    assert host.call("GET", "/api/group")["people"] == 10


# ---------- live tracking ----------


def follow(person, order_id, then=None):
    seen = []
    with person.http.stream("GET", f"/api/orders/{order_id}/live") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data: "):
                seen.append(json.loads(line[6:])["status"])
                if then and len(seen) == 1:
                    then()
    return seen


def order(person):
    person.add(JAIN)
    return person.place(person.preview())["order"]["order_id"]


def test_a_live_stream_shows_each_status_and_ends(person, run_sql):
    me = person()
    order_id = order(me)

    def hours_later(minutes):
        run_sql(
            "UPDATE orders SET placed_at = now() - make_interval(secs => $1) WHERE id = $2::uuid",
            minutes * 60.0,
            order_id,
        )

    assert follow(me, order_id, then=lambda: hours_later(60)) == ["PLACED", "DELIVERED"]
    assert follow(me, order_id) == ["DELIVERED"]


def test_a_live_stream_notices_a_cancellation_and_is_private(person):
    me, other = person(), person()
    order_id = order(me)
    assert other.http.get(f"/api/orders/{order_id}/live").status_code == 404
    seen = follow(me, order_id, lambda: me.call("POST", f"/api/orders/{order_id}/cancel"))
    assert seen == ["PLACED", "CANCELLED"]


# ---------- time and weather ----------


@pytest.mark.parametrize(
    ("hour", "meal"), [(8, "breakfast"), (13, "lunch"), (20, "dinner"), (2, "late-night snack")]
)
def test_the_hour_decides_the_meal(hour, meal):
    assert moment.meal_at(hour) == meal


def ask_weather(respond, times=1):
    async def go():
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
            weather = Weather(True, http)
            return [await weather.in_city("Pune") for _ in range(times)]

    return asyncio.run(go())


def test_weather_is_asked_once_and_says_nothing_about_the_user():
    urls = []

    def respond(request):
        urls.append(str(request.url))
        return httpx2.Response(200, json={"current": {"temperature_2m": 17.6, "weather_code": 63}})

    assert ask_weather(respond, times=3) == ["rain, 18°C, cold"] * 3
    assert len(urls) == 1 and "latitude=18.512" in urls[0]


@pytest.mark.parametrize("answer", [httpx2.Response(500), httpx2.Response(200, json={"x": 1})])
def test_without_weather_the_chat_goes_on(answer):
    assert ask_weather(lambda _: answer) == [None]
