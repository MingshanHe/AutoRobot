"""Plan joint tracks and simulate the draft. The same simulation code as the checks, but without a verdict."""
from __future__ import annotations

import copy

from autorobot.core import draft
from autorobot.goals import resolve, track
from autorobot.ir import Design
from autorobot.sdk import IRError, ToolContext, ToolError, tool
from autorobot.sim.plan import solve
from autorobot.sim import simulate
from autorobot.sim.run import summarize


@tool("plan_motion", """Move the origin of an interface along a path in a world plane. Solves the track of every driven joint and writes it to motion.
      Give the path as circle or points, in mm. start gives starting angles for the driven joints and so picks the elbow side.
      Returns the path error; a large error means the path is out of reach.""",
      {"frame": {"type": "string", "description": "'instance.interface'"}, "plane": {"type": "string", "enum": ["xy", "xz", "yz"]},
       "circle": {"type": "object", "properties": {"center": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "r": {"type": "number", "exclusiveMinimum": 0}},
                  "required": ["center", "r"], "additionalProperties": False},
       "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "minItems": 2},
       "duration": {"type": "number", "exclusiveMinimum": 0, "maximum": 60}, "start": {"type": "object", "additionalProperties": {"type": "number"}}},
      ["frame", "plane", "duration"])
def plan_motion(ctx: ToolContext, frame: str, plane: str, duration: float, circle: dict | None = None, points: list | None = None, start: dict | None = None):
    if bool(circle) == bool(points):
        raise ToolError("Give either circle or points")
    asm = draft.assembly(ctx)
    asm.frame(frame)
    request = {k: v for k, v in {"frame": frame, "plane": plane, "circle": circle, "points": points, "start": start}.items() if v}
    r = solve(asm, request, duration)
    new = copy.deepcopy(ctx.draft)
    new["motion"] = {"duration": duration, "tracks": r["tracks"], "plan": request}
    draft.commit(ctx, new)
    ok = r["max_error"] < 0.5
    return {"max_path_error_mm": round(r["max_error"], 3), "worst_point": r["worst_point"],
            "joint_ranges_deg": {j: [round(min(v[1] for v in t), 1), round(max(v[1] for v in t), 1)] for j, t in r["tracks"].items()},
            "note": "Written to motion" if ok else "Written to motion, but some points are out of reach"}


@tool("simulate_draft", """Simulate the motion of the draft. Returns torque, speed and tracking error for every servo and the range covered by the interfaces you list.
      This does not count as a submission.""",
      {"refs": {"type": "array", "items": {"type": "string"}, "description": "interfaces whose range you want to see"}})
def simulate_draft(ctx: ToolContext, refs: list[str] | None = None):
    asm = draft.assembly(ctx)
    try:
        payload = resolve(Design.model_validate(ctx.draft), ctx.task)["payload"]
    except IRError:
        payload = None
    r = simulate(asm, ctx.rules, payload)
    if not r.ok:
        raise ToolError(r.message)
    out = {"servos": {j: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()} for j, m in summarize(asm, r).items()},
           "max_closure_mm": round(float(r.closure_mm.max(initial=0)), 3)}
    for ref in refs or []:
        p = track(asm, r, ref)
        out.setdefault("ranges_mm", {})[ref] = {"min": p.min(0).round(1).tolist(), "max": p.max(0).round(1).tolist()}
    return out
