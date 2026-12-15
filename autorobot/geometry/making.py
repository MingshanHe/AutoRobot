"""From a design to a real robot: what to print, what to buy, and the order to put it together."""
from __future__ import annotations

import numpy as np

from ..library import nut_spec, screw_spec
from ..msg import msg, pack
from .assembly import Assembly
from .printing import estimate

SCREW_LENGTHS = [3, 4, 5, 6, 8, 10, 12, 14, 16, 20, 25, 30, 35, 40]


def screws(asm: Assembly) -> list[dict]:
    """Every screwed connection: size, number, clamped thickness and a length that fits."""
    out = []
    for j in asm.joints.values():
        for lib_i, ref, other, other_f in ((j.a, j.conn.a, j.b, j.fb), (j.b, j.conn.b, j.a, j.fa)):
            if lib_i not in asm.lib or other in asm.lib:
                continue
            pat = asm.lib[lib_i].interfaces[ref.split(".")[1]].holes
            if pat is None:
                continue
            grips = [h["depth"] for h in asm.bodies[other].holes if h["screw"] == pat.screw and abs((h["frame"][:3, 3] - other_f[:3, 3]) @ other_f[:3, 2]) < 0.1]
            grip = max(grips, default=0.0)
            s = {"joint": j.id, "screw": screw_spec(pat.screw)["size"], "count": len(pat.at), "grip": round(grip, 2), "into": ref, "nut": pat.kind == "through"}
            if s["nut"]:                        # through two plates with a nut on the other side, at least 0.5 mm sticking out
                nut = nut_spec(s["screw"])
                need = grip + pat.max_depth + float(nut["height"] if nut else 0.9 * screw_spec(pat.screw)["major_d"]) + 0.5
                s.update(length=min((n for n in SCREW_LENGTHS if n >= need), default=None),
                         note=msg("Passes through {} + {} mm, with an {} nut on the other end", f"{grip:.1f}", f"{pat.max_depth:g}", s["screw"]))
            else:
                s.update(length=max((n for n in SCREW_LENGTHS if grip + 1.5 <= n <= grip + pat.max_depth), default=None),
                         note=msg("Clamps {} mm, threads into {}, total length no more than {} mm", f"{grip:.1f}", ref, f"{grip + pat.max_depth:.1f}"))
            out.append(s)
    return out


def steps(asm: Assembly, fasten: list[dict]) -> list[dict]:
    """One instance per step, starting from the part on the ground. `pull` is the way it comes off again, in world coordinates."""
    pose = asm.fk(asm.home())
    by_joint = {s["joint"]: s for s in fasten}

    def name(i: str) -> str:
        """The title of a printed part, with its id when the part is used more than once."""
        inst = asm.design.instances[i]
        if not inst.part:
            return i
        title = asm.design.parts[inst.part].title or i
        return title if sum(x.part == inst.part for x in asm.design.instances.values()) == 1 else f"{title} ({i})"

    placed, out = {asm.root}, [{"instance": asm.root, "joint": None, "pull": [0, 0, 0], "text": msg("Put {} on the table", name(asm.root)), "screw": None, "zero": False}]
    left = [j for j in asm.joints.values()]
    while left:
        # fixed joints first, so that a servo is fastened before anything is mounted on its horn
        j = next((j for want in ("fixed", "revolute") for j in left if j.conn.type == want and (j.a in placed) != (j.b in placed)), None)
        if j is None:
            for j in left:
                if j.a in placed and j.b in placed:
                    out.append({"instance": None, "joint": j.id, "pull": [0, 0, 0], "text": msg("Close the loop at {}: join {} and {}", j.id, j.conn.a, j.conn.b), "screw": by_joint.get(j.id), "zero": False})
            break
        left.remove(j)
        new, f = (j.b, pose[j.a] @ j.fa) if j.a in placed else (j.a, pose[j.b] @ j.fb)
        placed.add(new)
        s = by_joint.get(j.id)
        size = f"{s['screw']}×{s['length']}" if s and s["length"] else s["screw"] if s else ""
        driven = bool(j.conn.actuator)
        how = (msg("Turn the servo to 0° first, then fasten {} with {} × {}", name(new), s["count"], size) if driven and s else
               msg("Fasten {} with {} × {}", name(new), s["count"], size) if s else
               msg("Push the shaft of {} into its hole. It must turn freely", j.id) if j.conn.type == "revolute" else msg("Attach {}. The design has no screw holes here", name(new)))
        out.append({"instance": new, "joint": j.id, "pull": f[:3, 2].round(4).tolist(), "text": how, "screw": s, "zero": driven})
    return out


def plan(asm: Assembly, rules: dict) -> dict:
    """Printed parts, things to buy, and assembly steps."""
    count = lambda key, v: sum(1 for i in asm.design.instances.values() if getattr(i, key) == v)  # noqa: E731
    printed = []
    for pid, b in asm.parts.items():
        n = count("part", pid)
        if n:
            e = estimate(b, rules, asm.design.parts[pid].print.up)
            printed.append({"part": pid, "title": asm.design.parts[pid].title or pid, "count": n, **e})
    buy: list[dict] = []
    for lid in dict.fromkeys(i.lib for i in asm.design.instances.values() if i.lib):
        p = next(x for x in asm.lib.values() if x.id == lid)
        buy.append({"id": lid, "title": p.title, "count": count("lib", lid), "kind": p.kind, "estimate": p.dims_source == "estimate"})
    fasten = screws(asm)
    need: dict[tuple, int] = {}
    for s in fasten:
        need["screw", s["screw"], s["length"]] = need.get(("screw", s["screw"], s["length"]), 0) + s["count"]
        if s["nut"]:
            need["nut", s["screw"], None] = need.get(("nut", s["screw"], None), 0) + s["count"]
    for (what, size, length), n in need.items():
        buy.append({"id": f"{what}-{size}-{length or ''}", "title": msg("{} screw", f"{size}×{length}" if length else size) if what == "screw" else msg("{} nut", size), "count": n, "kind": "standard", "estimate": False})
    m = {"printed": printed, "buy": buy, "screws": fasten, "steps": steps(asm, fasten), "minutes": round(sum(p["minutes"] * p["count"] for p in printed), 1),
         "mass_g": round(sum(p["mass_g"] * p["count"] for p in printed), 1), "support_mm2": round(sum(p["support_mm2"] * p["count"] for p in printed), 1)}
    size = np.max([p["bbox_mm"] for p in printed], axis=0) if printed else np.zeros(3)
    return pack({**m, "largest_mm": [float(x) for x in size]})
