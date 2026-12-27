"""Keeps the model's notes to itself off the user's screen.

Small models sometimes write "Now call preview_order" or "Tell the user it is placed" into their
answer. The prompt forbids it, but only code can promise it.
"""

import re

NOTE = re.compile(
    r"\b(?:search_restaurants|get_menu|add_to_cart|view_cart|preview_order|place_order|track_order"
    r"|cancel_order|dish_id|restaurant_id|confirmation_id|answer_in|app data)\b"
    r"|\b[DR]\d{3,4}\b|\bthe user\b",
    re.IGNORECASE,
)
SENTENCE = re.compile(r"[^.!?\n]*[.!?\n]+\s*")
# An answer starts to appear after this many letters. Words written before a tool call are notes,
# and nearly always shorter.
HOLD = 160
NOTHING_LEFT = "Sorry, I lost my words. What would you like to do next?"


class Speech:
    """One answer of the model. Text goes in as it arrives; what may be shown comes out."""

    def __init__(self) -> None:
        self._sentence = ""  # not finished yet
        self._held = ""  # finished, but maybe only an introduction to a tool call
        self._before_note = ""
        self._streaming = False
        self._had_note = False
        self._shown = False

    def hear(self, piece: str) -> str:
        self._sentence += piece
        while whole := SENTENCE.match(self._sentence):
            # More dots or spaces may still be coming.
            if whole.end() == len(self._sentence):
                break
            self._sentence = self._sentence[whole.end() :]
            self._add(whole[0])
        if self._had_note:  # wait for the end: more notes may follow
            return ""
        self._streaming = self._streaming or len(self._held) >= HOLD
        return self._release() if self._streaming else ""

    def end(self, used_tools: bool) -> str:
        """The rest. Everything still held before a tool call was a note."""
        if self._sentence:
            self._add(self._sentence)
            self._sentence = ""
        if used_tools:
            return ""
        if not self._held.strip() and not self._shown:
            self._held = self._before_note if self._before_note.strip() else NOTHING_LEFT
        return self._release()

    def _add(self, sentence: str) -> None:
        if NOTE.search(sentence):
            # The answer comes after the last note. What came before it belonged to the notes.
            self._before_note += self._held
            self._held, self._had_note = "", True
        else:
            self._held += sentence

    def _release(self) -> str:
        text, self._held = self._held, ""
        if not self._shown:
            text = text.lstrip()
        self._shown = self._shown or bool(text)
        return text


def spoken(blocks: list[dict]) -> str:
    """What the user saw of a saved answer."""
    speech = Speech()
    used_tools = any(block["type"] == "tool_use" for block in blocks)
    text = "".join(block["text"] for block in blocks if block["type"] == "text")
    return (speech.hear(text) + speech.end(used_tools)).strip() if text else ""
