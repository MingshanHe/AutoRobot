"""IR -> Fusion script.

Each feature becomes one sketch plus one extrude (join or cut), named after the feature id in the IR, so they match one to one in Fusion's timeline.
Dimensions are already evaluated and hole diameters already compensated for the printer, so numbers are written in: parameter relations stay in the IR; to change a parameter, change it in the app and land it again,
so Fusion is never half-edited with other places not following.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from autorobot.geometry.assembly import Assembly
from autorobot.geometry.build import Body, feature_frame, hole_diameter, mate_point
from autorobot.geometry.frames import make_frame
from autorobot.ir import Feature, evaluate
from autorobot.library import load_library, screw_spec

OVER = 0.02         # same as the reference geometry: cut a bit past the face


def _steps(f: Feature, t: np.ndarray, env: dict, rules: dict) -> list[dict]:
    """One feature -> several extrusions. outline is a closed contour in the local plane: c circle, l line, a three-point arc."""
    g = lambda v: evaluate(v, env)  # noqa: E731

    def step(outlines, depth, cut, at_z=0.0):
        base = t @ make_frame([0, 0, at_z], [0, 0, 1])
        return {"id": f.id, "frame": np.round(base[:3, :], 9).tolist(), "outlines": outlines, "depth": depth, "cut": cut}
    cut = f.op == "cut"
    if f.shape in ("box", "plate"):
        sx, sy, sz = (g(c) for c in f.size)
        r = 0.0 if f.shape == "box" else min(g(f.r) if f.r is not None else 2.0, sx / 2 - 1e-3, sy / 2 - 1e-3)
        return [step([_round_rect(sx, sy, r if r > 0.05 else 0.0)], sz, cut)]
    if f.shape == "cylinder":
        return [step([[["c", 0, 0, g(f.d) / 2]]], g(f.h), cut)]
    if f.shape == "bar":
        ln, r = g(f.length), g(f.width) / 2
        o = [["l", 0, -r, ln, -r], ["a", ln, -r, ln + r, 0, ln, r], ["l", ln, r, 0, r], ["a", 0, r, -r, 0, 0, -r]]
        return [step([o], g(f.thickness), cut)]
    depth = g(f.depth)
    if f.shape == "hole":
        return [step([[["c", 0, 0, hole_diameter(f, env, rules)[0] / 2]]], -(depth + OVER), True, OVER)]
    lib_id, iface = f.target.rsplit(":", 1)
    pat = load_library()[lib_id].interfaces[iface].holes
    comp = float(rules.get("hole_compensation", 0))
    r = (float(screw_spec(pat.screw)["clear_d"]) + comp) / 2
    outs = [[["c", *mate_point(u, v), r]] for u, v in pat.at]
    if pat.center_relief_d > 0:
        outs.append([["c", 0, 0, (pat.center_relief_d + comp) / 2]])
    return [step(outs, -(depth + OVER), True, OVER)]


def _round_rect(sx: float, sy: float, r: float) -> list:
    x, y = sx / 2, sy / 2
    if r == 0:
        p = [(-x, -y), (x, -y), (x, y), (-x, y)]
        return [["l", *p[i], *p[(i + 1) % 4]] for i in range(4)]
    k = r * (1 - 2 ** -0.5)
    return [["l", -x + r, -y, x - r, -y], ["a", x - r, -y, x - k, -y + k, x, -y + r], ["l", x, -y + r, x, y - r], ["a", x, y - r, x - k, y - k, x - r, y],
            ["l", x - r, y, -x + r, y], ["a", -x + r, y, -x + k, y - k, -x, y - r], ["l", -x, y - r, -x, -y + r], ["a", -x, -y + r, -x + k, -y + k, -x + r, -y]]


def payload(asm: Assembly, rules: dict, label: str, out: Path) -> dict:
    env = asm.design.env()
    comps: dict[str, dict] = {}

    def add(key: str, title: str, features: list[Feature], body: Body, e: dict, r: dict, own: bool) -> None:
        if key not in comps:
            comps[key] = {"title": title, "own": own, "steps": [s for f in features for s in _steps(f, feature_frame(f, body.frames, e), e, r)]}
    occs = []
    pose = asm.fk(asm.home())
    for i, inst in asm.design.instances.items():
        if inst.part:
            p = asm.design.parts[inst.part]
            add(inst.part, p.title or inst.part, p.features, asm.parts[inst.part], env, rules, True)
            key = inst.part
        else:
            lib = asm.lib[i]
            key = f"lib:{lib.id}"
            from autorobot.geometry.build import build_lib
            add(key, lib.title, lib.features, build_lib(lib), {}, {}, False)
        occs.append({"id": i, "comp": key, "pose": np.round(pose[i][:3, :], 9).tolist()})
    return {"label": label, "out": str(out).replace("\\", "/"), "comps": comps, "occs": occs}


def build_script(data: dict) -> str:
    return "DATA = " + repr(json.dumps(data, ensure_ascii=False)) + "\n" + (Path(__file__).parent / "_in_fusion.py").read_text(encoding="utf-8")
