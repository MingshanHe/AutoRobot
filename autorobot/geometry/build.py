"""Compile IR features into solids (manifold3d).

This is the "reference geometry": all gates are computed on it. Meshes from external CAD such as Fusion are only compared against it.
Diameters of mating holes (fit=slide/press/screw_*/insert) are derived from the print rules, so the same IR gives different holes on a different printer.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import manifold3d as m3
import numpy as np

from ..ir import Design, Feature, IRError, Part, evaluate
from ..library import LibPart, load_library, screw_spec
from .frames import apply, make_frame, resolve, vec
from ..msg import msg

# Neutral rules when there is no printing module: no compensation
NEUTRAL_RULES = {"hole_compensation": 0.0, "clearance_slide": 0.0, "clearance_press": 0.0, "line_width": 0.42}


def segments(d: float) -> int:
    return int(np.clip(round(d * 4), 32, 96))


def cylinder(d: float, h: float) -> m3.Manifold:
    return m3.Manifold.cylinder(h, d / 2, d / 2, segments(d))


@dataclass
class Body:
    """A part solid, with feature ownership."""
    id: str
    solid: m3.Manifold
    owners: dict[int, str] = field(default_factory=dict)      # manifold original_id -> feature id
    frames: dict[str, np.ndarray] = field(default_factory=dict)
    holes: list[dict] = field(default_factory=list)           # actual diameter of each hole after compilation
    lib: LibPart | None = None

    def owner(self, original_id: int) -> str:
        return self.owners.get(original_id, "?")

    @property
    def bbox(self) -> np.ndarray:
        return np.array(self.solid.bounding_box()).reshape(2, 3)


def hole_diameter(f: Feature, env: dict[str, float], rules: dict) -> tuple[float, float]:
    """Return (diameter drawn in CAD, diameter expected once printed)."""
    comp = float(rules.get("hole_compensation", 0))
    if f.fit == "exact":
        d = evaluate(f.d, env)
        return d, d
    if f.fit == "slide":
        want = evaluate(f.d, env) + 2 * float(rules.get("clearance_slide", 0))
    elif f.fit == "press":
        want = evaluate(f.d, env) - float(rules.get("clearance_press", 0))
    else:
        try:
            s = screw_spec(f.screw)
        except KeyError as e:
            raise IRError(str(e.args[0]), {"feature": f.id}) from e
        want = float({"screw_clear": s["clear_d"], "screw_tap": s["tap_plastic_d"], "insert": s["insert_hole_d"]}[f.fit])
    return want + comp, want


def mate_point(u: float, v: float) -> tuple[float, float]:
    """Map a point (u, v) in a library interface frame into the frame of the opposite part's interface. The two interfaces face each other, so y flips sign."""
    return u, -v


def feature_frame(f: Feature, frames: dict[str, np.ndarray], env: dict[str, float]) -> np.ndarray:
    local = make_frame(vec(f.at, env), vec(f.z, env), vec(f.x, env) if f.x else None)
    if f.frame is None:
        return local
    if f.frame not in frames:
        raise IRError(msg("Feature {} refers to interface {}, which does not exist", f.id, repr(f.frame)), {"feature": f.id})
    return frames[f.frame] @ local


def _positive(name: str, v: float, f: Feature) -> float:
    if v <= 0:
        raise IRError(msg("{1} of feature {0} must be greater than 0. It is {2}", f.id, name, f"{v:.3g}"), {"feature": f.id})
    return v


