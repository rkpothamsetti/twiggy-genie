"""The agent loop: ask the model, run the tools it wants, give back the results, repeat."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from starlette.types import ASGIApp

from app.agent import history
from app.agent.consent import is_clear_yes
from app.agent.language import language_of
from app.agent.limits import StatedLimits
from app.agent.model import Model, Reply, Usage
from app.agent.prompt import SYSTEM
from app.agent.speech import Speech
from app.agent.toolbox import Emit, Toolbox, connect
from app.config import Settings
from app.db.models import AuthToken
from app.db.session import DATABASE_TROUBLE, Database
from app.errors import AppError
from app.services import accounts, groups, memory
from app.services.moment import Weather, now_in_india
from app.services.security import hash_secret

log = logging.getLogger("twiggy.genie")
Event = tuple[str, dict]
HEARTBEAT_SECONDS = 15


class Genie:
    def __init__(self, settings: Settings, database: Database, mcp_app: ASGIApp, model: Model):
        self._settings = settings
        self._database = database
        self._mcp_app = mcp_app
        self._model = model
        self._weather = Weather(settings.weather)
        self._slots = asyncio.Semaphore(settings.genie_chats_at_once)
        self._waiting = 0
        self._talking: set[uuid.UUID] = set()
        self._spent_on = datetime.now(UTC).date()
        self._spent = 0.0

    # ---------- limits ----------

    @asynccontextmanager
    async def _slot(self, user_id: uuid.UUID) -> AsyncIterator[None]:
        """One answer at a time per user, and a short waiting line for everyone."""
        if user_id in self._talking:
            raise AppError("BUSY", "Genie is still answering your last message.", 409)
        if self._waiting >= self._settings.genie_chats_waiting:
            raise AppError("BUSY", "Genie is busy. Please try again.", 503, 10)
        self._talking.add(user_id)
        try:
            self._waiting += 1
            try:
                async with asyncio.timeout(self._settings.genie_wait_seconds):
                    await self._slots.acquire()
            except TimeoutError as error:
                raise AppError("BUSY", "Genie is busy. Please try again.", 503, 10) from error
            finally:
                self._waiting -= 1
            try:
                yield
            finally:
                self._slots.release()
        finally:
            self._talking.discard(user_id)

    def _check_spending(self) -> None:
        today = datetime.now(UTC).date()
        if today != self._spent_on:
            self._spent_on, self._spent = today, 0.0
        if self._spent >= self._settings.genie_dollars_per_day:
            raise AppError("GENIE_RESTING", "Genie has reached today's limit.", 503)

    # ---------- one message ----------

    async def answer(
        self, user_id: uuid.UUID, session_id: uuid.UUID | None, message: str
    ) -> AsyncIterator[Event]:
        """Yields events for the page. The work runs in its own task and stops if nobody listens."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue()

        async def emit(kind: str, data: dict) -> None:
            queue.put_nowait((kind, data))

        async def work() -> None:
            try:
                async with asyncio.timeout(self._settings.genie_turn_seconds):
                    async with self._slot(user_id):
                        self._check_spending()
                        await self._turn(user_id, session_id, message, emit)
            except AppError as error:
                await emit("error", {"code": error.code, "message": error.message})
            except TimeoutError:
                await emit(
                    "error",
                    {"code": "TIMEOUT", "message": "That took too long. Your cart is safe."},
                )
            except DATABASE_TROUBLE as error:
                log.error("database unavailable: %s", type(error).__name__)
                await emit(
                    "error", {"code": "BUSY", "message": "Twiggy is busy. Please try again."}
                )
            except Exception:
                log.exception("chat turn failed")
                await emit(
                    "error",
                    {"code": "INTERNAL", "message": "Something went wrong. Your cart is safe."},
                )
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(work())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield "ping", {}
                    continue
                if event is None:
                    return
                yield event
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _turn(
        self, user_id: uuid.UUID, session_id: uuid.UUID | None, message: str, emit: Emit
    ) -> None:
        started = time.perf_counter()
        async with self._database.transaction() as db:
            conversation = await history.begin_turn(db, user_id, session_id)
            table = await groups.table_of(db, user_id)
            profile, eater = await groups.eater_of(db, table)
            usual = await memory.usual_dishes(db, user_id)
        weather = await self._weather.in_city(profile.city)
        await emit("session", {"session_id": str(conversation.session_id)})

        limits = StatedLimits(**conversation.stated_limits)
        limits.hear(message)
        said_yes = conversation.pending is not None and is_clear_yes(message)
        agreed_id = conversation.pending["confirmation_id"] if said_yes else None

        replies: list[Reply] = []
        async with self._own_token(user_id) as token:
            async with connect(self._mcp_app, self._settings.public_base_url, token) as client:
                toolbox = Toolbox(
                    client, limits, agreed_id, emit, self._settings.genie_tool_seconds
                )
                await toolbox.load()
                app_data = {
                    "answer_in": language_of(message)
                    or ("the language of this chat" if conversation.messages else "English"),
                    "diet": " and ".join(sorted(eater.diets)),
                    "allergies": sorted(eater.allergens | eater.unverified),
                    "city": profile.city,
                    "now": now_in_india(),
                    "weather": weather,
                    "usual_dishes": usual,
                    "group_order": None
                    if table.group is None
                    else {
                        "people": len(table.user_ids),
                        "this_user_may_order": table.host_id == user_id,
                    },
                    "budget": profile.default_budget,
                    "cart": await toolbox.view_cart(),
                    "limits_stated_in_this_chat": asdict(limits),
                    "user_just_agreed_to_the_preview": said_yes,
                }
                new = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": message},
                            {
                                "type": "text",
                                "text": "[app data]\n" + json.dumps(app_data, ensure_ascii=False),
                            },
                        ],
                    }
                ]
                try:
                    await self._loop(conversation.messages, new, toolbox, replies, emit)
                finally:
                    cost = sum(reply.dollars for reply in replies)
                    self._spent += cost

        async with self._database.transaction() as db:
            await history.end_turn(db, conversation, new, asdict(limits), toolbox.new_preview)
        usage = Usage()
        for reply in replies:
            usage.add(reply.usage)
        model = replies[-1].model
        seconds = round(time.perf_counter() - started, 2)
        log.info(
            "chat model=%s tools=%d seconds=%s dollars=%.4f", model, toolbox.calls, seconds, cost
        )
        await emit(
            "done",
            {
                "model": model,
                "tool_calls": toolbox.calls,
                "seconds": seconds,
                "usage": asdict(usage),
                "cost_usd": round(cost, 6),
            },
        )

    async def _loop(
        self, past: list[dict], new: list[dict], toolbox: Toolbox, replies: list[Reply], emit: Emit
    ) -> None:
        for round_number in range(self._settings.genie_max_tool_rounds + 1):
            # In the last round tools are switched off, so the user always gets an answer.
            may_use_tools = round_number < self._settings.genie_max_tool_rounds
            reply: Reply | None = None
            speech = Speech()
            async for piece in self._model.reply(SYSTEM, toolbox.tools, past + new, may_use_tools):
                if isinstance(piece, str):
                    if text := speech.hear(piece):
                        await emit("text", {"text": text})
                else:
                    reply = piece
            if reply is None:
                raise AppError("BUSY", "Genie is busy. Please try again.", 503)
            replies.append(reply)
            if reply.stop == "refused":
                raise AppError("REFUSED", "Genie cannot help with that. Try asking about food.")
            if reply.stop == "cut_off":
                raise AppError("BUSY", "Genie's answer was cut off. Please try again.", 503)
            new.append({"role": "assistant", "content": reply.content})
            if reply.stop == "end":
                if not any(block["type"] == "text" for block in reply.content):
                    raise AppError("BUSY", "Genie had no answer. Please try again.", 503)
                if text := speech.end(used_tools=False):
                    await emit("text", {"text": text})
                return
            results = []
            for request in reply.tool_requests:  # in order: "remove, then add" must stay so
                result = await toolbox.run(request["name"], request["input"])
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": request["id"],
                        "content": result.text,
                        "is_error": result.is_error,
                    }
                )
            new.append({"role": "user", "content": results})
        raise AppError("BUSY", "Genie got stuck. Please try again.", 503)

    @asynccontextmanager
    async def _own_token(self, user_id: uuid.UUID) -> AsyncIterator[str]:
        """A token for this one turn, deleted when it ends."""
        async with self._database.transaction() as db:
            token = await accounts.issue_token(db, user_id, "internal", timedelta(minutes=15))
        try:
            yield token
        finally:
            async with self._database.transaction() as db:
                await db.execute(
                    delete(AuthToken).where(AuthToken.token_hash == hash_secret(token))
                )
