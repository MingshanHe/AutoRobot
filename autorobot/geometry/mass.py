"""Print mass estimate: solid shell plus interior at the infill ratio. An approximation without a slicer, usually within about 10%."""
from __future__ import annotations

from .build import Body


def printed_mass(body: Body, rules: dict) -> dict[str, float]:
    vol = body.solid.volume()                      # mm^3
    if body.lib is not None:
        m = body.lib.mass_g
        return {"mass_g": float(m) if m is not None else vol * body.lib.guess_density * 1e-3, "volume_mm3": vol, "known": float(m is not None)}
    shell_t = float(rules.get("shell_mm", 1.2))
    infill = float(rules.get("infill", 1.0))
    rho = float(rules.get("density_g_cm3", 1.24)) * 1e-3
    shell = min(vol, body.solid.surface_area() * shell_t * 0.9)
    solid = shell + (vol - shell) * infill
    return {"mass_g": solid * rho, "volume_mm3": vol, "plastic_mm3": solid, "known": 0.0}
