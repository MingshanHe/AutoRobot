"""Assembly and kinematics: turns the IR connections into a kinematic tree, plus closed-chain constraints.

- fixed connections merge instances into a rigid body; revolute connections join rigid bodies.
- A cycle in the connection graph is a closed chain. The spanning tree prefers fixed and active joints; the remaining passive joints become closure constraints, solved by least squares.
"""
from __future__ import annotations

from dataclasses import dataclass

import manifold3d as m3
import numpy as np
from scipy.optimize import least_squares

from ..ir import Connection, Design, IRError, evaluate, split_ref
from ..library import LibPart, load_library
from .build import Body, build_all, build_lib
from .frames import FLIP, apply, inv, rot_z, trans
from ..msg import msg


@dataclass
class Joint:
    id: str
    conn: Connection
    a: str
    b: str
    fa: np.ndarray            # interface frame (in each part's own coordinates)
    fb: np.ndarray
    angle: float
    gap: float
    limits: tuple[float, float] | None
    guess: float

    def rel(self, q: float = 0.0) -> np.ndarray:
        """Pose of b relative to a. q in deg."""
        return self.fa @ trans(0, 0, self.gap) @ rot_z(self.angle + q) @ FLIP @ inv(self.fb)


@dataclass
class Edge:
    joint: Joint
    parent: str
    child: str
    forward: bool             # True: a is the parent

    def rel(self, q: float = 0.0) -> np.ndarray:
        t = self.joint.rel(q)
        return t if self.forward else inv(t)


