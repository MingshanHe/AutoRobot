"""Goals: what a design must do, as numbers that can be checked.

A goal is a dict with a `kind` and its values. FORMS describes every kind for the interface and for the model that drafts goals.
`servos` and `payload` are conditions: they are used by other checks and have no result line of their own.

Interfaces are named by role: `tip`, `jaw`, `ground`. The contract maps a role to `instance.interface`. `*.tip` means the only instance
that has an interface called tip, so a project does not have to say how the model names its parts.
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np

from .geometry.assembly import Assembly
from .geometry.frames import apply, inv
from .geometry.mass import printed_mass
from .ir import Design, IRError, evaluate
from .library import load_library
from .msg import msg
from .sim.run import SimResult

F = lambda id, title, unit="", type="number", default=None, **kw: {"id": id, "title": title, "unit": unit, "type": type, "default": default, **kw}  # noqa: E731
FORMS: dict[str, dict] = {
    "path": {"title": "Follow a path", "fields": [
        F("frame", "Interface", type="role", default="tip"), F("plane", "Plane", type="choice", default="xz", options=["xz", "xy", "yz"]),
        F("path.shape", "Shape", type="choice", default="circle", options=["circle", "points"]),
        F("path.center", "Center", "mm", "pair", [90, 110], when=["path.shape", "circle"]), F("path.r", "Radius", "mm", default=25, when=["path.shape", "circle"]),
        F("path.points", "Points", "mm", "points", [[60, 100], [120, 100]], when=["path.shape", "points"]), F("tol", "Largest deviation", "mm", default=2)]},
    "gap": {"title": "Open and close", "fields": [
        F("closed_mm", "Closed to at most", "mm", default=10), F("open_mm", "Opens to at least", "mm", default=45),
        F("object_mm", "Object size", "mm", default=30), F("force_n", "Grip force from, to", "N", "pair", [2, 12])]},
    "radius": {"title": "Distance from the axis", "fields": [F("frame", "Interface", type="role", default="tip"), F("mm", "Distance", "mm", default=120), F("tol", "Tolerance", "mm", default=0.5)]},
    "joint_range": {"title": "Angle of travel", "fields": [F("min_deg", "At least", "°", default=120)]},
    "reach": {"title": "Reach", "fields": [F("frame", "Interface", type="role", default="tip"), F("min_mm", "At least", "mm", default=150)]},
    "foot_path": {"title": "Walking step", "fields": [F("frame", "Interface", type="role", default="tip"), F("stride_mm", "Stride", "mm", default=40), F("lift_mm", "Foot lift", "mm", default=12),
                                                      F("flat_mm", "Height change on the ground", "mm", default=3)]},
    "payload": {"title": "Carry a load", "fields": [F("frame", "Interface", type="role", default="tip"), F("mass_g", "Load", "g", default=100)]},
    "duration": {"title": "Time for one motion", "fields": [F("max_s", "At most", "s", default=6)]},
    "size": {"title": "Outer size", "fields": [F("max_mm", "At most (x, y, z)", "mm", "triple", [200, 200, 200])]},
    "mass": {"title": "Total weight", "fields": [F("max_g", "At most", "g", default=300)]},
    "servos": {"title": "Number of servos", "fields": [F("min", "At least", "", default=1), F("max", "At most", "", default=2)]},
    "axis_horizontal": {"title": "Horizontal axis", "fields": [F("tol_deg", "Tolerance", "°", default=2)]},
    "formula": {"title": "Your own formula", "fields": [F("label", "Name", type="text", default="My goal"), F("expr", "Formula", type="text", default="tip_x_max - tip_x_min"),
                                                         F("op", "Compare", type="choice", default=">=", options=["<=", ">="]), F("value", "Value", default=60), F("unit", "Unit", type="text", default="mm")]},
}
CONDITIONS = ("servos", "payload")
Out = list[dict]        # {level, message, measured, limit, unit, where, suggest}
KINDS: dict[str, Callable] = {}


def kind(name: str):
    def deco(fn):
        KINDS[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------- reading goals
def peek(g: dict, path: str) -> Any:
    x: Any = g
    for k in path.split("."):
        x = x.get(k) if isinstance(x, dict) else None
    return x


def validate(goals: list[dict]) -> list[dict]:
    """Check every value and return clean copies. Raises ValueError with a sentence for the user."""
    out = []
    for g in goals:
        form = FORMS.get(g.get("kind"))
        if form is None:
            raise ValueError(msg("There is no goal of the kind {}", repr(g.get("kind"))))
        c: dict[str, Any] = {"kind": g["kind"]}
        for f in form["fields"]:
            if "when" in f and peek(c, f["when"][0]) != f["when"][1]:
                continue
            v = peek(g, f["id"])
            v = f["default"] if v is None else v
            try:
                v = _clean(f, v)
            except (TypeError, ValueError) as e:
                raise ValueError(msg("{}: “{}” needs {}", form["title"], f["title"], {"number": "a number", "pair": "two numbers", "triple": "three numbers", "points": "two or more points"}.get(f["type"], "a value"))) from e
            *up, last = f["id"].split(".")
            x = c
            for k in up:
                x = x.setdefault(k, {})
            x[last] = v
        if c["kind"] == "formula":
            try:
                evaluate(c["expr"], _Any())
            except IRError as e:
                raise ValueError(e.message) from e
        if c["kind"] == "servos" and c["min"] > c["max"]:
            c["min"], c["max"] = c["max"], c["min"]
        out.append(c)
    return out


class _Any(dict):
    def __contains__(self, k) -> bool:
        return True

    def __getitem__(self, k) -> float:
        return 1.2345


def _clean(f: dict, v: Any) -> Any:
    t = f["type"]
    if t == "number":
        x = float(v)
        if not np.isfinite(x):
            raise ValueError
        return int(x) if x == int(x) else x
    if t in ("pair", "triple"):
        xs = [_clean({"type": "number"}, k) for k in v]
        if len(xs) != {"pair": 2, "triple": 3}[t]:
            raise ValueError
        return xs
    if t == "points":
        ps = [_clean({"type": "pair"}, p) for p in v]
        if len(ps) < 2:
            raise ValueError
        return ps
    if t == "choice" and v not in f["options"]:
        raise ValueError
    return str(v).strip()


def describe(g: dict) -> str:
    """One sentence for people and for the model."""
    k, n = g["kind"], lambda x: f"{x:g}"
    if k == "path" and g["path"]["shape"] == "circle":
        c = g["path"]["center"]
        return msg("{} follows a circle in the {} plane, {} mm across, center ({}, {}), at most {} mm off", _cap(g["frame"]), g["plane"], n(2 * g["path"]["r"]), n(c[0]), n(c[1]), n(g["tol"]))
    if k == "path":
        return msg("{} follows {} points in the {} plane, at most {} mm off", _cap(g["frame"]), len(g["path"]["points"]), g["plane"], n(g["tol"]))
    if k == "gap":
        return msg("Closes to {} mm or less, opens to {} mm or more, and holds a {} mm object with {} to {} N", n(g["closed_mm"]), n(g["open_mm"]), n(g["object_mm"]), n(g["force_n"][0]), n(g["force_n"][1]))
    if k == "radius":
        return msg("{} is {} mm from the driven axis, within {} mm", _cap(g["frame"]), n(g["mm"]), n(g["tol"]))
    if k == "joint_range":
        return msg("Travels at least {}°", n(g["min_deg"]))
    if k == "reach":
        return msg("{} reaches at least {} mm from the base", _cap(g["frame"]), n(g["min_mm"]))
    if k == "foot_path":
        return msg("Steps at least {} mm long and {} mm high, flat within {} mm on the ground", n(g["stride_mm"]), n(g["lift_mm"]), n(g["flat_mm"]))
    if k == "payload":
        return msg("Carries {} g at {}", n(g["mass_g"]), g["frame"])
    if k == "duration":
        return msg("One motion takes at most {} s", n(g["max_s"]))
    if k == "size":
        return msg("Fits in {} × {} × {} mm in the start pose", *map(n, g["max_mm"]))
    if k == "mass":
        return msg("Weighs at most {} g", n(g["max_g"]))
    if k == "servos":
        return msg("Uses {0} {0|servo|servos}", n(g["min"])) if g["min"] == g["max"] else msg("Uses {} to {} servos", n(g["min"]), n(g["max"]))
    if k == "axis_horizontal":
        return msg("The first driven axis is horizontal, within {}°", n(g["tol_deg"]))
    return msg("{}: {} {} {} {}", g["label"], g["expr"], {"<=": "≤", ">=": "≥"}[g["op"]], n(g["value"]), g["unit"])


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def condition(task: dict, kind: str) -> dict | None:
    return next((g for g in task.get("goals") or [] if g["kind"] == kind), None)


def roles(task: dict) -> dict[str, str]:
    """role -> instance.interface or *.interface. Every role that a goal names exists."""
    out = {"ground": "*.ground", **(task.get("contract") or {})}
    for g in task.get("goals") or []:
        if g.get("frame"):
            out.setdefault(g["frame"], f"*.{g['frame']}" if "." not in g["frame"] else g["frame"])
        if g["kind"] == "gap":
            out.setdefault("tip", "*.tip")
            out.setdefault("jaw", "*.jaw")
    return out


def resolve(design: Design, task: dict) -> dict:
    """The task with real instance names in `contract` and `payload`, for one design."""
    lib, names = load_library(), {}
    for role, ref in roles(task).items():
        inst, iface = ref.split(".", 1)
        if inst != "*":
            names[role] = ref
            continue
        have = [i for i, x in design.instances.items() if iface in (design.parts[x.part].interfaces if x.part in design.parts else lib[x.lib].interfaces if x.lib in lib else {})]
        if len(have) != 1:
            raise IRError(msg("No instance has an interface called {}. The goals need exactly one", iface) if not have else
                          msg("{} instances have an interface called {}: {}. The goals need exactly one", len(have), iface, ", ".join(have)), {"ref": ref, "role": role})
        names[role] = f"{have[0]}.{iface}"
    p = condition(task, "payload")
    return {**task, "contract": names, "payload": {"frame": names.get(p["frame"], p["frame"]), "mass_g": p["mass_g"]} if p else None}


# ---------------------------------------------------------------- measuring
def track(asm: Assembly, res: SimResult, ref: str) -> np.ndarray:
    """World position of an interface over time, (n, 3), mm."""
    iid, f = asm.frame(ref)
    p0 = asm.fk({})
    rel = inv(p0[asm.group[iid]]) @ p0[iid] @ f
    return np.array([apply(m @ rel, [0, 0, 0]) for m in res.pose[asm.group[iid]]])


def _row(ok: bool, message: str, measured: float, limit: float, unit: str, **kw) -> dict:
    return {"level": "info" if ok else "fail", "message": message, "measured": round(float(measured), 3), "limit": limit, "unit": unit, **kw}


@kind("joint_range")
def joint_range(asm, res, c, at) -> Out:
    spans = {j: float(np.ptp(res.q[j])) for j in asm.driven}
    j = max(spans, key=spans.get)
    return [_row(spans[j] >= c["min_deg"] - 0.5, msg("Joint {} actually travelled {}°", j, f"{spans[j]:.1f}"), spans[j], c["min_deg"], "°", where={"connection": j},
                 suggest="Widen the angle range in motion. If it is already wide enough, check for torque saturation")]


@kind("radius")
def radius(asm, res, c, at) -> Out:
    j = asm.joints[asm.driven[0]]
    p0 = asm.fk({})
    p = apply(inv(p0[j.a] @ j.fa), asm.world_frame(at[c["frame"]], p0)[:3, 3])
    r = float(np.hypot(p[0], p[1]))
    return [_row(abs(r - c["mm"]) <= c["tol"], msg("{} is {} mm from the axis, required {} ± {}", at[c["frame"]], f"{r:.2f}", c["mm"], c["tol"]), abs(r - c["mm"]), c["tol"], "mm", where={"ref": at[c["frame"]]})]


@kind("axis_horizontal")
def axis_horizontal(asm, res, c, at) -> Out:
    j = asm.joints[asm.driven[0]]
    z = (asm.fk({})[j.a] @ j.fa)[:3, 2]
    a = float(np.degrees(np.arcsin(np.clip(abs(z[2]), 0, 1))))
    return [_row(a <= c["tol_deg"], msg("The driven axis is {}° from horizontal", f"{a:.1f}"), a, c["tol_deg"], "°", where={"connection": j.id})]


def path_points(c: dict, n: int = 180) -> np.ndarray:
    """The wanted path, in the two coordinates of its plane."""
    p = c["path"]
    if p["shape"] == "circle":
        a = np.linspace(0, 2 * np.pi, n)
        return np.stack([p["center"][0] + p["r"] * np.cos(a), p["center"][1] + p["r"] * np.sin(a)], 1)
    pts = np.array(p["points"], float)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    u = np.linspace(0, s[-1], n)
    return np.stack([np.interp(u, s, pts[:, k]) for k in range(2)], 1)


@kind("path")
def path(asm, res, c, at) -> Out:
    """Largest distance in both directions: the tip may neither stray from the path nor leave out a piece of it."""
    axes = ["xyz".index(k) for k in c["plane"]]
    got = track(asm, res, at[c["frame"]])[:, axes]
    d = np.linalg.norm(got[:, None] - path_points(c)[None], axis=2)
    dev, miss = float(d.min(1).max()), float(d.min(0).max())
    w = {"ref": at[c["frame"]], "t": round(float(res.t[int(d.min(1).argmax())]), 2)}
    return [_row(dev <= c["tol"], msg("The tip strays from the path by up to {} mm", f"{dev:.2f}"), dev, c["tol"], "mm", where=w, suggest="Solve the joint motion again with plan_motion. If the deviation comes from tracking error, slow down"),
            _row(miss <= c["tol"], msg("The furthest missed point on the path is {} mm away", f"{miss:.2f}"), miss, c["tol"], "mm", where={"ref": at[c["frame"]]}, suggest="Check that the workspace is large enough and the motion covers the full circle")]


@kind("gap")
def gap(asm, res, c, at) -> Out:
    """Opening between two fingertips, and the grip force on an object of the given size at continuous torque (virtual work)."""
    from .sim.mjcf import servo_params
    a, b = track(asm, res, at["tip"]), track(asm, res, at["jaw"])
    g = np.linalg.norm(a - b, axis=1)
    w = {"ref": f"{at['tip']} / {at['jaw']}"}
    out = [_row(g.min() <= c["closed_mm"], msg("Smallest opening {} mm", f"{g.min():.1f}"), g.min(), c["closed_mm"], "mm", where=w),
           _row(g.max() >= c["open_mm"], msg("Largest opening {} mm", f"{g.max():.1f}"), g.max(), c["open_mm"], "mm", where=w)]
    if not g.min() <= c["object_mm"] <= g.max():
        out.append(_row(False, msg("The opening range of {} to {} mm does not cover a {} mm object, so the grip force cannot be worked out", f"{g.min():.1f}", f"{g.max():.1f}", c["object_mm"]), g.min(), c["object_mm"], "mm", where=w))
        return out
    j = asm.driven[0]
    q = np.radians(res.q[j])
    o = np.argsort(q)
    qs, gs = q[o], g[o]
    keep = np.r_[True, np.diff(qs) > 1e-4]
    qs, gs = qs[keep], gs[keep]
    k = int(np.argmin(np.abs(gs - c["object_mm"])))
    lo, hi = max(0, k - 4), min(len(qs) - 1, k + 4)
    slope = abs((gs[hi] - gs[lo]) / max(1e-9, qs[hi] - qs[lo])) * 1e-3           # m / rad
    f = servo_params(asm, asm.joints[j].conn.actuator)["budget"] / max(slope, 1e-6)
    lo_f, hi_f = c["force_n"]
    out.append(_row(f >= lo_f, msg("Continuous grip force is about {1} N on a {0} mm object", c["object_mm"], f"{f:.1f}"), f, lo_f, "N", where={"connection": j},
                    suggest="Reduce the transmission ratio dx/dθ: shorten the driving crank or the fingertip lever arm"))
    if f > hi_f:
        out.append({"level": "warn", "message": "The grip force may crush the object. Limit the current when running", "measured": round(f, 2), "limit": hi_f, "unit": "N", "where": {"connection": j}})
    return out


@kind("foot_path")
def foot_path(asm, res, c, at) -> Out:
    p = track(asm, res, at[c["frame"]])
    stride, lift = float(np.ptp(p[:, 0])), float(np.ptp(p[:, 2]))
    low = p[:, 2] < p[:, 2].min() + c["flat_mm"]
    flat = float(np.ptp(p[low, 0])) if low.any() else 0.0
    w = {"ref": at[c["frame"]]}
    return [_row(stride >= c["stride_mm"], msg("Stride {} mm", f"{stride:.1f}"), stride, c["stride_mm"], "mm", where=w),
            _row(lift >= c["lift_mm"], msg("Foot lift {} mm", f"{lift:.1f}"), lift, c["lift_mm"], "mm", where=w),
            _row(flat >= 0.5 * stride, msg("Ground contact is {} mm long", f"{flat:.1f}"), flat, round(0.5 * stride, 1), "mm", where=w, suggest="Ground contact must cover more than half the stride")]


@kind("reach")
def reach(asm, res, c, at) -> Out:
    p = track(asm, res, at[c["frame"]])
    r = float(np.linalg.norm(p, axis=1).max())
    return [_row(r >= c["min_mm"], msg("{} reaches {} mm from the base", at[c["frame"]], f"{r:.1f}"), r, c["min_mm"], "mm", where={"ref": at[c["frame"]]}, suggest="Lengthen the links, or move the base interface closer")]


@kind("duration")
def duration(asm, res, c, at) -> Out:
    s = asm.design.motion.duration
    return [_row(s <= c["max_s"] + 1e-9, msg("The motion takes {} s", f"{s:.1f}"), s, c["max_s"], "s", where={"motion": True}, suggest="Shorten motion.duration. Check the torque again afterwards")]


def outer_size(asm: Assembly) -> np.ndarray:
    pose = asm.fk(asm.home())
    pts = [apply(pose[i], np.array(np.meshgrid(*np.stack(b.bbox, 1))).reshape(3, -1).T) for i, b in asm.bodies.items()]
    p = np.concatenate(pts)
    return p.max(0) - p.min(0)


@kind("size")
def size(asm, res, c, at) -> Out:
    s = outer_size(asm)
    k = int(np.argmax(s - np.array(c["max_mm"], float)))
    return [_row(bool(np.all(s <= np.array(c["max_mm"], float) + 1e-6)), msg("The robot measures {} × {} × {} mm in the start pose", *(f"{x:.0f}" for x in s)), float(s[k]), c["max_mm"][k], "mm")]


@kind("mass")
def mass(asm, res, c, at) -> Out:
    m = sum(printed_mass(b, asm.rules)["mass_g"] for b in asm.bodies.values())
    return [_row(m <= c["max_g"], msg("The robot weighs {} g", f"{m:.0f}"), m, c["max_g"], "g", suggest="Shorten or thin the heaviest part, or choose a lighter servo")]


def formula_names(asm: Assembly, res: SimResult, at: dict[str, str]) -> dict[str, float]:
    """Everything a formula may use: positions of every role, joint travel and torque, size, mass and time."""
    from .sim.run import summarize
    out: dict[str, float] = {"duration_s": float(asm.design.motion.duration), "mass_g": float(sum(printed_mass(b, asm.rules)["mass_g"] for b in asm.bodies.values()))}
    out |= {f"size_{a}": float(v) for a, v in zip("xyz", outer_size(asm))}
    for role, ref in at.items():
        p = track(asm, res, ref)
        for k, a in enumerate("xyz"):
            out |= {f"{role}_{a}_min": float(p[:, k].min()), f"{role}_{a}_max": float(p[:, k].max())}
    for j, s in summarize(asm, res).items():
        out |= {f"{j}_range_deg": s["range_deg"][1] - s["range_deg"][0], f"{j}_torque_nm": s["rms_torque"], f"{j}_peak_nm": s["peak_torque"]}
    return {**asm.env, **out}


@kind("formula")
def formula(asm, res, c, at) -> Out:
    v = evaluate(c["expr"], formula_names(asm, res, at))
    ok = v <= c["value"] + 1e-9 if c["op"] == "<=" else v >= c["value"] - 1e-9
    return [_row(ok, msg("{}: {} {}", c["label"], f"{v:.3g}", c["unit"]), v, c["value"], c["unit"])]


def measure(asm: Assembly, res: SimResult, task: dict) -> Out:
    """One or more result lines per goal. `task` must have been resolved for this design."""
    out: Out = []
    for n, g in enumerate(task.get("goals") or []):
        if g["kind"] in CONDITIONS:
            continue
        if g["kind"] not in KINDS:
            raise ValueError(msg("There is no goal of the kind {}", repr(g["kind"])))
        out += [{**r, "goal": n} for r in KINDS[g["kind"]](asm, res, g, task["contract"])]
    return out
