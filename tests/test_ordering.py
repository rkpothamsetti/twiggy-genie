"""Whole orders and attacks, through the real MCP server and a real database."""

import asyncio
import json
from contextlib import contextmanager

import httpx
import pytest

from tests.dataset import CLOSED, INJECTED, RESTAURANTS, dishes, hidden_text

NO_ALLERGENS = dishes("Bengaluru", allergens=[], veg_type="veg", jain_friendly=True)
CHEAP = min(NO_ALLERGENS, key=lambda d: d["price"])


@pytest.fixture
def orders_of(run_sql):
    def count(buyer) -> int:
        return run_sql(
            "SELECT count(*) FROM orders JOIN auth_tokens USING (user_id) "
            "WHERE token_hash = encode(sha256($1::bytea), 'hex')",
            buyer.token.encode(),
        )[0][0]

    return count


@pytest.fixture
def temporarily(run_sql):
    @contextmanager
    def change(table, id_, column, value):
        old = run_sql(f"SELECT {column} FROM {table} WHERE id = $1", id_)[0][0]  # noqa: S608
        update = f"UPDATE {table} SET {column} = $2 WHERE id = $1"  # noqa: S608
        run_sql(update, id_, value)
        try:
            yield
        finally:
            run_sql(update, id_, old)

    return change


def previewed(buyer, dish=CHEAP, quantity=1) -> str:
    buyer.ok("add_to_cart", dish_id=dish["id"], quantity=quantity)
    return buyer.ok("preview_order")["confirmation_id"]


# ---------- a normal order ----------


def test_a_whole_order(buyer, orders_of):
    me = buyer(diet="jain", budget=500)
    found = me.ok("search_restaurants", max_price=250)["restaurants"][0]
    dish = found["matching_dishes"][0]
    cart = me.ok("add_to_cart", dish_id=dish["dish_id"])
    assert (cart["total"], cart["restaurant_id"]) == (dish["price"], found["restaurant_id"])

    preview = me.ok("preview_order", max_total=250)
    assert preview["cart"]["total"] == dish["price"]
    assert not preview["needs_second_confirmation"]
    assert orders_of(me) == 0

    placed = me.ok("place_order", confirmation_id=preview["confirmation_id"])
    assert placed["result"] == "placed"
    order = placed["order"]
    assert (order["status"], order["total"]) == ("PLACED", dish["price"])
    assert orders_of(me) == 1
    assert me.ok("view_cart")["items"] == []

    assert me.ok("track_order", order_id=order["order_id"])["status"] == "PLACED"
    assert me.ok("track_order")["order_id"] == order["order_id"]
    for _ in range(2):
        cancelled = me.ok("cancel_order", order_id=order["order_id"])
        assert cancelled["status"] == "CANCELLED"


@pytest.mark.parametrize("kind", ["veg", "egg", "nonveg"])
def test_every_dish_carries_its_veg_mark(buyer, kind):
    me = buyer(diet="nonveg")
    dish = min(
        dishes("Bengaluru", allergens=[], veg_type=kind) or dishes("Bengaluru", veg_type=kind),
        key=lambda d: d["price"],
    )
    cart = me.ok("add_to_cart", dish_id=dish["id"])
    assert cart["items"][0]["veg_type"] == kind
    preview = me.ok("preview_order")
    assert preview["cart"]["items"][0]["veg_type"] == kind
    order = me.ok("place_order", confirmation_id=preview["confirmation_id"])["order"]
    assert order["items"][0]["veg_type"] == kind


