"""OpenAI Responses API, and Chat Completions for everything that is compatible with it (DeepSeek, Qwen, OpenRouter, Ollama, vLLM)."""
from __future__ import annotations

import json

import openai

from ..msg import msg
from .base import Adapter, Attachment, Call, ModelError, OnDelta, Result, Turn, Usage, classify


def _client(entry: dict, key: str | None, **kw) -> openai.AsyncOpenAI:
    # local servers need no key, but the SDK insists on one
    return openai.AsyncOpenAI(api_key=key or "none", base_url=entry.get("base_url"), **{"max_retries": 2, "timeout": 1800, **kw})


def error(e: Exception) -> ModelError:
    if isinstance(e, openai.APIStatusError):
        return classify(e.status_code, e.message, e.response.headers, str(getattr(e, "code", "") or ""))
    if isinstance(e, openai.APIConnectionError):
        return classify(None, str(e))
    return ModelError(str(e), "server")


def _args(raw: str) -> tuple[object, str]:
    try:
        return json.loads(raw or "{}"), ""
    except json.JSONDecodeError:
        return None, raw


def _url(a: Attachment) -> str:
    return f"data:{a.media_type};base64,{a.data}"


def _plain(x) -> dict:
    return x.model_dump(mode="json", exclude_none=True)


class ResponsesAdapter(Adapter):
    """Nothing is stored at the provider (store=False). Reasoning comes back encrypted and is returned unchanged."""

    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        super().__init__(entry, system, tools, key)
        self.client = _client(entry, key)
        self.api_tools = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["schema"], "strict": False} for t in tools]

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        self.history += [{"type": "function_call_output", "call_id": r.call.id, "output": r.content} for r in results]
        if files:
            parts = [{"type": "input_file", "filename": a.name, "file_data": _url(a)} if a.media_type == "application/pdf" else {"type": "input_image", "image_url": _url(a)} for a in files]
            self.history.append({"role": "user", "content": [*parts, {"type": "input_text", "text": text}]})
        elif text:
            self.history.append({"role": "user", "content": text})

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        kw = {"reasoning": {"effort": self.entry["effort"], "summary": "auto"}} if self.entry.get("effort") else {}
        resp = None
        try:
            stream = await self.client.responses.create(model=self.entry["model"], instructions=self.system, input=self.history, tools=self.api_tools, store=False,
                                                        include=["reasoning.encrypted_content"], max_output_tokens=self.limit(max_output, 64000), stream=True, **kw)
            async for ev in stream:
                if ev.type == "response.output_text.delta":
                    await on_delta("text", ev.delta)
                elif ev.type == "response.reasoning_summary_text.delta":
                    await on_delta("thinking", ev.delta)
                elif ev.type == "response.output_item.added" and ev.item.type == "function_call":
                    await on_delta("tool", ev.item.name)
                elif ev.type in ("response.completed", "response.incomplete", "response.failed"):
                    resp = ev.response
        except openai.APIError as e:
            raise error(e) from e
        if resp is None or resp.status == "failed":
            raise ModelError(msg("The response did not complete: {}", getattr(resp and resp.error, "message", "the connection closed early")))
        self.history += [_plain(i) for i in resp.output]
        u = resp.usage
        cached = u.input_tokens_details.cached_tokens or 0
        t = Turn(usage=Usage(u.input_tokens - cached, cached, 0, u.output_tokens, u.output_tokens_details.reasoning_tokens or 0))
        refusal = []
        for it in resp.output:
            if it.type == "message":
                t.text += "".join(c.text for c in it.content if c.type == "output_text")
                refusal += [c.refusal for c in it.content if c.type == "refusal"]
            elif it.type == "reasoning":
                t.thinking += "\n".join(s.text for s in it.summary or [])
            elif it.type == "function_call":
                a, err = _args(it.arguments)
                t.calls.append(Call(it.call_id, it.name, a, err))
        if refusal:
            t.stop, t.detail = "refusal", refusal[0][:300]
        elif resp.status == "incomplete":
            reason = resp.incomplete_details.reason if resp.incomplete_details else ""
            t.stop, t.detail = ("refusal" if reason == "content_filter" else "max_tokens"), reason
        else:
            t.stop = "tools" if t.calls else "end"
        return t

    async def close(self) -> None:
        await self.client.close()


