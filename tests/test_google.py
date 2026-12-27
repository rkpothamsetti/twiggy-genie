"""Continue with Google, with a stand-in for Google's own server."""

import asyncio
import base64
import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import pytest

from app.config import Settings
from app.main import create_app
from app.services.google import GoogleSignIn
from tests.conftest import TEST_DATABASE_URL, _free_port, serving

RULES = {"diet": "jain", "allergens": ["peanut"], "city": "Pune", "budget": 400}
CALLBACK = "/api/auth/google/callback"


class PretendGoogle:
    """Answers the code exchange. Tests change the facts to play an attacker."""

    def __init__(self):
        self.changes: dict = {}
        self.asked: dict = {}
        self.status = 200

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.asked = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        facts = {
            "iss": "https://accounts.google.com",
            "aud": "our-id",
            "exp": time.time() + 600,
            "email_verified": True,
        } | self.changes
        body = base64.urlsafe_b64encode(json.dumps(facts).encode()).decode().rstrip("=")
        return httpx2.Response(self.status, json={"id_token": f"head.{body}.signature"})


@pytest.fixture(scope="module")
def site(base_url):
    port = _free_port()
    settings = Settings(
        database_url=TEST_DATABASE_URL,
        public_base_url=f"http://127.0.0.1:{port}",
        google_client_id="our-id",
        google_client_secret="our-secret",  # noqa: S106
        gemini_api_key=None,
        anthropic_api_key=None,
        login_per_minute_ip=1000,
    )
    google = PretendGoogle()
    app = create_app(settings)
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(google))
    app.state.google = GoogleSignIn(settings, client)
    with serving(app, port):
        yield settings.public_base_url, google


@pytest.fixture
def browser(site):
    url, google = site
    google.changes, google.status = {}, 200
    with httpx.Client(base_url=url, headers={"Origin": url}, timeout=20) as client:
        yield client


def go_to_google(browser) -> dict:
    response = browser.get("/api/auth/google")
    assert response.status_code == 303
    address = urlsplit(response.headers["location"])
    assert address.netloc == "accounts.google.com"
    return {k: v[0] for k, v in parse_qs(address.query).items()}


def come_back(browser, google, person=None, **changes) -> str:
    """The whole trip. Returns the page the browser ends on."""
    sent = go_to_google(browser)
    person = person or uuid.uuid4().hex
    google.changes = {
        "sub": person,
        "email": f"{person}@Example.com",
        "nonce": sent["nonce"],
    } | changes
    response = browser.get(CALLBACK, params={"code": "a-code", "state": sent["state"]})
    assert response.status_code == 303
    return response.headers["location"]


def test_a_new_person_gives_food_rules_first(browser, site):
    _, google = site
    person = uuid.uuid4().hex
    assert come_back(browser, google, person) == "/#food-rules"
    # Until we know the allergies, this session opens nothing.
    for path in ("/api/profile", "/api/cart", "/api/restaurants", "/api/tokens"):
        assert browser.get(path).status_code == 401
    assert browser.post("/api/tokens").status_code == 401
    limited = browser.cookies["twiggy_session"]
    refused = browser.post("/mcp", json={}, headers={"Authorization": f"Bearer {limited}"})
    assert refused.status_code == 401

    saved = browser.post("/api/auth/google/profile", json=RULES)
    assert saved.status_code == 201
    assert browser.get("/api/profile").json()["allergens"] == ["peanut"]

    # The limited session worked once and is over.
    browser.cookies.clear()
    browser.cookies.set("twiggy_session", limited)
    assert browser.post("/api/auth/google/profile", json=RULES).status_code == 401

    # Next time there is nothing to fill in, even if their email address has changed.
    browser.cookies.clear()
    assert come_back(browser, google, person, email="moved@example.com") == "/#restaurants"
    assert browser.get("/api/profile").json()["diet"] == "jain"


