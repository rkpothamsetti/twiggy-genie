"""Tests run against a real server and a real Postgres, the same way outside clients do."""

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://twiggy:twiggy_local_only@127.0.0.1:5433/twiggy_test"
)
VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    os.environ |= {
        "DATABASE_URL": TEST_DATABASE_URL,
        "ENVIRONMENT": "test",
        "PUBLIC_BASE_URL": url,
        # The tests create many users quickly; the limiter has tests of its own.
        "SIGNUP_PER_MINUTE_IP": "1000",
        "EVAL_TOKEN_PER_MINUTE_IP": "1000",
        "LOGIN_PER_MINUTE_IP": "1000",
    }
    for command in (["alembic", "upgrade", "head"], ["scripts.load_data"]):
        subprocess.run([sys.executable, "-m", *command], check=True)  # noqa: S603

    from app.main import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(), port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "the server did not start"
        time.sleep(0.05)
    yield url
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def web(base_url: str) -> Iterator[httpx.Client]:
    """A browser: keeps cookies and sends the Origin header."""
    with httpx.Client(base_url=base_url, headers={"Origin": base_url}, timeout=20) as client:
        yield client


@pytest.fixture
def eval_token(base_url: str) -> Callable[..., str]:
    def make(**changes) -> str:
        response = httpx.post(f"{base_url}/api/eval/token", json=VEG | changes, timeout=20)
        assert response.status_code == 200, response.text
        return response.json()["token"]

    return make


@pytest.fixture
def run_sql() -> Callable:
    import asyncpg

    def run(query: str, *args):
        async def go():
            connection = await asyncpg.connect(TEST_DATABASE_URL)
            try:
                return await connection.fetch(query, *args)
            finally:
                await connection.close()

        return asyncio.run(go())

    return run


@pytest.fixture
def with_client(base_url: str) -> Callable:
    """Runs some work with the official MCP client, connected over real HTTP."""

    def run(token, work):
        async def go():
            headers = {"Authorization": f"Bearer {token}"}
            async with httpx2.AsyncClient(headers=headers, timeout=20) as http:
                transport = streamable_http_client(f"{base_url}/mcp", http_client=http)
                async with Client(transport) as client:
                    return await work(client)

        return asyncio.run(go())

    return run


class Buyer:
    """One test user talking to the MCP server."""

    def __init__(self, token: str, with_client: Callable):
        self.token = token
        self._with_client = with_client

    def raw(self, tool: str, **args):
        return self._with_client(self.token, lambda c: c.call_tool(tool, args))

    def ok(self, tool: str, **args) -> dict:
        result = self.raw(tool, **args)
        assert not result.is_error, result.content[0].text
        return result.structured_content

    def refused(self, tool: str, **args) -> str:
        """The error text without the SDK's prefix. It starts with our error code."""
        result = self.raw(tool, **args)
        assert result.is_error, f"{tool} should have been refused"
        return result.content[0].text.removeprefix(f"Error executing tool {tool}: ")


@pytest.fixture
def buyer(eval_token, with_client) -> Callable[..., Buyer]:
    def make(**profile) -> Buyer:
        defaults = {"diet": "nonveg", "allergens": [], "budget": None}
        return Buyer(eval_token(**(defaults | profile)), with_client)

    return make
