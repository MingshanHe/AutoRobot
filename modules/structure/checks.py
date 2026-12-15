"""Names, references and motion are valid, and every part is one solid."""
import numpy as np
from pydantic import ValidationError

from autorobot.sdk import Context, Report, check
from autorobot.geometry.build import has_mating_face
from autorobot.goals import condition
from autorobot.ir import split_ref
from autorobot.sim.run import reference
from autorobot.msg import msg


@check("references", "structure", "Names and references")
def references(ctx: Context) -> Report:
    r = Report()
    try:
        d = ctx.design
    except ValidationError as e:
        for err in e.errors()[:12]:
            r.fail(err["msg"].removeprefix("Value error, "), where={"path": "/".join(map(str, err["loc"]))})
        return r
    asm = ctx.asm                                   # broken references and loose parts raise IRError
    for role, ref in ctx.contract.items():
        iid, iface = split_ref(ref)
        if iid not in asm.bodies or iface not in asm.bodies[iid].frames:
            r.fail(msg("The goals need the interface {} ({}), but the design does not have it", ref, role), where={"ref": ref}, suggest=msg("Add an instance {} and define interface {} on its part", iid, iface))
    if not asm.driven:
        r.fail("There are no driven joints", suggest="At least one revolute connection needs an actuator")
    want = condition(ctx.task, "servos")
    act = {i: p for i, p in asm.lib.items() if p.is_actuator}
    n = len(act)
    if want and not want["min"] <= n <= want["max"]:
        r.fail("The number of servos does not match the goals", measured=n, limit=want["max"], unit="servos")
    use = ctx.task.get("use")                       # models that the user asked for
    for i, p in act.items():
        if use and p.id not in use:
            r.fail(msg("{} uses {}, but this run requires {}", i, p.id, ", ".join(use)), where={"instance": i}, suggest="Switch to the required model")
    unused = set(d.parts) - {i.part for i in d.instances.values()}
    if unused:
        r.warn(msg("Unused parts: {}", ', '.join(sorted(unused))))
    r.metrics = {"parts": len(d.parts), "instances": len(asm.bodies), "joints": len(asm.joints), "closures": len(asm.closures), "servos": n}
    r.summary = msg("{0} custom {0|part|parts}, {1} {1|instance|instances}, {2} driven {2|joint|joints}", len(d.parts), len(asm.bodies), len(asm.driven))
    return r


@check("motion", "structure", "Motion is usable")
def motion(ctx: Context) -> Report:
    r = Report()
    if ctx.design.motion is None:
        r.fail("The design has no motion, so it cannot be simulated", suggest="Give every driven joint a track with plan_motion or set_motion")
        return r
    reference(ctx.asm, np.linspace(0, ctx.design.motion.duration, 5))      # missing joints and times that do not increase raise IRError
    for j in ctx.asm.driven:
        lim, tr = ctx.asm.joints[j].limits, ctx.design.motion.tracks[j]
        if lim and any(not lim[0] - 1e-6 <= q <= lim[1] + 1e-6 for _, q in tr):
            r.fail(msg("The track for joint {} goes beyond the limits {}", j, list(lim)), where={"connection": j}, suggest="Change limits or the track")
    r.summary = msg("{0} joint {0|track|tracks}, {1} s", len(ctx.asm.driven), f"{ctx.design.motion.duration:.1f}") if r.status == "pass" else "The track conflicts with the limits"
    return r


@check("solids", "geometry", "Valid solids")
def solids(ctx: Context) -> Report:
    r = Report()
    for pid, b in ctx.asm.parts.items():
        v = b.solid.volume()
        if b.solid.is_empty() or v < 1:
            r.fail(msg("Part {} has been cut away completely", pid), where={"part": pid}, measured=v, limit=1, unit="mm³")
            continue
        pieces = b.solid.decompose()
        if len(pieces) > 1:
            small = sorted(p.volume() for p in pieces)[:-1]
            r.fail(msg("Part {} is in {} separate pieces", pid, len(pieces)), where={"part": pid, "pieces_mm3": [round(s, 1) for s in small]},
                   measured=len(pieces), limit=1, unit="pieces", suggest="Make neighbouring features overlap by at least 0.2 mm, or check whether a hole cuts the part in two")
        for name, f in b.frames.items():
            if not has_mating_face(b, f, name=name):
                r.fail(msg("Interface {}.{} is not on any face of the part", pid, name), where={"part": pid, "interface": name, "at": f[:3, 3].round(2).tolist(), "z": f[:3, 2].round(3).tolist()},
                       suggest="The interface origin must lie on a real mating face, with its z axis pointing straight out of that face")
    r.metrics = {pid: {"volume_mm3": round(b.solid.volume(), 1), "bbox_mm": (b.bbox[1] - b.bbox[0]).round(2).tolist()} for pid, b in ctx.asm.parts.items()}
    r.summary = msg("{0} {0|part, a closed solid|parts, all closed solids}", len(ctx.asm.parts)) if r.status == "pass" else "Some parts are not a single closed solid"
    return r
