"""The four adapters against a fake API on this computer. This proves the format of requests and of replayed history. It has never touched a real service."""
import json

import pytest
from aiohttp import web

from autorobot.models import catalog
from autorobot.models.base import Adapter, Call, ModelError, Result, Turn, Usage, classify
from autorobot.models.catalog import Catalog
from autorobot.settings import Settings

TOOLS = [{"name": "add", "description": "Add", "schema": {"type": "object", "properties": {"a": {"type": "number"}}, "required": ["a"], "additionalProperties": False}}]


@pytest.fixture
async def api(aiohttp_server):
    """replies: the answers to give, in order. got: the (path, body) of every request."""
    state = {"replies": [], "got": []}

    async def h(req):
        state["got"].append((req.path, await req.json()))
        status, kind, body = state["replies"].pop(0)
        return web.Response(status=status, content_type=kind, text=body)
    app = web.Application()
    app.router.add_post("/{p:.*}", h)
    s = await aiohttp_server(app)
    state["url"] = str(s.make_url("")).rstrip("/")
    return state


def sse(events):
    return 200, "text/event-stream", "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def js(x, status=200):
    return status, "application/json", json.dumps(x)


async def two_turns(adapter, first="Begin", second="Go on"):
    """One answer with a tool call, then the tool result and a final answer. Returns both turns and what was streamed."""
    deltas = []

    async def on(k, t):
        deltas.append((k, t))
    adapter.add([], first)
    a = await adapter.reply(on)
    adapter.add([Result(c, '{"ok": true}', False) for c in a.calls], second)
    b = await adapter.reply(on)
    await adapter.close()
    return a, b, deltas


async def one(adapter, close=True, **kw):
    async def on(*_):
        pass
    adapter.add([], "x")
    try:
        return await adapter.reply(on, **kw)
    finally:
        if close:
            await adapter.close()


def entry(adapter, url, **kw):
    return {"key": "t", "adapter": adapter, "model": "x", "base_url": url, **kw}


def claude_msg(blocks, stop, usage=(10, 5)):
    ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None, "stop_sequence": None,
                                               "usage": {"input_tokens": usage[0], "output_tokens": 0, "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3}}}]
    for i, (start, deltas) in enumerate(blocks):
        ev.append({"type": "content_block_start", "index": i, "content_block": start})
        ev += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        ev.append({"type": "content_block_stop", "index": i})
    ev += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": usage[1]}}, {"type": "message_stop"}]
    return sse(ev)


def oai_resp(output, status="completed", reason=None):
    return {"type": f"response.{status}", "sequence_number": 9, "response": {
        "id": "r", "object": "response", "created_at": 1, "model": "x", "status": status, "output": output, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "incomplete_details": {"reason": reason} if reason else None,
        "usage": {"input_tokens": 10, "input_tokens_details": {"cached_tokens": 4}, "output_tokens": 6, "output_tokens_details": {"reasoning_tokens": 2}, "total_tokens": 16}}}


async def test_claude(api):
    api["replies"] = [
        claude_msg([({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "thinking_delta", "thinking": "hm"}, {"type": "signature_delta", "signature": "SIG"}]),
                    ({"type": "text", "text": ""}, [{"type": "text_delta", "text": "ok"}]),
                    ({"type": "tool_use", "id": "t1", "name": "add", "input": {}}, [{"type": "input_json_delta", "partial_json": '{"a": '}, {"type": "input_json_delta", "partial_json": "2}"}])], "tool_use"),
        claude_msg([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "done"}])], "end_turn")]
    e = entry("anthropic", api["url"], model="claude-opus-5-5", effort="high")
    a, b, deltas = await two_turns(catalog.create(e, "system", TOOLS, "test"))
    assert (a.text, a.thinking, a.stop, a.calls[0].args) == ("ok", "hm", "tools", {"a": 2})
    assert a.usage == Usage(10, 7, 3, 5) and b.stop == "end"
    assert ("tool", "add") in deltas and ("thinking", "hm") in deltas
    r1, r2 = (g[1] for g in api["got"])
    assert r1["thinking"]["type"] == "adaptive" and r1["output_config"] == {"effort": "high"} and r1["system"] == "system" and "fallbacks" not in r1
    assert r1["tools"][0]["eager_input_streaming"] is True and r1["cache_control"] == {"type": "ephemeral"}
    assert r2["messages"][0] == r1["messages"][0], "the history is only ever appended to"
    think = r2["messages"][1]["content"][0]
    assert (think["signature"], think["thinking"]) == ("SIG", "hm")
    assert [c["type"] for c in r2["messages"][2]["content"]] == ["tool_result", "text"]


