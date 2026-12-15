# The built-in kernel behind the part kit. Runs in a separate Python process.
import manifold3d as _m3
import numpy as _np

_MODULES = ("math",)
_NATIVE = {"m3": _m3}           # a script may also use the kernel directly: hulls, extrusions, revolves


def _is_solid(x):
    return isinstance(x, _m3.Manifold)


def _box(sx, sy, sz):
    return _m3.Manifold.cube([sx, sy, sz]).translate([-sx / 2, -sy / 2, 0])


def _cyl(d, h):
    return _m3.Manifold.cylinder(h, d / 2, d / 2, int(min(96, max(32, round(d * 4)))))      # as many sides as the feature-built parts


def _xform(b, m):
    return b.transform(_np.array(m, float).reshape(3, 4))


def _bool(a, b, op):
    out = a + b if op == "+" else a - b if op == "-" else a ^ b
    if out.status() != _m3.Error.NoError:
        raise RuntimeError("The boolean operation failed: %s" % out.status())
    return out


def _volume(b):
    return float(b.volume())


def _bbox(b):
    return tuple(float(c) for c in b.bounding_box())


def _mesh(b):
    g = b.to_mesh64()
    return _np.asarray(g.vert_properties)[:, :3].tolist(), _np.asarray(g.tri_verts).reshape(-1, 3).tolist()
