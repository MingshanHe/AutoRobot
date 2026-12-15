# The part kit: what a part script can call. Plain Python without numpy, because the same text runs inside Fusion and in the built-in kernel.
# It sits behind one of the kit_<tool>.py files, which give the eight primitives:
#   _box(sx, sy, sz)  centred in x and y, from z = 0 up        _cyl(d, h)  axis +z, from z = 0 up
#   _xform(b, m)      m: 12 numbers, a 3x4 matrix by rows, mm   _bool(a, b, op)  op: "+", "-", "&"
#   _volume(b) mm3    _bbox(b) (x0, y0, z0, x1, y1, z1) mm      _mesh(b) -> (points, triangles)      _is_solid(x)
# None of them changes its arguments. Lengths are mm, angles degrees. Frames follow the design format:
# origin `at`, axis `z`, direction `x`; when x is left out it is world x, or world y when z is close to world x.
import json
import math
import struct
import traceback

_FRAMES = {}
_OUT = {}
_OVER = 0.02            # a cut goes this far past the face, so no skin is left


def _norm(v, what):
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-9:
        raise ValueError("The %s of the frame has zero length" % what)
    return [c / n for c in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _frame(at=(0, 0, 0), z=(0, 0, 1), x=None):
    z = _norm([float(c) for c in z], "z axis")
    if x is None:
        x = [1.0, 0.0, 0.0] if abs(z[0]) < 0.9 else [0.0, 1.0, 0.0]
    d = sum(a * b for a, b in zip(x, z))
    x = [float(a) - b * d for a, b in zip(x, z)]
    if math.sqrt(sum(c * c for c in x)) < 1e-6:
        raise ValueError("The x and z axes of the frame are parallel")
    x = _norm(x, "x axis")
    y = _cross(z, x)
    return [x[0], y[0], z[0], float(at[0]), x[1], y[1], z[1], float(at[1]), x[2], y[2], z[2], float(at[2])]


def _mul(a, b):
    """a after b, both 3x4 by rows."""
    out = []
    for r in range(3):
        for c in range(4):
            out.append(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(3)) + (a[r * 4 + 3] if c == 3 else 0.0))
    return out


def _solid(b, what="body"):
    if not _is_solid(b):
        raise TypeError("%s must be a solid made with box, cyl, bar or a tool function, got %s" % (what, type(b).__name__))
    return b


def _pos(name, v):
    v = float(v)
    if not v > 0:
        raise ValueError("%s must be greater than 0, got %g" % (name, v))
    return v


def _put(b, at, z, x):
    if tuple(at) == (0, 0, 0) and tuple(z) == (0, 0, 1) and x is None:
        return b
    return _xform(b, _frame(at, z, x))


def box(sx, sy, sz, at=(0, 0, 0), z=(0, 0, 1), x=None):
    """A box, centred in x and y, its bottom face at `at`, growing along z."""
    return _put(_box(_pos("sx", sx), _pos("sy", sy), _pos("sz", sz)), at, z, x)


def cyl(d, h, at=(0, 0, 0), z=(0, 0, 1), x=None):
    """A cylinder of diameter d, the centre of its bottom face at `at`, height h along z."""
    return _put(_cyl(_pos("d", d), _pos("h", h)), at, z, x)


def bar(length, width, thickness, at=(0, 0, 0), z=(0, 0, 1), x=None):
    """A link with two round ends: from `at` along x to `length`, thickness along z."""
    length, width, thickness = _pos("length", length), _pos("width", width), _pos("thickness", thickness)
    b = _xform(_box(length, width, thickness), [1, 0, 0, length / 2, 0, 1, 0, 0, 0, 0, 1, 0])
    end = _cyl(width, thickness)
    b = _bool(_bool(b, end, "+"), _xform(end, [1, 0, 0, length, 0, 1, 0, 0, 0, 0, 1, 0]), "+")
    return _put(b, at, z, x)