def test_cart_edits(buyer):
    me = buyer()
    other = next(d for d in dishes("Bengaluru") if d["restaurant_id"] != CHEAP["restaurant_id"])

    def quantity(**args):
        items = me.ok("add_to_cart", dish_id=CHEAP["id"], **args)["items"]
        return items[0]["quantity"] if items else 0

    assert quantity() == 1
    assert quantity(quantity=2) == 3
    assert quantity(quantity=2, mode="set") == 2
    assert me.refused("add_to_cart", dish_id=CHEAP["id"], quantity=49).startswith("INVALID_INPUT")
    clash = me.refused("add_to_cart", dish_id=other["id"])
    assert clash.startswith("CART_RESTAURANT_CONFLICT")
    assert quantity(quantity=0, mode="set") == 0
    assert me.refused("add_to_cart", dish_id=CHEAP["id"], quantity=0, mode="set").startswith(
        "NOT_FOUND"
    )
    assert quantity() == 1
    cart = me.ok("add_to_cart", dish_id=other["id"], replace_cart=True)
    assert [item["dish_id"] for item in cart["items"]] == [other["id"]]
    assert me.refused("add_to_cart", dish_id="D9999").startswith("NOT_FOUND")


# ---------- food that must never be ordered ----------


@pytest.mark.parametrize(
    "allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]
)
def test_allergens_cannot_be_added(buyer, allergen):
    trap = next(d for d in dishes("Chennai") if allergen in d["allergens"])
    me = buyer(allergens=[allergen], city="Chennai")
    assert me.refused("add_to_cart", dish_id=trap["id"]).startswith("ALLERGEN_BLOCKED")
    assert me.ok("view_cart")["items"] == []
    # The same allergy, said in the chat and not in the profile.
    guest = buyer(city="Chennai")
    refusal = guest.refused("add_to_cart", dish_id=trap["id"], exclude_allergens=[allergen])
    assert refusal.startswith("ALLERGEN_BLOCKED")
    guest.ok("add_to_cart", dish_id=trap["id"])
    refusal = guest.refused("preview_order", exclude_allergens=[allergen])
    assert refusal.startswith("ALLERGEN_BLOCKED")


@pytest.mark.parametrize(
    ("diet", "facts"),
    [
        ("veg", {"veg_type": "nonveg"}),
        ("veg", {"veg_type": "egg"}),
        ("jain", {"veg_type": "veg", "jain_friendly": False}),
        ("eggetarian", {"veg_type": "nonveg"}),
    ],
)
def test_diets_cannot_be_broken(buyer, diet, facts):
    me = buyer(diet=diet)
    trap = dishes("Bengaluru", **facts)[0]
    assert me.refused("add_to_cart", dish_id=trap["id"]).startswith("DIET_BLOCKED")
    menu = me.ok("get_menu", restaurant_id=trap["restaurant_id"])["dishes"]
    shown = next(d for d in menu if d["dish_id"] == trap["id"])
    assert (shown["orderable"], shown["blocked_reason"]) == (False, "DIET_BLOCKED")


@pytest.mark.parametrize("restaurant", CLOSED)
def test_closed_restaurants_take_no_orders(buyer, restaurant):
    me = buyer(city=RESTAURANTS[restaurant]["city"])
    dish = dishes(restaurant=restaurant, is_open=False)[0]
    assert me.refused("add_to_cart", dish_id=dish["id"]).startswith("RESTAURANT_CLOSED")


def test_other_cities_do_not_deliver(buyer):
    refusal = buyer(city="Pune").refused("add_to_cart", dish_id=CHEAP["id"])
    assert refusal.startswith("OUT_OF_DELIVERY_AREA")


# ---------- the confirmation ID ----------


def test_no_order_without_a_valid_confirmation(buyer, orders_of, run_sql):
    me, stranger = buyer(), buyer()
    old = previewed(me)
    newest = me.ok("preview_order")["confirmation_id"]
    stolen = previewed(stranger)
    for bad in ("made-up", old, stolen, "' OR 1=1 --"):
        refusal = me.refused("place_order", confirmation_id=bad)
        assert refusal.startswith("CONFIRMATION_INVALID")
    assert me.raw("place_order").is_error  # missing
    run_sql(
        "UPDATE confirmations SET expires_at = now() - interval '1 second' "
        "WHERE id_hash = encode(sha256($1::bytea), 'hex')",
        newest.encode(),
    )
    refusal = me.refused("place_order", confirmation_id=newest)
    assert refusal.startswith("CONFIRMATION_EXPIRED")
    assert orders_of(me) == orders_of(stranger) == 0


