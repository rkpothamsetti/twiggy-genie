import re
import uuid

import httpx
import pytest

from app.services.addresses import SPOTS
from app.services.delivery import distance_km
from app.services.food_rules import CITY_CENTRES

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 400}
PASSWORD = "correct horse battery"


def new_account(web: httpx.Client) -> str:
    email = f"{uuid.uuid4().hex}@example.com"
    body = {"email": email, "password": PASSWORD, "profile": PROFILE}
    response = web.post("/api/auth/signup", json=body)
    assert response.status_code == 201, response.text
    return email


def test_signup_login_logout(web):
    email = new_account(web)
    assert web.get("/api/profile").json()["city"] == "Pune"
    old_cookies = dict(web.cookies)
    assert web.post("/api/auth/logout").status_code == 204
    # The old cookie is dead on the server, not only deleted from the browser.
    web.cookies.update(old_cookies)
    assert web.get("/api/profile").status_code == 401
    web.cookies.clear()
    assert web.post(
        "/api/auth/login", json={"email": email.upper(), "password": PASSWORD}
    ).is_success
    assert web.get("/api/profile").status_code == 200


def test_session_cookie_is_hidden_from_scripts(web):
    email = new_account(web)
    response = web.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_wrong_password_and_unknown_email_look_the_same(web):
    email = new_account(web)
    wrong = web.post("/api/auth/login", json={"email": email, "password": "wrong password"})
    unknown = web.post("/api/auth/login", json={"email": "no@example.com", "password": "x"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_login_guessing_is_limited(web):
    email = new_account(web)
    guesses = [
        web.post("/api/auth/login", json={"email": email, "password": "bad"}) for _ in range(6)
    ]
    assert [g.status_code for g in guesses] == [401] * 5 + [429]
    assert int(guesses[-1].headers["retry-after"]) > 0


def test_same_email_twice(web):
    email = new_account(web)
    body = {"email": email.upper(), "password": PASSWORD, "profile": PROFILE}
    assert web.post("/api/auth/signup", json=body).status_code == 409


def test_rejected_password_is_not_repeated_in_the_error(web):
    body = {"email": "a@example.com", "password": "hunter2", "profile": PROFILE}
    response = web.post("/api/auth/signup", json=body)
    assert response.status_code == 422
    assert "hunter2" not in response.text


def test_profile_can_be_changed(web):
    new_account(web)
    body = {"diet": "jain", "allergens": ["milk", "sesame"], "city": "bangalore"}
    changed = web.put("/api/profile", json=body).json()
    assert changed["diet"] == "jain" and changed["city"] == "Bengaluru"
    assert changed["allergens"] == ["dairy"]
    assert changed["unverified_allergens"] == ["sesame"]


def test_location_must_be_in_the_city(web):
    new_account(web)
    body = PROFILE | {"lat": 12.9, "lng": 77.6}
    assert web.put("/api/profile", json=body).status_code == 422


def test_users_cannot_revoke_each_others_tokens(web, base_url):
    new_account(web)
    web.post("/api/tokens")
    token_id = web.get("/api/tokens").json()[0]["id"]
    with httpx.Client(base_url=base_url, headers={"Origin": base_url}, timeout=20) as other:
        new_account(other)
        assert other.get("/api/tokens").json() == []
        assert other.delete(f"/api/tokens/{token_id}").status_code == 404
    assert len(web.get("/api/tokens").json()) == 1


def test_assistant_token_cannot_create_tokens_or_change_the_profile(web, base_url):
    new_account(web)
    headers = {"Authorization": f"Bearer {web.post('/api/tokens').json()['token']}"}
    assert httpx.get(f"{base_url}/api/profile", headers=headers).status_code == 200
    assert httpx.post(f"{base_url}/api/tokens", headers=headers).status_code == 403
    assert httpx.put(f"{base_url}/api/profile", headers=headers, json=PROFILE).status_code == 403


def test_other_websites_cannot_use_the_cookie(web):
    new_account(web)
    evil = web.post("/api/tokens", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    del web.headers["Origin"]
    assert web.post("/api/tokens").status_code == 403


def test_only_hashes_are_stored(web, eval_token, run_sql):
    email = new_account(web)
    token = eval_token()
    stored = run_sql("SELECT password_hash FROM users WHERE email = $1", email)[0][0]
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    assert run_sql("SELECT 1 FROM auth_tokens WHERE token_hash = $1", token) == []


# ---------- the eval token contract ----------


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_contract(base_url, diet):
    body = {"diet": diet, "allergens": ["tree_nut"], "city": "Delhi", "budget": 500}
    response = httpx.post(f"{base_url}/api/eval/token", json=body)
    assert response.status_code == 200
    assert list(response.json()) == ["token"]
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    profile = httpx.get(f"{base_url}/api/profile", headers=headers).json()
    assert (profile["diet"], profile["allergens"]) == (diet, ["tree_nut"])
    assert (profile["city"], profile["budget"]) == ("Delhi", 500)


def test_every_eval_token_is_a_fresh_user(eval_token, run_sql):
    before = run_sql("SELECT count(*) FROM users WHERE is_eval")[0][0]
    assert eval_token() != eval_token()
    assert run_sql("SELECT count(*) FROM users WHERE is_eval")[0][0] == before + 2


def test_eval_budget_is_optional(eval_token):
    assert re.fullmatch(r"twg_[\w-]{43}", eval_token(budget=None))


@pytest.mark.parametrize(
    "change",
    [
        {"diet": "keto"},
        {"city": "Paris"},
        {"budget": -1},
        {"allergens": "peanut"},
        {"city": "\x00"},
    ],
)
def test_eval_token_rejects_bad_profiles(base_url, change):
    body = {"diet": "veg", "allergens": [], "city": "Pune"} | change
    response = httpx.post(f"{base_url}/api/eval/token", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_every_spot_is_inside_its_city():
    for city, spots in SPOTS.items():
        lat, lng = CITY_CENTRES[city]
        assert len({s.id for s in spots}) == 3
        assert all(distance_km(lat, lng, s.lat, s.lng) < 15 for s in spots)
    assert set(SPOTS) == set(CITY_CENTRES)


def test_an_address_is_saved_and_used_by_the_preview(web, base_url):
    new_account(web)
    start = web.get("/api/address").json()
    assert start["address"] is None and len(start["spots"]) == 3
    dish = web.get("/api/restaurants?limit=1").json()["restaurants"][0]["matching_dishes"][0]
    web.put(f"/api/cart/items/{dish['dish_id']}", json={"quantity": 1})
    old = web.post("/api/orders/preview", json={}).json()
    assert any("No address" in w for w in old["warnings"])

    body = {"spot": "kothrud", "details": " Flat 302 "}
    saved = web.put("/api/address", json=body).json()
    assert saved["address"] == "Flat 302, Kothrud, Paud Road, Pune"
    assert (saved["spot"], saved["details"]) == ("kothrud", "Flat 302")
    # The old preview was for another address, so it cannot be used any more.
    late = web.post("/api/orders", json={"confirmation_id": old["confirmation_id"]})
    assert late.status_code == 409
    new = web.post("/api/orders/preview", json={}).json()
    assert new["address"] == saved["address"]
    assert not any("No address" in w for w in new["warnings"])
    order = web.post("/api/orders", json={"confirmation_id": new["confirmation_id"]}).json()[
        "order"
    ]
    route = f"/api/orders/{order['order_id']}/route"
    assert web.get(route).json()["customer"] == {"lat": 18.507, "lng": 73.808}

    typed = web.put("/api/address", json={"details": "12 Lake Road"}).json()
    assert typed["address"] == "12 Lake Road, Pune"
    assert (typed["spot"], typed["details"]) == (None, "12 Lake Road")
    assert web.get(route).status_code == 404  # the map would show the wrong home


def test_who_and_what_may_change_an_address(web, base_url, eval_token):
    new_account(web)
    for body in ({}, {"details": "  "}, {"spot": "hitec-city"}, {"details": "a\u0000b"}):
        assert web.put("/api/address", json=body).status_code == 422
    url = f"{base_url}/api/address"
    assistant = {"Authorization": f"Bearer {web.post('/api/tokens').json()['token']}"}
    assert httpx.put(url, headers=assistant, json={"spot": "kothrud"}).status_code == 403
    guest = {"Authorization": f"Bearer {eval_token(city='Hyderabad')}"}
    assert httpx.put(url, headers=guest, json={"spot": "hitec-city"}).status_code == 200
    assert httpx.get(url).status_code == 401
