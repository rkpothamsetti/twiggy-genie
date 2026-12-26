"""Talking to Genie. The answer is a stream of server-sent events (SSE)."""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from app.agent import history
from app.agent.genie import Genie
from app.api.deps import CurrentUser, DatabaseDep, LimiterDep, SettingsDep, client_ip
from app.errors import AppError

router = APIRouter()


class ChatBody(BaseModel):
    message: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"
        ),
    ]
    session_id: uuid.UUID | None = None


@router.post("/api/chat", tags=["genie"], response_class=StreamingResponse)
async def chat(
    body: ChatBody,
    request: Request,
    user: CurrentUser,
    settings: SettingsDep,
    limiter: LimiterDep,
) -> StreamingResponse:
    """Send one message. Leave out session_id to start a new chat.

    Events: session, text, tool, cart, preview, ask_again, order, error, done.
    """
    if user.kind not in ("web", "eval"):
        # Outside assistants have their own AI. Their token must not spend our money.
        raise AppError("FORBIDDEN", "Use the website to talk to Genie.", status=403)
    genie: Genie | None = request.app.state.genie
    if genie is None:
        raise AppError("GENIE_OFF", "Genie is not set up on this server.", status=503)
    limiter.check(f"chat-ip:{client_ip(request)}", settings.genie_messages_per_minute_ip)
    limiter.check(f"chat:{user.user_id}", settings.genie_messages_per_minute_user)

    async def events() -> AsyncIterator[str]:
        async for kind, data in genie.answer(user.user_id, body.session_id, body.message):
            yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


class ChatLine(BaseModel):
    role: Literal["user", "assistant"]
    text: str


@router.get("/api/chat/{session_id}", tags=["genie"])
async def read_chat(
    session_id: uuid.UUID, user: CurrentUser, database: DatabaseDep
) -> list[ChatLine]:
    """What was said, so the page can show the chat again after a reload."""
    async with database.transaction() as db:
        return [
            ChatLine(role=role, text=text)
            for role, text in await history.spoken_lines(db, user.user_id, session_id)
        ]
