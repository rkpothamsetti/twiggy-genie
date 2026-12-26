"""The adapter for Gemini, by Google.

It calls Google's web API directly. Their Python library brings ten more packages and a slow start,
for what is one request here.
"""

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import httpx2

from app.agent.model import MAX_TOKENS, SILENCE_SECONDS, Price, Reply, Usage
from app.errors import AppError

# From https://ai.google.dev/gemini-api/docs/pricing on 26 December 2026: (first day, price).
# Thinking counts as output. Writing to the cache is not charged separately.
PRICES = {
    "gemini-3.8-flash": [
        (date(2026, 1, 1), Price(0.75, 3.75, 0, 0.075)),
        (date(2027, 1, 1), Price(1.50, 7.50, 0, 0.15)),
    ],
    "gemini-3.5-flash-lite": [(date(2026, 1, 1), Price(0.30, 2.50, 0, 0.03))],
}
REFUSED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}
# Google's documented stand-in for tool calls that another model made.
NO_SIGNATURE = "skip_thought_signature_validator"
LONGEST_WAIT = 5  # seconds before the second try; beyond that the backup is quicker
URL = "https://generativelanguage.googleapis.com/v1/models/{}:streamGenerateContent?alt=sse"
SCHEMA_WORDS = ("type", "description", "enum", "minimum", "maximum", "required")