def test_what_we_tell_google(browser, site):
    url, google = site
    come_back(browser, google)
    assert google.asked["redirect_uri"] == url + CALLBACK
    assert google.asked["client_secret"] == "our-secret"
    assert len(google.asked["code_verifier"]) >= 43


@pytest.mark.parametrize(
    "lie",
    [
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"exp": 1},
        {"nonce": "from another sign-in"},
        {"email_verified": False},
        {"email_verified": "true"},
        {"sub": ""},
        {"email": ""},
        {"email": None},
    ],
)
def test_false_facts_are_refused(browser, site, lie):
    assert come_back(browser, site[1], **lie) == "/#google-failed"
    assert "twiggy_session" not in browser.cookies


def test_someone_elses_sign_in_link_does_nothing(browser, site):
    """An attacker sends their own link, hoping we log the victim in to the attacker's account."""
    url, google = site
    with httpx.Client(base_url=url) as attacker:
        sent = go_to_google(attacker)
    google.changes = {"sub": "attacker", "email": "a@example.com", "nonce": sent["nonce"]}
    stolen = {"code": "a-code", "state": sent["state"]}
    for _ in range(2):  # without a ticket, then with a ticket of their own
        assert browser.get(CALLBACK, params=stolen).headers["location"] == "/#google-failed"
        assert "twiggy_session" not in browser.cookies
        go_to_google(browser)


def test_a_link_works_once(browser, site):
    _, google = site
    sent = go_to_google(browser)
    google.changes = {"sub": uuid.uuid4().hex, "email": "x@example.com", "nonce": sent["nonce"]}
    back = {"code": "a-code", "state": sent["state"]}
    browser.get(CALLBACK, params=back)
    assert browser.get(CALLBACK, params=back).headers["location"] == "/#google-failed"


def test_an_account_with_a_password_is_never_taken_over(browser, site):
    _, google = site
    email = f"{uuid.uuid4().hex}@example.com"
    account = {"email": email, "password": "correct horse battery", "profile": RULES}
    assert browser.post("/api/auth/signup", json=account).status_code == 201
    browser.cookies.clear()
    assert come_back(browser, google, email=email.upper()) == "/#google-email-taken"
    assert "twiggy_session" not in browser.cookies


def test_a_google_account_has_no_password(browser, site):
    _, google = site
    person = uuid.uuid4().hex
    come_back(browser, google, person)
    browser.cookies.clear()
    login = {"email": f"{person}@example.com", "password": "anything at all"}
    assert browser.post("/api/auth/login", json=login).status_code == 401
    signup = login | {"profile": RULES}
    assert browser.post("/api/auth/signup", json=signup).status_code == 409


def test_cancelling_and_google_trouble(browser, site):
    _, google = site
    go_to_google(browser)
    cancelled = browser.get(CALLBACK, params={"error": "access_denied"})
    assert cancelled.headers["location"] == "/#google-cancelled"
    google.status = 500
    assert come_back(browser, google) == "/#google-failed"


def test_food_rules_need_our_own_page(browser, site):
    come_back(browser, site[1])
    del browser.headers["Origin"]
    assert browser.post("/api/auth/google/profile", json=RULES).status_code == 403


def test_without_keys_the_button_is_off(web):
    assert web.get("/api/auth/options").json() == {"google": False}
    assert web.get("/api/auth/google").status_code == 503


@pytest.mark.parametrize(
    ("opened", "status"), [("http://127.0.0.1:8000", 307), ("http://localhost:8000", 200)]
)
def test_the_other_name_of_this_computer_leads_to_the_right_one(opened, status):
    app = create_app(Settings(database_url="postgresql://a:b@127.0.0.1:1/none"))
    app.state.settings.public_base_url = "http://localhost:8000"

    async def go():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=opened
        ) as client:
            return await client.get("/")

    response = asyncio.run(go())
    assert response.status_code == status
    if status == 307:
        assert response.headers["location"] == "http://localhost:8000"
