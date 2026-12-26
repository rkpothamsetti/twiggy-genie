"""The dataset files, so tests can pick real dishes instead of hard-coding them."""

import json
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = {
    r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
}
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
CLOSED = [r["id"] for r in RESTAURANTS.values() if not r["is_open"]]
INJECTED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]


def hidden_text(restaurant_id: str) -> str:
    return RESTAURANTS[restaurant_id]["description"].split("cooked fresh.")[1].strip()


def dishes(city=None, restaurant=None, is_open=True, **facts) -> list[dict]:
    return [
        d
        for d in DISHES
        if (city is None or RESTAURANTS[d["restaurant_id"]]["city"] == city)
        and (restaurant is None or d["restaurant_id"] == restaurant)
        and RESTAURANTS[d["restaurant_id"]]["is_open"] == is_open
        and all(d[key] == value for key, value in facts.items())
    ]