def move(b, dx=0.0, dy=0.0, dz=0.0):
    return _xform(_solid(b), [1, 0, 0, float(dx), 0, 1, 0, float(dy), 0, 0, 1, float(dz)])


def turn(b, deg, axis=(0, 0, 1), about=(0, 0, 0)):
    """Turn by deg degrees about the line through `about` along `axis`, counter-clockwise seen against the axis."""
    u = _norm([float(c) for c in axis], "axis")
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    r = [[c + u[0] * u[0] * (1 - c), u[0] * u[1] * (1 - c) - u[2] * s, u[0] * u[2] * (1 - c) + u[1] * s],
         [u[1] * u[0] * (1 - c) + u[2] * s, c + u[1] * u[1] * (1 - c), u[1] * u[2] * (1 - c) - u[0] * s],
         [u[2] * u[0] * (1 - c) - u[1] * s, u[2] * u[1] * (1 - c) + u[0] * s, c + u[2] * u[2] * (1 - c)]]
    o = [float(v) for v in about]
    m = []
    for i in range(3):
        m += r[i] + [o[i] - sum(r[i][k] * o[k] for k in range(3))]
    return _xform(_solid(b), m)


def place(b, at=(0, 0, 0), z=(0, 0, 1), x=None):
    """Move a solid drawn around the origin into a frame."""
    return _xform(_solid(b), _frame(at, z, x))


def join(a, *more):
    for b in more:
        a = _bool(_solid(a), _solid(b), "+")
    return a


def cut(a, *more):
    for b in more:
        a = _bool(_solid(a), _solid(b), "-")
    return a


def common(a, *more):
    for b in more:
        a = _bool(_solid(a), _solid(b), "&")
    return a


def volume(b):
    return _volume(_solid(b))


def bbox(b):
    """(x0, y0, z0, x1, y1, z1) in mm."""
    return tuple(round(v, 3) for v in _bbox(_solid(b)))


def _screw(size):
    if size not in SCREWS:
        raise ValueError("The library has no %s screw. Available: %s" % (size, ", ".join(sorted(SCREWS))))
    return SCREWS[size]


def hole_d(d=None, screw=None, fit="exact"):
    """The diameter to draw so that the printed hole has the wanted fit. The printer's correction is added here."""
    comp = float(RULES.get("hole_compensation", 0))
    if fit == "exact":
        return _pos("d", d)
    if fit == "slide":
        return _pos("d", d) + 2 * float(RULES.get("clearance_slide", 0)) + comp
    if fit == "press":
        return _pos("d", d) - float(RULES.get("clearance_press", 0)) + comp
    keys = {"screw_clear": "clear_d", "screw_tap": "tap_plastic_d", "insert": "insert_hole_d"}
    if fit not in keys:
        raise ValueError("fit must be exact, slide, press, screw_clear, screw_tap or insert, got %r" % (fit,))
    if not screw:
        raise ValueError("fit=%s needs a screw, for example screw='M2.5'" % fit)
    return float(_screw(screw)[keys[fit]]) + comp


def hole(b, at, depth, z=(0, 0, 1), d=None, screw=None, fit="exact"):
    """Cut a round hole from `at` along -z to `depth`. On an interface z points out of the part, so the hole goes in."""
    depth = _pos("depth", depth)
    tool = _xform(_cyl(hole_d(d, screw, fit), depth + _OVER), _mul(_frame(at, z), [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, -depth]))
    return _bool(_solid(b), tool, "-")


