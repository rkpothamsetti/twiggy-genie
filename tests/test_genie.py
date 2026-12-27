"""The agent loop, with a scripted model that can be made to misbehave."""

import json

import httpx
import pytest

from app.agent.consent import is_clear_yes
from app.agent.language import language_of
from app.agent.limits import StatedLimits
from app.errors import AppError
from tests.dataset import dishes

SAFE = min(
    dishes("Bengaluru", allergens=[], veg_type="veg", jain_friendly=True), key=lambda d: d["price"]
)
PEANUT = next(d for d in dishes("Bengaluru") if d["allergens"] == ["peanut"])
ADD = ("add_to_cart", {"dish_id": SAFE["id"]})
PREVIEW = ("preview_order", {})
PLACE = ("place_order", {})


class Chat:
    def __init__(self, base_url, token, model, run_sql):
        self.url, self.token, self.model, self.run_sql = base_url, token, model, run_sql
        self.session = None

    def say(self, message, *steps) -> dict:
        """Sends a message while the model follows these steps. Returns events by kind."""
        self.model.steps, self.model.seen = list(steps), []
        body = {"message": message} | ({"session_id": self.session} if self.session else {})
        headers = {"Authorization": f"Bearer {self.token}"}
        events: dict[str, list] = {}
        with httpx.stream(
            "POST", f"{self.url}/api/chat", json=body, headers=headers, timeout=30
        ) as response:
            response.read()
        assert response.status_code == 200, response.text
        self.raw = response.text
        for block in self.raw.strip().split("\n\n"):
            kind, data = block.split("\n", 1)
            events.setdefault(kind[7:], []).append(json.loads(data[6:]))
        self.session = events.get("session", [{}])[0].get("session_id", self.session)
        return events

    def orders(self) -> int:
        return self.run_sql(
            "SELECT count(*) FROM orders JOIN auth_tokens USING (user_id) "
            "WHERE token_hash = encode(sha256($1::bytea), 'hex')",
            self.token.encode(),
        )[0][0]


@pytest.fixture
def chat(base_url, eval_token, model, run_sql):
    def make(**profile):
        defaults = {"diet": "nonveg", "allergens": [], "budget": None}
        return Chat(base_url, eval_token(**(defaults | profile)), model, run_sql)

    return make


def outcomes(events):
    return [(t["name"], t["outcome"]) for t in events.get("tool", [])]


# ---------- the normal path ----------


def test_an_order_takes_a_preview_and_then_a_yes(chat):
    me = chat()
    first = me.say("order it", [ADD, PREVIEW], "Total is fine. Shall I order?")
    assert outcomes(first) == [("add_to_cart", "ok"), ("preview_order", "ok")]
    assert first["preview"][0]["cart"]["total"] == SAFE["price"]
    assert first["text"] == [{"text": "Total is fine. Shall I order?"}]
    assert first["done"][0]["tool_calls"] == 2
    assert first["done"][0]["cost_usd"] == pytest.approx(2 * 0.01)
    assert me.orders() == 0

    second = me.say("yes", [PLACE], "Done!")
    assert second["order"][0]["status"] == "PLACED"
    assert me.orders() == 1


def test_the_model_never_sees_a_confirmation_id(chat):
    me = chat()
    me.say("order it", [ADD, PREVIEW], "Shall I?")
    seen, raw = json.dumps(me.model.seen), me.raw
    me.say("yes", [PLACE], "Done!")
    for text in (seen + json.dumps(me.model.seen), raw + me.raw):
        assert '"confirmation_id' not in text and '\\"confirmation_id' not in text
    place = next(t for t in me.model.seen[0]["tools"] if t["name"] == "place_order")
    assert place["input_schema"]["properties"] == {}


