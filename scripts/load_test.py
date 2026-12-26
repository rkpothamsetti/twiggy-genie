"""Sends many requests at the same moment and checks that no order is lost or doubled.

python -m scripts.load_test --url http://127.0.0.1:8000 --users 300

Each user orders through /mcp. Every step is one burst: all users do it at the same time, and
place_order is sent twice per user. Eval tokens are created first, so raise
EVAL_TOKEN_PER_MINUTE_IP on the server you test. Use it only against your own server.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time

import httpx

ACCEPT = {"Accept": "application/json, text/event-stream"}


class Report:
    def __init__(self) -> None:
        self.failed = False

    def line(self, step: str, seconds: list[float], wall: float, problems: list[str]) -> None:
        slow = sorted(seconds)[int(len(seconds) * 0.95) - 1]
        print(
            f"{step:<20} {len(seconds):>4} requests in {wall:5.2f} s   "
            f"median {statistics.median(seconds):5.2f} s   95% under {slow:5.2f} s   "
            f"errors {len(problems)}"
        )
        for problem in sorted(set(problems))[:3]:
            print(f"    {problem[:160]}")
        self.failed |= bool(problems)


async def call(client: httpx.AsyncClient, token: str, tool: str, args: dict) -> tuple:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": args},
    }
    started = time.perf_counter()
    try:
        response = await client.post(
            "/mcp", json=body, headers=ACCEPT | {"Authorization": f"Bearer {token}"}
        )
    except httpx.HTTPError as error:
        return time.perf_counter() - started, None, type(error).__name__
    seconds = time.perf_counter() - started
    if response.status_code != 200:
        return seconds, None, f"HTTP {response.status_code}"
    result = response.json().get("result") or {}
    if "structuredContent" not in result or result.get("isError"):
        return seconds, None, json.dumps(result.get("content") or response.json())
    return seconds, result["structuredContent"], None


async def main(url: str, users: int) -> bool:
    report = Report()
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(base_url=url, timeout=60, limits=limits) as client:

        async def burst(step: str, tool: str, jobs: list[tuple[str, dict]], expected=()) -> list:
            started = time.perf_counter()
            answers = await asyncio.gather(*[call(client, t, tool, a) for t, a in jobs])
            wall = time.perf_counter() - started
            problems = [e for _, _, e in answers if e and not any(code in e for code in expected)]
            report.line(step, [s for s, _, _ in answers], wall, problems)
            return [answer for _, answer, _ in answers]

        profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        tokens = []
        for _ in range(users):
            response = await client.post("/api/eval/token", json=profile)
            response.raise_for_status()
            tokens.append(response.json()["token"])

        found = await burst(
            "search_restaurants", "search_restaurants", [(t, {"limit": 20}) for t in tokens]
        )
        first = next(answer for answer in found if answer)
        dishes = [d["dish_id"] for r in first["restaurants"] for d in r["matching_dishes"]]
        adds = [(t, {"dish_id": dishes[i % len(dishes)]}) for i, t in enumerate(tokens)]
        await burst("add_to_cart", "add_to_cart", adds)
        previews = await burst("preview_order", "preview_order", [(t, {}) for t in tokens])
        places = [
            (t, {"confirmation_id": p["confirmation_id"]})
            for t, p in zip(tokens, previews, strict=True)
            if p
            for _ in range(2)
        ]
        placed = await burst(
            "place_order (x2)", "place_order", places, expected=("CONFIRMATION_ALREADY_USED",)
        )
        orders = [p["order"]["order_id"] for p in placed if p]
        await burst("track_order", "track_order", [(t, {}) for t in tokens])
    print(f"users {users}   orders placed {len(orders)}   different orders {len(set(orders))}")
    return not report.failed and len(orders) == len(set(orders)) == users


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, default=300)
    options = parser.parse_args()
    passed = asyncio.run(main(options.url, options.users))
    print("PASSED" if passed else "FAILED")
    sys.exit(0 if passed else 1)