async def test_claude_attachments_come_before_the_text():
    from autorobot.models.base import Attachment
    ad = catalog.create({"key": "c", "adapter": "anthropic", "model": "x"}, "s", TOOLS, "test")
    ad.add([], "look", [Attachment("a.png", "image/png", "QQ=="), Attachment("b.pdf", "application/pdf", "QQ==")])
    assert [c["type"] for c in ad.history[0]["content"]] == ["image", "document", "text"]


@pytest.mark.parametrize("stop,want", [("refusal", "refusal"), ("max_tokens", "max_tokens")])
async def test_claude_stop_reasons(api, stop, want):
    api["replies"] = [claude_msg([({"type": "tool_use", "id": "t1", "name": "add", "input": {}}, [{"type": "input_json_delta", "partial_json": '{"a": 2'}])], stop)]
    t = await one(catalog.create(entry("anthropic", api["url"]), "s", TOOLS, "test"))
    assert t.stop == want


async def test_max_output_is_a_limit_not_a_demand(api):
    api["replies"] = [claude_msg([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "a"}])], "end_turn")] * 3
    ad = catalog.create(entry("anthropic", api["url"], max_output=5000), "s", TOOLS, "test")
    await one(ad, False, max_output=100)
    await one(ad, False, max_output=9000)
    await one(ad)
    assert [g[1]["max_tokens"] for g in api["got"]] == [100, 5000, 5000]


async def test_claude_api_error_says_what_to_do(api):
    api["replies"] = [js({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}, 401)]
    with pytest.raises(ModelError, match="does not accept the key") as e:
        await one(catalog.create(entry("anthropic", api["url"]), "s", TOOLS, "test"))
    assert e.value.kind == "auth"
    api["replies"] = [js({"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low"}}, 400)]
    with pytest.raises(ModelError) as e:
        await one(catalog.create(entry("anthropic", api["url"]), "s", TOOLS, "test"))
    assert e.value.kind == "credit" and "no credit left" in str(e.value)


def test_errors_of_the_gemini_sdk_are_sorted_like_the_others():
    from google.genai import errors
    from autorobot.models.google_ import error
    assert error(OSError("refused")).kind == "offline"
    assert error(errors.APIError(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})).kind == "auth", "Gemini answers 400 to a key that is not valid"
    assert error(errors.APIError(429, {"error": {"message": "quota"}})).kind == "rate_limit" and error(errors.APIError(400, {"error": {"message": "bad field"}})).kind == "bad_request"


async def test_the_provider_cannot_be_reached(unused_tcp_port):
    ad = catalog.create(entry("anthropic", f"http://127.0.0.1:{unused_tcp_port}"), "s", TOOLS, "test")
    ad.client.max_retries = 0
    with pytest.raises(ModelError, match="Cannot reach the provider") as e:
        await one(ad)
    assert e.value.kind == "offline"