class CompatAdapter(Adapter):
    """Any OpenAI-compatible service. Not streamed, because their streaming formats differ too much."""

    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        super().__init__(entry, system, tools, key)
        self.client = _client(entry, key)
        self.api_tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]}} for t in tools]

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        self.history += [{"role": "tool", "tool_call_id": r.call.id, "content": r.content} for r in results]
        if files:
            self.history.append({"role": "user", "content": [*[{"type": "image_url", "image_url": {"url": _url(a)}} for a in files], {"type": "text", "text": text}]})
        elif text:
            self.history.append({"role": "user", "content": text})

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        kw = {"tools": self.api_tools} if self.api_tools else {}
        try:
            r = await self.client.chat.completions.create(model=self.entry["model"], messages=[{"role": "system", "content": self.system}, *self.history],
                                                          max_tokens=self.limit(max_output, 16000), extra_body=self.entry.get("extra_body"), **kw)
        except openai.APIError as e:
            raise error(e) from e
        if not r.choices:
            raise ModelError(msg("The endpoint returned empty choices"))
        c = r.choices[0]
        m = c.message
        self.history.append(_plain(m))
        u = r.usage
        cached = (getattr(u.prompt_tokens_details, "cached_tokens", 0) or 0) if u and u.prompt_tokens_details else 0
        t = Turn(text=m.content or "", thinking=getattr(m, "reasoning_content", "") or "", usage=Usage(u.prompt_tokens - cached, cached, 0, u.completion_tokens) if u else Usage())
        for k in m.tool_calls or []:
            a, err = _args(k.function.arguments)
            t.calls.append(Call(k.id, k.function.name, a, err))
        if getattr(m, "refusal", None) or c.finish_reason == "content_filter":
            t.stop, t.detail = "refusal", (m.refusal or "content_filter")[:300]
        elif c.finish_reason == "length":
            t.stop, t.detail = "max_tokens", "length"
        else:
            t.stop = "tools" if t.calls else "end"
        if t.text:
            await on_delta("text", t.text)
        return t

    async def close(self) -> None:
        await self.client.close()


async def models(key: str | None, base_url: str | None = None) -> list[str]:
    async with _client({"base_url": base_url}, key, max_retries=0, timeout=20) as c:
        try:
            return sorted([m.id async for m in c.models.list()])
        except openai.APIError as e:
            raise error(e) from e


async def structured(entry: dict, key: str | None, system: str, text: str, files: list[Attachment], schema: dict) -> tuple[str, Usage]:
    """One question with a JSON answer. Compatible services do not all support schemas, so the schema is also in the text."""
    if entry["adapter"] == "openai":
        a = ResponsesAdapter(entry, system, [], key)
        a.add([], text, files)
        try:
            r = await a.client.responses.create(model=entry["model"], instructions=system, input=a.history, store=False, max_output_tokens=16000,
                                                text={"format": {"type": "json_schema", "name": "answer", "schema": schema, "strict": False}})
        except openai.APIError as e:
            raise error(e) from e
        finally:
            await a.close()
        return r.output_text, Usage(r.usage.input_tokens, 0, 0, r.usage.output_tokens)
    c = CompatAdapter(entry, f"{system}\n\nAnswer with one JSON object that follows this schema and nothing else:\n{json.dumps(schema)}", [], key)
    c.add([], text, files)

    async def nothing(kind: str, part: str) -> None:
        pass
    try:
        t = await c.reply(nothing, 8000)
    finally:
        await c.close()
    raw = t.text.strip()
    return raw[raw.find("{"):raw.rfind("}") + 1], t.usage