def _solids(f: Feature, env: dict[str, float], rules: dict, holes: list[dict], t: np.ndarray) -> list[m3.Manifold]:
    """A feature's solid in its own local frame."""
    g = lambda n, v: _positive(n, evaluate(v, env), f)  # noqa: E731
    if f.shape == "box":
        sx, sy, sz = (g("size", c) for c in f.size)
        return [m3.Manifold.cube([sx, sy, sz]).translate([-sx / 2, -sy / 2, 0])]
    if f.shape == "plate":
        sx, sy, sz = (g("size", c) for c in f.size)
        r = min(evaluate(f.r, env) if f.r is not None else 2.0, sx / 2 - 1e-3, sy / 2 - 1e-3)
        if r <= 0.05:
            return [m3.Manifold.cube([sx, sy, sz]).translate([-sx / 2, -sy / 2, 0])]
        c = cylinder(2 * r, sz)
        return [m3.Manifold.batch_hull([c.translate([x, y, 0]) for x in (-sx / 2 + r, sx / 2 - r)
                                        for y in (-sy / 2 + r, sy / 2 - r)])]
    if f.shape == "cylinder":
        return [cylinder(g("d", f.d), g("h", f.h))]
    if f.shape == "bar":
        ln, w, th = g("length", f.length), g("width", f.width), g("thickness", f.thickness)
        c = cylinder(w, th)
        return [m3.Manifold.batch_hull([c, c.translate([ln, 0, 0])])]
    depth = g("depth", f.depth)
    over = 0.02  # cut a bit past the open face, to avoid leaving a zero-thickness skin
    if f.shape == "hole":
        d_cad, d_want = hole_diameter(f, env, rules)
        _positive("diameter", d_cad, f)
        holes.append({"feature": f.id, "frame_of": f.frame, "fit": f.fit, "screw": f.screw, "d_cad": d_cad, "d_want": d_want, "depth": depth, "frame": t})
        return [cylinder(d_cad, depth + over).translate([0, 0, -depth])]
    # mount: cut holes and centre relief according to the library entry's interface
    ref = f.target or ""
    if ":" not in ref:
        raise IRError(msg("Feature {}: for must look like 'library-id:interface', got {}", f.id, repr(ref)), {"feature": f.id})
    lib_id, iface = ref.rsplit(":", 1)
    lib = load_library().get(lib_id)
    if lib is None or iface not in lib.interfaces or lib.interfaces[iface].holes is None:
        raise IRError(msg("Feature {}: the library has no interface {} with screw holes", f.id, repr(ref)), {"feature": f.id})
    pat = lib.interfaces[iface].holes
    s = screw_spec(pat.screw)
    comp = float(rules.get("hole_compensation", 0))
    out = []
    for u, v in pat.at:
        x, y = mate_point(u, v)
        d_cad = float(s["clear_d"]) + comp
        ht = t @ make_frame([x, y, 0], [0, 0, 1])
        holes.append({"feature": f.id, "frame_of": f.frame, "fit": "screw_clear", "screw": pat.screw, "d_cad": d_cad,
                      "d_want": float(s["clear_d"]), "depth": depth, "frame": ht})
        out.append(cylinder(d_cad, depth + over).translate([x, y, -depth]))
    if pat.center_relief_d > 0:
        out.append(cylinder(pat.center_relief_d + comp, depth + over).translate([0, 0, -depth]))
    return out


def build_features(pid: str, features: list[Feature], frames: dict[str, np.ndarray],
                   env: dict[str, float], rules: dict) -> Body:
    body: m3.Manifold | None = None
    owners: dict[int, str] = {}
    holes: list[dict] = []
    for f in features:
        try:
            t = feature_frame(f, frames, env)
            for s in _solids(f, env, rules, holes, t):
                s = s.transform(t[:3, :]).as_original()
                owners[s.original_id()] = f.id
                body = s if body is None else (body + s if f.op == "add" else body - s)
        except IRError as e:
            raise IRError(e.message, {"part": pid, "feature": f.id, **e.where}) from e
    assert body is not None
    if body.status() != m3.Error.NoError:
        raise IRError(msg("Boolean operation failed on part {}: {}", pid, body.status()), {"part": pid})
    return Body(pid, body, owners, frames, holes)


def build_part(pid: str, part: Part, env: dict[str, float], rules: dict) -> Body:
    frames = {}
    for name, spec in part.interfaces.items():
        try:
            frames[name] = resolve(spec, env)
        except IRError as e:
            raise IRError(msg("Interface {}.{}: {}", pid, name, e.message), {"part": pid, "interface": name}) from e
    if part.shape:
        from ..cad.meshes import solid
        try:
            s = solid(part.shape.mesh)
        except IRError as e:
            raise IRError(msg("Part {}: {}", pid, e.message), {"part": pid}) from e
        return Body(pid, s, {s.original_id(): "shape"}, frames, [])
    return build_features(pid, part.features, frames, env, rules)


def compile_lib(lib: LibPart) -> Body:
    if not lib.features:
        raise IRError(msg("{} ({})", lib.title, lib.id) + ("is a print template. Copy it into a custom part with library_insert first" if lib.template else "only has a size and no shape, so it cannot be placed in an assembly"), {"lib": lib.id})
    frames = {n: resolve(s, {}) for n, s in lib.interfaces.items()}
    b = build_features(lib.id, lib.features, frames, {}, NEUTRAL_RULES)
    b.lib = lib
    return b


_LIB_CACHE: dict[int, Body] = {}


def build_lib(lib: LibPart) -> Body:
    key = id(lib)                       # Body keeps a reference to lib, so the id() cannot be reused by another object
    if key not in _LIB_CACHE:
        if len(_LIB_CACHE) > 400:
            _LIB_CACHE.clear()
        _LIB_CACHE[key] = compile_lib(lib)
    return _LIB_CACHE[key]