async def test_openai_responses(api):
    out = [{"type": "reasoning", "id": "rs", "summary": [{"type": "summary_text", "text": "hm"}], "encrypted_content": "ENC"},
           {"type": "function_call", "id": "fc", "call_id": "c1", "name": "add", "arguments": '{"a": 2}', "status": "completed"}]
    msg = [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "done", "annotations": []}]}]
    api["replies"] = [sse([oai_resp(out)]), sse([{"type": "response.output_text.delta", "delta": "done", "item_id": "m", "output_index": 0, "content_index": 0, "sequence_number": 1, "logprobs": []}, oai_resp(msg)])]
    a, b, deltas = await two_turns(catalog.create(entry("openai", api["url"], effort="high"), "system", TOOLS, "test"))
    assert (a.thinking, a.stop, a.calls[0].args, a.usage) == ("hm", "tools", {"a": 2}, Usage(6, 4, 0, 6, 2))
    assert (b.text, b.stop) == ("done", "end") and ("text", "done") in deltas
    r1, r2 = (g[1] for g in api["got"])
    assert r1["store"] is False and r1["include"] == ["reasoning.encrypted_content"]
    assert [x.get("type", x.get("role")) for x in r2["input"]] == ["user", "reasoning", "function_call", "function_call_output", "user"]
    assert r2["input"][1]["encrypted_content"] == "ENC" and r2["input"][3]["call_id"] == "c1"


