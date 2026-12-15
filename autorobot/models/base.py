"""Shared by all model adapters.

Every provider keeps its conversation in its own format, as plain JSON in `history`. It is replayed unchanged (thinking blocks, signatures,
encrypted reasoning), and it can be saved after every turn and loaded again. Adapters never change prompts, repeat tools or cut history,
so that a result is the work of the model alone.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

from ..msg import msg

OnDelta = Callable[[str, str], Awaitable[None]]          # (kind: text | thinking | tool, content)
KINDS = ("rate_limit", "offline", "credit", "auth", "server", "bad_request")


class ModelError(RuntimeError):
    """A call to the provider failed. It says nothing about the ability of the model."""

    def __init__(self, text: str, kind: str = "server", retry_after: float | None = None):
        super().__init__(text)
        self.kind, self.retry_after = kind, retry_after


def classify(status: int | None, message: str, headers: Any = None, code: str = "") -> ModelError:
    """Turn an HTTP status into one of KINDS, with a sentence that says what to do."""
    m = " ".join(str(message).split())[:400]
    try:
        wait = float((headers or {}).get("retry-after") or 0) or None
    except (TypeError, ValueError):
        wait = None
    if status is None:
        return ModelError(msg("Cannot reach the provider: {}", m), "offline")
    if status == 402 or re.search(r"insufficient[_ ](quota|balance|funds)|credit balance|billing", f"{code} {m}", re.I):
        return ModelError(msg("The account with this provider has no credit left: {}", m), "credit")
    if status in (401, 403):
        return ModelError(msg("The provider does not accept the key: {}", m), "auth")
    if status in (429, 529):
        return ModelError(msg("The provider is limiting requests: {}", m), "rate_limit", wait)
    if status >= 500 or status == 408:
        return ModelError(msg("The provider has a problem ({}): {}", status, m), "server", wait)
    return ModelError(msg("The provider refused the request ({}): {}", status, m), "bad_request")


@dataclass
class Usage:
    input: int = 0              # input that was not in the cache
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0             # includes thinking
    reasoning: int = 0          # the thinking part of output, when the provider tells

    def add(self, o: "Usage") -> None:
        for k, v in asdict(o).items():
            setattr(self, k, getattr(self, k) + v)

    @property
    def context(self) -> int:
        return self.input + self.cache_read + self.cache_write

    def cost(self, price: dict | None) -> float | None:
        """US dollars. Without a price it is unknown, never a guess."""
        if not price:
            return None
        p = price
        tier = price.get("long")
        if tier and self.context > tier["over"]:
            p = {**price, **tier}
        i = p["input"]
        read, write = (p[k] if p.get(k) is not None else i for k in ("cache_read", "cache_write"))
        return (self.input * i + self.cache_read * read + self.cache_write * write + self.output * p["output"]) / 1e6


@dataclass
class Call:
    id: str
    name: str
    args: Any
    error: str = ""             # arguments that are not valid JSON. The call is not executed


@dataclass
class Turn:
    text: str = ""
    thinking: str = ""
    calls: list[Call] = field(default_factory=list)
    stop: str = "end"           # tools, end, max_tokens, refusal
    detail: str = ""
    usage: Usage = field(default_factory=Usage)

    @classmethod
    def load(cls, d: dict) -> "Turn":
        return cls(d["text"], d["thinking"], [Call(**c) for c in d["calls"]], d["stop"], d["detail"], Usage(**d["usage"]))


@dataclass
class Result:
    call: Call
    content: str
    error: bool = False

    @classmethod
    def load(cls, d: dict) -> "Result":
        return cls(Call(**d["call"]), d["content"], d["error"])


@dataclass
class Attachment:
    """A sketch, a photo or a PDF. data is base64."""
    name: str
    media_type: str
    data: str


class Adapter:
    scripted = False

    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        self.entry, self.system, self.tools, self.key = entry, system, tools, key
        self.history: list[dict] = []

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        """Append the next user message to the history: tool results, then attachments, then text."""
        raise NotImplementedError

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        """Send the history, wait for one complete answer and append it."""
        raise NotImplementedError

    async def close(self) -> None:
        pass

    def limit(self, max_output: int | None, default: int) -> int:
        top = self.entry.get("max_output") or default
        return top if max_output is None else max(1, min(top, int(max_output)))


async def quiet(kind: str, text: str) -> None:
    """An on_delta that shows nothing."""
