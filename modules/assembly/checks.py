"""Screw holes line up, loops close, nothing overlaps, and library dimensions have a source."""
import numpy as np

from autorobot.sdk import Context, Report, check
from autorobot.geometry.build import mate_point, measure_bore
from autorobot.geometry.frames import make_frame
from autorobot.library import screw_spec
from autorobot.msg import msg


@check("interface_fit", "assembly", "Mounting holes line up")
def interface_fit(ctx: Context) -> Report:
    """Measure every hole on the geometry of the other part, whatever the design says about it."""
    r, n = Report(), 0
    shrink = float(ctx.rules.get("hole_compensation", 0))
    for j in ctx.asm.joints.values():
        for lib_i, lib_f, lib_side, other_i, other_f in ((j.a, j.fa, j.conn.a, j.b, j.fb), (j.b, j.fb, j.conn.b, j.a, j.fa)):
            if lib_i not in ctx.asm.lib or other_i in ctx.asm.lib:
                continue
            iface = lib_side.split(".")[1]
            pat = ctx.asm.lib[lib_i].interfaces[iface].holes
            if pat is None:
                continue
            s = screw_spec(pat.screw)
            body = ctx.asm.bodies[other_i]
            # the mounting angle turns the pattern; seen from the other part it is +angle for both orders
            for k, (u, v) in enumerate(pat.at):
                x, y = mate_point(u, v)
                a = np.radians(j.angle)
                x, y = x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a)
                d = measure_bore(body.solid, other_f @ make_frame([x, y, 0], [0, 0, 1]), 0.6)
                n += 1
                where = {"connection": j.id, "part": other_i, "hole": k, "at": [round(float(x), 2), round(float(y), 2)]}
                if d is None:
                    r.fail(msg("{0} has no hole where {1}.{2} needs {4} screw no. {3}", other_i, lib_i, iface, k + 1, pat.screw), where=where,
                           suggest=msg("Add a feature with shape=mount, for='{}:{}' on this interface", ctx.asm.lib[lib_i].id, iface))
                elif d - shrink < s["major_d"] + 0.1:
                    r.fail(msg("The clearance hole in {} will print at about {} mm, too small for {}", other_i, f"{d - shrink:.2f}", pat.screw), where=where, measured=d - shrink, limit=s["major_d"] + 0.1, unit="mm")
                elif d > s["head_d"] - 0.6:
                    r.fail(msg("The {1} mm clearance hole in {0} is too large for the {2} screw head to hold", other_i, f"{d:.2f}", pat.screw), where=where, measured=d, limit=s["head_d"] - 0.6, unit="mm")
            if pat.center_relief_d:
                d = measure_bore(body.solid, other_f, 0.6)
                if d is None or d < pat.center_relief_d - 0.3:
                    r.fail(msg("{} leaves no room for the centre screw of the {} horn", other_i, lib_i), where={"connection": j.id, "part": other_i}, measured=d or 0, limit=pat.center_relief_d, unit="mm")
    r.metrics = {"holes": n}
    r.summary = msg("{0} screw {0|hole matches|holes match} in position and diameter", n) if r.status == "pass" else "Some screw holes do not line up"
    return r


@check("provenance", "assembly", "Source of library dimensions")
def provenance(ctx: Context) -> Report:
    r = Report()
    for lid in sorted({p.id for p in ctx.asm.lib.values()}):
        p = next(x for x in ctx.asm.lib.values() if x.id == lid)
        if p.dims_source == "estimate":
            r.warn(msg("The mounting dimensions of {} are estimates. Check them against the official drawing before printing", p.title), where={"lib": lid})
        elif not p.verified:
            r.info(msg("{} has not been verified on a real assembly", p.title), where={"lib": lid})
    r.summary = "Some entries use estimated dimensions" if r.status == "warn" else "All dimensions used have a source"
    return r


@check("closure", "assembly", "Closed loops close")
def closure(ctx: Context) -> Report:
    r = Report()
    if not ctx.asm.closures:
        r.skip = "No closed loops"
        return r
    for j, (mm, deg) in ctx.asm.closure_error(ctx.home_pose).items():
        if mm > 0.05 or deg > 0.5:
            r.fail(msg("The closed loop does not close at {}: position is off by {} mm, axis by {}°", j, f"{mm:.2f}", f"{deg:.2f}"), where={"connection": j}, measured=mm, limit=0.05, unit="mm",
                   suggest="Check the link lengths and axial offsets. For passive joints, guess can set a starting angle")
    r.summary = msg("{0} loop {0|closure|closures}, all within 0.05 mm", len(ctx.asm.closures)) if r.status == "pass" else "A closed loop does not close"
    return r


@check("overlap", "assembly", "No overlap in the start pose")
def overlap(ctx: Context) -> Report:
    r = Report()
    for o in ctx.asm.overlaps(ctx.home_pose):
        r.fail(msg("{} and {} overlap by {} mm³", o['a'], o['b'], f"{o['volume']:.1f}"), where={"instances": [o["a"], o["b"]], "features": o["features"], "center": o["center"], "size": o["size"]},
               measured=o["volume"], limit=0.5, unit="mm³", suggest="Move them apart along the smallest dimension in size, or shrink the features involved")
    if ctx.contract.get("ground"):
        z, who = ctx.asm.min_z(ctx.home_pose)
        if z < -0.1:
            r.fail(msg("{} is {} mm below the mounting plane", who, f"{-z:.1f}"), where={"instances": [who]}, measured=z, limit=0, unit="mm")
    r.summary = "No parts overlap" if r.status == "pass" else "Some parts overlap"
    return r
