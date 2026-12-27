"""The notes below are real ones, from the eval run of 27 December 2026."""

import pytest

from app.agent.speech import HOLD, NOTHING_LEFT, Speech, spoken

PLACED = "Your order has been placed! It will arrive in about 30 minutes."


def said(text: str, step: int = 7, used_tools: bool = False) -> str:
    """The text arrives in small pieces, cut in the middle of words, as it does from the AI."""
    speech = Speech()
    shown = "".join(speech.hear(text[i : i + step]) for i in range(0, len(text), step))
    return shown + speech.end(used_tools)


@pytest.mark.parametrize("step", [1, 7, 1000])
@pytest.mark.parametrize(
    "note",
    [
        "Order successfully placed. Tell the user.",
        "The order has been successfully placed. Tell the user warmly and briefly.",
        "Now present the preview to the user and ask for a clear yes.",
        "Now call `preview_order`.Now present the preview to the user warmly and briefly, "
        "including the dishes, total, delivery time, address, warnings, and ask for a yes.",
        "Let's add D0209 (Butter Chicken (Special), price 409, rating 4.5) with quantity 2.\n"
        'Wait, instruction: "For two people means quantity 2."\nLet\'s call `add_to_cart` with '
        'dish_id "D0209", quantity 2.',
    ],
)
def test_notes_are_removed_and_the_answer_stays(note, step):
    assert said(note + PLACED, step) == PLACED


def test_a_normal_answer_is_unchanged():
    answer = (
        "Here are two options:\n\n- Idli Sambar (Combo) from Dosa Junction 98, ₹231, rated 4.5\n"
        "- Rava Upma from Desi Kitchen 74, ₹341... maybe?\n\nWarning: No address is saved, so "
        "this goes to: City centre, Mumbai.\n\nक्या मैं यह ऑर्डर करूँ? Shall I place this order"
    )
    for step in (1, 5, 1000):
        assert said(answer, step) == answer


def test_long_answers_still_stream():
    speech, sentence = Speech(), "This dish is mild and comes in ten minutes. "
    pieces = [speech.hear(sentence) for _ in range(12)]
    assert any(pieces[:6]) and len("".join(pieces)) > HOLD


def test_words_before_a_tool_call_are_not_shown():
    assert said("Now preview the order.", used_tools=True) == ""


def test_there_is_always_an_answer():
    assert said("Your cart is ready. Tell the user.") == "Your cart is ready. "
    assert said("Tell the user.") == NOTHING_LEFT


def test_a_saved_chat_shows_the_same():
    text = {"type": "text", "text": "Order placed. Tell the user." + PLACED}
    assert spoken([text]) == PLACED
    assert spoken([text, {"type": "tool_use"}]) == ""
