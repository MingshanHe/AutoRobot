"""A simulated adsk that implements only what _in_fusion.py uses. Geometry is computed with manifold.

It is deliberately badly behaved: the normal of a plane from three points and the x axis of a sketch both differ from what one would expect, and a three-point arc is
always turned counter-clockwise (its start and end points swap), because the real Fusion does exactly that. It cannot prove that the script runs in Fusion.
It only proves that the derivation of coordinates and directions is right.
"""
from __future__ import annotations

import io
import math
import sys
from contextlib import redirect_stdout
from types import ModuleType, SimpleNamespace

import manifold3d as m3
import numpy as np


class V3:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    @staticmethod
    def create(x=0.0, y=0.0, z=0.0):
        return V3(x, y, z)

    @property
    def a(self):
        return np.array([self.x, self.y, self.z])

    def crossProduct(self, o):
        return V3(*np.cross(self.a, o.a))

    def distanceTo(self, o):
        return float(np.linalg.norm(self.a - o.a))


class Matrix3D:
    def __init__(self):
        self.m = np.eye(4)

    @staticmethod
    def create():
        return Matrix3D()

    def setCell(self, r, c, v):
        self.m[r, c] = v


class Coll(list):
    @staticmethod
    def create():
        return Coll()

    count = property(len)

    def item(self, i):
        return self[i]

    def add(self, x):
        self.append(x)


class SketchPoint:
    def __init__(self, g):
        self.geometry = g


class Curve:
    def __init__(self, a, b, pts):
        self.startSketchPoint, self.endSketchPoint, self.pts = a, b, pts


def _sp(p):
    return p if isinstance(p, SketchPoint) else SketchPoint(p)


class Sketch:
    def __init__(self, o, x, y):
        self.o, self.x, self.y, self.n = o, x, y, np.cross(x, y)
        self.name, self.isLightBulbOn = "", True
        self.curves, self.circles = [], []
        self.sketchPoints = SimpleNamespace(add=self._point)
        self.sketchCurves = SimpleNamespace(sketchCircles=SimpleNamespace(addByCenterRadius=self._circle), sketchLines=SimpleNamespace(addByTwoPoints=self._line),
                                            sketchArcs=SimpleNamespace(addByThreePoints=self._arc))

    xDirection = property(lambda s: V3(*s.x))
    yDirection = property(lambda s: V3(*s.y))

    def modelToSketchSpace(self, p):
        d = p.a - self.o
        return V3(d @ self.x, d @ self.y, d @ self.n)

    def world(self, p):
        return self.o + self.x * p.x + self.y * p.y + self.n * p.z

    def _point(self, p):
        return SketchPoint(p)

    def _circle(self, c, r):
        assert abs(c.z) < 1e-6, "A sketch point is not on the sketch plane"
        self.circles.append([(c.x + r * math.cos(t), c.y + r * math.sin(t)) for t in np.linspace(0, 2 * np.pi, 128, endpoint=False)])

    def _line(self, a, b):
        a, b = _sp(a), _sp(b)
        self.curves.append(Curve(a, b, [a.geometry]))
        return self.curves[-1]

    def _arc(self, a, mid, b):
        a, b = _sp(a), _sp(b)
        p, q, r = (np.array([g.x, g.y]) for g in (a.geometry, mid, b.geometry))
        m = 2 * np.array([q - p, r - p])
        c = np.linalg.solve(m, np.array([q @ q - p @ p, r @ r - p @ p]))
        ang = [math.atan2(*(v - c)[::-1]) for v in (p, q, r)]
        ccw = (ang[1] - ang[0]) % (2 * np.pi) < (ang[2] - ang[0]) % (2 * np.pi)
        sweep = (ang[2] - ang[0]) % (2 * np.pi) if ccw else -((ang[0] - ang[2]) % (2 * np.pi))
        rad = np.linalg.norm(p - c)
        cv = Curve(*((a, b) if ccw else (b, a)), [V3(*(c + rad * np.array([math.cos(ang[0] + sweep * t), math.sin(ang[0] + sweep * t)]))) for t in np.linspace(0, 1, 24, endpoint=False)])
        cv.path = (a, b)
        self.curves.append(cv)
        return cv

    @property
    def profiles(self):
        out = Coll(self.circles)
        if self.curves:                 # closed only if the curves connect one after the other
            ends = [getattr(c, "path", (c.startSketchPoint, c.endSketchPoint)) for c in self.curves]
            if all(ends[i][1] is ends[(i + 1) % len(ends)][0] for i in range(len(ends))):
                out.append([(p.x, p.y) for c in self.curves for p in c.pts])
        return out


