"""Printer profiles and the design rules that follow from them.

Built-in profiles are in printers/, the user's own in <workspace>/printers/. A profile holds only what can be measured.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .msg import msg
from .paths import PRINTERS_DIR, home_dir, write_atomic

TOLERANCES = {"hole_shrink_mm": "Hole correction", "slide_per_side_mm": "Sliding gap", "press_interference_mm": "Press fit"}


def user_dir() -> Path:
    return home_dir() / "printers"


def _files() -> dict[str, Path]:
    return {f.stem: f for d in (PRINTERS_DIR, user_dir()) for f in sorted(d.glob("*.yaml"))}


def load(id: str) -> dict:
    f = _files().get(id)
    if f is None:
        raise ValueError(msg("There is no printer profile {}", id))
    p = yaml.safe_load(f.read_text(encoding="utf-8"))
    p.update(id=id, mine=f.parent != PRINTERS_DIR, process_kind=p.get("process_kind", "fdm"))
    return p


def all_profiles() -> list[dict]:
    return [load(i) for i in _files()]


def save(id: str, data: dict) -> str:
    """Save the user's own profile. Built-in files are never changed."""
    id = re.sub(r"[^a-z0-9._-]+", "-", id.lower()).strip("-.") or "printer"
    if (PRINTERS_DIR / f"{id}.yaml").exists():
        id += "-mine"
    keep = {k: data[k] for k in ("title", "process_kind", "machine", "process", "material", "tolerance") if k in data}
    rules(keep)                 # raises when something is missing
    write_atomic(user_dir() / f"{id}.yaml", yaml.safe_dump(keep, allow_unicode=True, sort_keys=False))
    return id


def rules(p: dict) -> dict:
    """The design rules for one printer. Checks and tools use these names."""
    m, t, proc = p["machine"], p["tolerance"], p["process"]
    return {
        "min_wall": round(proc.get("min_wall_mm") or 2 * m["line_width_mm"], 3),         # about two lines
        "line_width": m["line_width_mm"],
        "layer_height": m["layer_height_mm"],
        "clearance_slide": t["slide_per_side_mm"],
        "clearance_press": t["press_interference_mm"],
        "hole_compensation": t["hole_shrink_mm"],       # holes come out this much smaller, so the model draws them larger
        "max_overhang_deg": m["max_overhang_deg"],
        "build_volume": m["build_volume_mm"],
        "density_g_cm3": p["material"]["density_g_cm3"],
        "shell_mm": round(proc["walls"] * m["line_width_mm"], 3),
        "infill": proc["infill"],
        "flow_mm3_s": proc.get("effective_flow_mm3_s", 0),
        "seconds_per_layer": proc.get("seconds_per_layer", 0),          # resin printers: time depends on height only
        "profile_measured": bool(t.get("measured")),            # the profile says that its tolerances were measured on the printer
    }
