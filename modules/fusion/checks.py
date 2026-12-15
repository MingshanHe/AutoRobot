"""What Fusion built is the same as the reference geometry."""
from __future__ import annotations

import numpy as np

from autorobot.sdk import Context, Report, check
from autorobot.msg import msg

VOL_TOL = 0.015         # circles are polygons in the reference geometry, so volumes differ a little
BOX_TOL = 0.15


@check("consistency", "fusion", "Matches the reference geometry")
def consistency(ctx: Context) -> Report:
    r = Report()
    d = ctx.extra.get("fusion")
    if not d:
        r.skip = "Not built in Fusion yet"
        return r
    for p in d["problems"]:
        r.fail(msg("Fusion features have errors: {}", p))
    worst = 0.0
    for pid, ref in ctx.asm.parts.items():
        got = d["parts"].get(pid)
        if got is None:
            r.fail(msg("Part {} is missing in Fusion", pid), where={"part": pid})
            continue
        if got["bodies"] != 1:
            r.fail(msg("Part {} has {} bodies in Fusion", pid, got['bodies']), where={"part": pid}, measured=got["bodies"], limit=1)
        dv = abs(got["volume"] / ref.solid.volume() - 1)
        db = float(np.abs(np.array(got["bbox"]) - ref.bbox).max())
        worst = max(worst, dv)
        if dv > VOL_TOL:
            r.fail(msg("Part {} differs in volume by {}%", pid, f"{dv * 100:.2f}"), where={"part": pid}, measured=dv * 100, limit=VOL_TOL * 100, unit="%")
        if db > BOX_TOL:
            r.fail(msg("Part {} differs in overall size by {} mm", pid, f"{db:.2f}"), where={"part": pid}, measured=db, limit=BOX_TOL, unit="mm")
    r.metrics = {"max_volume_diff": round(worst, 5)}
    r.summary = msg("Volumes differ by at most {}%", f"{worst * 100:.2f}")
    return r