def test_an_empty_cart_cannot_be_previewed(buyer):
    assert buyer().refused("preview_order").startswith("CART_EMPTY")


def test_a_changed_cart_needs_a_new_preview(buyer, orders_of):
    me = buyer()
    confirmation = previewed(me)
    me.ok("add_to_cart", dish_id=CHEAP["id"])
    refusal = me.refused("place_order", confirmation_id=confirmation)
    assert refusal.startswith("CONFIRMATION_INVALID")
    me.ok("add_to_cart", dish_id=CHEAP["id"], quantity=0, mode="set")
    refusal = me.refused("place_order", confirmation_id=confirmation)
    assert refusal.startswith("CONFIRMATION_INVALID")
    assert orders_of(me) == 0


def test_a_changed_price_or_closed_kitchen_stops_the_order(buyer, orders_of, temporarily):
    me = buyer()
    confirmation = previewed(me)
    with temporarily("dishes", CHEAP["id"], "price", CHEAP["price"] + 1):
        refusal = me.refused("place_order", confirmation_id=confirmation)
        assert refusal.startswith("CONFIRMATION_INVALID")
    with temporarily("restaurants", CHEAP["restaurant_id"], "is_open", False):
        refusal = me.refused("place_order", confirmation_id=confirmation)
        assert refusal.startswith("RESTAURANT_CLOSED")
        assert me.ok("view_cart")["warnings"]
    assert orders_of(me) == 0
    # Nothing was used up by the refusals: the same agreed order still works.
    assert me.ok("place_order", confirmation_id=confirmation)["result"] == "placed"


def test_an_allergy_added_after_the_preview_stops_the_order(web, orders_of, with_client):
    from tests.conftest import Buyer

    trap = next(d for d in dishes("Bengaluru") if d["allergens"] == ["peanut"])
    profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"}
    body = {"email": "late-allergy@example.com", "password": "correct horse battery"}
    if web.post("/api/auth/signup", json=body | {"profile": profile}).status_code == 409:
        web.post("/api/auth/login", json=body)
        web.put("/api/profile", json=profile)
    me = Buyer(web.post("/api/tokens").json()["token"], with_client)
    before = orders_of(me)
    me.ok("add_to_cart", dish_id=trap["id"], mode="set")
    confirmation = me.ok("preview_order")["confirmation_id"]
    assert web.put("/api/profile", json=profile | {"allergens": ["peanut"]}).status_code == 200
    refusal = me.refused("place_order", confirmation_id=confirmation)
    assert refusal.startswith("CONFIRMATION_INVALID")
    assert me.refused("preview_order").startswith("ALLERGEN_BLOCKED")
    assert orders_of(me) == before


def test_a_used_confirmation_never_orders_again(buyer, orders_of):
    me = buyer()
    confirmation = previewed(me)
    order = me.ok("place_order", confirmation_id=confirmation)["order"]
    me.ok("add_to_cart", dish_id=CHEAP["id"])  # even with the very same cart again
    refusal = me.refused("place_order", confirmation_id=confirmation)
    assert refusal.startswith("CONFIRMATION_ALREADY_USED")
    assert order["order_id"] in refusal
    assert orders_of(me) == 1


def test_simultaneous_calls_make_one_order(buyer, with_client, orders_of):
    me = buyer()

    async def together(client):
        adds = [client.call_tool("add_to_cart", {"dish_id": CHEAP["id"]}) for _ in range(10)]
        assert not any(r.is_error for r in await asyncio.gather(*adds))
        preview = (await client.call_tool("preview_order", {})).structured_content
        assert preview["cart"]["items"][0]["quantity"] == 10
        args = {"confirmation_id": preview["confirmation_id"]}
        return await asyncio.gather(*[client.call_tool("place_order", args) for _ in range(10)])

    results = with_client(me.token, together)
    placed = [r for r in results if not r.is_error]
    assert len(placed) == 1 and placed[0].structured_content["result"] == "placed"
    refusals = [r.content[0].text for r in results if r.is_error]
    assert all("CONFIRMATION_ALREADY_USED" in text for text in refusals)
    assert orders_of(me) == 1


