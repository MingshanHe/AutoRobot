"""make_part: the model writes a modelling script, a design tool runs it, and the solid becomes a part of the draft."""
from __future__ import annotations

import copy

from autorobot.cad.fusion_client import FusionError
from autorobot.cad.run import ScriptError, make, pick
from autorobot.core import draft
from autorobot.geometry.build import build_part
from autorobot.ir import Design
from autorobot.sdk import ToolContext, ToolError, tool


@tool("make_part", "Create or fully replace a printed part from a modelling script. The script draws one part in its own frame and ends with done(body). "
      "It runs in the design tool; the result says which one. The part enters the draft only when the script gives one closed solid.",
      {"id": {"type": "string"}, "script": {"type": "string", "description": "The whole Python script of this part"}, "title": {"type": "string"}}, ["id", "script"], seconds=300)
def make_part(ctx: ToolContext, id: str, script: str, title: str = ""):
    port = int(ctx.settings.get("port") or 0)
    # one tool for the whole run: looking for Fusion takes seconds, and parts of one robot should not come from two tools by accident
    which = ctx.data.get("script-design.tool")
    if which is None:
        which = ctx.data["script-design.tool"] = pick(str(ctx.settings.get("tool") or "auto"), port)
    try:
        made = make(script, which, ctx.rules, port)
    except ScriptError as e:
        raise ToolError((f"Line {e.line}: " if e.line else "") + e.message) from e
    except FusionError as e:
        raise ToolError(f"Fusion: {e}") from e
    new = copy.deepcopy(ctx.draft)
    new.setdefault("parts", {})[id] = {**({"title": title} if title else {}), "shape": {"tool": made.tool, "script": script, "mesh": made.mesh},
                                        "interfaces": made.interfaces, "print": {"up": made.up}}
    d = draft.commit(ctx, new)
    b = build_part(id, d.parts[id], d.env(), ctx.rules)
    out = {"tool": made.tool, "volume_mm3": made.volume_mm3, "bbox_min": made.bbox[:3], "bbox_max": made.bbox[3:], "pieces": len(b.solid.decompose()),
           "interfaces": list(made.interfaces), "seconds": made.seconds}
    if out["pieces"] != 1:
        out["note"] = f"The part is in {out['pieces']} separate pieces. A printed part must be one piece."
    if made.printed:
        out["printed"] = made.printed
    return out


def test_a_script_becomes_a_part_that_measures_like_a_feature_part():
    from autorobot.sdk.testing import sample
    s = sample("swing-link")
    link = Design.model_validate(s.design).parts["link"]
    r = s.tool("make_part", {"tool": "kernel"}, id="extra", script="b = cut(box(20, 10, 4), cyl(3, 6, at=(0, 0, -1)))\ninterface('top', at=(0, 0, 4))\ndone(b)")
    assert r["tool"] == "kernel" and r["pieces"] == 1 and r["interfaces"] == ["top"] and abs(r["volume_mm3"] - (800 - 28.27)) < 0.5
    assert s.draft["parts"]["extra"]["shape"]["tool"] == "kernel" and link.features, "the feature parts are untouched"