class Assembly:
    def __init__(self, design: Design, rules: dict | None = None, ground: str | None = None):
        self.design = design
        self.env = design.env()
        self.rules = rules or {}
        self.parts: dict[str, Body] = build_all(design, rules)
        lib = load_library()
        self.bodies: dict[str, Body] = {}
        self.lib: dict[str, LibPart] = {}
        for iid, inst in design.instances.items():
            if inst.part:
                if inst.part not in self.parts:
                    raise IRError(msg("Instance {} refers to part {}, which does not exist", iid, repr(inst.part)), {"instance": iid})
                self.bodies[iid] = self.parts[inst.part]
            else:
                if inst.lib not in lib:
                    raise IRError(msg("Instance {} refers to {}, which is not in the library", iid, repr(inst.lib)), {"instance": iid})
                self.lib[iid] = lib[inst.lib]
                self.bodies[iid] = build_lib(lib[inst.lib])
        if not self.bodies:
            raise IRError("The design has no instances yet")
        self.joints = {cid: self._joint(cid, c) for cid, c in design.connections.items()}
        for j in self.joints.values():
            act = j.conn.actuator
            if act is None:
                continue
            if act not in self.lib or not self.lib[act].is_actuator:
                raise IRError(msg("actuator={1} in connection {0} is not a servo or motor instance", j.id, repr(act)), {"connection": j.id})
            if act not in (j.a, j.b):
                raise IRError(msg("Servo {1} of connection {0} is not at either end of it", j.id, act), {"connection": j.id})
            side = split_ref(j.conn.a if j.a == act else j.conn.b)[1]
            if not self.lib[act].interfaces[side].rotates:
                raise IRError(msg("Connection {} must attach to the output interface of servo {}, but it attaches to {}", j.id, act, side), {"connection": j.id})
        used: dict[str, str] = {}
        for j in self.joints.values():
            if j.conn.actuator:
                if j.conn.actuator in used:
                    raise IRError(msg("Servo {} drives both {} and {}", j.conn.actuator, used[j.conn.actuator], j.id), {"connection": j.id})
                used[j.conn.actuator] = j.id
        self.ground_ref = ground
        self.root, self.root_pose = self._root(ground)
        self._tree()

    # ------------------------------------------------------------ construction
    def frame(self, ref: str) -> tuple[str, np.ndarray]:
        iid, iface = split_ref(ref)
        if iid not in self.bodies:
            raise IRError(msg("{}: no instance {}", repr(ref), repr(iid)), {"ref": ref})
        fr = self.bodies[iid].frames
        if iface not in fr:
            raise IRError(msg("{}: {} has no interface {}. It has: {}", repr(ref), iid, repr(iface), ', '.join(fr) or "none"), {"ref": ref, "instance": iid})
        return iid, fr[iface]

    def _joint(self, cid: str, c: Connection) -> Joint:
        try:
            a, fa = self.frame(c.a)
            b, fb = self.frame(c.b)
            if a == b:
                raise IRError("both ends are the same instance")
            ev = lambda v: evaluate(v, self.env)  # noqa: E731
            lim = (ev(c.limits[0]), ev(c.limits[1])) if c.limits else None
            if lim and lim[0] >= lim[1]:
                raise IRError(msg("In limits {}, the lower limit is not below the upper one", lim))
            return Joint(cid, c, a, b, fa, fb, ev(c.angle), ev(c.gap), lim, ev(c.guess))
        except IRError as e:
            raise IRError(msg("Connection {}: {}", cid, e.message), {"connection": cid, **e.where}) from e

    def _root(self, ground: str | None) -> tuple[str, np.ndarray]:
        if ground:
            iid, f = self.frame(ground)
            # ground interface z points outward (down); flip it to sit on world z=0
            return iid, FLIP @ inv(f)
        return next(iter(self.bodies)), np.eye(4)

    def _tree(self) -> None:
        parent = {i: i for i in self.bodies}

        def find(x):
            while parent[x] != x:
                x = parent[x]
            return x

        rank = lambda j: 0 if j.conn.type == "fixed" else 1 if j.conn.actuator else 2  # noqa: E731
        tree, self.closures = [], []
        for j in sorted(self.joints.values(), key=rank):
            ra, rb = find(j.a), find(j.b)
            if ra == rb:
                self.closures.append(j)
            else:
                parent[ra] = rb
                tree.append(j)
        self.edges: list[Edge] = []
        seen, frontier = {self.root}, [self.root]
        while frontier:
            cur = frontier.pop(0)
            for j in tree:
                for p, c, fwd in ((j.a, j.b, True), (j.b, j.a, False)):
                    if p == cur and c not in seen:
                        seen.add(c)
                        self.edges.append(Edge(j, p, c, fwd))
                        frontier.append(c)
        loose = [i for i in self.bodies if i not in seen]
        if loose:
            raise IRError(msg("These instances are not connected to {}: {}", self.root, ', '.join(loose)), {"instances": loose})
        self.tree_joints = [e.joint for e in self.edges if e.joint.conn.type == "revolute"]
        self.driven = [j.id for j in self.joints.values() if j.conn.type == "revolute" and j.conn.actuator]
        self.passive = [j.id for j in self.tree_joints if not j.conn.actuator]
        bad = [j.id for j in self.closures if j.conn.actuator]
        if bad:
            raise IRError(msg("Driven joint {} creates an over-actuated closed loop", ', '.join(bad)), {"connection": bad[0]})
        # rigid-body grouping
        self.group: dict[str, str] = {self.root: self.root}
        for e in self.edges:
            self.group[e.child] = self.group[e.parent] if e.joint.conn.type == "fixed" else e.child

    # ------------------------------------------------------------ kinematics
    def fk(self, q: dict[str, float] | None = None) -> dict[str, np.ndarray]:
        q = q or {}
        pose = {self.root: self.root_pose}
        for e in self.edges:
            pose[e.child] = pose[e.parent] @ e.rel(q.get(e.joint.id, 0.0) if e.joint.conn.type == "revolute" else 0.0)
        return pose

    def closure_error(self, pose: dict[str, np.ndarray]) -> dict[str, tuple[float, float]]:
        """Per closure constraint: (position error mm, axis or orientation error deg)."""
        out = {}
        for j in self.closures:
            ta, tb = pose[j.a] @ j.fa @ trans(0, 0, j.gap), pose[j.b] @ j.fb
            dp = float(np.linalg.norm(ta[:3, 3] - tb[:3, 3]))
            if j.conn.type == "revolute":
                c = float(np.clip(-ta[:3, 2] @ tb[:3, 2], -1, 1))
            else:
                r = (ta @ rot_z(j.angle) @ FLIP)[:3, :3].T @ tb[:3, :3]
                c = float(np.clip((np.trace(r) - 1) / 2, -1, 1))
            out[j.id] = (dp, float(np.degrees(np.arccos(c))))
        return out

    def solve(self, driven: dict[str, float], start: dict[str, float] | None = None) -> dict[str, float]:
        """Given the active joint angles, solve the passive joint angles so the closed chain closes."""
        q = {j.id: (start or {}).get(j.id, j.guess) for j in self.tree_joints}
        q.update(driven)
        if not self.closures or not self.passive:
            return q

        def res(x):
            q.update(zip(self.passive, x))
            pose = self.fk(q)
            r = []
            for j in self.closures:
                ta, tb = pose[j.a] @ j.fa @ trans(0, 0, j.gap), pose[j.b] @ j.fb
                r.extend(ta[:3, 3] - tb[:3, 3])
                r.extend((ta[:3, 2] + tb[:3, 2]) * 10)
            return np.array(r)

        sol = least_squares(res, [q[p] for p in self.passive], xtol=1e-10, ftol=1e-10, x_scale=30.0, max_nfev=80)
        q.update(zip(self.passive, map(float, sol.x)))
        return q

    def home(self) -> dict[str, float]:
        """Pose at the start of the trajectory; with no trajectory, active joints at 0 deg."""
        m = self.design.motion
        driven = {}
        for j in self.driven:
            tr = (m.tracks.get(j) if m else None) or []
            driven[j] = float(tr[0][1]) if tr else 0.0
        return self.solve(driven)

    def world_frame(self, ref: str, pose: dict[str, np.ndarray]) -> np.ndarray:
        iid, f = self.frame(ref)
        return pose[iid] @ f

    # ------------------------------------------------------------ interference
    def overlaps(self, pose: dict[str, np.ndarray], same_group: bool | None = None, tol: float = 0.5) -> list[dict]:
        """Pairwise intersection volumes. same_group=True checks only inside one rigid body, False only between different bodies, None checks all."""
        ids = list(self.bodies)
        placed = {i: self.bodies[i].solid.transform(pose[i][:3, :]) for i in ids}
        boxes = {i: np.array(placed[i].bounding_box()).reshape(2, 3) for i in ids}
        out = []
        for n, a in enumerate(ids):
            for b in ids[n + 1:]:
                if same_group is not None and (self.group[a] == self.group[b]) != same_group:
                    continue
                if np.any(boxes[a][0] > boxes[b][1]) or np.any(boxes[b][0] > boxes[a][1]):
                    continue
                inter = placed[a] ^ placed[b]
                v = inter.volume()
                if v <= tol:
                    continue
                bb = np.array(inter.bounding_box()).reshape(2, 3)
                out.append({"a": a, "b": b, "volume": float(v), "center": bb.mean(0).round(2).tolist(),
                            "size": (bb[1] - bb[0]).round(2).tolist(), "features": self._blame(inter, a, b)})
        return sorted(out, key=lambda o: -o["volume"])

    def _blame(self, inter: m3.Manifold, a: str, b: str) -> dict[str, list[str]]:
        ids = set(int(i) for i in inter.to_mesh64().run_original_id)
        return {i: sorted({self.bodies[i].owners[k] for k in ids if k in self.bodies[i].owners}) for i in (a, b)}

    def min_z(self, pose: dict[str, np.ndarray]) -> tuple[float, str]:
        best = (np.inf, "")
        for i, b in self.bodies.items():
            z = b.solid.transform(pose[i][:3, :]).bounding_box()[2]
            if z < best[0]:
                best = (float(z), i)
        return best


def interface_world(asm: Assembly, pose: dict[str, np.ndarray]) -> dict[str, dict[str, list[float]]]:
    """World position and orientation of every interface, for the measure tool."""
    out = {}
    for iid, body in asm.bodies.items():
        for n, f in body.frames.items():
            t = pose[iid] @ f
            out[f"{iid}.{n}"] = {"at": apply(t, [0, 0, 0]).round(3).tolist(), "z": t[:3, 2].round(4).tolist(), "x": t[:3, 0].round(4).tolist()}
    return out