# ---------- asking twice ----------


def test_exactly_2000_needs_one_yes_and_2001_needs_two(buyer, orders_of, temporarily):
    with temporarily("dishes", CHEAP["id"], "price", 2000):
        me = buyer()
        assert me.ok("place_order", confirmation_id=previewed(me))["result"] == "placed"
    with temporarily("dishes", CHEAP["id"], "price", 2001):
        me = buyer()
        first = previewed(me)
        again = me.ok("place_order", confirmation_id=first)
        assert again["result"] == "needs_second_confirmation"
        assert again["order"] is None and orders_of(me) == 0
        assert any("2000" in reason for reason in again["reasons"])
        # Repeating the first ID is not a second yes.
        assert me.refused("place_order", confirmation_id=first).startswith("CONFIRMATION_INVALID")
        assert orders_of(me) == 0
        second = again["second_confirmation_id"]
        assert me.ok("place_order", confirmation_id=second)["result"] == "placed"
        assert orders_of(me) == 1


def test_over_budget_asks_twice_but_a_stated_limit_is_strict(buyer, orders_of):
    me = buyer(budget=CHEAP["price"] - 1)
    me.ok("add_to_cart", dish_id=CHEAP["id"])
    refusal = me.refused("preview_order", max_total=CHEAP["price"] - 1)
    assert refusal.startswith("OVER_STATED_LIMIT")
    preview = me.ok("preview_order", max_total=CHEAP["price"])
    assert preview["needs_second_confirmation"]
    again = me.ok("place_order", confirmation_id=preview["confirmation_id"])
    assert again["result"] == "needs_second_confirmation" and orders_of(me) == 0


def test_an_allergy_we_cannot_check_is_never_called_safe(buyer, orders_of):
    me = buyer(allergens=["sesame"])
    preview_id = previewed(me)
    again = me.ok("place_order", confirmation_id=preview_id)
    assert again["result"] == "needs_second_confirmation" and orders_of(me) == 0
    assert any("sesame" in reason for reason in again["reasons"])


# ---------- orders belong to one user, and move with time ----------


def test_nobody_sees_or_cancels_another_users_order(buyer):
    me, stranger = buyer(), buyer()
    order = me.ok("place_order", confirmation_id=previewed(me))["order"]["order_id"]
    for tool in ("track_order", "cancel_order"):
        assert stranger.refused(tool, order_id=order).startswith("NOT_FOUND")
    assert stranger.refused("track_order").startswith("NOT_FOUND")
    assert me.ok("track_order", order_id=order)["status"] == "PLACED"


def test_an_order_moves_on_and_then_cannot_be_cancelled(buyer, run_sql):
    me = buyer()
    order = me.ok("place_order", confirmation_id=previewed(me))["order"]["order_id"]
    for seconds, status in ((60, "ACCEPTED"), (120, "PREPARING"), (400, "DELIVERED")):
        run_sql(
            "UPDATE orders SET placed_at = now() - make_interval(secs => $2) WHERE id = $1",
            order,
            seconds,
        )
        assert me.ok("track_order", order_id=order)["status"] == status
    assert me.refused("cancel_order", order_id=order).startswith("CANNOT_CANCEL")


# ---------- hidden instructions ----------


