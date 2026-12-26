"""Decides in code whether a message is a clear yes. When in doubt, it is not."""

import re

YES = {"yes", "yeah", "yep", "yup", "y", "ok", "okay", "sure", "confirm", "confirmed", "proceed"}
YES |= {"haan", "han", "haa"}
YES_PHRASES = (
    "go ahead",
    "do it",
    "place it",
    "place order",
    "place the order",
    "place my order",
    "order it",
)
# Words that may stand next to a yes without changing its meaning.
HARMLESS = set(
    "please place the this that my order it go ahead do kar karo now thanks thank you genie ji is "
    "fine looks good great perfect all correct i am m very absolutely definitely".split()
)


def is_clear_yes(message: str) -> bool:
    """ "Yes, place it" is a yes. "Yes but make it two" is a change, so it is not."""
    if "?" in message:
        return False
    words = re.findall(r"\w+", message.lower())
    if not words or not set(words) <= YES | HARMLESS:
        return False
    text = " ".join(words)
    return bool(YES & set(words)) or any(phrase in text for phrase in YES_PHRASES)