async def test_openai_compatible_servers_and_arguments_that_are_not_json(api):
    def reply(**m):
        return js({"id": "x", "object": "chat.completion", "created": 1, "model": "x", "choices": [{"index": 0, "finish_reason": m.pop("finish"), "message": {"role": "assistant", **m}}],
                   "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}})
    api["replies"] = [reply(finish="tool_calls", content=None, tool_calls=[{"id": "c1", "type": "function", "function": {"name": "add", "arguments": '{"a": '}}]), reply(finish="stop", content="done")]
    a, b, _ = await two_turns(catalog.create(entry("openai_compat", api["url"]), "system", TOOLS, None))
    assert a.calls[0].args is None and a.calls[0].error == '{"a": ' and b.text == "done"
    assert [m["role"] for m in api["got"][1][1]["messages"]] == ["system", "user", "assistant", "tool", "user"]


async def test_openai_error_kinds(api):
    api["replies"] = [js({"error": {"message": "You exceeded your current quota", "type": "insufficient_quota", "code": "insufficient_quota"}}, 400)]
    with pytest.raises(ModelError) as e:
        await one(catalog.create(entry("openai", api["url"]), "s", TOOLS, "test"))
    assert e.value.kind == "credit"


async def test_gemini(api):
    u = {"promptTokenCount": 10, "cachedContentTokenCount": 4, "candidatesTokenCount": 3, "thoughtsTokenCount": 2}
    api["replies"] = [js({"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"text": "hm", "thought": True}, {"functionCall": {"name": "add", "args": {"a": 2}}, "thoughtSignature": "U0lH"}]}}], "usageMetadata": u}),
                      js({"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"text": "done"}]}}], "usageMetadata": u})]
    a, b, _ = await two_turns(catalog.create(entry("google", api["url"], effort="high"), "system", TOOLS, "test"))
    assert (a.thinking, a.stop, a.calls[0].args, a.usage) == ("hm", "tools", {"a": 2}, Usage(6, 4, 0, 5, 2)) and b.text == "done"
    c = api["got"][1][1]["contents"]
    assert c[1]["parts"][1]["thoughtSignature"] == "U0lH", "the thought signature goes back unchanged"
    assert "functionResponse" in c[2]["parts"][0] and c[2]["parts"][1]["text"] == "Go on"


# ---------------------------------------------------------------- history and errors, for every provider
async def replies_for(name, api):
    if name == "anthropic":
        api["replies"] = [claude_msg([({"type": "tool_use", "id": "t1", "name": "add", "input": {}}, [{"type": "input_json_delta", "partial_json": '{"a": 2}'}])], "tool_use"),
                          claude_msg([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "done"}])], "end_turn")]
    elif name == "openai":
        out = [{"type": "function_call", "id": "fc", "call_id": "c1", "name": "add", "arguments": '{"a": 2}', "status": "completed"}]
        msg = [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "done", "annotations": []}]}]
        api["replies"] = [sse([oai_resp(out)]), sse([oai_resp(msg)])]
    else:
        u = {"promptTokenCount": 10, "candidatesTokenCount": 3}
        api["replies"] = [js({"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"functionCall": {"name": "add", "args": {"a": 2}}}]}}], "usageMetadata": u}),
                          js({"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"text": "done"}]}}], "usageMetadata": u})]


@pytest.mark.parametrize("name", ["anthropic", "openai", "google"])
async def test_a_conversation_saved_as_json_goes_on_in_a_new_adapter(api, name):
    """The history is plain JSON. A second adapter that gets it asks for the same next step as the first one would have."""
    await replies_for(name, api)
    first = catalog.create(entry(name, api["url"]), "system", TOOLS, "test")

    async def on(*_):
        pass
    first.add([], "Begin")
    a = await first.reply(on)
    saved = json.loads(json.dumps(first.history))
    first.add([Result(c, '{"ok": true}', False) for c in a.calls], "Go on")
    await first.reply(on)
    expect = api["got"][1][1]
    await first.close()
    api["got"].clear()
    await replies_for(name, api)
    api["replies"] = api["replies"][1:]
    second = catalog.create(entry(name, api["url"]), "system", TOOLS, "test")
    second.history = saved
    second.add([Result(c, '{"ok": true}', False) for c in a.calls], "Go on")
    assert (await second.reply(on)).text == "done"
    assert api["got"][0][1] == expect and second.history == first.history
    await second.close()


def test_turns_and_results_survive_a_round_trip_through_json():
    t = Turn("text", "think", [Call("c1", "add", {"a": 1}), Call("c2", "add", None, "{bad")], "tools", "", Usage(1, 2, 3, 4, 5))
    from dataclasses import asdict
    assert Turn.load(json.loads(json.dumps(asdict(t)))) == t
    r = Result(t.calls[1], "x", True)
    assert Result.load(json.loads(json.dumps(asdict(r)))) == r


@pytest.mark.parametrize("status,text,kind", [
    (None, "boom", "offline"), (401, "no", "auth"), (403, "no", "auth"), (402, "pay", "credit"), (400, "Your credit balance is too low", "credit"), (429, "slow", "rate_limit"),
    (529, "busy", "rate_limit"), (500, "oops", "server"), (503, "oops", "server"), (408, "late", "server"), (400, "bad json", "bad_request"), (404, "no model", "bad_request"),
])
def test_http_status_becomes_a_kind_with_a_sentence(status, text, kind):
    e = classify(status, text)
    assert isinstance(e, ModelError) and e.kind == kind and text in str(e) and e.retry_after is None


def test_retry_after_is_read_when_it_is_a_number():
    assert classify(429, "x", {"retry-after": "12"}).retry_after == 12.0
    assert classify(429, "x", {"retry-after": "tomorrow"}).retry_after is None and classify(429, "x", {"retry-after": "0"}).retry_after is None
    assert len(str(classify(500, "word " * 500))) < 520, "long provider messages are cut"


def test_the_cost_of_a_turn_follows_the_price_and_the_long_tier():
    price = {"input": 4, "output": 20, "cache_read": 0.2, "cache_write": 5}
    assert Usage(1_000_000, 0, 0, 0).cost(price) == 4 and Usage(0, 1_000_000, 0, 0).cost(price) == 0.2 and Usage(0, 0, 1_000_000, 1_000_000).cost(price) == 25
    assert Usage(1000, 0, 0, 100).cost(None) is None, "no price, no guess"
    assert Usage(1_000_000, 0, 0, 0).cost({"input": 4, "output": 20}) == 4 and Usage(0, 1_000_000, 0, 0).cost({"input": 4, "output": 20}) == 4, "a missing cache price is the input price"
    tier = {**price, "long": {"over": 200_000, "input": 8, "output": 30}}
    assert Usage(100_000, 0, 0, 1_000_000).cost(tier) == 0.4 + 20 and Usage(300_000, 0, 0, 1_000_000).cost(tier) == 2.4 + 30
    u = Usage(1, 2, 3, 4, 5)
    u.add(Usage(10, 20, 30, 40, 50))
    assert (u.input, u.cache_read, u.cache_write, u.output, u.reasoning, u.context) == (11, 22, 33, 44, 55, 66)


# ---------------------------------------------------------------- the catalog
def test_the_catalog_reports_what_is_missing(monkeypatch):
    c = Catalog(Settings())
    assert c.ready("scripted") == (True, "")
    ok, why = c.ready("claude-opus-5-5")
    assert not ok and "Add a key for" in why
    with pytest.raises(ValueError, match="There is no model"):
        c.get("no-such-model-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert c.ready("claude-opus-5-5") == (True, "") and c.key_source("anthropic") == "env" and c.key("anthropic") == "test-key-not-real"
    c.save_key("anthropic", "saved-key")
    assert c.key_source("anthropic") == "saved" and c.key("anthropic") == "saved-key", "a saved key wins over the environment"
    c.delete_key("anthropic")
    assert c.key_source("anthropic") == "env"
    for bad in ("", "has space", "ключ"):
        with pytest.raises(ValueError, match="does not look like a key"):
            c.save_key("anthropic", bad)
    with pytest.raises(ValueError, match="no provider"):
        c.save_key("nope", "k")


def test_custom_models_and_per_model_settings():
    s = Settings()
    c = Catalog(s)
    k = c.add("anthropic", "my-model", "Mine", {"input": 1, "output": 2}, "low")
    assert k == "my-model" and c.get(k)["price"] == {"input": 1, "output": 2} and c.get(k)["custom"] and c.get(k)["context"] == 200_000
    assert c.add("anthropic", "my-model") == "anthropic:my-model"
    with pytest.raises(ValueError, match="already in the list"):
        c.add("anthropic", "my-model")
    with pytest.raises(ValueError, match="Enter the name"):
        c.add("anthropic", " ")
    s.set("models/my-model", {"effort": "high", "off": True, "context": 5})
    got = c.get(k)
    assert got["effort"] == "high" and got["off"] is True and got["context"] == 200_000, "only some fields can be overridden"
    assert "switched off" in c.ready(k)[1]
    c.remove(k)
    assert k not in c.models()
    d = c.describe()
    assert {m["key"] for m in d["models"]} >= {"scripted", "claude-opus-5-5"} and all("ready" in m for m in d["models"]) and all(p["id"] != "scripted" for p in d["providers"])


def test_a_local_server_that_is_not_running_is_not_ready(unused_tcp_port):
    s = Settings()
    c = Catalog(s)
    local = next(i for i, p in c.providers().items() if p.get("local"))
    s.set(f"providers/{local}", {"base_url": f"http://127.0.0.1:{unused_tcp_port}/v1"})
    key = c.add(local, "some-local-model")
    ok, why = c.ready(key)
    assert not ok and "Nothing answers at" in why


def test_the_adapter_that_is_made_depends_on_the_entry():
    names = {a: type(catalog.create({"adapter": a, "model": "x", "key": "k", "base_url": "http://127.0.0.1:9"}, "s", [], "k")).__name__ for a in ("anthropic", "google", "openai", "openai_compat")}
    assert names == {"anthropic": "ClaudeAdapter", "google": "GoogleAdapter", "openai": "ResponsesAdapter", "openai_compat": "CompatAdapter"}
    assert issubclass(type(catalog.create({"adapter": "scripted", "key": "scripted", "delay_s": 0, "demo": "swing-link"}, "s", [], None)), Adapter)
    assert catalog.supports({"adapter": "scripted"}, "swing-link") and not catalog.supports({"adapter": "scripted"}, "gripper-x") and catalog.supports({"adapter": "openai"}, None)
