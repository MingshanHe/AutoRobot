"""Tools that edit the draft. Every change is checked at once, so a broken one never gets in."""
from __future__ import annotations

import copy

import numpy as np

from autorobot.core import draft
from autorobot.sdk import ToolContext, ToolError, tool
from autorobot.geometry.assembly import interface_world
from autorobot.ir import Design
from autorobot.msg import msg

VEC = {"type": "array", "items": {"type": ["number", "string"]}, "minItems": 3, "maxItems": 3}
NUM = {"type": ["number", "string"]}

FEATURE = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "op": {"type": "string", "enum": ["add", "cut"], "description": "Default add. hole and mount always cut"},
        "shape": {"type": "string", "enum": ["box", "cylinder", "plate", "bar", "hole", "mount"]},
        "frame": {"type": "string", "description": "Use one of this part's interfaces as the local frame. at, z and x are relative to it"},
        "at": VEC, "z": VEC, "x": VEC,
        "size": {**VEC, "description": "box and plate: local [x, y, z] size, centered in xy, bottom face at `at`, growing along +z"},
        "r": {**NUM, "description": "corner radius of a plate"},
        "d": {**NUM, "description": "diameter of a cylinder or hole"},
        "h": {**NUM, "description": "height of a cylinder, bottom face at `at`, growing along +z"},
        "length": {**NUM, "description": "bar: distance between the two end centers, from `at` along local +x"},
        "width": NUM, "thickness": NUM,
        "depth": {**NUM, "description": "hole and mount: how deep to cut from `at` along -z"},
        "fit": {"type": "string", "enum": ["exact", "slide", "press", "screw_clear", "screw_tap", "insert"],
                "description": "Fit of a hole. Except for exact, the printer rules correct the diameter: give the nominal shaft diameter for slide and press, and screw for screw_* and insert"},
        "screw": {"type": "string", "description": "a screw size from the library, for example M3"},
        "for": {"type": "string", "description": "mount: 'library id:interface'. Cuts clearance holes and the center relief to match that interface"},
    },
    "required": ["id", "shape"], "additionalProperties": False,
}
FRAME = {"type": "object", "properties": {"at": VEC, "z": VEC, "x": VEC}, "required": ["at", "z"], "additionalProperties": False}


@tool("get_design", "Read the complete current draft and the value of every parameter.")
def get_design(ctx: ToolContext):
    d = Design.model_validate(ctx.draft)
    return {"design": ctx.draft, "params_resolved": {k: round(v, 4) for k, v in d.env().items()}}


@tool("set_params", "Set or change parameters. A value is a number or an expression that uses other parameters, for example 'link_len/2 + 3'. Trigonometric functions take degrees.",
      {"params": {"type": "object", "additionalProperties": NUM}}, ["params"])
def set_params(ctx: ToolContext, params: dict):
    new = copy.deepcopy(ctx.draft)
    new.setdefault("params", {}).update(params)
    d = draft.commit(ctx, new)
    return {"params_resolved": {k: round(v, 4) for k, v in d.env().items()}}


@tool("put_part", "Create or fully replace a printed part. Features are applied in order and the first one must be an add. Lengths in mm. An interface frame has its origin on the mating face and z pointing out of the part. Returns the volume, the outer size and every interface.",
      {"id": {"type": "string"},
       "part": {"type": "object", "properties": {
           "title": {"type": "string"}, "features": {"type": "array", "items": FEATURE, "minItems": 1},
           "interfaces": {"type": "object", "additionalProperties": FRAME},
           "print": {"type": "object", "properties": {"up": {"type": "string", "enum": ["auto", "+x", "-x", "+y", "-y", "+z", "-z"]}}, "additionalProperties": False},
       }, "required": ["features"], "additionalProperties": False}}, ["id", "part"])
def put_part(ctx: ToolContext, id: str, part: dict):
    return draft.put_part(ctx, id, part)


@tool("put_instance", "Place a part in the assembly. Give either part, the id of a printed part, or lib, a library id. Copy print templates with library_insert first. Goals refer to interfaces by instance name.",
      {"id": {"type": "string"}, "part": {"type": "string"}, "lib": {"type": "string"}}, ["id"])