def build_all(design: Design, rules: dict | None = None) -> dict[str, Body]:
    """Compile all self-drawn parts; returns part id -> Body."""
    rules = rules or NEUTRAL_RULES
    env = design.env()
    return {pid: build_part(pid, p, env, rules) for pid, p in design.parts.items()}


# ---------------------------------------------------------------- measuring
def ray(solid: m3.Manifold, origin, direction, length: float):
    o = np.asarray(origin, float)
    e = o + np.asarray(direction, float) * length
    return solid.ray_cast(o.tolist(), e.tolist())


def measure_bore(solid: m3.Manifold, frame: np.ndarray, depth: float, max_d: float = 60, n: int = 16) -> float | None:
    """Shoot rays outward from a point on the hole axis to measure the real hole diameter. Returns None if it is not a hole (axis inside solid, or not closed all around)."""
    o = apply(frame, [0, 0, -depth])
    radii = []
    for a in np.linspace(0, 2 * np.pi, n, endpoint=False) + 0.013:
        hits = ray(solid, o, frame[:3, :3] @ [np.cos(a), np.sin(a), 0], max_d)
        if not hits or hits[0].distance <= 1e-9:
            return None
        if np.dot(hits[0].normal, frame[:3, :3] @ [np.cos(a), np.sin(a), 0]) > 0:
            return None  # shot from inside the solid
        radii.append(hits[0].distance * max_d)
    if max(radii) - min(radii) > 0.35 * np.mean(radii) + 0.3:
        return None
    return 2 * float(np.mean(radii))


def has_mating_face(body: Body, frame: np.ndarray, tol: float = 0.15, name: str | None = None) -> bool:
    """Whether there is an outward-facing face in the plane of the interface. The centre of a hole mouth or shaft root has no material anyway, so look on several small radii.

    An eared servo's mounting interface has a big opening in the middle and the face is around the screw holes: given `name`, also look next to the holes opened on this interface.
    """
    rings = [0.0, 1.5, 3.0, 3.6, 4.5, 6.0]
    rings += [h["d_cad"] / 2 + 0.8 for h in body.holes if np.linalg.norm(h["frame"][:3, 3] - frame[:3, 3]) < 0.5]
    if _face_near(body, frame, rings, tol):
        return True
    own = [h for h in body.holes if name and h["frame_of"] == name and abs((h["frame"][:3, 3] - frame[:3, 3]) @ frame[:3, 2]) < tol and h["frame"][:3, 2] @ frame[:3, 2] > 0.999]
    return bool(own) and all(_face_near(body, h["frame"], [h["d_cad"] / 2 + 0.8], tol) for h in own)


def _face_near(body: Body, frame: np.ndarray, rings: list[float], tol: float) -> bool:
    z = frame[:3, 2]
    for r in rings:
        for a in np.linspace(0, 2 * np.pi, 1 if r == 0 else 8, endpoint=False) + 0.01:
            o = apply(frame, [r * np.cos(a), r * np.sin(a), 1.0])
            for h in ray(body.solid, o, -z, 1.0 + tol):
                if h.distance * (1.0 + tol) > 1.0 - tol and np.dot(h.normal, z) > 0.95:
                    return True
    return False


def mesh_arrays(solid: m3.Manifold) -> tuple[np.ndarray, np.ndarray]:
    me = solid.to_mesh64()
    return np.asarray(me.vert_properties)[:, :3], np.asarray(me.tri_verts)


def stl_bytes(solid: m3.Manifold, t: np.ndarray | None = None, scale: float = 1.0) -> bytes:
    v, f = mesh_arrays(solid)
    if t is not None:
        v = apply(t, v)
    v = v * scale
    tri = v[f].astype("<f4")
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, ln, out=np.zeros_like(n), where=ln > 0)
    rec = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tri
    return b"AutoRobot".ljust(80, b"\0") + np.uint32(len(tri)).tobytes() + rec.tobytes()


def mass_properties(solid: m3.Manifold, mass_g: float) -> tuple[np.ndarray, np.ndarray]:
    """Centre of mass (mm) and inertia tensor about it (g mm2) at uniform density."""
    v, f = mesh_arrays(solid)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    vol6 = np.einsum("ij,ij->i", a, np.cross(b, c))
    vol = vol6.sum() / 6
    com = ((a + b + c) / 4 * (vol6 / 6)[:, None]).sum(0) / vol
    a, b, c = a - com, b - com, c - com
    vol6 = np.einsum("ij,ij->i", a, np.cross(b, c))
    cov = np.zeros((3, 3))
    for p in (a, b, c):
        for q in (a, b, c):
            cov += np.einsum("i,ij,ik->jk", vol6, p, q) * (2 if p is q else 1)
    cov = cov / 120 / vol * mass_g
    return com, np.trace(cov) * np.eye(3) - cov

