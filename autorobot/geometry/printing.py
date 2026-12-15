"""Printability analysis: local wall thickness, overhangs, orientation. Shared by the gate and the estimate_print tool."""
from __future__ import annotations

import numpy as np

from .build import Body, mesh_arrays
from .mass import printed_mass

UPS = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}


def _tris(body: Body):
    v, f = mesh_arrays(body.solid)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a)
    ar = np.linalg.norm(n, axis=1) / 2
    ok = ar > 1e-9
    return a[ok], b[ok], c[ok], n[ok] / (2 * ar[ok])[:, None], ar[ok]


def _face_owners(body: Body):
    """Corners and feature id of every triangle of the solid."""
    g = body.solid.to_mesh64()
    v, f = np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts).reshape(-1, 3)
    start, own = np.asarray(g.run_index) // 3, np.zeros(len(f), int)
    for k, i in enumerate(np.asarray(g.run_original_id)):
        own[start[k]:start[k + 1]] = i
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a)
    return a, b, c, n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None], own


def _hit_owner(body: Body, hit, faces: list) -> str:
    """The feature a ray hit belongs to. Newer kernels give no id with the hit, so the triangle under the hit point is looked up."""
    if hasattr(hit, "original_id"):
        return body.owner(hit.original_id)
    if not faces:
        faces.append(_face_owners(body))
    a, b, c, n, own = faces[0]
    p = np.asarray(hit.position, float)
    off = np.abs(np.einsum("ij,ij->i", p - a, n))
    # inside a triangle: the point is on the inner side of all three edges
    inside = np.ones(len(a), bool)
    for u, w in ((a, b), (b, c), (c, a)):
        inside &= np.einsum("ij,ij->i", np.cross(w - u, p - u), n) > -1e-7
    cand = np.where(inside & (off < 1e-4))[0]
    return body.owner(int(own[cand[np.argmin(off[cand])]])) if len(cand) else "?"


def thin_spots(body: Body, limit: float, samples: int = 2500) -> dict:
    """Shoot rays inward from the surface to measure wall thickness. Only hits on the opposite parallel face count; false thin walls at edges do not."""
    a, b, c, n, ar = _tris(body)
    rng = np.random.default_rng(0)                    # fixed seed, reproducible
    idx = rng.choice(len(ar), samples, p=ar / ar.sum())
    u, w = rng.random(samples), rng.random(samples)
    flip = u + w > 1
    u[flip], w[flip] = 1 - u[flip], 1 - w[flip]
    p = a[idx] + u[:, None] * (b[idx] - a[idx]) + w[:, None] * (c[idx] - a[idx])
    reach = max(limit * 4, 8.0)
    best, hits, faces = np.inf, {}, []
    for q, m in zip(p, n[idx]):
        o = q - m * 1e-4
        for h in body.solid.ray_cast(o.tolist(), (o - m * reach).tolist()):
            d = h.distance * reach
            if d < 1e-3:
                continue
            if np.dot(h.normal, m) > -0.85:
                break
            best = min(best, d)
            if d < limit:
                own = _hit_owner(body, h, faces)
                e = hits.setdefault(own, {"feature": own, "min": d, "at": q.round(2).tolist(), "n": 0})
                e["n"] += 1
                if d < e["min"]:
                    e["min"], e["at"] = d, q.round(2).tolist()
            break
    area = float(ar.sum())
    for e in hits.values():
        e["area_mm2"] = round(e["n"] / samples * area, 1)
    return {"min": float(best), "spots": sorted(hits.values(), key=lambda e: e["min"])}


def overhang(body: Body, up, max_deg: float) -> float:
    """Area in mm2 that needs support in this orientation (faces on the print bed do not count)."""
    a, b, c, n, ar = _tris(body)
    up = np.asarray(up, float)
    z = np.stack([a @ up, b @ up, c @ up])
    bed = z.min()
    down = -(n @ up)
    need = (down > np.sin(np.radians(max_deg)) + 1e-6) & (z.max(0) > bed + 0.3)
    return float(ar[need].sum())


def orient(body: Body, hint: str, max_deg: float) -> dict:
    """Pick the print orientation: least support area; if close, the lower one."""
    cands = [hint] if hint != "auto" else list(UPS)
    out = []
    size = body.bbox[1] - body.bbox[0]
    for k in cands:
        out.append({"up": k, "support_mm2": overhang(body, UPS[k], max_deg), "height": float(np.abs(np.array(UPS[k])) @ size)})
    best = min(o["support_mm2"] for o in out)
    return min((o for o in out if o["support_mm2"] <= best + 5), key=lambda o: o["height"])


def estimate(body: Body, rules: dict, hint: str = "auto") -> dict:
    """Rough material and time from volume. No slicing, so only good for comparing options."""
    o = orient(body, hint, rules["max_overhang_deg"])
    m = printed_mass(body, rules)
    plastic = m["plastic_mm3"] + o["support_mm2"] * 1.5
    layers = o["height"] / rules["layer_height"]
    sec = layers * rules["seconds_per_layer"] if rules.get("seconds_per_layer") else plastic / rules["flow_mm3_s"] + layers * 4
    return {"up": o["up"], "support_mm2": round(o["support_mm2"], 1), "mass_g": round(plastic * rules["density_g_cm3"] * 1e-3, 2),
            "minutes": round(sec / 60, 1), "bbox_mm": (body.bbox[1] - body.bbox[0]).round(2).tolist()}
