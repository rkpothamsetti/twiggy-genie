"""Loading and saving a conversation."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.speech import spoken
from app.db.models import ChatMessage, ChatSession
from app.errors import AppError

MAX_MESSAGES = 200


@dataclass
class Conversation:
    session_id: uuid.UUID
    messages: list[dict]
    stated_limits: dict
    pending: dict | None


async def open_session(db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID | None):
    if session_id is None:
        session = ChatSession(id=uuid.uuid4(), user_id=user_id, stated_limits={})
        db.add(session)
        await db.flush()
        return session
    session = await db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id)
    )
    if session is None:
        raise AppError("NOT_FOUND", "Chat not found.", status=404)
    return session


async def _read(db: AsyncSession, session_id: uuid.UUID) -> list[dict]:
    rows = await db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.position)
    )
    return [{"role": row.role, "content": row.content["blocks"]} for row in rows]


async def spoken_lines(
    db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> list[tuple[str, str]]:
    """Only what the user and Genie said: no app data, tool calls or tool results."""
    session = await open_session(db, user_id, session_id)
    lines = []
    for message in await _read(db, session.id):
        if message["role"] == "user":
            # The second text is our own app data.
            texts = [block["text"] for block in message["content"] if block["type"] == "text"]
            text = "".join(texts[:1]).strip()
        else:
            text = spoken(message["content"])
        if text:
            lines.append((message["role"], text))
    return lines


async def begin_turn(
    db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID | None
) -> Conversation:
    session = await open_session(db, user_id, session_id)
    messages = await _read(db, session.id)
    if len(messages) >= MAX_MESSAGES:
        raise AppError("CHAT_TOO_LONG", "This chat is very long. Please start a new one.", 409)
    pending = session.pending_confirmation
    # A preview counts only for the very next message. If this turn fails, the user is asked again.
    session.pending_confirmation = None
    return Conversation(session.id, messages, session.stated_limits, pending)


async def end_turn(
    db: AsyncSession,
    conversation: Conversation,
    new_messages: list[dict],
    stated_limits: dict,
    pending: dict | None,
) -> None:
    session = await db.get_one(ChatSession, conversation.session_id)
    session.stated_limits = stated_limits
    session.pending_confirmation = pending
    start = len(conversation.messages)
    for position, message in enumerate(new_messages, start):
        # The model's private thinking is valid only inside the turn that made it.
        blocks = [
            block
            for block in message["content"]
            if block["type"] not in ("thinking", "redacted_thinking")
        ]
        db.add(
            ChatMessage(
                session_id=session.id,
                position=position,
                role=message["role"],
                content={"blocks": blocks},
            )
        )
