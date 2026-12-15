"""Print files: one STL per part in its print orientation, a 3MF plate, a parts list, and assembly notes."""
from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import numpy as np

from autorobot.geometry.assembly import Assembly
from autorobot.geometry.build import Body, mesh_arrays, stl_bytes
from autorobot.geometry.frames import apply, make_frame, trans
from autorobot.geometry.making import plan
from autorobot.geometry.printing import UPS
from autorobot.sdk import msg
from autorobot.texts import Texts

KINDS = {"standard": "Standard part", "hardware": "Hardware", "mechanical": "Mechanical part"}
CHECK = "Mounting dimensions are estimates. Check them before printing"


def on_bed(body: Body, up: str) -> np.ndarray:
    """Turn a part so that `up` points up, stand it on the bed and center it."""
    r = np.eye(4)
    r[:3, :3] = make_frame([0, 0, 0], UPS[up])[:3, :3].T
    v = apply(r, mesh_arrays(body.solid)[0])
    lo, hi = v.min(0), v.max(0)
    return trans(*(-(lo + hi)[:2] / 2), -lo[2]) @ r


def threemf(items: list[tuple[str, np.ndarray, np.ndarray, int]], bed: list[float], lang: str = "en") -> bytes:
    """items: (name, vertices, triangles, count). Laid out on the bed from left to right with 8 mm between them."""
    objs, build = [], []
    x = y = row = 0.0
    for k, (name, v, f, n) in enumerate(items, 1):
        pts = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in v)
        tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
        objs.append(f'<object id="{k}" name="{name}" type="model"><mesh><vertices>{pts}</vertices><triangles>{tris}</triangles></mesh></object>')
        w, d = np.ptp(v[:, 0]), np.ptp(v[:, 1])
        for _ in range(n):
            if x and x + w > bed[0]:
                x, y, row = 0.0, y + row + 8, 0.0
            build.append(f'<item objectid="{k}" transform="1 0 0 0 1 0 0 0 1 {x + w / 2:.3f} {y + d / 2:.3f} 0"/>')
            x, row = x + w + 8, max(row, d)
    model = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xml:lang="{lang}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources>{"".join(objs)}</resources><build>{"".join(build)}</build></model>')
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="r0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
    return b.getvalue()


def export(asm: Assembly, rules: dict, printer: str, out: Path, title: str, t: Texts) -> list[str]:
    d = out / "print"
    d.mkdir(parents=True, exist_ok=True)
    making = plan(asm, rules)
    files, items = [], []
    for p in making["printed"]:
        b = asm.parts[p["part"]]
        pose = on_bed(b, p["up"])
        (d / f"{p['part']}.stl").write_bytes(stl_bytes(b.solid, pose))
        files.append(f"print/{p['part']}.stl")
        v, f = mesh_arrays(b.solid)
        items.append((p["part"], apply(pose, v), f, p["count"]))
    (d / "plate.3mf").write_bytes(threemf(items, rules["build_volume"], t.language))
    say = lambda row, key: t(_back(row, key))  # noqa: E731
    with open(d / "BOM.csv", "w", newline="", encoding="utf-8-sig") as h:
        w = csv.writer(h)
        w.writerow([t(c) for c in ("Type", "Item", "Qty", "Notes")])
        for p in making["printed"]:
            w.writerow([t("Printed part"), p["title"], p["count"], f"{p['part']}.stl, {p['mass_g']} g"])
        for p in making["buy"]:
            w.writerow([t(KINDS[p["kind"]]), say(p, "title"), p["count"], t(CHECK) if p["estimate"] else ""])
    md = [f"# {title}", "", t(msg("Printer: {}", printer)) + ("" if rules["profile_measured"] else ". " + t("Its tolerances are estimates.")), "",
          t("Material and time are estimates from the volume. Your slicer knows better."), "",
          "| " + " | ".join(t(c) for c in ("Part", "File", "Qty", "Up", "Support mm²", "Material g", "Time min")) + " |", "|---|---|---|---|---|---|---|",
          *[f"| {p['title']} | {p['part']}.stl | {p['count']} | {p['up']} | {p['support_mm2']} | {p['mass_g']} | {p['minutes']} |" for p in making["printed"]], ""]
    guessed = [say(p, "title") for p in making["buy"] if p["estimate"]]
    if guessed:
        md += [t(msg("**Check before printing:** the mounting dimensions of {} are estimates. Measure the real part or look at the official drawing.", ", ".join(guessed))), ""]
    md += ["## " + t("Assembly"), "", *[f"{n}. {say(s, 'text')}." for n, s in enumerate(making["steps"], 1)]]
    (d / "Assembly.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return [*files, "print/plate.3mf", "print/BOM.csv", "print/Assembly.md"]


def _back(row: dict, key: str):
    """The translatable message behind a packed field."""
    w = (row.get("tr") or {}).get(key)
    return msg(w["k"], *[msg(a["k"], *a["a"]) if isinstance(a, dict) else a for a in w["a"]]) if w else row[key]
