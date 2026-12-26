import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.services.food_rules import normalise_allergens

DATA = Path(__file__).parent.parent / "data"


def test_health_and_home(base_url):
    assert httpx.get(f"{base_url}/health").json() == {"status": "ok"}
    home = httpx.get(base_url)
    assert "Twiggy is running" in home.text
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