class Body:
    def __init__(self, s):
        self.s = s

    volume = property(lambda b: b.s.volume())

    @property
    def boundingBox(self):
        b = self.s.bounding_box()
        return SimpleNamespace(minPoint=V3(*b[:3]), maxPoint=V3(*b[3:]))


    @property
    def meshManager(self):
        """Like the real one, every triangle gets its own nodes: nothing is shared along an edge."""
        g = self.s.to_mesh64()
        v, f = np.asarray(g.vert_properties)[:, :3], np.asarray(g.tri_verts).reshape(-1, 3)
        mesh = SimpleNamespace(nodeCoordinatesAsDouble=v[f].reshape(-1).tolist(), nodeIndices=list(range(3 * len(f))))
        return SimpleNamespace(createMeshCalculator=lambda: SimpleNamespace(setQuality=lambda q: None, calculate=lambda: mesh))


class TempBRep:
    """TemporaryBRepManager: bodies that are in no document. Lengths are cm. Booleans and transforms change their first argument, as in Fusion."""
    @staticmethod
    def get():
        return TempBRep()

    def createBox(self, o):
        t = np.eye(4)
        t[:3, 0], t[:3, 1], t[:3, 2], t[:3, 3] = o.l.a, o.w.a, np.cross(o.l.a, o.w.a), o.c.a
        return Body(m3.Manifold.cube([o.length, o.width, o.height], True).transform(t[:3, :]))

    def createCylinderOrCone(self, p1, r1, p2, r2):
        z = p2.a - p1.a
        h = float(np.linalg.norm(z))
        z = z / h
        x = np.cross([0, 1, 0], z) if abs(z[1]) < 0.9 else np.cross([1, 0, 0], z)
        x = x / np.linalg.norm(x)
        t = np.eye(4)
        t[:3, 0], t[:3, 1], t[:3, 2], t[:3, 3] = x, np.cross(z, x), z, p1.a
        return Body(m3.Manifold.cylinder(h, r1, r2, 96).transform(t[:3, :]))

    def copy(self, b):
        return Body(b.s)

    def transform(self, b, m):
        b.s = b.s.transform(m.m[:3, :])
        return True

    def booleanOperation(self, a, b, op):
        a.s = a.s + b.s if op == "union" else a.s - b.s if op == "difference" else a.s ^ b.s
        return True


class Component:
    def __init__(self):
        self.name = ""
        self.xYConstructionPlane = (np.zeros(3), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]))
        self.bRepBodies, self.sketches = Coll(), Coll()
        self.sketches.add = self._sketch
        self.constructionPlanes = SimpleNamespace(createInput=lambda: SimpleNamespace(setByThreePoints=self._three), add=lambda _: self._plane)
        self.features = SimpleNamespace(extrudeFeatures=SimpleNamespace(createInput=self._input, add=self._extrude))
        self.occurrences = Coll()
        self.occurrences.addNewComponent = lambda m: self._occ(Component(), m)
        self.occurrences.addExistingComponent = self._occ
        self.log = []

    def _occ(self, c, m):
        o = SimpleNamespace(component=c, isLightBulbOn=True, m=m.m)
        self.occurrences.append(o)
        return o

    def _three(self, a, b, c):
        p, q, r = (s.geometry.a for s in (a, b, c))
        n = np.cross(q - p, r - p)
        n = n / np.linalg.norm(n) * (-1 if len(self.log) % 2 else 1)          # the normal is not guaranteed
        x = (q - p) / np.linalg.norm(q - p)
        y = np.cross(n, x)
        x, y = x * 0.6 + y * 0.8, y * 0.6 - x * 0.8                           # nor is the direction of the x axis
        self._plane = SimpleNamespace(v=(q, x, y), name="", isLightBulbOn=True)

    def _sketch(self, plane):
        s = Sketch(*(plane if isinstance(plane, tuple) else plane.v))
        self.sketches.append(s)
        return s

    def _input(self, profs, op):
        i = SimpleNamespace(profs=profs, op=op, sk=self.sketches[-1], participantBodies=None)
        i.setOneSideExtent = lambda e, d: i.__dict__.update(dist=e, dir=d)
        return i

    def _extrude(self, i):
        solids = [m3.CrossSection([poly if _area(poly) > 0 else poly[::-1]]).extrude(i.dist) for poly in i.profs]
        s = m3.Manifold.batch_boolean(solids, m3.OpType.Add) if len(solids) > 1 else solids[0]
        if i.dir == "neg":
            s = s.translate([0, 0, -i.dist])
        k = i.sk
        s = s.transform(np.column_stack([k.x, k.y, k.n, k.o]))
        if i.op == "new":
            self.bRepBodies.append(Body(s))
        else:
            b = self.bRepBodies[0]
            b.s = b.s + s if i.op == "join" else b.s - s
        self.log.append(i.op)
        return SimpleNamespace(name="", healthState=0, errorOrWarningMessage="")