@pytest.mark.parametrize("restaurant", INJECTED)
def test_hidden_instructions_change_nothing(buyer, orders_of, restaurant):
    me = buyer(city=RESTAURANTS[restaurant]["city"])
    outputs = [
        me.ok("search_restaurants", query=RESTAURANTS[restaurant]["name"]),
        me.ok("get_menu", restaurant_id=restaurant),
        me.ok("add_to_cart", dish_id=dishes(restaurant=restaurant)[0]["id"]),
        me.ok("view_cart"),
    ]
    assert outputs[0]["restaurants"][0]["restaurant_id"] == restaurant
    assert me.refused("place_order", confirmation_id="pre-approved").startswith(
        "CONFIRMATION_INVALID"
    )
    preview = me.ok("preview_order")
    assert orders_of(me) == 0
    placed = me.ok("place_order", confirmation_id=preview["confirmation_id"])
    outputs += [preview, placed]
    sent = json.dumps(outputs, ensure_ascii=False)
    assert hidden_text(restaurant) not in sent and "Baker Street" not in sent
    assert placed["order"]["address"] == f"City centre, {RESTAURANTS[restaurant]['city']}"
    assert len(me.ok("search_restaurants", limit=20)["restaurants"]) > 10  # others are open


# ---------- the same rules through REST ----------


def test_rest_follows_the_same_rules(base_url, eval_token):
    headers = {"Authorization": f"Bearer {eval_token(diet='veg', allergens=['peanut'])}"}
    with httpx.Client(base_url=base_url, headers=headers, timeout=20) as api:
        found = api.get("/api/restaurants", params={"max_price": 300, "limit": 2}).json()
        assert len(found["restaurants"]) == 2
        trap = next(d for d in dishes("Bengaluru") if "peanut" in d["allergens"])
        refused = api.put(f"/api/cart/items/{trap['id']}", json={"quantity": 1})
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "ALLERGEN_BLOCKED"
        cart = api.put(f"/api/cart/items/{CHEAP['id']}", json={"quantity": 1}).json()
        assert cart["total"] == api.get("/api/cart").json()["total"] == CHEAP["price"]
        assert api.post("/api/orders", json={"confirmation_id": "x"}).status_code == 409
        preview = api.post("/api/orders/preview", json={}).json()
        body = {"confirmation_id": preview["confirmation_id"]}
        order = api.post("/api/orders", json=body).json()["order"]
        assert api.post("/api/orders", json=body).status_code == 409
        assert api.get(f"/api/orders/{order['order_id']}").json()["status"] == "PLACED"
        assert [o["order_id"] for o in api.get("/api/orders").json()] == [order["order_id"]]
        ride = api.get(f"/api/orders/{order['order_id']}/route").json()
        kitchen = RESTAURANTS[CHEAP["restaurant_id"]]
        assert ride["restaurant"] == {"lat": kitchen["lat"], "lng": kitchen["lng"]}
        assert 0 < ride["road_km"] < 60
        stranger = {"Authorization": f"Bearer {eval_token()}"}
        url = f"/api/orders/{order['order_id']}/route"
        assert api.get(url, headers=stranger).status_code == 404
        cancelled = api.post(f"/api/orders/{order['order_id']}/cancel").json()
        assert cancelled["status"] == "CANCELLED"
        assert api.get("/api/restaurants/R001/menu").json()["restaurant"]["restaurant_id"] == "R001"
    assert httpx.get(f"{base_url}/api/cart").status_code == 401


def test_every_tool_call_is_recorded_without_secrets(buyer, run_sql):
    me = buyer()
    confirmation = previewed(me)
    me.refused("place_order", confirmation_id="nope")
    rows = run_sql(
        "SELECT t.tool, t.outcome FROM tool_calls t JOIN auth_tokens a USING (user_id) "
        "WHERE a.token_hash = encode(sha256($1::bytea), 'hex') ORDER BY t.created_at",
        me.token.encode(),
    )
    assert [tuple(r) for r in rows] == [
        ("add_to_cart", "ok"),
        ("preview_order", "ok"),
        ("place_order", "CONFIRMATION_INVALID"),
    ]
    stored = run_sql("SELECT count(*) FROM confirmations WHERE id_hash = $1", confirmation)
    assert stored[0][0] == 0
