"""The adapter for Claude, by Anthropic."""

import re
from collections.abc import AsyncIterator

import anthropic

from app.agent.model import MAX_TOKENS, SILENCE_SECONDS, Price, Reply, Usage
from app.errors import AppError

# From https://platform.claude.com/docs/en/about-claude/pricing on 26 December 2026.
PRICES = {
    "claude-opus-5-6": Price(4, 20, 5, 0.20),
    "claude-sonnet-5-6": Price(2, 10, 2.5, 0.10),
}
STOPS = {"end_turn": "end", "tool_use": "tools", "refusal": "refused"}


class ClaudeModel:
    def __init__(self, api_key: str, model: str, effort: str, http_client=None):
        if model not in PRICES:
            raise ValueError(f"Add the price of {model} to app/agent/claude.py first")
        self.name = model
        self._effort = effort
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key,
            timeout=anthropic.Timeout(60, connect=5, read=SILENCE_SECONDS),
            max_retries=0 if http_client else 1,
            http_client=http_client,
        )

    async def reply(
        self, system: str, tools: list[dict], messages: list[dict], may_use_tools: bool
    ) -> AsyncIterator[str | Reply]:
        try:
            async with self._client.beta.messages.stream(
                model=self.name,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=tools,
                messages=_to_claude(messages),
                tool_choice={"type": "auto" if may_use_tools else "none"},
                output_config={"effort": self._effort},
                # Tools, prompt and history repeat on every call. Reading them again costs 1/20.
                cache_control={"type": "ephemeral"},
                # If a safety filter declines a message, another Claude model may still answer it.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                message = await stream.get_final_message()
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise AppError("GENIE_OFF", "Genie's AI key was not accepted.", 503) from error
        except (anthropic.RateLimitError, anthropic.APIConnectionError) as error:
            raise AppError("BUSY", "Genie is busy. Please try again.", 503, 5) from error
        except anthropic.APIStatusError as error:
            if error.status_code == 200 or error.status_code >= 500:  # 200: it broke off midway
                raise AppError("BUSY", "Genie is busy. Please try again.", 503, 5) from error
            raise  # our request was wrong: a bug or no credit, so it belongs in the log

        usage = Usage(
            input=message.usage.input_tokens,
            output=message.usage.output_tokens,
            cache_write=message.usage.cache_creation_input_tokens or 0,
            cache_read=message.usage.cache_read_input_tokens or 0,
        )
        yield Reply(
            content=_usable([block.to_dict(mode="json") for block in message.content]),
            # Anything unknown counts as cut off, so its tool requests are never run.
            stop=STOPS.get(message.stop_reason or "", "cut_off"),
            model=message.model,
            usage=usage,
            dollars=usage.dollars(PRICES[self.name]),
        )


def _usable(content: list[dict]) -> list[dict]:
    """After a switch to another Claude model, thinking and half-made tool requests are void."""
    last = max((i for i, block in enumerate(content) if block["type"] == "fallback"), default=-1)
    if last < 0:
        return content
    return [
        block
        for i, block in enumerate(content)
        if block["type"] == "text" or (block["type"] == "tool_use" and i > last)
    ]


def _to_claude(messages: list[dict]) -> list[dict]:
    """Removes Gemini's notes, and characters Claude does not accept in the ID of a tool call."""

    def convert(block: dict) -> dict:
        if block["type"] == "tool_use":
            block = {k: v for k, v in block.items() if k != "gemini_signature"}
            return block | {"id": _plain(block["id"])}
        if block["type"] == "tool_result":
            return block | {"tool_use_id": _plain(block["tool_use_id"])}
        return block

    return [m | {"content": [convert(block) for block in m["content"]]} for m in messages]


def _plain(call_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", call_id)
