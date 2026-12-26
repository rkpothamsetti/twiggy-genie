"""Both AI adapters against fake servers, the backup, and Genie's own limits. Nothing is spent."""

import asyncio
import json
import uuid
from datetime import date

import httpx2
import pytest

from app.agent import claude, gemini
from app.agent.genie import Genie
from app.agent.model import Reply, Usage
from app.agent.providers import REST_SECONDS, WithBackup, choose_model
from app.config import Settings
from app.errors import AppError
from app.main import create_app

SETTINGS = Settings(
    database_url="postgresql://unused",
    genie_chats_at_once=1,
    genie_chats_waiting=1,
    genie_wait_seconds=1,
)


def sse(*events) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def answer(stop_reason="tool_use") -> bytes:
    usage = {
        "input_tokens": 10,
        "output_tokens": 1,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 30,
    }
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    tool = {"type": "tool_use", "id": "toolu_1", "name": "view_cart", "input": {}}
    return sse(
        {"type": "message_start", "message": message},
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "signature_delta", "signature": "sig"},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "text_delta", "text": "Let me look."},
        },
        {"type": "content_block_stop", "index": 1},
        {"type": "content_block_start", "index": 2, "content_block": tool},
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": '{"a": 1}'},
        },
        {"type": "content_block_stop", "index": 2},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 40},
        },
        {"type": "message_stop"},
    )


