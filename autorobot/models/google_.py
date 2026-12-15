"""Gemini: generate_content from google-genai. The content of an answer is replayed unchanged, because it carries the thought signatures."""
from __future__ import annotations

import base64
import json

import aiohttp
from google import genai
from google.genai import errors, types

from ..msg import msg
from .base import Adapter, Attachment, Call, ModelError, OnDelta, Result, Turn, Usage, classify

try:                                    # the SDK uses whichever HTTP library it finds
    import httpx2 as httpx
except ImportError:
    import httpx

NETWORK = (httpx.HTTPError, aiohttp.ClientError, OSError)


def _client(entry: dict, key: str | None, attempts: int = 3) -> genai.Client:
    return genai.Client(api_key=key or "none", http_options=types.HttpOptions(base_url=entry.get("base_url"), timeout=1_800_000, retry_options=types.HttpRetryOptions(attempts=attempts)))


def error(e: Exception) -> ModelError:
    if isinstance(e, errors.APIError):
        # Gemini answers 400 to a key that is not valid
        return classify(401 if e.code == 400 and "api key" in str(e.message).lower() else e.code, e.message or str(e))
    return classify(None, str(e))


def _part(a: Attachment) -> types.Part:
    return types.Part(inline_data=types.Blob(mime_type=a.media_type, data=base64.b64decode(a.data)))


def _plain(c: types.Content) -> dict:
    return c.model_dump(mode="json", exclude_none=True)


class GoogleAdapter(Adapter):
    def __init__(self, entry: dict, system: str, tools: list[dict], key: str | None = None):
        super().__init__(entry, system, tools, key)
        self.client = _client(entry, key)

    def _config(self, max_output: int) -> types.GenerateContentConfig:
        decl = [types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["schema"]) for t in self.tools]
        return types.GenerateContentConfig(
            system_instruction=self.system, max_output_tokens=max_output, thinking_config=types.ThinkingConfig(include_thoughts=True, thinking_level=self.entry.get("effort")),
            tools=[types.Tool(function_declarations=decl)] if decl else None, automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))

    def add(self, results: list[Result], text: str, files: list[Attachment] = ()) -> None:
        parts = []
        for r in results:
            try:
                body = {"error": r.content} if r.error else {"result": json.loads(r.content)}
            except json.JSONDecodeError:        # a shortened result is no longer JSON
                body = {"result": r.content}
            parts.append(types.Part(function_response=types.FunctionResponse(id=None if r.call.id.startswith("local-") else r.call.id, name=r.call.name, response=body)))
        parts += [_part(a) for a in files]
        if text:
            parts.append(types.Part(text=text))
        self.history.append(_plain(types.Content(role="user", parts=parts)))

    async def reply(self, on_delta: OnDelta, max_output: int | None = None) -> Turn:
        try:
            r = await self.client.aio.models.generate_content(model=self.entry["model"], contents=[types.Content.model_validate(c) for c in self.history],
                                                              config=self._config(self.limit(max_output, 64000)))
        except (errors.APIError, *NETWORK) as e:
            raise error(e) from e
        u = r.usage_metadata
        cached, thought = (u.cached_content_token_count or 0, u.thoughts_token_count or 0) if u else (0, 0)
        t = Turn(usage=Usage((u.prompt_token_count or 0) - cached, cached, 0, (u.candidates_token_count or 0) + thought, thought) if u else Usage())
        if not r.candidates:
            t.stop, t.detail = "refusal", str(getattr(r.prompt_feedback, "block_reason", "") or "no candidates")
            return t
        c = r.candidates[0]
        reason = c.finish_reason.name if c.finish_reason else ""
        if c.content and c.content.parts:
            self.history.append(_plain(c.content))
            for i, p in enumerate(c.content.parts):
                if p.function_call:
                    t.calls.append(Call(p.function_call.id or f"local-{len(self.history)}-{i}", p.function_call.name, p.function_call.args or {}))
                elif p.text and p.thought:
                    t.thinking += p.text
                elif p.text:
                    t.text += p.text
        else:
            self.history.append({"role": "model", "parts": [{"text": "(empty reply)"}]})
        if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
            t.stop, t.detail = "refusal", reason
        elif reason == "MAX_TOKENS":
            t.stop, t.detail = "max_tokens", reason
        else:
            t.stop, t.detail = ("tools" if t.calls else "end"), "" if reason == "STOP" else reason
        for k, v in (("thinking", t.thinking), ("text", t.text)):
            if v:
                await on_delta(k, v)
        return t


async def models(key: str | None, base_url: str | None = None) -> list[str]:
    try:
        return [m.name.removeprefix("models/") async for m in await _client({"base_url": base_url}, key, 1).aio.models.list() if "generateContent" in (m.supported_actions or ["generateContent"])]
    except (errors.APIError, *NETWORK) as e:
        raise error(e) from e


async def structured(entry: dict, key: str | None, system: str, text: str, files: list[Attachment], schema: dict) -> tuple[str, Usage]:
    try:
        r = await _client(entry, key).aio.models.generate_content(model=entry["model"], contents=[types.Content(role="user", parts=[*map(_part, files), types.Part(text=text)])],
                                                                  config=types.GenerateContentConfig(system_instruction=system, max_output_tokens=16000, response_mime_type="application/json", response_json_schema=schema))
    except (errors.APIError, *NETWORK) as e:
        raise error(e) from e
    if not r.text:
        raise ModelError(msg("The model declined to answer"), "bad_request")
    u = r.usage_metadata
    return r.text, Usage(u.prompt_token_count or 0, 0, 0, u.candidates_token_count or 0) if u else Usage()
