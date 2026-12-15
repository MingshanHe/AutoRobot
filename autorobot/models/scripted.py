"""Scripted replay: not a model. It plays a fixed list of tool calls, to show how a run works and to test the app."""
from __future__ import annotations

import asyncio

from .base import Adapter, Attachment, Call, OnDelta, Result, Turn
from .demos import demo


class ScriptedAdapter(Adapter):
    scripted = True

    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        super().__init__(entry, system, tools, key)
        self.turns = demo(entry["demo"]) or []
        self.delay = float(entry.get("delay_s", 0.6))

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        self.history.append({"role": "user", "results": len(results), "text": text})

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        await asyncio.sleep(self.delay)
        i = sum(h["role"] == "assistant" for h in self.history)
        say, calls = self.turns[i] if i < len(self.turns) else ("The script has finished.", [])
        self.history.append({"role": "assistant", "step": i})
        if say:
            await on_delta("text", say)
        return Turn(say, "", [Call(f"s{i + 1}-{k}", n, a) for k, (n, a) in enumerate(calls)], "tools" if calls else "end")
