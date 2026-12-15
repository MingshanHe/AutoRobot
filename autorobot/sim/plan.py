"""Joint tracks for a tip that follows a path. The request is kept in the design, so the tracks can be solved again when a length changes."""
from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares

from ..geometry.assembly import Assembly

POINTS = 49


def wanted(request: dict, n: int = POINTS) -> tuple[np.ndarray, np.ndarray]:
    """Path points over time, slowing down at both ends. Returns (share of the duration, points)."""
    u = np.linspace(0, 1, n)
    s = u - np.sin(2 * np.pi * u) / (2 * np.pi) * 0.6
    if request.get("circle"):
        c = request["circle"]
        a = 2 * np.pi * s
        return u, np.array(c["center"], float) + c["r"] * np.stack([np.cos(a), np.sin(a)], 1)
    p = np.array(request["points"], float)
    d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    return u, np.stack([np.interp(s * d[-1], d, p[:, k]) for k in range(2)], 1)


def solve(asm: Assembly, request: dict, duration: float, n: int = POINTS) -> dict:
    """request: {frame, plane, circle or points, start}. Returns tracks and the error at the worst point."""
    u, want = wanted(request, n)
    frame, ax, js = request["frame"], ["xyz".index(k) for k in request["plane"]], asm.driven
    lim = [asm.joints[j].limits or (-360, 360) for j in js]
    lo, hi = np.array([b[0] for b in lim], float), np.array([b[1] for b in lim], float)
    x = np.clip(np.array([(request.get("start") or {}).get(j, 0.0) for j in js], float), lo + 1e-3, hi - 1e-3)
    state: dict = {"q": None}
    tracks: dict[str, list] = {j: [] for j in js}
    errs = []
    for k in range(n):
        x0 = x.copy()

        def res(v):
            state["q"] = asm.solve(dict(zip(js, map(float, v))), state["q"])
            e = asm.world_frame(frame, asm.fk(state["q"]))[:3, 3][ax] - want[k]
            return np.r_[e, (v - x0) * 1e-3]
        x = least_squares(res, x, bounds=(lo, hi), x_scale=20.0).x
        errs.append(float(np.linalg.norm(res(x)[:2])))
        for j, v in zip(js, x):
            tracks[j].append([round(float(u[k] * duration), 4), round(float(v), 3)])
    worst = int(np.argmax(errs))
    return {"tracks": tracks, "max_error": max(errs), "worst_point": want[worst].round(1).tolist()}


def refresh(design: dict, asm: Assembly, n: int = POINTS) -> dict | None:
    """Solve the stored request again for changed geometry. Returns the new motion, or None when there is nothing to solve."""
    m = design.get("motion") or {}
    if not m.get("plan"):
        return None
    r = solve(asm, m["plan"], m["duration"], n)
    return {**m, "tracks": r["tracks"]}
