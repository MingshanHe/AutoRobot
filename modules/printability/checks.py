"""Parts can be printed and moving fits have the right gap. Limits come from the printer profile."""
import numpy as np

from autorobot.sdk import Context, Report, check
from autorobot.geometry.build import measure_bore, ray
from autorobot.geometry.frames import apply
from autorobot.geometry.printing import estimate, orient, thin_spots
from autorobot.msg import msg


@check("printability", "print", "Printable parts")
def printability(ctx: Context) -> Report:
    r, ru = Report(), ctx.rules
    total_m = total_t = 0.0
    counts = {p: sum(1 for i in ctx.design.instances.values() if i.part == p) for p in ctx.design.parts}
    vol = sorted(ru["build_volume"])
    for pid, b in ctx.asm.parts.items():
        size = sorted((b.bbox[1] - b.bbox[0]).tolist())
        if any(s > v for s, v in zip(size, vol)):
            r.fail(msg("Part {} does not fit in the printer", pid), where={"part": pid}, measured=size[-1], limit=vol[-1], unit="mm", suggest="Split it into pieces joined with screws")
        thin = thin_spots(b, ru["min_wall"])
        for s in thin["spots"]:
            if s["area_mm2"] < 1.0:
                continue
            r.fail(msg("Part {} is only {} mm thick at its thinnest point", pid, f"{s['min']:.2f}"), where={"part": pid, "feature": s["feature"], "at": s["at"], "area_mm2": s["area_mm2"]},
                   measured=s["min"], limit=ru["min_wall"], unit="mm", suggest=msg("Thicken the wall near {}, or move the hole inwards", s['feature']))
        o = orient(b, ctx.design.parts[pid].print.up, ru["max_overhang_deg"])
        if o["support_mm2"] > 30:
            r.warn(msg("Part {0} needs about {2} mm² of support when printed with {1} up", pid, o['up'], f"{o['support_mm2']:.0f}"), where={"part": pid}, measured=o["support_mm2"], limit=30, unit="mm²")
        e = estimate(b, ru, ctx.design.parts[pid].print.up)
        total_m += e["mass_g"] * counts[pid]
        total_t += e["minutes"] * counts[pid]
        r.metrics[pid] = {**e, "min_wall_mm": round(thin["min"], 2) if np.isfinite(thin["min"]) else None, "count": counts[pid]}
    r.metrics["total"] = {"mass_g": round(total_m, 1), "minutes": round(total_t)}
    r.summary = msg("About {} g, {} h (rough estimate)", f"{total_m:.0f}", f"{total_t / 60:.1f}") if r.status != "fail" else "Some parts cannot be printed"
    return r


def _pin(solid, frame, height: float, max_d: float = 40, n: int = 16) -> float | None:
    """Whether a round shaft sticks out `height` beyond the interface face; returns its diameter."""
    o = apply(frame, [0, 0, height])
    rad = []
    for a in np.linspace(0, 2 * np.pi, n, endpoint=False) + 0.013:
        d = frame[:3, :3] @ [np.cos(a), np.sin(a), 0]
        h = ray(solid, o, d, max_d)
        if not h or np.dot(h[0].normal, d) < 0.5:
            return None
        rad.append(h[0].distance * max_d)
    return 2 * float(np.mean(rad)) if max(rad) - min(rad) < 0.2 else None


@check("fit_check", "print", "Fit clearances")
def fit_check(ctx: Context) -> Report:
    """Gap per side between the shaft and the hole of every passive hinge, at the size they will print."""
    r, ru, n = Report(), ctx.rules, 0
    for j in ctx.asm.joints.values():
        if j.conn.type != "revolute" or j.conn.actuator:
            continue
        sides = [(j.a, j.fa, j.conn.a), (j.b, j.fb, j.conn.b)]
        bores = [measure_bore(ctx.asm.bodies[i].solid, f, 1.0) for i, f, _ in sides]
        pins = [_pin(ctx.asm.bodies[i].solid, f, 1.0) for i, f, _ in sides]
        pair = next(((p, b, sides[k][0], sides[1 - k][0]) for k, p in enumerate(pins) if p for b in [bores[1 - k]] if b), None)
        where = {"connection": j.id}
        if pair is None:
            r.fail(msg("The two sides of hinge {} do not form a shaft and a hole", j.id), where={**where, "pins": pins, "bores": bores},
                   suggest="One side needs a cylinder sticking out at the interface (more than 1 mm tall), and the other a hole at the interface")
            continue
        n += 1
        pin, bore, pi, bi = pair
        gap = (bore - ru["hole_compensation"] - pin) / 2
        lo, hi = ru["clearance_slide"] * 0.75, ru["clearance_slide"] + 0.25
        if gap < lo:
            r.fail(msg("Hinge {} will have about {} mm clearance per side after printing. It will not turn", j.id, f"{gap:.2f}"), where={**where, "pin": pi, "bore": bi}, measured=gap, limit=lo, unit="mm",
                   suggest="Use fit=slide on the hole and give the shaft’s nominal diameter. It is enlarged for the printer automatically")
        elif gap > hi:
            r.fail(msg("Hinge {} will have about {} mm clearance per side after printing. Too loose", j.id, f"{gap:.2f}"), where={**where, "pin": pi, "bore": bi}, measured=gap, limit=hi, unit="mm")
        else:
            r.metrics[j.id] = {"pin_mm": round(pin, 3), "bore_cad_mm": round(bore, 3), "gap_per_side_mm": round(gap, 3)}
    if not ru["profile_measured"]:
        r.warn("Printer tolerances have not been measured. Clearances use rule-of-thumb values", suggest="Print a tolerance test piece first and put the measured values in the profile")
    r.summary = (msg("{0} hinge {0|clearance is|clearances are} fine", n) if n else "No passive hinges") if r.status != "fail" else "Some fits are out of range"
    return r
