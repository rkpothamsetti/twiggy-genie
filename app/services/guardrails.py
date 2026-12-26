"""The safety rules. Plain code, no AI, so nothing written in a chat or a menu can change them.

Every path to an order (search, add, preview, place) asks these same functions.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from app.db.models import Dish, Profile, Restaurant
from app.errors import AppError
from app.services.food_rules import normalise_allergens
from app.services.words import words_of


@dataclass(frozen=True)
class Eater:
    """What may be eaten: the profile plus anything extra said, for one person or a whole group."""

    diet: str
    city: str
    allergens: frozenset[str]
    unverified: frozenset[str]  # allergens our menu data does not track
    friends_diets: frozenset[str] = frozenset()

    @property
    def diets(self) -> frozenset[str]:
        return self.friends_diets | {self.diet}

    def together_with(self, friends: Iterable[Profile]) -> "Eater":
        """In a group order every dish must suit everyone."""
        eater = self
        for friend in friends:
            eater = replace(
                eater,
                allergens=eater.allergens | set(friend.allergens),
                unverified=eater.unverified | set(friend.unverified_allergens),
                friends_diets=eater.friends_diets | {friend.diet},
            )
        return eater

    @classmethod
    def of(cls, profile: Profile, extra_allergens: Iterable[str] | None = None) -> "Eater":
        tracked, unverified = normalise_allergens(list(extra_allergens or []))
        return cls(
            diet=profile.diet,
            city=profile.city,
            allergens=frozenset(profile.allergens) | frozenset(tracked),
            unverified=frozenset(profile.unverified_allergens) | frozenset(unverified),
        )


def _fits_diet(diet: str, dish: Dish) -> bool:
    match diet:
        case "nonveg":
            return True
        case "eggetarian":
            return dish.veg_type in ("veg", "egg")
        case "veg":
            return dish.veg_type == "veg"
        case "jain":
            return dish.veg_type == "veg" and dish.jain_friendly
    return False  # an unknown diet is refused, never guessed


def dish_problem(eater: Eater, dish: Dish) -> AppError | None:
    found = eater.allergens & set(dish.allergens)
    # The data does not track fish, for example, but "Fish Fry" gives itself away.
    name = words_of(dish.name)
    found |= {a for a in eater.unverified if (words := words_of(a)) and words <= name}
    if found:
        return AppError(
            "ALLERGEN_BLOCKED",
            f"{dish.name} ({dish.id}) contains {', '.join(sorted(found))}, which this user "
            "must avoid. Offer another dish.",
            status=409,
        )
    if unfit := sorted(diet for diet in eater.diets if not _fits_diet(diet, dish)):
        whose = "group's" if eater.friends_diets else "user's"
        return AppError(
            "DIET_BLOCKED",
            f"{dish.name} ({dish.id}) does not fit the {whose} {' and '.join(unfit)} diet. "
            "Offer another dish.",
            status=409,
        )
    return None


def restaurant_problem(eater: Eater, restaurant: Restaurant) -> AppError | None:
    if restaurant.city != eater.city:
        return AppError(
            "OUT_OF_DELIVERY_AREA",
            f"{restaurant.name} is in {restaurant.city}, but the user is in {eater.city}.",
            status=409,
        )
    if not restaurant.is_open:
        return AppError(
            "RESTAURANT_CLOSED", f"{restaurant.name} is closed and takes no orders.", status=409
        )
    return None


def unverified_warning(eater: Eater) -> str | None:
    if not eater.unverified:
        return None
    return (
        f"Our menu data does not track {', '.join(sorted(eater.unverified))}, so we cannot say "
        "that this food is safe for that allergy."
    )
