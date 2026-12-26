"""Genie's hands. It uses our own /mcp server, exactly like an outside assistant would.

This is where code, not the model, decides whether an order may be placed.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.types import ASGIApp

from app.agent.limits import StatedLimits

Emit = Callable[[str, dict], Awaitable[None]]


@asynccontextmanager
async def connect(mcp_app: ASGIApp, base_url: str, token: str) -> AsyncIterator[Client]:
    """The official MCP client, handing requests straight to our app without leaving the process."""
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=mcp_app),
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        ) as http:
            transport = streamable_http_client(f"{base_url}/mcp", http_client=http)
            async with Client(transport) as client:
                yield client
    except BaseExceptionGroup as group:
        # The MCP library wraps any error raised in here. Hand back the original one.
        error: BaseException = group
        while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        raise error from None


@dataclass
class ToolResult:
    text: str
    is_error: bool


class Toolbox:
    def __init__(
        self,
        client: Client,
        limits: StatedLimits,
        agreed_id: str | None,
        emit: Emit,
        timeout_seconds: float,
    ):
        self._client = client
        self._limits = limits
        # Set only if the user clearly said yes to a preview shown in the previous answer.
        self._agreed_id = agreed_id
        self._emit = emit
        self._timeout = timeout_seconds
        self.tools: list[dict] = []
        self.calls = 0
        # A preview made in this turn. The user has not seen it yet, so it cannot be used now.
        self.new_preview: dict | None = None

    async def load(self) -> None:
        for tool in (await self._client.list_tools()).tools:
            schema = tool.input_schema
            description = tool.description or ""
            if tool.name == "place_order":
                # The model never sees the confirmation ID, so it cannot leak or invent one.
                schema = {"type": "object", "properties": {}}
                description = (
                    "Place the order the user just agreed to. Takes no input. Refused unless the "
                    "user's latest message is a clear yes to the preview in your last message."
                )
            self.tools.append(
                {"name": tool.name, "description": description, "input_schema": schema}
            )

    async def view_cart(self) -> dict:
        async with asyncio.timeout(self._timeout):
            result = await self._client.call_tool("view_cart", {})
        return result.structured_content or {"items": []}

    async def run(self, name: str, args: dict) -> ToolResult:
        self.calls += 1
        if name == "place_order":
            if self._agreed_id is None:
                text = (
                    "NOT_CONFIRMED: No order was made. The user's latest message is not a clear "
                    "yes to a preview from your last message. Call preview_order, show it, and "
                    "ask."
                )
                await self._trace(name, {}, "NOT_CONFIRMED")
                return ToolResult(text, True)
            sent = {"confirmation_id": self._agreed_id}
            self._agreed_id = None
            shown: dict = {}
        else:
            sent = shown = self._limits.apply(name, args)

        try:
            async with asyncio.timeout(self._timeout):
                result = await self._client.call_tool(name, sent)
        except TimeoutError:
            await self._trace(name, shown, "TIMEOUT")
            return ToolResult("TIMEOUT: The tool took too long. Check before trying again.", True)

        if result.is_error:
            text = "".join(getattr(block, "text", "") for block in result.content)
            text = text.removeprefix(f"Error executing tool {name}: ")
            await self._trace(name, shown, text.split(":")[0][:40])
            return ToolResult(text, True)
        answer = await self._after(name, dict(result.structured_content or {}))
        await self._trace(name, shown, "ok")
        return ToolResult(json.dumps(answer, ensure_ascii=False), False)

    async def _after(self, name: str, answer: dict) -> dict:
        """Keeps confirmation IDs on our side and tells the page what really happened."""
        if name == "add_to_cart":
            self._agreed_id = self.new_preview = None  # the user agreed to a different cart
            await self._emit("cart", answer)
        elif name == "preview_order":
            self._agreed_id = None
            self.new_preview = {"confirmation_id": answer.pop("confirmation_id")}
            await self._emit("preview", answer)
        elif name == "place_order":
            second = answer.pop("second_confirmation_id", None)
            if answer["result"] == "placed":
                self._limits.max_total = None  # that limit was for this order
                await self._emit("order", answer["order"])
            elif second:
                self.new_preview = {"confirmation_id": second}
                answer["message"] = (
                    "NOT placed yet. Tell the user the reasons and ask once more. If their next "
                    "message is a clear yes, call place_order again."
                )
                await self._emit("ask_again", {"reasons": answer["reasons"]})
        return answer

    async def _trace(self, name: str, args: dict, outcome: str) -> None:
        await self._emit("tool", {"name": name, "input": args, "outcome": outcome})
