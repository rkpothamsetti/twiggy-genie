"""The words we accept for diets, allergens and cities, turned into the dataset's own words."""

from typing import Literal

from app.errors import AppError

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]

TRACKED_ALLERGENS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

_ALLERGEN_WORDS: dict[str, set[str]] = {
    "milk": {"dairy"},
    "lactose": {"dairy"},
    "wheat": {"gluten"},
    "soya": {"soy"},
    "soybean": {"soy"},
    "peanuts": {"peanut"},
    "groundnut": {"peanut"},
    "groundnuts": {"peanut"},
    "tree_nuts": {"tree_nut"},
    "treenut": {"tree_nut"},
    "treenuts": {"tree_nut"},
    "cashew": {"tree_nut"},
    "almond": {"tree_nut"},
    "walnut": {"tree_nut"},
    "pistachio": {"tree_nut"},
    # "nuts" is unclear, so take the safer meaning: both kinds.
    "nut": {"peanut", "tree_nut"},
    "nuts": {"peanut", "tree_nut"},
    "eggs": {"egg"},
    "prawn": {"shellfish"},
    "prawns": {"shellfish"},
    "shrimp": {"shellfish"},
    "crab": {"shellfish"},
    # Hindi, in both alphabets.
    "moongfali": {"peanut"},
    "mungfali": {"peanut"},
    "मूंगफली": {"peanut"},
    "मूँगफली": {"peanut"},
    "doodh": {"dairy"},
    "दूध": {"dairy"},
    "anda": {"egg"},
    "ande": {"egg"},
    "अंडा": {"egg"},
    "अंडे": {"egg"},
    "kaju": {"tree_nut"},
    "काजू": {"tree_nut"},
    "badam": {"tree_nut"},
    "बादाम": {"tree_nut"},
    "jhinga": {"shellfish"},
    "झींगा": {"shellfish"},
    "maida": {"gluten"},
    "मैदा": {"gluten"},
    "gehu": {"gluten"},
    "गेहूं": {"gluten"},
}

ALLERGEN_WORDS = TRACKED_ALLERGENS | _ALLERGEN_WORDS.keys()

_DIET_WORDS = {
    "vegetarian": "veg",
    "non_veg": "nonveg",
    "non_vegetarian": "nonveg",
    "nonvegetarian": "nonveg",
}

# The middle of each city's restaurants. Used when a user has no exact location.
CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.968, 77.587),
    "Chennai": (13.069, 80.275),
    "Delhi": (28.622, 77.215),
    "Hyderabad": (17.389, 78.480),
    "Mumbai": (19.059, 72.878),
    "Pune": (18.512, 73.874),
}
_CITY_WORDS = {
    "bangalore": "Bengaluru",
    "new delhi": "Delhi",
    "bombay": "Mumbai",
    "madras": "Chennai",
}
_CITY_WORDS |= {name.lower(): name for name in CITY_CENTRES}


def _key(word: str) -> str:
    return "_".join(word.lower().replace("-", " ").replace("_", " ").split())


def normalise_diet(word: str) -> str:
    key = _key(word)
    return _DIET_WORDS.get(key, key)


def normalise_allergens(words: list[str]) -> tuple[list[str], list[str]]:
    """Returns (allergens our data tracks, allergens it does not)."""
    tracked: set[str] = set()
    unverified: set[str] = set()
    for word in words:
        key = _key(word)
        if not key or key == "none":
            continue
        if key in TRACKED_ALLERGENS:
            tracked.add(key)
        elif key in _ALLERGEN_WORDS:
            tracked |= _ALLERGEN_WORDS[key]
        else:
            unverified.add(key)
    return sorted(tracked), sorted(unverified)


def normalise_city(word: str) -> str:
    city = _CITY_WORDS.get(" ".join(word.lower().split()))
    if city is None:
        raise AppError(
            "INVALID_INPUT", f"We deliver only in: {', '.join(sorted(CITY_CENTRES))}.", status=422
        )
    return city