class GeminiModel:
    def __init__(self, api_key: str, model: str, effort: str, http_client=None):
        if model not in PRICES:
            raise ValueError(f"Add the price of {model} to app/agent/gemini.py first")
        self.name = model
        self._effort = effort
        self._headers = {"x-goog-api-key": api_key}  # never in the URL, because URLs get logged
        self._attempts = 1 if http_client else 2
        self._http = http_client or httpx2.AsyncClient(
            timeout=httpx2.Timeout(SILENCE_SECONDS, connect=5)
        )

    async def reply(
        self, system: str, tools: list[dict], messages: list[dict], may_use_tools: bool
    ) -> AsyncIterator[str | Reply]:
        body = {
            "systemInstruction": {"role": "user", "parts": [{"text": system}]},
            "contents": _to_gemini(messages, self.name),
            "tools": [{"functionDeclarations": [_declare(tool) for tool in tools]}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO" if may_use_tools else "NONE"}},
            "generationConfig": {
                "maxOutputTokens": MAX_TOKENS,
                "thinkingConfig": {"thinking_level": self._effort.upper()},
            },
        }
        text, requests, finish, blocked, counts = "", [], "", False, {}
        async for chunk in self._chunks(body):
            counts = chunk.get("usageMetadata") or counts
            blocked = blocked or bool(chunk.get("promptFeedback", {}).get("blockReason"))
            candidate = (chunk.get("candidates") or [{}])[0]
            finish = candidate.get("finishReason") or finish
            for part in candidate.get("content", {}).get("parts", []):
                if "functionCall" in part:
                    requests.append(_request(part, self.name))
                elif part.get("text") and not part.get("thought"):
                    text += part["text"]
                    yield part["text"]

        if blocked or finish in REFUSED:
            stop = "refused"
        elif finish == "STOP":
            stop = "tools" if requests else "end"
        else:
            stop = "cut_off"
        cached = counts.get("cachedContentTokenCount", 0)
        usage = Usage(
            input=counts.get("promptTokenCount", 0) - cached,
            output=counts.get("candidatesTokenCount", 0) + counts.get("thoughtsTokenCount", 0),
            cache_read=cached,
        )
        yield Reply(
            content=([{"type": "text", "text": text}] if text else []) + requests,
            stop=stop,
            model=self.name,
            usage=usage,
            dollars=usage.dollars(_price(self.name, datetime.now(UTC).date())),
        )

    async def _chunks(self, body: dict) -> AsyncIterator[dict]:
        """The pieces of the answer. Tries once more if Google was busy before the first piece."""
        for attempt in range(1, self._attempts + 1):
            started, wait = False, 1
            try:
                async with self._http.stream(
                    "POST", URL.format(self.name), json=body, headers=self._headers
                ) as response:
                    if response.is_error:
                        _raise_for(response.status_code, (await response.aread()).decode())
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        chunk = json.loads(line[5:])
                        if "error" in chunk:  # it broke off midway
                            _raise_for(chunk["error"].get("code", 500), line)
                        started = True
                        yield chunk
                return
            except httpx2.TransportError as error:
                # After a long silence, waiting the same time again helps nobody.
                silent = isinstance(error, httpx2.ReadTimeout)
                if started or silent or attempt == self._attempts:
                    raise AppError("BUSY", "Genie is busy. Please try again.", 503, 5) from error
            except AppError as error:
                wait = error.retry_after or 1
                again = error.code == "BUSY" and wait <= LONGEST_WAIT
                if started or attempt == self._attempts or not again:
                    raise
            await asyncio.sleep(wait)


def _raise_for(status: int, detail: str) -> None:
    if status in (401, 403) or "API_KEY_INVALID" in detail:
        raise AppError("GENIE_OFF", "Genie's AI key was not accepted.", 503)
    if status == 429:  # over the key's limit per minute or day; Google says how long to wait
        told = re.search(r'"retryDelay":\s*"(\d+)', detail)
        seconds = int(told[1]) + 1 if told else 60
        message = f"Genie has reached its AI limit. Please try again in {seconds} seconds."
        raise AppError("BUSY", message, 503, seconds)
    if status >= 500:
        raise AppError("BUSY", "Genie is busy. Please try again.", 503, 1)
    # Our request was wrong: a bug, so it belongs in the log.
    raise RuntimeError(f"Gemini answered {status}: {detail[:500]}")


def _price(model: str, today: date) -> Price:
    return [price for first_day, price in PRICES[model] if first_day <= today][-1]


def _request(part: dict, model: str) -> dict:
    call = part["functionCall"]
    block = {
        "type": "tool_use",
        "id": call.get("id") or f"call_{uuid.uuid4().hex}",
        "name": call["name"],
        "input": call.get("args") or {},
    }
    if "thoughtSignature" in part:  # Gemini wants this back, unchanged, with the tool result
        block["gemini_signature"] = {"model": model, "value": part["thoughtSignature"]}
    return block


def _declare(tool: dict) -> dict:
    declared = {"name": tool["name"], "description": tool["description"]}
    schema = _simple(tool["input_schema"])
    if schema.get("properties"):
        declared["parameters_json_schema"] = schema
    return declared


def _simple(schema: dict) -> dict:
    """Keeps only what Gemini documents. Our MCP server still checks every input strictly."""
    for option in schema.get("anyOf", []):
        if option.get("type") != "null":
            schema = option  # "text or nothing" becomes "text", which stays optional
            break
    simple = {word: schema[word] for word in SCHEMA_WORDS if word in schema}
    if "properties" in schema:
        simple["properties"] = {k: _simple(v) for k, v in schema["properties"].items()}
    if "items" in schema:
        simple["items"] = _simple(schema["items"])
    return simple


def _to_gemini(messages: list[dict], model: str) -> list[dict]:
    contents, names = [], {}
    for message in messages:
        parts: list[dict] = []
        first_request = True
        for block in message["content"]:
            if block["type"] == "text" and block["text"]:
                parts.append({"text": block["text"]})
            elif block["type"] == "tool_use":
                names[block["id"]] = block["name"]
                call = {"id": block["id"], "name": block["name"], "args": block["input"]}
                part = {"functionCall": call}
                signature = block.get("gemini_signature")
                if signature and signature["model"] == model:
                    part["thoughtSignature"] = signature["value"]
                elif first_request:
                    part["thoughtSignature"] = NO_SIGNATURE
                first_request = False
                parts.append(part)
            elif block["type"] == "tool_result":
                call_id = block["tool_use_id"]
                answer = {"error" if block["is_error"] else "result": block["content"]}
                parts.append(
                    {
                        "functionResponse": {
                            "id": call_id,
                            "name": names[call_id],
                            "response": answer,
                        }
                    }
                )
            # Claude's private thinking means nothing to Gemini, so it is left out.
        if parts:
            role = "model" if message["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": parts})
    return contents