def put_instance(ctx: ToolContext, id: str, part: str | None = None, lib: str | None = None):
    new = copy.deepcopy(ctx.draft)
    new.setdefault("instances", {})[id] = {k: v for k, v in (("part", part), ("lib", lib)) if v}
    d = draft.commit(ctx, new)
    if part and part not in d.parts:
        return {"ok": True, "note": msg("Part {} is not defined yet", part)}
    return {"ok": True}


@tool("put_connection", "Connect two interfaces. Origins coincide, z axes oppose, x axes align, then b turns by angle degrees about the z axis of a. fixed means screwed together. revolute means it turns: actuator names the servo or motor instance that drives it, and one side must be that actuator's rotating interface. Without actuator it is a passive hinge. Positive joint angles are counterclockwise about the z axis of a. Connections that form a loop are solved automatically; guess gives a passive joint its starting angle.",
      {"id": {"type": "string"},
       "connection": {"type": "object", "properties": {
           "type": {"type": "string", "enum": ["fixed", "revolute"]}, "a": {"type": "string", "description": "'instance.interface'"}, "b": {"type": "string"},
           "angle": NUM, "gap": NUM, "limits": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 2}, "actuator": {"type": "string"}, "guess": NUM,
       }, "required": ["type", "a", "b"], "additionalProperties": False}}, ["id", "connection"])
def put_connection(ctx: ToolContext, id: str, connection: dict):
    new = copy.deepcopy(ctx.draft)
    new.setdefault("connections", {})[id] = connection
    draft.commit(ctx, new)
    return {"ok": True}


@tool("remove", "Remove parameters, parts, instances or connections.",
      {"kind": {"type": "string", "enum": ["params", "parts", "instances", "connections"]}, "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1}}, ["kind", "ids"])
def remove(ctx: ToolContext, kind: str, ids: list[str]):
    new = copy.deepcopy(ctx.draft)
    missing = [i for i in ids if i not in new.get(kind, {})]
    if missing:
        raise ToolError(msg("{} has no {}", kind, ', '.join(missing)))
    for i in ids:
        del new[kind][i]
    draft.commit(ctx, new)
    return {"ok": True}


@tool("set_motion", "Give every driven joint a track [[time s, angle deg], ...]. It is interpolated smoothly and starts and ends at rest. Use plan_motion when the tip has to follow a path.",
      {"duration": {"type": "number", "exclusiveMinimum": 0, "maximum": 60},
       "tracks": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "minItems": 1}}},
      ["duration", "tracks"])
def set_motion(ctx: ToolContext, duration: float, tracks: dict):
    new = copy.deepcopy(ctx.draft)
    new["motion"] = {"duration": duration, "tracks": tracks}
    draft.commit(ctx, new)
    return {"ok": True}


@tool("measure", "Measure the draft: world position of every interface, loop closure error and overlaps. Optionally set driven joint angles in degrees; the default is the start of the motion. refs returns only the listed interfaces. between gives the distance between two interface origins.",
      {"joints": {"type": "object", "additionalProperties": {"type": "number"}}, "refs": {"type": "array", "items": {"type": "string"}},
       "between": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2}})
def measure(ctx: ToolContext, joints: dict | None = None, refs: list[str] | None = None, between: list[str] | None = None):
    asm = draft.assembly(ctx)
    unknown = [j for j in joints or {} if j not in asm.driven]
    if unknown:
        raise ToolError(msg("{} is not a driven joint. Driven joints: {}", ', '.join(unknown), ', '.join(asm.driven)))
    q = asm.solve({**{j: asm.home()[j] for j in asm.driven}, **joints}) if joints else asm.home()
    pose = asm.fk(q)
    w = interface_world(asm, pose)
    out = {"joints_deg": {k: round(v, 3) for k, v in q.items()},
           "interfaces": {k: v for k, v in w.items() if not refs or k in refs},
           "closure": {k: {"mm": round(a, 3), "deg": round(b, 3)} for k, (a, b) in asm.closure_error(pose).items()},
           "overlaps": [{"a": o["a"], "b": o["b"], "volume_mm3": round(o["volume"], 1), "size": o["size"], "features": o["features"]} for o in asm.overlaps(pose)][:8]}
    if between:
        (_, _), pts = between, [asm.world_frame(r, pose)[:3, 3] for r in between]
        out["distance_mm"] = round(float(np.linalg.norm(pts[0] - pts[1])), 3)
    return out
