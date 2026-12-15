"""Changing a draft. Every change is checked at once, so a broken one never gets in."""
from __future__ import annotations

import copy

from pydantic import ValidationError

from ..geometry.assembly import Assembly
from ..geometry.build import build_part
from ..goals import resolve
from ..ir import Design, IRError
from ..sdk import ToolContext, ToolError


def _say(e: ValidationError, skip: int = 0) -> str:
    return "; ".join(f"{'/'.join(map(str, x['loc'][skip:]))}: {x['msg'].removeprefix('Value error, ')}" for x in e.errors()[:5])


def commit(ctx: ToolContext, new: dict) -> Design:
    try:
        d = Design.model_validate(new)
        d.env()
    except ValidationError as e:
        raise ToolError(_say(e)) from e
    ctx.draft.clear()
    ctx.draft.update(new)
    return d


def design_assembly(design: dict, task: dict, rules: dict) -> Assembly:
    """The assembled design, standing on its ground interface when it already has one."""
    d = Design.model_validate(design)
    try:
        ground = resolve(d, {"contract": {k: v for k, v in (task.get("contract") or {}).items() if k == "ground"}})["contract"]["ground"]
    except IRError:
        ground = None
    return Assembly(d, rules, ground=ground)


def assembly(ctx: ToolContext) -> Assembly:
    return design_assembly(ctx.draft, ctx.task, ctx.rules)


def put_part(ctx: ToolContext, id: str, part: dict, params: dict | None = None) -> dict:
    """Create or replace a printed part. It enters the draft only when it can be built."""
    new = copy.deepcopy(ctx.draft)
    new.setdefault("params", {}).update(params or {})
    new.setdefault("parts", {})[id] = part
    try:
        d = Design.model_validate(new)
    except ValidationError as e:
        raise ToolError(_say(e, 2)) from e
    b = build_part(id, d.parts[id], d.env(), ctx.rules)
    commit(ctx, new)
    size = b.bbox
    return {"volume_mm3": round(b.solid.volume(), 1), "bbox_min": size[0].round(2).tolist(), "bbox_max": size[1].round(2).tolist(),
            "pieces": len(b.solid.decompose()), "interfaces": list(b.frames),
            "holes": [{"feature": h["feature"], "d_cad": round(h["d_cad"], 3), "fit": h["fit"]} for h in b.holes][:24]}