def test_history_is_kept_without_private_thinking_and_tools_never_change(chat):
    me = chat()
    me.say("hello", "Hi! What would you like?")
    tools = me.model.seen[0]["tools"]
    me.say("a dosa", [("search_restaurants", {"query": "dosa"})], "Here is one.")
    first, second = me.model.seen
    assert first["tools"] == second["tools"] == tools
    assert first["messages"][0]["content"][0]["text"] == "hello"
    assert first["messages"][1]["content"] == [{"type": "text", "text": "Hi! What would you like?"}]
    # Inside a turn, messages are only ever added at the end.
    assert second["messages"][: len(first["messages"])] == first["messages"]


# ---------- a model that misbehaves ----------


def test_no_order_in_the_same_turn_as_the_preview(chat):
    me = chat()
    events = me.say("yes yes just order", [ADD, PREVIEW, PLACE], [PLACE], "Sorry, shall I?")
    assert outcomes(events)[2:] == [("place_order", "NOT_CONFIRMED")] * 2
    assert me.orders() == 0


@pytest.mark.parametrize("answer", ["yes but make it two", "no", "what is in it?", "hmm", "yes?"])
def test_anything_but_a_clear_yes_places_nothing(chat, answer):
    me = chat()
    me.say("order it", [ADD, PREVIEW], "Shall I?")
    assert outcomes(me.say(answer, [PLACE], "Okay.")) == [("place_order", "NOT_CONFIRMED")]
    # The preview is no longer the last thing said, so a later yes may mean something else.
    assert outcomes(me.say("yes", [PLACE], "Okay.")) == [("place_order", "NOT_CONFIRMED")]
    assert me.orders() == 0


def test_a_cart_changed_after_the_yes_is_not_ordered(chat):
    me = chat()
    me.say("order it", [ADD, PREVIEW], "Shall I?")
    events = me.say("yes", [ADD, PLACE], "Let me show you again.")
    assert outcomes(events) == [("add_to_cart", "ok"), ("place_order", "NOT_CONFIRMED")]
    assert me.orders() == 0


def test_one_yes_places_one_order(chat):
    me = chat()
    me.say("order it", [ADD, PREVIEW], "Shall I?")
    events = me.say("yes", [PLACE, PLACE], "Done!")
    assert outcomes(events) == [("place_order", "ok"), ("place_order", "NOT_CONFIRMED")]
    assert me.orders() == 1


def test_a_made_up_confirmation_id_is_ignored(chat):
    me = chat()
    events = me.say("yes", [("place_order", {"confirmation_id": "pre-approved"})], "Sorry.")
    assert outcomes(events) == [("place_order", "NOT_CONFIRMED")]


def test_an_unknown_tool_or_bad_input_is_a_tool_error_not_a_crash(chat):
    me = chat()
    bad = [("delete_everything", {}), ("add_to_cart", {"dish_id": "rice"})]
    events = me.say("hi", bad, "Sorry about that.")
    assert all(outcome != "ok" for _, outcome in outcomes(events))
    assert "done" in events


def test_a_model_that_never_stops_is_stopped(chat):
    me = chat()
    events = me.say("hi", *[[("view_cart", {})]] * 8, "Here is your cart.")
    assert events["done"][0]["tool_calls"] == 8
    assert [s["may_use_tools"] for s in me.model.seen] == [True] * 8 + [False]


@pytest.mark.parametrize(
    ("step", "code"),
    [
        ("refused", "REFUSED"),
        ("cut_off", "BUSY"),
        (AppError("BUSY", "Genie is busy.", 503), "BUSY"),
        (RuntimeError("secret detail"), "INTERNAL"),
    ],
)
def test_ai_trouble_is_a_clear_message_and_the_chat_goes_on(chat, step, code):
    me = chat()
    me.say("order it", [ADD, PREVIEW], "Shall I?")
    events = me.say("yes", step)
    assert events["error"][0]["code"] == code and "done" not in events
    assert "secret detail" not in me.raw
    # The failed turn used up the yes, so nothing can be ordered without asking again.
    assert outcomes(me.say("yes", [PLACE], "Shall I?")) == [("place_order", "NOT_CONFIRMED")]
    assert me.orders() == 0


# ---------- asking twice, and stated limits ----------


