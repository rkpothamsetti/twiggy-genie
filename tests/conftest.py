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
import pytest
import uvicorn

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
