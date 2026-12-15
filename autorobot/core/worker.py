"""A helper process for quick answers while the user edits: live preview, suggested fixes, part swaps.

It uses the same geometry, simulation and checks as the evaluator, but its results never count. Only a submitted version is checked for real.
Requests and answers are JSON lines. One at a time; when a newer preview is waiting, an older one is skipped.
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
import time
from typing import Any

from ..geometry.build import stl_bytes
from ..geometry.mass import printed_mass
from ..geometry.printing import estimate
from ..goals import resolve
from ..ir import Design, IRError
from ..library import load_library, reload_library
from ..msg import error_text, msg, pack
from ..paths import sub
from ..sdk import AUTO_STAGES, STAGE_INDEX, Context
from ..sim.mjcf import mesh_files
from ..sim.plan import refresh
from ..sim import simulate
from ..sim.run import summarize, to_replay
from .checks import run_check
from .draft import design_assembly
from .evaluator import scene
from .modules import Frozen, digest
from .stdio import chunks


# ---------------------------------------------------------------- preview
def settle(design: dict, task: dict, rules: dict) -> dict:
    """Solve the planned motion again when lengths have changed."""
    if not (design.get("motion") or {}).get("plan"):
        return design
    m = refresh(design, design_assembly(design, task, rules))
    return {**design, "motion": m} if m else design


def preview(design: dict, task: dict, rules: dict, sim: bool = True) -> dict:
    """Shape, weight, print time and torque for a draft. Meshes go to cache/preview/, named by content."""
    t0 = time.perf_counter()
    out: dict[str, Any] = {"design": design}
    folder = sub("cache", "preview")
    try:
        design = out["design"] = settle(design, task, rules)
        asm = design_assembly(design, task, rules)
        sc = scene(asm)
        names = {}
        for n, b in mesh_files(asm).items():
            data = stl_bytes(b.solid, scale=1e-3)
            names[f"meshes/{n}"] = f"{digest(data.hex())}.stl"
            f = folder / names[f"meshes/{n}"]
            if not f.exists():
                f.write_bytes(data)
        for i in sc["instances"]:
            i["mesh"] = names[i["mesh"]]
        printed = {}
        for pid, b in asm.parts.items():
            n = sum(1 for i in asm.design.instances.values() if i.part == pid)
            if n:
                printed[pid] = {"count": n, **estimate(b, rules, asm.design.parts[pid].print.up)}
        out |= {"scene": sc, "params": asm.design.env(), "parts": printed, "mass_g": round(sum(printed_mass(b, rules)["mass_g"] for b in asm.bodies.values()), 1),
                "print_g": round(sum(p["mass_g"] * p["count"] for p in printed.values()), 1), "minutes": round(sum(p["minutes"] * p["count"] for p in printed.values()), 1)}
        if sim and asm.driven and asm.design.motion:
            r = simulate(asm, rules, resolve(asm.design, task)["payload"], fps=25)
            if r.ok:
                out |= {"servos": summarize(asm, r), "replay": to_replay(asm, r)}
            else:
                out["problem"] = r.message
    except (IRError, ValueError) as e:
        out["problem"] = e.message if isinstance(e, IRError) else error_text(e)
    out["ms"] = round((time.perf_counter() - t0) * 1000)
    return out


# ---------------------------------------------------------------- swapping a library part
def swap(design: dict, old: str, new: str) -> dict:
    """Use another library part everywhere. Screw patterns follow, because mount features name the part they are for."""
    d = copy.deepcopy(design)
    for i in d.get("instances", {}).values():
        if i.get("lib") == old:
            i["lib"] = new
    for p in d.get("parts", {}).values():
        for f in p.get("features", []):
            if str(f.get("for") or "").rsplit(":", 1)[0] == old:
                f["for"] = f"{new}:{f['for'].rsplit(':', 1)[1]}"
    return d


def swaps(design: dict, old: str) -> list[dict]:
    """Parts of the same category that have every interface the design uses."""
    lib = load_library()
    if old not in lib:
        return []
    used = set()
    names = {n for n, i in design.get("instances", {}).items() if i.get("lib") == old}
    for c in design.get("connections", {}).values():
        used |= {r.split(".")[1] for r in (c.get("a", ""), c.get("b", "")) if r.split(".")[0] in names}
    for p in design.get("parts", {}).values():
        used |= {f["for"].rsplit(":", 1)[1] for f in p.get("features", []) if str(f.get("for") or "").startswith(old + ":")}
    a = lib[old]
    return [{"id": p.id, "title": p.title, "mass_g": p.mass_g, "stall": p.sim and p.sim.stall_torque_nm, "rpm": p.sim and p.sim.no_load_rpm, "estimate": p.dims_source == "estimate"}
            for p in lib.values() if p.id != old and (p.kind, p.category) == (a.kind, a.category) and used <= set(p.interfaces)]


# ---------------------------------------------------------------- suggested fixes
class Checker:
    """Runs checks in this process, only as far as needed."""

    def __init__(self, task: dict, snap: dict):
        self.task, self.rules = task, snap["rules"]
        self.checks = sorted(((c, s) for c, s in Frozen(snap["modules"], ("checks",)).each("checks") if c.stage in AUTO_STAGES), key=lambda x: STAGE_INDEX[x[0].stage])

    def run(self, design: dict, upto: str | None = None) -> list[dict]:
        base = Context(design, self.task, self.rules, sub("cache", "fixes"))
        out: list[dict] = []
        bad = None
        for c, s in self.checks:
            if bad and c.stage != bad:
                break
            ctx = Context(base.raw, base.task, base.rules, base.out, s, {}, base.shared)
            out.append(run_check(c, ctx))
            if out[-1]["status"] in ("fail", "error"):
                bad = c.stage
            if out[-1]["check"] == upto:
                break
        return out


def _fails(reports: list[dict]) -> list[dict]:
    return [{**i, "check": r["check"], "title": r["title"]} for r in reports if r["status"] == "fail" for i in r["items"] if i["level"] == "fail"]


def _score(reports: list[dict]) -> tuple:
    """Further along is better, then fewer failures, then smaller ones."""
    f = _fails(reports)
    stage = max((STAGE_INDEX[r["stage"]] for r in reports), default=0)
    size = sum(min(5.0, abs(i["measured"] - i["limit"]) / max(abs(i["limit"]), 1e-6)) if i.get("measured") is not None and i.get("limit") is not None else 5.0 for i in f)
    return (-stage, len(f), round(size, 4)) if f else (-99, 0, 0)


def _where(i: dict) -> set[str]:
    w = i.get("where") or {}
    return {str(x) for k in ("part", "instance", "servo", "connection") for x in [w.get(k)] if x} | set(map(str, w.get("instances") or []))


def fixes(design: dict, task: dict, snap: dict, seconds: float = 20, on=lambda f: None) -> list[dict]:
    """Try small changes to the numbers and stronger servos. Returns those that solve the first problem, best first."""
    end = time.monotonic() + seconds
    ck = Checker(task, snap)
    now = ck.run(design)
    fails = _fails(now)
    if not fails:
        return []
    target = fails[0]
    first = _score(now)
    mass0 = preview(design, task, snap["rules"], sim=False).get("mass_g")
    tries: list[tuple[int, Any, dict]] = []
    # a stronger servo, the smallest that could be enough
    servo = (target.get("where") or {}).get("servo")
    lib_id = (design.get("instances", {}).get(servo) or {}).get("lib") if servo else None
    if lib_id and target.get("unit") in ("N·m", "rpm"):
        have = load_library()[lib_id].sim
        strong = [s for s in swaps(design, lib_id) if s["stall"] and (s["stall"] > have.stall_torque_nm if target["unit"] == "N·m" else (s["rpm"] or 0) > have.no_load_rpm)]
        for s in sorted(strong, key=lambda s: s["stall"])[:4]:
            tries.append((1, {"swap": [lib_id, s["id"]], "title": msg("Use {}", s["title"])}, swap(design, lib_id, s["id"])))
    # numbers, those of the part in question first
    params = {k: v for k, v in (design.get("params") or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v}
    names = _where(target) | {design.get("instances", {}).get(n, {}).get("part") or "" for n in _where(target)}
    text = json.dumps({n: design.get("parts", {}).get(n) for n in names if n in design.get("parts", {})})
    order = sorted(params, key=lambda k: (f'{k}' not in text, list(params).index(k)))[:10]
    for k in order:
        v = float(params[k])
        steps = [v + d for d in (0.5, 1, 2, -0.5, -1)] if abs(v) < 10 else [v * f for f in (0.95, 0.9, 1.05, 1.1, 0.8, 1.2, 1.4, 1.7)]
        for n, x in enumerate(steps):
            x = round(x, 1 if abs(v) < 10 else 0)
            if x > 0 and x != v:
                d = copy.deepcopy(design)
                d["params"][k] = x
                tries.append((2 + n + 10 * (f'{k}' not in text), {"params": {k: x}, "title": msg("Change {} from {} to {}", k, f"{v:g}", f"{x:g}")}, d))
    if (design.get("motion") or {}).get("duration") and target["check"].startswith("simulation."):
        for f in (1.25, 1.5, 2):
            d = copy.deepcopy(design)
            m = d["motion"]
            m["duration"] = round(m["duration"] * f, 2)
            m["tracks"] = {j: [[round(t * f, 4), a] for t, a in tr] for j, tr in m["tracks"].items()}
            tries.append((3, {"duration": m["duration"], "title": msg("Move more slowly: {} s instead of {} s", f"{m['duration']:g}", f"{design['motion']['duration']:g}")}, d))
    if len(task_tracks := (design.get("motion") or {}).get("tracks") or {}) == 1 and not design["motion"].get("plan") and target["check"] == "simulation.goals" and target.get("unit") in ("mm", "°"):
        (joint, tr), = task_tracks.items()              # a mechanism with one servo: let it travel further to one side or both
        lo, hi = min(a for _, a in tr), max(a for _, a in tr)
        for n, f in enumerate((0.1, 0.2, 0.35, 0.5)):
            for m, (dl, dh) in enumerate(((1, 1), (1, 0), (0, 1))):
                new = (round(lo - dl * f * (hi - lo), 1), round(hi + dh * f * (hi - lo), 1))
                d = copy.deepcopy(design)
                d["motion"]["tracks"][joint] = [[t, round(new[0] + (a - lo) / ((hi - lo) or 1) * (new[1] - new[0]), 2)] for t, a in tr]
                lim = (d["connections"].get(joint) or {}).get("limits")
                if lim and all(isinstance(x, (int, float)) for x in lim):
                    d["connections"][joint]["limits"] = [min(lim[0], new[0]), max(lim[1], new[1])]
                tries.append((1 + n, {"travel": list(new), "title": msg("Turn {} from {}° to {}°", joint, f"{new[0]:g}", f"{new[1]:g}")}, d))
    best: dict[str, dict] = {}
    for _, change, d in sorted(tries, key=lambda t: t[0]):
        key = next(iter(change.get("params") or {}), next(iter(change)))
        if best.get(key, {}).get("passes") or sum(f["passes"] for f in best.values()) >= 3 or time.monotonic() > end:
            continue
        try:
            d = settle(d, task, snap["rules"])
            rep = ck.run(d)
        except (IRError, ValueError):
            continue
        same = [i for i in _fails(rep) if i["check"] == target["check"] and _where(i) == _where(target) and i.get("unit") == target.get("unit")]
        score = _score(rep)
        if same or score >= min(first, best.get(key, {}).get("score", first)):
            continue
        left = _fails(rep)
        after = _measure(rep, target)
        mass = preview(d, task, snap["rules"], sim=False).get("mass_g")
        f = {**change, "design": d, "passes": not left, "left": len(left), "next": left[0]["message"] if left else "", "before": target.get("measured"), "after": after, "limit": target.get("limit"),
             "unit": target.get("unit", ""), "mass_g": None if mass is None or mass0 is None else round(mass - mass0, 1), "score": score}
        best[key] = f
        if f["passes"]:
            on(f)
    return sorted(best.values(), key=lambda f: f["score"])[:4]


def _measure(reports: list[dict], target: dict) -> float | None:
    """The same quantity after the change. Torque is read from the metrics, because a passed check lists no items."""
    r = next((r for r in reports if r["check"] == target["check"]), None)
    j = (target.get("where") or {}).get("connection")
    m = (r or {}).get("metrics", {}).get(j) if j else None
    if isinstance(m, dict) and target.get("unit") == "N·m":
        return m["rms_torque"] if abs(target["limit"] - m["budget"]) < abs(target["limit"] - m["stall"] / 2) else m["peak_torque"]
    return None


# ---------------------------------------------------------------- the process
async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    buf, queue = b"", []

    def send(**kw: Any) -> None:
        sys.stdout.write(json.dumps(pack(kw), ensure_ascii=False, default=float) + "\n")
        sys.stdout.flush()

    def handle(m: dict) -> None:
        reload_library()
        a = m["args"]
        if m["do"] == "preview":
            send(id=m["id"], result=preview(**a))
        elif m["do"] == "fixes":
            send(id=m["id"], result=fixes(**a, on=lambda f: send(id=m["id"], part=f)))
        elif m["do"] == "swaps":
            send(id=m["id"], result=swaps(**a))
        elif m["do"] == "swap":
            send(id=m["id"], result=settle(swap(a["design"], a["old"], a["new"]), a["task"], a["rules"]))
        else:
            raise ValueError(m["do"])

    async for data in chunks():
        buf += data
        *done, buf = buf.split(b"\n")
        queue += [json.loads(x) for x in done if x.strip()]
        while queue:
            m = queue.pop(0)
            if m["do"] == "preview" and any(q["do"] == "preview" for q in queue):
                send(id=m["id"], skipped=True)
                continue
            try:
                handle(m)
            except Exception as e:
                send(id=m["id"], error=e.message if isinstance(e, IRError) else error_text(e))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
