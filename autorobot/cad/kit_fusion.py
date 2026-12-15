# Autodesk Fusion behind the part kit. Only temporary bodies are made (TemporaryBRepManager): nothing is added to a document,
# nothing is saved, and the timeline does not grow. Fusion works in cm; this file converts.
#
# Run in the real program on 2026-12-15 (scripts/fusion_smoke.py): boxes, cylinders, transforms, booleans and the mesh of a temporary body
# gave the same part as the built-in kernel, within 0.1 % of the volume. Nothing else of Fusion's API has been tried through this file.
import adsk.core
import adsk.fusion

_tb = adsk.fusion.TemporaryBRepManager.get()
_P3, _V3, _CM = adsk.core.Point3D.create, adsk.core.Vector3D.create, 0.1
_OPS = {"+": adsk.fusion.BooleanTypes.UnionBooleanType, "-": adsk.fusion.BooleanTypes.DifferenceBooleanType, "&": adsk.fusion.BooleanTypes.IntersectionBooleanType}
_MODULES = ("math", "adsk")
_NATIVE = {"adsk": adsk, "tb": _tb}      # a script may also use Fusion's own modelling calls on temporary bodies


def _is_solid(x):
    try:
        return adsk.fusion.BRepBody.cast(x) is not None
    except Exception:           # cast refuses what is not a Fusion object at all
        return False


def _box(sx, sy, sz):
    return _tb.createBox(adsk.core.OrientedBoundingBox3D.create(_P3(0, 0, sz / 2 * _CM), _V3(1, 0, 0), _V3(0, 1, 0), sx * _CM, sy * _CM, sz * _CM))


def _cyl(d, h):
    return _tb.createCylinderOrCone(_P3(0, 0, 0), d / 2 * _CM, _P3(0, 0, h * _CM), d / 2 * _CM)


def _xform(b, m):
    t = adsk.core.Matrix3D.create()
    for r in range(3):
        for c in range(3):
            t.setCell(r, c, float(m[r * 4 + c]))
        t.setCell(r, 3, float(m[r * 4 + 3]) * _CM)
    out = _tb.copy(b)
    _tb.transform(out, t)
    return out


def _bool(a, b, op):
    out = _tb.copy(a)
    _tb.booleanOperation(out, b, _OPS[op])
    return out


def _volume(b):
    return b.volume * 1000.0


def _bbox(b):
    bb = b.boundingBox
    return (bb.minPoint.x * 10, bb.minPoint.y * 10, bb.minPoint.z * 10, bb.maxPoint.x * 10, bb.maxPoint.y * 10, bb.maxPoint.z * 10)


def _mesh(b):
    calc = b.meshManager.createMeshCalculator()
    calc.setQuality(adsk.fusion.TriangleMeshQualityOptions.HighQualityTriangleMesh)
    mesh = calc.calculate()
    c, i = mesh.nodeCoordinatesAsDouble, mesh.nodeIndices
    return [(c[k] * 10, c[k + 1] * 10, c[k + 2] * 10) for k in range(0, len(c), 3)], [(i[k], i[k + 1], i[k + 2]) for k in range(0, len(i), 3)]
