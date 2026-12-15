"""Design rules of the selected printer, and a rough estimate for the draft."""
from __future__ import annotations

from autorobot.geometry.build import build_all
from autorobot.geometry.printing import estimate, thin_spots
from autorobot.sdk import Design, PromptContext, ToolContext, context, tool


@context("printer", "Print rules")
def printer(ctx: PromptContext) -> str:
    r, p = ctx.rules, ctx.printer
    resin = p.get("process_kind") == "resin"
    lines = [f"# Printer: {p.get('title', 'unknown')}", "",
             f"- Thinnest wall {r['min_wall']:g} mm. Layer {r['layer_height']:g} mm" + ("." if resin else f", line {r['line_width']:g} mm."),
             f"- Build size {' x '.join(f'{v:g}' for v in r['build_volume'])} mm.",
             f"- Faces that lean out more than {r['max_overhang_deg']:g}° from vertical need support." + (" Resin prints also need drain holes in closed hollows; keep parts solid." if resin else ""),
             f"- Sliding fits get {r['clearance_slide']:g} mm per side, press fits {r['clearance_press']:g} mm interference, and holes are drawn {r['hole_compensation']:g} mm larger. "
             "These are added automatically when the fit of a hole is not exact. Do not add them yourself."]
    if not r["profile_measured"]:
        lines.append("- These tolerances are estimates. They have not been measured on this printer.")
    return "\n".join(lines)


@tool("estimate_print", "Estimate the thinnest wall, print orientation, material and time of every printed part. Nothing is sliced, so use it only to compare options.")
def estimate_print(ctx: ToolContext):
    d = Design.model_validate(ctx.draft)
    out = {}
    for pid, b in build_all(d, ctx.rules).items():
        t = thin_spots(b, ctx.rules["min_wall"], 1200)
        out[pid] = {**estimate(b, ctx.rules, d.parts[pid].print.up), "min_wall_mm": round(t["min"], 2) if t["min"] < 1e6 else None}
    return out