HELLO = [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


def ask(respond, messages=HELLO, make=claude.ClaudeModel, name="claude-opus-5-6", tools=()):
    async def go():
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        model = make("test-key", name, "medium", http)
        return [piece async for piece in model.reply("system", list(tools), messages, True)]

    return asyncio.run(go())


def test_claude_adapter_reads_a_streamed_answer():
    sent = {}

    def respond(request):
        sent.update(json.loads(request.content))
        return httpx2.Response(200, content=answer(), headers={"content-type": "text/event-stream"})

    text, reply = ask(respond)
    assert text == "Let me look."
    assert isinstance(reply, Reply) and reply.stop == "tools"
    assert [block["type"] for block in reply.content] == ["thinking", "text", "tool_use"]
    assert reply.content[0]["signature"] == "sig"
    assert reply.tool_requests[0]["input"] == {"a": 1}
    assert reply.usage == Usage(input=10, output=40, cache_write=20, cache_read=30)
    assert sent["model"] == "claude-opus-5-6" and sent["stream"] is True
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert sent["fallbacks"] == "default"
    assert reply.dollars == pytest.approx((10 * 4 + 40 * 20 + 20 * 5 + 30 * 0.2) / 1e6)


def test_after_a_switch_inside_claude_only_the_new_tool_requests_count():
    old, new = {"type": "tool_use", "id": "old"}, {"type": "tool_use", "id": "new"}
    text = {"type": "text", "text": "Hm."}
    content = [{"type": "thinking"}, text, old, {"type": "fallback"}, {"type": "thinking"}, new]
    assert claude._usable(content) == [text, new]


@pytest.mark.parametrize(
    ("reason", "stop"),
    [("end_turn", "end"), ("refusal", "refused"), ("max_tokens", "cut_off"), ("new", "cut_off")],
)
def test_only_a_finished_answer_may_use_tools(reason, stop):
    def respond(_):
        return httpx2.Response(
            200, content=answer(reason), headers={"content-type": "text/event-stream"}
        )

    assert ask(respond)[-1].stop == stop


@pytest.mark.parametrize(
    ("status", "code"), [(401, "GENIE_OFF"), (429, "BUSY"), (500, "BUSY"), (529, "BUSY")]
)
def test_claude_errors_become_clear_codes(status, code):
    body = {"type": "error", "error": {"type": "some_error", "message": "test-key leaked"}}
    with pytest.raises(AppError) as caught:
        ask(lambda _: httpx2.Response(status, json=body))
    assert caught.value.code == code
    assert "test-key" not in caught.value.message


# ---------- Gemini ----------

SIGNATURE = "c2VjcmV0IG5vdGU="
SIGNED = {"model": "gemini-3.8-flash", "value": SIGNATURE}
CALL = {"functionCall": {"id": "a.b:1", "name": "view_cart", "args": {"a": 1}}}
COUNTS = {
    "promptTokenCount": 100,
    "cachedContentTokenCount": 30,
    "candidatesTokenCount": 5,
    "thoughtsTokenCount": 7,
}


def gemini_answer(*parts, finish="STOP") -> httpx2.Response:
    chunks = [{"candidates": [{"content": {"role": "model", "parts": [p]}}]} for p in parts]
    end = {"finishReason": finish, "content": {"role": "model", "parts": [{"text": ""}]}}
    chunks.append({"candidates": [end], "usageMetadata": COUNTS})
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx2.Response(
        200, content=body.encode(), headers={"content-type": "text/event-stream"}
    )


def ask_gemini(respond, messages=HELLO, tools=()):
    return ask(respond, messages, gemini.GeminiModel, "gemini-3.8-flash", tools)


def test_gemini_adapter_reads_a_streamed_answer():
    sent = {}

    def respond(request):
        assert request.headers["x-goog-api-key"] == "test-key"
        assert "test-key" not in str(request.url)
        sent.update(json.loads(request.content))
        return gemini_answer(
            {"text": "private", "thought": True},
            {"text": "Let me "},
            {"text": "look."},
            CALL | {"thoughtSignature": SIGNATURE},
        )

    limit = {"anyOf": [{"type": "integer", "exclusiveMinimum": 0}, {"type": "null"}]}
    tools = [
        {
            "name": "search",
            "description": "Find",
            "input_schema": {"type": "object", "properties": {"max_price": limit}},
        },
        {
            "name": "view_cart",
            "description": "See",
            "input_schema": {"type": "object", "properties": {}},
        },
    ]
    *text, reply = ask_gemini(respond, tools=tools)
    assert text == ["Let me ", "look."]
    assert reply.stop == "tools" and reply.model == "gemini-3.8-flash"
    assert reply.content[0] == {"type": "text", "text": "Let me look."}
    request = reply.tool_requests[0]
    assert (request["id"], request["name"], request["input"]) == ("a.b:1", "view_cart", {"a": 1})
    assert request["gemini_signature"] == SIGNED
    assert reply.usage == Usage(input=70, output=12, cache_read=30)
    search, view = sent["tools"][0]["functionDeclarations"]
    assert search["parameters_json_schema"]["properties"] == {"max_price": {"type": "integer"}}
    assert "parameters_json_schema" not in view
    assert sent["generationConfig"]["thinkingConfig"]["thinking_level"] == "MEDIUM"


def turn(**extra) -> list[dict]:
    """A turn with two tool calls at once, made by either company."""
    calls = [
        {"type": "tool_use", "id": "a.b:1", "name": "view_cart", "input": {}} | extra,
        {"type": "tool_use", "id": "a.b:2", "name": "get_menu", "input": {}},
    ]
    results = [
        {"type": "tool_result", "tool_use_id": "a.b:1", "content": "{}", "is_error": False},
        {"type": "tool_result", "tool_use_id": "a.b:2", "content": "NO", "is_error": True},
    ]
    thinking = {"type": "thinking", "thinking": "", "signature": "claude"}
    return [
        *HELLO,
        {"role": "assistant", "content": [thinking, *calls]},
        {"role": "user", "content": results},
    ]


@pytest.mark.parametrize(
    ("messages", "signature"),
    [
        (turn(gemini_signature=SIGNED), SIGNATURE),
        (turn(gemini_signature=SIGNED | {"model": "smaller"}), gemini.NO_SIGNATURE),
        (turn(), gemini.NO_SIGNATURE),
    ],
)
def test_gemini_can_continue_its_own_turn_or_one_that_another_model_began(messages, signature):
    sent = {}

    def respond(request):
        sent.update(json.loads(request.content))
        return gemini_answer({"text": "Done."})

    assert ask_gemini(respond, messages)[-1].stop == "end"
    _, asked, answered = sent["contents"]
    assert (asked["role"], answered["role"]) == ("model", "user")
    assert asked["parts"][0]["thoughtSignature"] == signature
    assert "thoughtSignature" not in asked["parts"][1]
    answers = [part["functionResponse"] for part in answered["parts"]]
    assert [(a["id"], a["name"], a["response"]) for a in answers] == [
        ("a.b:1", "view_cart", {"result": "{}"}),
        ("a.b:2", "get_menu", {"error": "NO"}),
    ]


def test_claude_can_continue_a_turn_that_gemini_began():
    sent = {}

    def respond(request):
        sent.update(json.loads(request.content))
        return httpx2.Response(
            200, content=answer("end_turn"), headers={"content-type": "text/event-stream"}
        )

    ask(respond, turn(gemini_signature=SIGNED))
    _, asked, answered = sent["messages"]
    assert "gemini_signature" not in json.dumps(sent)
    assert asked["content"][1]["id"] == answered["content"][0]["tool_use_id"] == "a_b_1"


@pytest.mark.parametrize(
    ("finish", "stop"),
    [("SAFETY", "refused"), ("MAX_TOKENS", "cut_off"), ("MALFORMED_FUNCTION_CALL", "cut_off")],
)
def test_only_a_finished_gemini_answer_may_use_tools(finish, stop):
    assert ask_gemini(lambda _: gemini_answer(CALL, finish=finish))[-1].stop == stop


def test_a_message_blocked_by_gemini_is_a_refusal():
    body = f"data: {json.dumps({'promptFeedback': {'blockReason': 'SAFETY'}})}\n\n"
    response = httpx2.Response(
        200, content=body.encode(), headers={"content-type": "text/event-stream"}
    )
    assert ask_gemini(lambda _: response)[-1].stop == "refused"


@pytest.mark.parametrize(
    ("status", "reason", "code"),
    [
        (400, "API_KEY_INVALID", "GENIE_OFF"),
        (403, "", "GENIE_OFF"),
        (429, "", "BUSY"),
        (503, "", "BUSY"),
    ],
)
def test_gemini_errors_become_clear_codes(status, reason, code):
    error = {"code": status, "message": "test-key", "status": "X", "details": [{"reason": reason}]}
    with pytest.raises(AppError) as caught:
        ask_gemini(lambda _: httpx2.Response(status, json={"error": error}))
    assert caught.value.code == code
    assert "test-key" not in caught.value.message


@pytest.mark.parametrize("words_first", [False, True])
def test_gemini_is_tried_again_only_before_its_first_words(words_first):
    calls = []
    broken = 'data: {"candidates": [{"content": {"parts": [{"text": "I "}]}}]}\n\n' * words_first
    broken += 'data: {"error": {"code": 503}}\n\n'

    def respond(_):
        calls.append(1)
        if len(calls) == 1:
            return httpx2.Response(200, content=broken.encode())
        return gemini_answer({"text": "Hi!"})

    async def go():
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        model = gemini.GeminiModel("test-key", "gemini-3.8-flash", "medium", http)
        model._attempts = 2
        return [piece async for piece in model.reply("system", [], HELLO, True)]

    if words_first:
        with pytest.raises(AppError):
            asyncio.run(go())
    else:
        assert asyncio.run(go())[0] == "Hi!"
    assert len(calls) == (1 if words_first else 2)


@pytest.mark.parametrize(("failure", "tries"), [("ReadTimeout", 1), ("ConnectError", 2)])
def test_no_answer_from_gemini_is_busy_and_only_a_quick_failure_is_tried_again(failure, tries):
    calls = []

    def respond(request):
        calls.append(1)
        raise getattr(httpx2, failure)("nothing", request=request)

    async def go():
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        model = gemini.GeminiModel("test-key", "gemini-3.8-flash", "medium", http)
        model._attempts = 2
        return [piece async for piece in model.reply("system", [], HELLO, True)]

    with pytest.raises(AppError) as caught:
        asyncio.run(go())
    assert caught.value.code == "BUSY"
    assert len(calls) == tries


@pytest.mark.parametrize(("delay", "tries"), [("0.4s", 2), ("44.2s", 1)])
def test_over_the_limit_gemini_is_tried_again_only_after_a_short_wait(delay, tries, monkeypatch):
    calls, waits = [], []

    async def sleep(seconds):
        waits.append(seconds)

    def respond(_):
        calls.append(1)
        if len(calls) == 1:
            return httpx2.Response(429, json={"error": {"details": [{"retryDelay": delay}]}})
        return gemini_answer({"text": "Hi!"})

    async def go():
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        model = gemini.GeminiModel("test-key", "gemini-3.5-flash-lite", "medium", http)
        model._attempts = 2
        monkeypatch.setattr(gemini.asyncio, "sleep", sleep)
        return [piece async for piece in model.reply("system", [], HELLO, True)]

    if tries == 2:
        assert asyncio.run(go())[0] == "Hi!"
        assert waits == [1]
    else:
        with pytest.raises(AppError, match="45 seconds"):
            asyncio.run(go())
    assert len(calls) == tries


def test_gemini_price_rises_on_new_years_day():
    assert gemini._price("gemini-3.8-flash", date(2026, 12, 31)).input == 0.75
    assert gemini._price("gemini-3.8-flash", date(2027, 1, 1)).input == 1.50


# ---------- which AI ----------

GEMINI = "gemini-3.5-flash-lite"
SPARE = "gemini-3.8-flash"


@pytest.mark.parametrize(
    ("changes", "name"),
    [
        ({}, "claude-opus-5-6"),
        ({"anthropic_api_key": "", "gemini_api_key": "k"}, f"{GEMINI} / {SPARE}"),
        (
            {"anthropic_api_key": "", "gemini_api_key": "k", "gemini_backup_model": ""},
            GEMINI,
        ),
        ({"gemini_api_key": "k"}, f"claude-opus-5-6 / {GEMINI} / {SPARE}"),
        (
            {"gemini_api_key": "k", "genie_first_provider": "gemini"},
            f"{GEMINI} / claude-opus-5-6 / {SPARE}",
        ),
    ],
)
def test_the_keys_decide_which_ai_is_used(changes, name):
    values = {"anthropic_api_key": "test-key", "gemini_api_key": ""} | changes
    assert choose_model(Settings(database_url="postgresql://unused", **values)).name == name


@pytest.mark.parametrize("setting", ["anthropic_model", "gemini_model", "gemini_backup_model"])
def test_an_unpriced_model_is_refused_at_startup(setting):
    keys = {"anthropic_api_key": "k", "gemini_api_key": "k", setting: "something-new"}
    with pytest.raises(ValueError, match="price"):
        choose_model(Settings(database_url="postgresql://unused", **keys))


def test_without_a_key_only_genie_is_off():
    settings = Settings(database_url="postgresql://unused", anthropic_api_key="", gemini_api_key="")
    assert create_app(settings).state.genie is None


class Fake:
    def __init__(self, name, *pieces):
        self.name, self.pieces, self.calls = name, pieces, 0

    async def reply(self, *_):
        self.calls += 1
        for piece in self.pieces:
            if isinstance(piece, Exception):
                raise piece
            yield piece


def talk(model) -> list:
    async def go():
        return [piece async for piece in model.reply("", [], [], True)]

    return asyncio.run(go())


DOWN = AppError("BUSY", "Genie is busy.", 503)


@pytest.mark.parametrize("error", [DOWN, AppError("GENIE_OFF", "", 503), RuntimeError("no credit")])
def test_the_second_ai_takes_over_and_the_first_rests(error):
    first, second = Fake("first", error), Fake("second", "Hi!")
    both = WithBackup([first, second])
    assert talk(both) == ["Hi!"] and talk(both) == ["Hi!"]
    assert (first.calls, second.calls) == (1, 2)
    both._resting_until["first"] -= REST_SECONDS
    talk(both)
    assert first.calls == 2


def test_no_switch_after_words_were_shown_or_after_a_refusal():
    second = Fake("second", "Hi!")
    with pytest.raises(AppError):
        talk(WithBackup([Fake("first", "I found", DOWN), second]))
    refusal = Reply([], "refused", "first")
    assert talk(WithBackup([Fake("first", refusal), second])) == [refusal]
    assert second.calls == 0


def test_when_both_are_down_the_error_is_passed_on():
    with pytest.raises(AppError):
        talk(WithBackup([Fake("first", DOWN), Fake("second", DOWN)]))


# ---------- the waiting line and the daily limit ----------


def genie() -> Genie:
    return Genie(SETTINGS, database=None, mcp_app=None, model=None)


def test_the_waiting_line_is_short_and_fair():
    async def go():
        g, results = genie(), []

        async def visit(user, seconds):
            try:
                async with g._slot(user):
                    await asyncio.sleep(seconds)
                    results.append("answered")
            except AppError as error:
                results.append(error.status)

        same = uuid.uuid4()
        first = asyncio.create_task(visit(same, 0.2))
        await asyncio.sleep(0.05)
        await visit(same, 0)  # the same user again: one answer at a time
        second = asyncio.create_task(visit(uuid.uuid4(), 1.5))  # waits, then is served
        await asyncio.sleep(0.05)
        await visit(uuid.uuid4(), 0)  # the line is full
        await first
        await asyncio.sleep(0.05)
        await visit(uuid.uuid4(), 0)  # waits longer than allowed
        await second
        await visit(same, 0)  # everything was given back
        assert not g._talking and g._waiting == 0
        return results

    assert asyncio.run(go()) == [409, 503, "answered", 503, "answered", "answered"]


def test_the_daily_limit_stops_spending_and_resets():
    g = genie()
    g._check_spending()
    g._spent = SETTINGS.genie_dollars_per_day
    with pytest.raises(AppError, match="today's limit"):
        g._check_spending()
    g._spent_on = g._spent_on.replace(year=2000)
    g._check_spending()
    assert g._spent == 0
