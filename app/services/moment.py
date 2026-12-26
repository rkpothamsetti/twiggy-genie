"""The time and weather, so Genie can suggest hot soup on a rainy evening."""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

import httpx2

from app.services.food_rules import CITY_CENTRES

log = logging.getLogger("twiggy")
INDIA = timezone(timedelta(hours=5, minutes=30))
URL = "https://api.open-meteo.com/v1/forecast"
KEEP_SECONDS = 1800
PATIENCE_SECONDS = 2  # weather is a nicety, so it may never hold up a chat


def meal_at(hour: int) -> str:
    if 5 <= hour < 11:
        return "breakfast"
    if 11 <= hour < 16:
        return "lunch"
    if 16 <= hour < 19:
        return "evening snack"
    if 19 <= hour < 23:
        return "dinner"
    return "late-night snack"


def now_in_india(now: datetime | None = None) -> str:
    local = (now or datetime.now(INDIA)).astimezone(INDIA)
    return f"{local:%A %H:%M}, {meal_at(local.hour)} time"


def describe(celsius: float, code: int) -> str:
    """The code is the weather service's number for the kind of weather (WMO code)."""
    if code >= 95:
        sky = "thunderstorm"
    elif code >= 51:
        sky = "rain"
    elif code in (45, 48):
        sky = "fog"
    else:
        sky = "cloudy" if code == 3 else "clear"
    feel = "hot" if celsius >= 32 else "cold" if celsius <= 18 else "mild"
    return f"{sky}, {round(celsius)}°C, {feel}"


class Weather:
    """Asks about the city centre only. Nothing about the user leaves our server."""

    def __init__(self, enabled: bool, http_client: httpx2.AsyncClient | None = None):
        self._enabled = enabled
        self._http = http_client
        self._known: dict[str, tuple[float, str | None]] = {}

    async def in_city(self, city: str) -> str | None:
        if not self._enabled:
            return None
        asked_at, words = self._known.get(city, (float("-inf"), None))
        if time.monotonic() - asked_at > KEEP_SECONDS:
            # Failures are remembered too, so a broken service does not slow every chat.
            words = await self._ask(city)
            self._known[city] = (time.monotonic(), words)
        return words

    async def _ask(self, city: str) -> str | None:
        latitude, longitude = CITY_CENTRES[city]
        where = {"latitude": latitude, "longitude": longitude}
        self._http = self._http or httpx2.AsyncClient()
        try:
            async with asyncio.timeout(PATIENCE_SECONDS):
                answer = await self._http.get(
                    URL, params=where | {"current": "temperature_2m,weather_code"}
                )
            current = answer.raise_for_status().json()["current"]
            return describe(float(current["temperature_2m"]), int(current["weather_code"]))
        except (TimeoutError, httpx2.HTTPError, KeyError, TypeError, ValueError) as error:
            log.warning("no weather: %s", type(error).__name__)
            return None
