"""Claude: Messages API with streaming, adaptive thinking and automatic prompt caching.

Server-side refusal fallbacks are not switched on. They would answer with another model than the one that was chosen.
A refusal is recorded as its own outcome.
"""
from __future__ import annotations

import anthropic

from ..msg import msg
from .base import Adapter, Attachment, Call, ModelError, OnDelta, Result, Turn, Usage, classify


def signed_in() -> bool:
    """A sign-in made with `ant auth login`, or a key in the environment."""
    c = anthropic.AsyncAnthropic()
    return bool(c.api_key or c.auth_token or c.credentials)


def error(e: Exception) -> ModelError:
    if isinstance(e, anthropic.APIStatusError):
        return classify(e.status_code, e.message, e.response.headers)
    if isinstance(e, anthropic.APIConnectionError):
        return classify(None, str(e))
    return ModelError(str(e), "bad_request")


def block(a: Attachment) -> dict:
    src = {"type": "base64", "media_type": a.media_type, "data": a.data}
    return {"type": "document", "source": src} if a.media_type == "application/pdf" else {"type": "image", "source": src}


class ClaudeAdapter(Adapter):
    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        super().__init__(entry, system, tools, key)
        self.client = anthropic.AsyncAnthropic(max_retries=2, base_url=entry.get("base_url"), **({"api_key": key} if key else {}))
        self.api_tools = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"], "eager_input_streaming": True} for t in tools]

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        content: list[dict] = [{"type": "tool_result", "tool_use_id": r.call.id, "content": r.content, "is_error": r.error} for r in results]
        content += [block(a) for a in files]
        if text:
            content.append({"type": "text", "text": text})
        self.history.append({"role": "user", "content": content})

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        for attempt in range(3):
            try:
                m = await self._stream(on_delta, self.limit(max_output, 64000))
                break
            except anthropic.APIError as e:
                raise error(e) from e
            except ValueError as e:         # tool arguments that the SDK cannot parse. There is no tool_use_id yet to answer, so ask again
                if attempt == 2:
                    raise ModelError(msg("The model gave tool arguments that could not be parsed three times in a row: {}", e)) from e
        self.history.append({"role": "assistant", "content": [{k: v for k, v in b.to_dict(mode="json").items() if k != "parsed_output"} for b in m.content]})
        u = m.usage
        t = Turn(usage=Usage(u.input_tokens, u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0, u.output_tokens))
        t.text = "\n".join(b.text for b in m.content if b.type == "text")
        t.thinking = "\n".join(b.thinking for b in m.content if b.type == "thinking" and b.thinking)
        t.calls = [Call(b.id, b.name, b.input) for b in m.content if b.type == "tool_use"]
        if m.stop_reason == "refusal":
            d = getattr(m, "stop_details", None)
            t.stop, t.detail = "refusal", (getattr(d, "category", "") or "") if d else ""
        elif m.stop_reason in ("max_tokens", "model_context_window_exceeded"):
            t.stop, t.detail = "max_tokens", m.stop_reason
        else:
            t.stop = "tools" if t.calls else "end"
        return t

    async def _stream(self, on_delta: OnDelta, max_tokens: int):
        async with self.client.messages.stream(
            model=self.entry["model"], max_tokens=max_tokens, system=self.system, messages=self.history, tools=self.api_tools,
            thinking={"type": "adaptive", "display": "summarized"}, output_config={"effort": self.entry.get("effort") or "high"}, cache_control={"type": "ephemeral"},
        ) as s:
            async for ev in s:
                if ev.type == "content_block_start" and ev.content_block.type == "tool_use":
                    await on_delta("tool", ev.content_block.name)
                elif ev.type == "content_block_delta":
                    if ev.delta.type == "text_delta":
                        await on_delta("text", ev.delta.text)
                    elif ev.delta.type == "thinking_delta":
                        await on_delta("thinking", ev.delta.thinking)
            return await s.get_final_message()

    async def close(self) -> None:
        await self.client.close()


async def models(key: str | None, base_url: str | None = None) -> list[str]:
    """Ask the provider which models this key can use. Also the cheapest way to test a key."""
    async with anthropic.AsyncAnthropic(max_retries=0, timeout=20, base_url=base_url, **({"api_key": key} if key else {})) as c:
        try:
            return [m.id async for m in c.models.list(limit=100)]
        except anthropic.APIError as e:
            raise error(e) from e


async def structured(entry: dict, key: str | None, system: str, text: str, files: list[Attachment], schema: dict) -> tuple[str, Usage]:
    """One question with a JSON answer that follows `schema`."""
    async with anthropic.AsyncAnthropic(max_retries=2, base_url=entry.get("base_url"), **({"api_key": key} if key else {})) as c:
        try:
            async with c.messages.stream(model=entry["model"], max_tokens=16000, system=system, messages=[{"role": "user", "content": [*map(block, files), {"type": "text", "text": text}]}],
                                         thinking={"type": "adaptive"}, output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}}) as s:
                m = await s.get_final_message()
        except anthropic.APIError as e:
            raise error(e) from e
    if m.stop_reason == "refusal":
        raise ModelError(msg("The model declined to answer"), "bad_request")
    u = m.usage
    return "".join(b.text for b in m.content if b.type == "text"), Usage(u.input_tokens, u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0, u.output_tokens)
