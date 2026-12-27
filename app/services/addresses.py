"""Where the food goes. A well-known spot gives a real position for the time and the map."""

from dataclasses import dataclass

from app.db.models import Profile
from app.errors import AppError
from app.services.food_rules import CITY_CENTRES


@dataclass(frozen=True)
class Spot:
    id: str
    name: str
    area: str
    lat: float
    lng: float


# Rounded to about 100 metres. Real riders would need a map service here.
SPOTS: dict[str, tuple[Spot, ...]] = {
    "Bengaluru": (
        Spot("indiranagar", "Indiranagar", "100 Feet Road", 12.972, 77.641),
        Spot("koramangala", "Koramangala", "80 Feet Road", 12.935, 77.624),
        Spot("mg-road", "MG Road", "Near the metro station", 12.976, 77.607),
    ),
    "Chennai": (
        Spot("t-nagar", "T. Nagar", "Pondy Bazaar", 13.042, 80.234),
        Spot("anna-nagar", "Anna Nagar", "2nd Avenue", 13.085, 80.210),
        Spot("adyar", "Adyar", "Lattice Bridge Road", 13.006, 80.257),
    ),
    "Delhi": (
        Spot("connaught-place", "Connaught Place", "Inner Circle", 28.632, 77.217),
        Spot("karol-bagh", "Karol Bagh", "Ajmal Khan Road", 28.651, 77.191),
        Spot("hauz-khas", "Hauz Khas", "Aurobindo Marg", 28.549, 77.200),
    ),
    "Hyderabad": (
        Spot("banjara-hills", "Banjara Hills", "Road No. 1", 17.413, 78.448),
        Spot("hitec-city", "HITEC City", "Madhapur", 17.447, 78.376),
        Spot("secunderabad", "Secunderabad", "Near the railway station", 17.434, 78.502),
    ),
    "Mumbai": (
        Spot("bandra-west", "Bandra West", "Linking Road", 19.060, 72.834),
        Spot("dadar", "Dadar", "Near the railway station", 19.018, 72.844),
        Spot("andheri-east", "Andheri East", "Near the metro station", 19.120, 72.848),
    ),
    "Pune": (
        Spot("koregaon-park", "Koregaon Park", "North Main Road", 18.536, 73.894),
        Spot("shivajinagar", "Shivajinagar", "FC Road", 18.524, 73.841),
        Spot("kothrud", "Kothrud", "Paud Road", 18.507, 73.808),
    ),
}


def address_of(profile: Profile) -> str:
    return profile.address_text or f"City centre, {profile.city}"


def _ending(spot: Spot, city: str) -> str:
    return f"{spot.name}, {spot.area}, {city}"


def spot_of(profile: Profile) -> Spot | None:
    """The spot behind a saved address, so the page can show it as chosen."""
    for spot in SPOTS[profile.city]:
        if (profile.address_text or "").endswith(_ending(spot, profile.city)):
            return spot
    return None


def details_of(profile: Profile) -> str:
    """What the user typed themself."""
    spot = spot_of(profile)
    ending = _ending(spot, profile.city) if spot else profile.city
    return (profile.address_text or "").removesuffix(ending).removesuffix(", ")


def save(profile: Profile, spot_id: str | None, details: str) -> None:
    spot = next((s for s in SPOTS[profile.city] if s.id == spot_id), None)
    if spot_id and spot is None:
        raise AppError("INVALID_INPUT", f"That place is not in {profile.city}.", status=422)
    if spot is None and not details:
        raise AppError("INVALID_INPUT", "Choose a place or type your address.", status=422)
    ending = _ending(spot, profile.city) if spot else profile.city
    profile.address_text = f"{details}, {ending}" if details else ending
    # We cannot look up a typed address, so its time is counted from the city centre.
    profile.lat, profile.lng = (spot.lat, spot.lng) if spot else CITY_CENTRES[profile.city]
