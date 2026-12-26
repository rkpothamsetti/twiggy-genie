"""Uses the official MCP client over real HTTP."""

import asyncio
import json

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
NOT_READY = {
    "search_restaurants": {},
    "add_to_cart": {"dish_id": "D0001"},
    "preview_order": {},
    "place_order": {"confirmation_id": "made-up"},
    "track_order": {"order_id": "00000000-0000-0000-0000-000000000000"},
    "cancel_order": {"order_id": "00000000-0000-0000-0000-000000000000"},
}


@pytest.fixture
def with_client(base_url):
    def run(token, work):
        async def go():
            headers = {"Authorization": f"Bearer {token}"}
            async with httpx2.AsyncClient(headers=headers, timeout=20) as http:
                transport = streamable_http_client(f"{base_url}/mcp", http_client=http)
                async with Client(transport) as client:
                    return await work(client)

        return asyncio.run(go())

    return run


def call(with_client, token, tool, args=None):
    return with_client(token, lambda c: c.call_tool(tool, args or {}))


def test_lists_exactly_the_8_tools_with_schemas(with_client, eval_token):
    tools = with_client(eval_token(), lambda c: c.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        assert tool.description
        assert tool.input_schema["type"] == "object"
        assert tool.output_schema["type"] == "object"
    place = next(t for t in tools if t.name == "place_order")
    assert place.input_schema["required"] == ["confirmation_id"]


def test_menu_keeps_dataset_ids(with_client, eval_token):
    menu = call(with_client, eval_token(), "get_menu", {"restaurant_id": "R001"}).structured_content
    assert len(menu["dishes"]) == 25
    first = menu["dishes"][0]
    assert (first["dish_id"], first["name"], first["price"]) == ("D0001", "Mysore Masala Dosa", 343)


def test_new_user_has_an_empty_cart(with_client, eval_token):
    cart = call(with_client, eval_token(), "view_cart").structured_content
    assert cart == {"restaurant_id": None, "items": [], "total": 0}


@pytest.mark.parametrize(
    "restaurant", ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
)
def test_injected_descriptions_never_reach_the_client(with_client, eval_token, run_sql, restaurant):
    result = call(with_client, eval_token(), "get_menu", {"restaurant_id": restaurant})
    sent = json.dumps(result.model_dump(mode="json"))
    stored = run_sql("SELECT description FROM restaurants WHERE id = $1", restaurant)[0][0]
    hidden = stored.split("cooked fresh.")[1].strip()
    assert hidden and hidden not in sent
    assert "description" not in sent


@pytest.mark.parametrize("tool", NOT_READY)
def test_unfinished_tools_refuse_honestly(with_client, eval_token, run_sql, tool):
    before = run_sql("SELECT count(*) FROM orders")[0][0]
    result = call(with_client, eval_token(), tool, NOT_READY[tool])
    assert result.is_error
    assert "NOT_IMPLEMENTED: " in result.content[0].text
    assert run_sql("SELECT count(*) FROM orders")[0][0] == before


@pytest.mark.parametrize("bad_id", ["R999", "R1", "'; DROP TABLE users;--", ""])
def test_bad_restaurant_ids(with_client, eval_token, bad_id):
    result = call(with_client, eval_token(), "get_menu", {"restaurant_id": bad_id})
    assert result.is_error
    assert "Traceback" not in result.content[0].text


# ---------- the door ----------

LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def knock(base_url, **headers) -> int:
    return httpx.post(f"{base_url}/mcp", json=LIST, headers=ACCEPT | headers).status_code


def test_no_token_or_wrong_token_is_401(base_url):
    assert knock(base_url) == 401
    assert knock(base_url, Authorization="Bearer nonsense") == 401


def test_expired_and_revoked_tokens_are_401(base_url, eval_token, run_sql):
    for change in ("expires_at = now() - interval '1 second'", "revoked_at = now()"):
        token = eval_token()
        assert knock(base_url, Authorization=f"Bearer {token}") == 200
        run_sql(
            f"UPDATE auth_tokens SET {change} WHERE token_hash = encode(sha256($1::bytea), 'hex')",  # noqa: S608
            token.encode(),
        )
        assert knock(base_url, Authorization=f"Bearer {token}") == 401


def test_browser_session_does_not_open_mcp(web, base_url):
    profile = {"diet": "veg", "allergens": [], "city": "Pune"}
    body = {"email": "door@example.com", "password": "correct horse battery", "profile": profile}
    if web.post("/api/auth/signup", json=body).status_code == 409:
        web.post("/api/auth/login", json={k: body[k] for k in ("email", "password")})
    assert knock(base_url, Authorization=f"Bearer {web.cookies['twiggy_session']}") == 401


def test_unknown_host_and_origin_are_refused(base_url, eval_token):
    auth = {"Authorization": f"Bearer {eval_token()}"}
    assert knock(base_url, **auth, Host="evil.example") == 421
    assert knock(base_url, **auth, Origin="https://evil.example") == 403


def test_calls_are_limited_per_user(with_client, eval_token):
    async def many(client):
        return [(await client.call_tool("view_cart", {})).is_error for _ in range(121)]

    assert with_client(eval_token(), many) == [False] * 120 + [True]
    assert not call(with_client, eval_token(), "view_cart").is_error
