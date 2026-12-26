"""Remembers limits the user states in a chat, so the model cannot forget them."""

import re
from dataclasses import dataclass, field

from app.services.food_rules import ALLERGEN_WORDS, normalise_allergens

_FOOD = "|".join(
    sorted((re.escape(w).replace("_", "[ _-]") for w in ALLERGEN_WORDS), key=len, reverse=True)
)
# Python does not count Hindi vowel signs as letters, so \b fails there. These two do not.
_START, _END = r"(?<![\w\u0900-\u097f])", r"(?![\w\u0900-\u097f])"
_AND = r"(?:,|and|or|&|aur|ya|और|या)"
_FOOD_LIST = rf"(?:any\s+)?(?:{_FOOD}){_END}(?:\s*{_AND}\s*(?:or\s+|and\s+)?(?:{_FOOD}){_END})*"
_AVOID = re.compile(
    r"\b(?:no|without|avoid|allergic\s+to|allergy\s+to|(?:can't|cannot|can\s+not|don't)\s+"
    rf"(?:eat|have))\s+({_FOOD_LIST})"
    rf"|\b({_FOOD})[\s-]+(?:free|allergy|allergic)\b"
    # Hindi puts the "no" after the food: "mungfali nahi", "doodh se allergy hai".
    rf"|{_START}({_FOOD_LIST})\s+(?:(?:nahi|nahin|nai|mat|नहीं|मत){_END}"
    r"|(?:se|ke|से|के)\s+(?:allergy|allergic|bina|bagair|एलर्जी|बिना))"
)
_MONEY = r"(?:rs\.?|inr|₹|rupees)?\s*(\d[\d,]*)"
_NOT_MONEY = r"(?![\d,]*\s*(?:min|minute|minutes|mins|km|star|stars|each|per|a\s+plate|people)\b)"
_LIMIT = re.compile(
    rf"\b(?:under|below|within|less\s+than|at\s+most|max(?:imum)?|up\s*to|budget(?:\s+(?:is|of))?)"
    rf"\s+(?:of\s+)?{_MONEY}{_NOT_MONEY}"
)
# "400 ke andar", "300 se kam", "500 tak", "४०० के अंदर"
_LIMIT_HINDI = re.compile(
    rf"{_START}{_MONEY}\s*(?:rs|rupees|rupaye|rupay|rupee|रुपये|रुपए)?\s*"
    rf"(?:(?:ke|के)\s+(?:andar|under|niche|neeche|अंदर|नीचे)|(?:se|से)\s+(?:kam|कम)|tak|तक){_END}"
)
_NO_LIMIT = re.compile(
    r"\b(?:any\s+price|no\s+(?:price\s+)?limit|no\s+budget|"
    r"(?:forget|ignore|drop)\s+the\s+(?:price|budget|limit))\b"
)


@dataclass
class StatedLimits:
    max_total: int | None = None
    allergens: list[str] = field(default_factory=list)

    def hear(self, message: str) -> None:
        text = message.lower().replace("’", "'")
        for match in _AVOID.finditer(text):
            foods = match[1] or match[2] or match[3]
            self.avoid(re.split(r"\s*(?:,|&|\b(?:and|or|any|aur|ya)\b|और|या)\s*", foods))
        if _NO_LIMIT.search(text):
            self.max_total = None
        for match in (*_LIMIT.finditer(text), *_LIMIT_HINDI.finditer(text)):
            amount = int(match[1].replace(",", ""))
            if amount > 0:
                self.max_total = amount

    def avoid(self, words: list[str]) -> None:
        tracked, unverified = normalise_allergens(words)
        self.allergens = sorted({*self.allergens, *tracked, *unverified})[:20]

    def apply(self, tool: str, args: dict) -> dict:
        """Adds the limits to a tool call. The model can make them stricter, never looser."""
        args = dict(args)
        if tool in ("search_restaurants", "add_to_cart", "preview_order"):
            said = args.get("exclude_allergens")
            if isinstance(said, list):
                self.avoid([word for word in said if isinstance(word, str)])
            if self.allergens:
                args["exclude_allergens"] = self.allergens
        price = {"search_restaurants": "max_price", "preview_order": "max_total"}.get(tool)
        if price and self.max_total is not None:
            asked = args.get(price)
            args[price] = min(asked, self.max_total) if isinstance(asked, int) else self.max_total
        return args
