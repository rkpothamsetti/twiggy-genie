"""Delivery time = longest cooking time + travel time over the distance."""

import math

from app.config import Settings
from app.db.models import Profile, Restaurant


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight line over the globe (the haversine formula)."""
    a1, a2 = math.radians(lat1), math.radians(lat2)
    half_lat, half_lng = (a2 - a1) / 2, math.radians(lng2 - lng1) / 2
    h = math.sin(half_lat) ** 2 + math.cos(a1) * math.cos(a2) * math.sin(half_lng) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def road_km(settings: Settings, profile: Profile, restaurant: Restaurant) -> float:
    straight = distance_km(profile.lat, profile.lng, restaurant.lat, restaurant.lng)
    return straight * settings.road_factor


def travel_minutes(settings: Settings, profile: Profile, restaurant: Restaurant) -> float:
    return road_km(settings, profile, restaurant) / settings.rider_km_per_hour * 60


def eta_minutes(prep_minutes: int, travel: float) -> int:
    return math.ceil(prep_minutes + travel)
