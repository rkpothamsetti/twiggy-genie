"""Splits text into comparable words, so "2 Paneer Biryanis" matches "Paneer Biryani"."""

import re


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words_of(text: str) -> set[str]:
    return {_singular(word) for word in re.findall(r"[a-z0-9]+", text.lower())}
