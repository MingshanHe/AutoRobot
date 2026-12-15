# This part runs inside Fusion; a line DATA = '...' is prepended.
# Rules: touch only an empty document or one with the AutoRobot marker; put each version in a new component, hide old versions but never delete them; do not save the document.
import json
import os

import adsk.core
import adsk.fusion

TAG = ("AutoRobot", "doc")


def cm(v):
    return v / 10.0


def matrix(m):
    o = adsk.core.Matrix3D.create()
    for r in range(3):
        for c in range(4):
            o.setCell(r, c, cm(m[r][c]) if c == 3 else m[r][c])
    return o


def document():
    app = adsk.core.Application.get()
    des = adsk.fusion.Design.cast(app.activeProduct)
    if des is None:
        raise RuntimeError("The active Fusion document is not a design. Create a new blank design")
    root = des.rootComponent
    if des.attributes.itemByName(*TAG) is None:
        if root.occurrences.count or root.bRepBodies.count or root.sketches.count:
            raise RuntimeError("The current document already has other content, so it was left alone. Create a new blank design and try again")
        des.attributes.add(TAG[0], TAG[1], "1")
    if des.designType != adsk.fusion.DesignTypes.ParametricDesignType:
        raise RuntimeError("Design history is off in the current document. Create a new design with a timeline")
    return app, des, root


def draw(sk, frame, outline):
    def pt(x, y):
        p = adsk.core.Point3D.create(*[cm(frame[r][0] * x + frame[r][1] * y + frame[r][3]) for r in range(3)])
        return sk.modelToSketchSpace(p)
    cur = sk.sketchCurves
    if outline[0][0] == "c":
        _, x, y, r = outline[0]
        cur.sketchCircles.addByCenterRadius(pt(x, y), cm(r))
        return
    first = prev = None
    for i, s in enumerate(outline):
        a = prev.endSketchPoint if prev else pt(s[1], s[2])
        b = first.startSketchPoint if i == len(outline) - 1 else pt(s[-2], s[-1])
        prev = cur.sketchLines.addByTwoPoints(a, b) if s[0] == "l" else cur.sketchArcs.addByThreePoints(a, pt(s[3], s[4]), b)
        # Fusion may swap the start and end of a three-point arc; continue from the end not yet used
        first = first or prev
        if s[0] == "a" and prev.endSketchPoint.geometry.distanceTo(a.geometry) < 1e-5:
            prev = Flipped(prev)


class Flipped:
    def __init__(self, c):
        self.startSketchPoint, self.endSketchPoint = c.endSketchPoint, c.startSketchPoint


def extrude(comp, step, is_first):
    f = step["frame"]
    helper = comp.sketches.add(comp.xYConstructionPlane)
    helper.name = step["id"] + " datum"
    pts = []
    for dx, dy in ((0, 0), (1, 0), (0, 1)):
        pts.append(helper.sketchPoints.add(adsk.core.Point3D.create(*[cm(f[r][3] + 10 * (f[r][0] * dx + f[r][1] * dy)) for r in range(3)])))
    pi = comp.constructionPlanes.createInput()
    pi.setByThreePoints(*pts)
    plane = comp.constructionPlanes.add(pi)
    plane.name = step["id"] + " plane"
    plane.isLightBulbOn = False
    helper.isLightBulbOn = False
    sk = comp.sketches.add(plane)
    sk.name = step["id"]
    for o in step["outlines"]:
        draw(sk, f, o)
    profs = adsk.core.ObjectCollection.create()
    for i in range(sk.profiles.count):
        profs.add(sk.profiles.item(i))
    if not profs.count:
        raise RuntimeError("The sketch of feature %s has no closed profile" % step["id"])
    ops = adsk.fusion.FeatureOperations
    op = ops.CutFeatureOperation if step["cut"] else ops.NewBodyFeatureOperation if is_first else ops.JoinFeatureOperation
    ex = comp.features.extrudeFeatures
    ei = ex.createInput(profs, op)
    # the normal of a plane defined by three points may point either way; extrude according to the sketch's actual normal
    n = sk.xDirection.crossProduct(sk.yDirection)
    along = n.x * f[0][2] + n.y * f[1][2] + n.z * f[2][2]
    up = (along > 0) == (step["depth"] > 0)
    dirs = adsk.fusion.ExtentDirections
    ei.setOneSideExtent(adsk.fusion.DistanceExtentDefinition.create(adsk.core.ValueInput.createByReal(cm(abs(step["depth"])))),
                        dirs.PositiveExtentDirection if up else dirs.NegativeExtentDirection)
    if not is_first:
        ei.participantBodies = [comp.bRepBodies.item(i) for i in range(comp.bRepBodies.count)]
    feat = ex.add(ei)
    feat.name = step["id"]
    return feat


def run(_context: str):
    data = json.loads(DATA)  # noqa: F821
    app, des, root = document()
    for i in range(root.occurrences.count):
        root.occurrences.item(i).isLightBulbOn = False
    top = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    top.component.name = data["label"]
    made, parts, problems = {}, {}, []
    for o in data["occs"]:
        m = matrix(o["pose"])
        if o["comp"] in made:
            top.component.occurrences.addExistingComponent(made[o["comp"]], m)
            continue
        c = data["comps"][o["comp"]]
        comp = top.component.occurrences.addNewComponent(m).component
        comp.name = c["title"]
        made[o["comp"]] = comp
        for k, s in enumerate(c["steps"]):
            feat = extrude(comp, s, k == 0)
            if feat.healthState != adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState:
                problems.append("%s / %s: %s" % (c["title"], s["id"], feat.errorOrWarningMessage))
        if c["own"]:
            bodies = [comp.bRepBodies.item(i) for i in range(comp.bRepBodies.count)]
            b = bodies[0].boundingBox
            parts[o["comp"]] = {"bodies": len(bodies), "volume": sum(x.volume for x in bodies) * 1000,
                                "bbox": [[b.minPoint.x * 10, b.minPoint.y * 10, b.minPoint.z * 10], [b.maxPoint.x * 10, b.maxPoint.y * 10, b.maxPoint.z * 10]]}
    out, em, files = data["out"], des.exportManager, []
    os.makedirs(out + "/fusion", exist_ok=True)
    for key, p in parts.items():
        fn = out + "/fusion/" + key + ".stl"
        opt = em.createSTLExportOptions(made[key].bRepBodies.item(0), fn)
        opt.isBinaryFormat = True
        opt.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementHigh
        em.execute(opt)
        files.append("fusion/" + key + ".stl")
    for ext, fn in (("step", em.createSTEPExportOptions), ("f3d", em.createFusionArchiveExportOptions)):
        em.execute(fn(out + "/fusion/assembly." + ext, top.component))
        files.append("fusion/assembly." + ext)
    app.activeViewport.fit()
    print("RESULT " + json.dumps({"parts": parts, "problems": problems, "files": files, "document": app.activeDocument.name}))
