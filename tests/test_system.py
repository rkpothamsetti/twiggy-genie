import asyncio
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.agent.genie import Genie
from app.api.deps import client_ip
from app.config import Settings
from app.db.session import Database
from app.errors import AppError
from app.main import create_app
from app.services import tally
from app.services.food_rules import normalise_allergens
from tests.conftest import TEST_DATABASE_URL

DATA = Path(__file__).parent.parent / "data"


def test_health_and_home(base_url):
    assert httpx.get(f"{base_url}/health").json() == {"status": "ok"}
    home = httpx.get(base_url)
    assert "Tell Genie" in home.text
    assert "default-src 'self'" in home.headers["content-security-policy"]


def test_database_matches_the_dataset(base_url, run_sql):
    for table in ("restaurants", "dishes"):
        expected = {r["id"]: r for r in json.loads((DATA / f"{table}.json").read_text("utf-8"))}
        stored = {r["id"]: dict(r) for r in run_sql(f"SELECT * FROM {table}")}  # noqa: S608
        assert stored == expected


def test_large_bodies_are_refused(base_url):
    response = httpx.post(f"{base_url}/api/eval/token", content=b"x" * 70_000)
    assert response.status_code == 413


def test_broken_json_is_a_clean_error(base_url):
    response = httpx.post(
        f"{base_url}/api/eval/token", content=b"{", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_INPUT"


@pytest.mark.parametrize(
    ("words", "tracked", "unverified"),
    [
        (["Peanuts", "MILK"], ["dairy", "peanut"], []),
        (["nuts"], ["peanut", "tree_nut"], []),
        (["tree-nut", "tree nuts"], ["tree_nut"], []),
        (["sesame", "fish"], [], ["fish", "sesame"]),
        (["", "none"], [], []),
    ],
)
def test_allergen_words(words, tracked, unverified):
    assert normalise_allergens(words) == (tracked, unverified)


def test_hosted_database_urls_are_understood():
    url = "postgres://u:p@h/db?sslmode=require&channel_binding=require"
    settings = Settings(database_url=url)
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db?ssl=require"


def test_live_site_must_use_https():
    with pytest.raises(ValueError, match="https"):
        Settings(database_url="x", environment="production", public_base_url="http://a.example")


@pytest.mark.parametrize(("method", "path"), [("GET", "/health"), ("POST", "/mcp")])
def test_database_down_is_a_clean_503(method, path):
    app = create_app(Settings(database_url="postgresql://a:b@127.0.0.1:1/none"))

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
            return await c.request(method, path, headers={"Authorization": "Bearer x"})

    response = asyncio.run(go())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "BUSY"


def test_every_copy_of_the_app_shares_the_bill_and_the_login_limit(base_url):
    async def go():
        settings = Settings(database_url=TEST_DATABASE_URL)
        one, two = Database(settings), Database(settings)
        try:
            before = await tally.spent_today(two)
            await asyncio.gather(*(tally.spend(db, 0.01) for db in (one, two) * 5))
            assert await tally.spent_today(one) == pytest.approx(before + 0.1)
            limited = settings.model_copy(update={"genie_dollars_per_day": before + 0.09})
            with pytest.raises(AppError, match="today's limit"):
                await Genie(limited, two, None, None)._check_spending()
            await tally.spend(one, -0.1)

            email = f"{uuid.uuid4().hex}@example.com"
            refused = 0
            for db in (one, two) * 6:  # a new minute may begin once in the middle
                try:
                    await tally.check_login(db, email, 5)
                except AppError as error:
                    assert error.status == 429
                    refused += 1
            assert refused >= 2
        finally:
            await one.close()
            await two.close()

    asyncio.run(go())


def test_the_callers_address_is_trusted_only_from_vercel():
    def ip(vercel: bool) -> str:
        settings = Settings(database_url="postgresql://unused", vercel=vercel)
        app = SimpleNamespace(state=SimpleNamespace(settings=settings))
        client = SimpleNamespace(host="10.0.0.1")
        return client_ip(SimpleNamespace(app=app, headers={"x-real-ip": "9.9.9.9"}, client=client))

    assert (ip(True), ip(False)) == ("9.9.9.9", "10.0.0.1")