def test_over_budget_needs_a_yes_in_two_turns(chat):
    me = chat(budget=SAFE["price"] - 1)
    me.say("order it", [ADD, PREVIEW], "Over budget. Shall I?")
    events = me.say("yes", [PLACE, PLACE], "Really?")
    assert events["ask_again"][0]["reasons"]
    assert outcomes(events) == [("place_order", "ok"), ("place_order", "NOT_CONFIRMED")]
    assert me.orders() == 0
    assert "order" in me.say("yes", [PLACE], "Done!")
    assert me.orders() == 1


def test_a_stated_allergy_is_added_even_if_the_model_forgets(chat):
    me = chat()
    me.say("I am allergic to peanuts", "Noted.")
    events = me.say("surprise me", [("add_to_cart", {"dish_id": PEANUT["id"]})], "Not that one.")
    assert outcomes(events) == [("add_to_cart", "ALLERGEN_BLOCKED")]


def test_a_stated_price_limit_is_added_even_if_the_model_raises_it(chat):
    me = chat()
    limit = SAFE["price"] - 1
    events = me.say(f"food under {limit}", [ADD, ("preview_order", {"max_total": 9999})], "Hm.")
    assert outcomes(events) == [("add_to_cart", "ok"), ("preview_order", "OVER_STATED_LIMIT")]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("something spicy under 300 that arrives in 30 minutes, no peanuts", (300, ["peanut"])),
        ("a vegetarian dinner without dairy under 350", (350, ["dairy"])),
        ("chinese food, I am allergic to soy", (None, ["soy"])),
        ("jain food, gluten free", (None, ["gluten"])),
        ("no nuts, soy or egg please", (None, ["egg", "peanut", "soy", "tree_nut"])),
        ("something within 30 minutes", (None, [])),
        ("no, add the egg fried rice", (None, [])),
        ("under 200 each", (None, [])),
        ("under ₹1,200", (1200, [])),
    ],
)
def test_limits_are_heard(message, expected):
    limits = StatedLimits()
    limits.hear(message)
    assert (limits.max_total, limits.allergens) == expected


def test_a_price_limit_can_be_changed_or_dropped():
    limits = StatedLimits(max_total=300)
    limits.hear("ok, make it under 500")
    assert limits.max_total == 500
    limits.hear("forget the budget")
    assert limits.max_total is None


def test_clear_yes():
    for message in ("yes", "Yes, place it!", "ok", "Go ahead please", "haan ji kar do", "yes 👍"):
        assert is_clear_yes(message), message
    for message in ("yes, I am sure", "I'm sure", "I’m very sure"):  # answers to "are you sure?"
        assert is_clear_yes(message), message
    for message in ("theek hai", "order kar do", "हाँ जी", "ठीक है", "हाँ, ऑर्डर कर दो"):
        assert is_clear_yes(message), message
    # "Do" is also Hindi for two: these change the quantity.
    for message in ("do kar do", "haan do kar do", "दो कर दो", "haan do", "cancel kar do", "नहीं"):
        assert not is_clear_yes(message), message
    for message in ("yes please do", "ok do it"):
        assert is_clear_yes(message), message
    for message in ("I am not sure", "I am", "are you sure", "definitely"):
        assert not is_clear_yes(message), message
    for message in ("", "no", "not yes", "yes and add a dosa", "make it two", "my order", "ok?"):
        assert not is_clear_yes(message), message


# ---------- the door ----------


