"""Calling a tool: check the arguments, limit the time, shorten long results."""
from __future__ import annotations

import asyncio
import inspect
import json
from typing import Any

from jsonschema import Draft202012Validator

from ..ir import IRError
from ..msg import msg
from ..sdk import Tool, ToolContext, ToolError

MAX_CHARS = 24_000


async def call_tool(t: Tool, args: Any, ctx: ToolContext) -> Any:
    if not isinstance(args, dict):
        raise ToolError("The arguments are not a JSON object")
    errs = sorted(Draft202012Validator(t.schema).iter_errors(args), key=lambda e: list(map(str, e.path)))
    if errs:
        raise ToolError("Wrong arguments: " + "; ".join(f"{'/'.join(map(str, e.path)) or 'top level'}: {e.message[:200]}" for e in errs[:4]))
    try:
        job = t.fn(ctx, **args) if inspect.iscoroutinefunction(t.fn) else asyncio.to_thread(t.fn, ctx, **args)
        return await asyncio.wait_for(job, t.seconds)
    except asyncio.TimeoutError as e:
        raise ToolError(msg("{} took longer than {} s and was stopped", t.name, t.seconds)) from e
    except IRError as e:
        raise ToolError(e.message + (f" (at {json.dumps(e.where, ensure_ascii=False)})" if e.where else "")) from e


def shorten(text: str, name: str, limit: int = MAX_CHARS) -> str:
    """Long results would fill the context. Say what is missing and how to see it."""
    if len(text) <= limit:
        return text
    hint = {"get_design": "Ask for single parts with measure or put_part results", "library_search": "Narrow the search with query, kind or category", "measure": "List the interfaces you need in refs"}.get(name, "Ask for less at a time")
    return f"{text[:limit]}\n[{len(text) - limit} of {len(text)} characters left out. {hint}]"