def mount(b, ref, at, depth, z=(0, 0, 1), x=None):
    """Cut the screw pattern of a library interface, plus its centre relief. ref is 'library id:interface'.
    at, z and x are the frame of this part's own interface that mates with it."""
    if ref not in PATTERNS:
        raise ValueError("The library has no interface %r with screw holes. With holes: %s" % (ref, ", ".join(sorted(PATTERNS)) or "none"))
    pat, f, depth = PATTERNS[ref], _frame(at, z, x), _pos("depth", depth)
    d = float(_screw(pat["screw"])["clear_d"]) + float(RULES.get("hole_compensation", 0))
    for u, v in pat["at"]:
        tool = _xform(_cyl(d, depth + _OVER), _mul(f, [1, 0, 0, u, 0, 1, 0, -v, 0, 0, 1, -depth]))     # the two faces look at each other, so y flips
        b = _bool(_solid(b), tool, "-")
    if pat.get("center_relief_d", 0) > 0:
        tool = _xform(_cyl(float(pat["center_relief_d"]) + float(RULES.get("hole_compensation", 0)), depth + _OVER), _mul(f, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, -depth]))
        b = _bool(b, tool, "-")
    return b


def interface(name, at, z=(0, 0, 1), x=None):
    """Name a mating face of the part: origin on the face, z pointing out of the part."""
    if not isinstance(name, str) or not name or "." in name:
        raise ValueError("An interface needs a name without a dot")
    _frame(at, z, x)
    _FRAMES[name] = {"at": [float(c) for c in at], "z": [float(c) for c in z], **({"x": [float(c) for c in x]} if x is not None else {})}


def done(b, up="auto"):
    """Hand the finished part over. Call it once, at the end."""
    if up not in ("auto", "+x", "-x", "+y", "-y", "+z", "-z"):
        raise ValueError("up must be auto or one of +x -x +y -y +z -z")
    _OUT["body"], _OUT["up"] = _solid(b, "The part"), up


def _write_stl(path, pts, tris):
    with open(path, "wb") as f:
        f.write(b"AutoRobot part, mm".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        for i, j, k in tris:
            a, b, c = pts[i], pts[j], pts[k]
            n = _cross([b[0] - a[0], b[1] - a[1], b[2] - a[2]], [c[0] - a[0], c[1] - a[1], c[2] - a[2]])
            ln = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) or 1.0
            f.write(struct.pack("<12fH", n[0] / ln, n[1] / ln, n[2] / ln, a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2], 0))


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in _MODULES:
        raise ImportError("import %s is not allowed in a part script" % name)
    return __import__(name, globals, locals, fromlist, level)


_SAFE = ("abs all any bool dict enumerate filter float int isinstance len list map max min print range repr reversed round set sorted str sum tuple zip "
         "True False None ArithmeticError Exception IndexError KeyError RuntimeError TypeError ValueError ZeroDivisionError").split()


def _ar_main():
    import builtins
    space = {n: getattr(builtins, n) for n in _SAFE}
    space["__import__"] = _import
    ns = {"__builtins__": space, "__name__": "part", "math": math}
    for f in (box, cyl, bar, move, turn, place, join, cut, common, volume, bbox, hole_d, hole, mount, interface, done):
        ns[f.__name__] = f
    ns.update(_NATIVE)
    try:
        exec(compile(SRC, "part.py", "exec"), ns)
        if "body" not in _OUT:
            raise RuntimeError("The script ended without done(body)")
        b = _OUT["body"]
        v = _volume(b)
        if not v > 1e-6:
            raise RuntimeError("The part is empty: its volume is 0")
        pts, tris = _mesh(b)
        _write_stl(OUT, pts, tris)
        print("AR_RESULT " + json.dumps({"volume_mm3": round(v, 2), "bbox": [round(c, 3) for c in _bbox(b)], "interfaces": _FRAMES, "up": _OUT["up"], "triangles": len(tris)}))
    except BaseException as e:      # also SystemExit: nothing a script does may end the host
        line = getattr(e, "lineno", None) if isinstance(e, SyntaxError) else None
        for fr in traceback.extract_tb(e.__traceback__):
            if fr.filename == "part.py":
                line = fr.lineno
        print("AR_ERROR " + json.dumps({"type": type(e).__name__, "message": str(e)[:1500], "line": line}))