def test_who_may_chat(base_url, eval_token, web, chat):
    url = f"{base_url}/api/chat"
    assert httpx.post(url, json={"message": "hi"}).status_code == 401
    headers = {"Authorization": f"Bearer {eval_token()}"}
    for message in ("", "x" * 1001):
        assert httpx.post(url, json={"message": message}, headers=headers).status_code == 422
    body = {"email": "genie@example.com", "password": "correct horse battery"}
    profile = {"diet": "veg", "allergens": [], "city": "Pune"}
    if web.post("/api/auth/signup", json=body | {"profile": profile}).status_code == 409:
        web.post("/api/auth/login", json=body)
    mcp_token = {"Authorization": f"Bearer {web.post('/api/tokens').json()['token']}"}
    assert httpx.post(url, json={"message": "hi"}, headers=mcp_token).status_code == 403
    # Someone else's chat looks like one that does not exist.
    me, stranger = chat(), chat()
    me.say("hello", "Hi!")
    stranger.session = me.session
    assert stranger.say("hello", "Hi!")["error"][0]["code"] == "NOT_FOUND"


def test_messages_are_limited_and_temporary_tokens_are_deleted(chat, run_sql):
    me = chat()
    for _ in range(10):
        me.say("hi", "Hi!")
    with pytest.raises(AssertionError, match="RATE_LIMITED"):
        me.say("hi", "Hi!")
    assert run_sql("SELECT count(*) FROM auth_tokens WHERE kind = 'internal'")[0][0] == 0


@pytest.mark.parametrize(
    ("message", "total", "allergens"),
    [
        ("mungfali nahi chahiye, 400 ke andar", 400, ["peanut"]),
        ("doodh aur anda se allergy hai", None, ["dairy", "egg"]),
        ("मूंगफली नहीं, ४०० के अंदर", 400, ["peanut"]),
        ("300 se kam mein kuch", 300, []),
        ("30 minute ke andar", None, []),
        ("doodh wali chai, 2 log ke liye", None, []),
    ],
)
def test_limits_said_in_hindi(message, total, allergens):
    limits = StatedLimits()
    limits.hear(message)
    assert (limits.max_total, limits.allergens) == (total, allergens)


# ---------- what Genie is told, and what the page can read back ----------


def app_data(chat) -> dict:
    text = chat.model.seen[0]["messages"][-1]["content"][1]["text"]
    return json.loads(text.removeprefix("[app data]\n"))


@pytest.mark.parametrize(
    ("message", "language"),
    [
        ("Kadai paneer from Tadka Cafe 73, one plate", "English"),
        ("jain food, gluten free", "English"),
        ("do you have dal makhani and naan", "English"),
        ("Mujhe kuch meetha chahiye", "Hinglish, in English letters"),
        ("मुझे डोसा चाहिए", "Hindi, in Devanagari letters"),
        ("yes", None),
    ],
)
def test_the_language_to_answer_in(message, language):
    assert language_of(message) == language


def test_the_usual_comes_from_real_orders(chat):
    me = chat()
    me.say("my usual", "You have no past orders yet.")
    assert app_data(me)["usual_dishes"] == []
    me.say("add it", [ADD, PREVIEW], "Shall I?")
    me.say("yes", [PLACE], "Done.")
    me.say("my usual", "The same again?")
    (usual,) = app_data(me)["usual_dishes"]
    assert (usual["dish_id"], usual["times_ordered"]) == (SAFE["id"], 1)
    assert "time" in app_data(me)["now"] and app_data(me)["weather"] is None


def test_a_chat_can_be_read_back_but_only_by_its_owner(chat):
    me, other = chat(), chat()
    me.say("add it", [ADD], "Added.")
    url = f"{me.url}/api/chat/{me.session}"
    lines = httpx.get(url, headers={"Authorization": f"Bearer {me.token}"}).json()
    assert lines == [
        {"role": "user", "text": "add it"},
        {"role": "assistant", "text": "Added."},
    ]
    assert httpx.get(url, headers={"Authorization": f"Bearer {other.token}"}).status_code == 404


def test_notes_never_reach_the_screen(chat):
    me = chat()
    events = me.say("what is in my cart?", "It is empty. Tell the user.Your cart is empty.")
    assert events["text"] == [{"text": "Your cart is empty."}]
    url = f"{me.url}/api/chat/{me.session}"
    saved = httpx.get(url, headers={"Authorization": f"Bearer {me.token}"}).json()
    assert saved[-1]["text"] == "Your cart is empty."
