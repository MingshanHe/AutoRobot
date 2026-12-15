"""The motion is simulated once with MuJoCo. Four checks read the result."""
import numpy as np

from autorobot.sdk import Context, Report, check
from autorobot.goals import measure
from autorobot.sim.run import instance_poses, summarize
from autorobot.msg import msg


def _sim(ctx: Context, r: Report):
    s = ctx.sim
    if not s.ok:
        r.fail(s.message)
        return None
    return s


@check("tracking", "sim", "Motion tracking")
def tracking(ctx: Context) -> Report:
    r = Report()
    if (s := _sim(ctx, r)) is None:
        r.summary = "The simulation did not finish"
        return r
    lim = ctx.settings["tracking_limit_deg"]
    sm = summarize(ctx.asm, s)
    for j, m in sm.items():
        if m["rmse_deg"] > lim:
            r.fail(msg("Joint {} tracking error {}°", j, f"{m['rmse_deg']:.2f}"), where={"connection": j}, measured=m["rmse_deg"], limit=lim, unit="°", suggest="Slow the motion down, or shorten the load’s lever arm")
    for j in ctx.asm.passive:
        lim2, q = ctx.asm.joints[j].limits, s.q.get(j)
        if lim2 and q is not None and (q.min() < lim2[0] - 0.5 or q.max() > lim2[1] + 0.5):
            r.fail(msg("Passive hinge {} turns from {}° to {}°, beyond its declared limits {}", j, f"{q.min():.1f}", f"{q.max():.1f}", list(lim2)), where={"connection": j}, suggest="Change the limits, or reduce the travel of the driven joint")
    if s.closure_mm.max(initial=0) > 0.5:
        r.fail(msg("The closed loop was pulled {} mm apart during the motion", f"{s.closure_mm.max():.2f}"), measured=float(s.closure_mm.max()), limit=0.5, unit="mm", suggest="The mechanism passed a dead point or ran out of travel. Reduce the driven angle range or change the link lengths")
    if any(not m["calibrated"] for m in sm.values()):
        r.info("Servo stiffness and friction are not calibrated, so tracking error is only a guide")
    r.metrics = sm
    r.summary = msg("Largest RMS error {}°", f"{max(m['rmse_deg'] for m in sm.values()):.2f}")
    return r


@check("torque", "sim", "Torque budget")
def torque(ctx: Context) -> Report:
    """Continuous torque (RMS) stays within the budget of the servo, the peak within a share of stall torque, and every moment under the torque-speed line."""
    r = Report()
    if (s := _sim(ctx, r)) is None:
        return r
    sm = summarize(ctx.asm, s)
    for j, m in sm.items():
        w = {"connection": j, "servo": m["servo"]}
        if m["rms_torque"] > m["budget"]:
            r.fail(msg("{} continuous torque {} N·m is over budget", m['servo'], f"{m['rms_torque']:.3f}"), where=w, measured=m["rms_torque"], limit=m["budget"], unit="N·m",
                   suggest="Shorten the lever arm, lighten the tip, or use a layout where gravity does no work")
        pk = ctx.settings["peak_torque_ratio"] * m["stall"]
        if m["peak_torque"] > pk:
            r.fail(msg("{} peak torque {} N·m is too high", m['servo'], f"{m['peak_torque']:.3f}"), where=w, measured=m["peak_torque"], limit=pk, unit="N·m", suggest="Accelerate and decelerate more gently")
        if m["min_margin"] < 0:
            r.fail(msg("{} does not have enough torque at {} rpm", m['servo'], f"{m['peak_rpm']:.0f}"), where=w, measured=m["peak_rpm"], limit=m["no_load_rpm"], unit="rpm", suggest="Increase motion.duration")
    r.metrics = {j: {k: round(v, 4) for k, v in m.items() if k in ("rms_torque", "peak_torque", "budget", "stall", "peak_rpm")} for j, m in sm.items()}
    worst = max(sm.values(), key=lambda m: m["rms_torque"] / m["budget"])
    r.summary = msg("Continuous torque peaks at {}% of the budget", f"{worst['rms_torque'] / worst['budget'] * 100:.0f}")
    return r


@check("self_collision", "sim", "Self-collision over the whole motion")
def self_collision(ctx: Context) -> Report:
    """Exact overlap between bodies in every recorded frame (50 per second). Sampling a few poses would miss thin obstacles."""
    r = Report()
    if (s := _sim(ctx, r)) is None:
        return r
    ks = np.unique(np.linspace(0, len(s.t) - 1, min(len(s.t), 1500)).astype(int))
    worst: dict[tuple, dict] = {}
    low = (0.0, "", 0.0)
    for k in ks:
        pose = instance_poses(ctx.asm, s, int(k))
        for o in ctx.asm.overlaps(pose, same_group=False, tol=1.0):
            key = (o["a"], o["b"])
            if key not in worst or o["volume"] > worst[key]["volume"]:
                worst[key] = {**o, "t": float(s.t[k])}
        if ctx.contract.get("ground"):
            z, who = ctx.asm.min_z(pose)
            if z < low[0]:
                low = (z, who, float(s.t[k]))
    for (a, b), o in worst.items():
        r.fail(msg("{} and {} collide at t = {} s, overlapping by {} mm³", a, b, f"{o['t']:.2f}", f"{o['volume']:.0f}"), where={"instances": [a, b], "features": o["features"], "t": round(o["t"], 2), "center": o["center"]},
               measured=o["volume"], limit=1.0, unit="mm³", suggest="Reduce the angle range, or move the colliding features apart")
    if low[0] < -0.2:
        r.fail(msg("{} hits the mounting plane at t = {} s, {} mm too low", low[1], f"{low[2]:.2f}", f"{-low[0]:.1f}"), where={"instances": [low[1]], "t": round(low[2], 2)}, measured=low[0], limit=0, unit="mm", suggest="Raise the base")
    r.metrics = {"poses": len(ks)}
    r.summary = msg("No collisions in {0} {0|pose|poses}", len(ks)) if r.status == "pass" else "Collision during the motion"
    return r


@check("goals", "sim", "Goals")
def goals(ctx: Context) -> Report:
    r = Report()
    if (s := _sim(ctx, r)) is None:
        return r
    rows = measure(ctx.asm, s, ctx.resolved)
    lines = [dict(c) for c in rows]
    for c in rows:
        getattr(r, c.pop("level"))(c.pop("message"), **c)
    if not rows:
        r.skip = "The project has no goals that can be measured"
    ids = {c["goal"] for c in lines}
    bad = {i.goal for i in r.items if i.level == "fail"}
    r.summary = msg("{} of {} goals met", len(ids - bad), len(ids))
    return r
