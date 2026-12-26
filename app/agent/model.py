"""What Genie needs from any AI company. Each company has its own adapter file.

Messages are kept in one plain format: a list of {"role", "content"}, where content is a list of
text, tool_use and tool_result blocks. Adapters translate it, so a chat can move between companies.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

MAX_TOKENS = 16_000  # for one answer, including the model's own thinking
SILENCE_SECONDS = 20  # the longest wait for the next sign of life


@dataclass(frozen=True)
class Price:
    """Dollars for a million tokens."""

    input: float
    output: float
    cache_write: float
    cache_read: float


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0

    def add(self, other: "Usage") -> None:
        self.input += other.input
        self.output += other.output
        self.cache_write += other.cache_write
        self.cache_read += other.cache_read

    def dollars(self, price: Price) -> float:
        return (
            self.input * price.input
            + self.output * price.output
            + self.cache_write * price.cache_write
            + self.cache_read * price.cache_read
        ) / 1_000_000


@dataclass(frozen=True)
class Reply:
    """One finished answer: text, tool requests, or both."""

    content: list[dict]
    stop: Literal["end", "tools", "refused", "cut_off"]
    model: str
    usage: Usage = field(default_factory=Usage)
    dollars: float = 0

    @property
    def tool_requests(self) -> list[dict]:
        return [block for block in self.content if block["type"] == "tool_use"]


class Model(Protocol):
    name: str

    def reply(
        self, system: str, tools: list[dict], messages: list[dict], may_use_tools: bool
    ) -> AsyncIterator[str | Reply]:
        """Yields pieces of text as they are written, then the whole Reply."""
        ...