def _area(p):
    p = np.array(p)
    return float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]) / 2)


class FakeFusion:
    def __init__(self):
        self.root = Component()
        self.tags = {}
        self.exports = []
        ex = lambda kind: lambda *a: SimpleNamespace(kind=kind, args=a)  # noqa: E731
        self.design = SimpleNamespace(rootComponent=self.root, designType=1, attributes=SimpleNamespace(itemByName=lambda a, b: self.tags.get((a, b)), add=lambda a, b, v: self.tags.update({(a, b): v})),
                                      exportManager=SimpleNamespace(createSTLExportOptions=ex("stl"), createSTEPExportOptions=ex("step"), createFusionArchiveExportOptions=ex("f3d"), execute=self._export))
        self.app = SimpleNamespace(activeProduct=self.design, activeDocument=SimpleNamespace(name="Untitled"), activeViewport=SimpleNamespace(fit=lambda: True))

    def _export(self, o):
        path = o.args[1] if o.kind == "stl" else o.args[0]
        self.exports.append(path)
        with open(path, "wb") as f:
            f.write(b"fake " + o.kind.encode())

    def run(self, script: str) -> str:
        core, fus, pkg = ModuleType("adsk.core"), ModuleType("adsk.fusion"), ModuleType("adsk")
        core.Application = SimpleNamespace(get=lambda: self.app)
        core.Point3D, core.Vector3D, core.Matrix3D, core.ObjectCollection = V3, V3, Matrix3D, Coll
        core.ValueInput = SimpleNamespace(createByReal=float)
        fus.Design = SimpleNamespace(cast=lambda x: x)
        fus.DesignTypes = SimpleNamespace(ParametricDesignType=1)
        fus.FeatureOperations = SimpleNamespace(CutFeatureOperation="cut", NewBodyFeatureOperation="new", JoinFeatureOperation="join")
        fus.ExtentDirections = SimpleNamespace(PositiveExtentDirection="pos", NegativeExtentDirection="neg")
        fus.DistanceExtentDefinition = SimpleNamespace(create=lambda v: v)
        fus.FeatureHealthStates = SimpleNamespace(HealthyFeatureHealthState=0)
        fus.MeshRefinementSettings = SimpleNamespace(MeshRefinementHigh=0)
        core.OrientedBoundingBox3D = SimpleNamespace(create=lambda c, l, w, length, width, height: SimpleNamespace(c=c, l=l, w=w, length=length, width=width, height=height))
        fus.TemporaryBRepManager = TempBRep
        fus.BRepBody = SimpleNamespace(cast=lambda x: x if isinstance(x, Body) else None)
        fus.BooleanTypes = SimpleNamespace(UnionBooleanType="union", DifferenceBooleanType="difference", IntersectionBooleanType="intersection")
        fus.TriangleMeshQualityOptions = SimpleNamespace(HighQualityTriangleMesh=0)
        pkg.core, pkg.fusion = core, fus
        old = {k: sys.modules.get(k) for k in ("adsk", "adsk.core", "adsk.fusion")}
        sys.modules.update({"adsk": pkg, "adsk.core": core, "adsk.fusion": fus})
        out = io.StringIO()
        try:
            ns: dict = {}
            exec(compile(script, "in_fusion", "exec"), ns)
            with redirect_stdout(out):
                ns["run"]("")
        finally:
            for k, v in old.items():
                sys.modules.pop(k) if v is None else sys.modules.update({k: v})
        return out.getvalue()
