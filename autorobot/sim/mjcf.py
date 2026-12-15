"""IR -> MJCF.

- Mass and inertia are written as explicit <inertial>: printed parts have infill, so MuJoCo must not compute them from the solid mesh.
- Closed chains use <equality><connect site1 site2>, one site on each side, so the chain need not be closed at the zero pose.
- Joint limits are not written into the model: the design declares them, there is no physical stop, and writing them would give phantom support force at the limit, saving servo torque. The gates check limits.
- Meshes are for display only. Interference is checked on exact geometry (MuJoCo mesh collision uses convex hulls and would give false alarms on concave parts such as brackets).
"""
from __future__ import annotations

from xml.sax.saxutils import quoteattr

import numpy as np

from ..geometry.assembly import Assembly, Edge
from ..geometry.build import mass_properties
from ..geometry.frames import apply, inv, quat, trans
from ..geometry.mass import printed_mass

MM = 1e-3


def _f(*v) -> str:
    return " ".join(f"{float(x):.8g}" for x in np.ravel(v))


def servo_params(asm: Assembly, servo: str) -> dict[str, float]:
    s = asm.lib[servo].sim
    stall, w0 = s.stall_torque_nm, s.no_load_rpm * 2 * np.pi / 60
    return {"stall": stall, "w0": w0, "kp": s.kp_nm_per_rad or stall / np.radians(3), "kv": stall / w0,
            "armature": s.armature, "friction": s.frictionloss_nm, "budget": stall * s.continuous_ratio, "calibrated": s.calibrated}


def mesh_name(inst) -> str:
    """Mesh file name of an instance. Library entries get a prefix, so a user-chosen id cannot collide with a self-drawn part."""
    return inst.part or "lib." + inst.lib.replace("/", ".")


def group_inertia(asm: Assembly, members: list[str], rel: dict[str, np.ndarray], rules: dict):
    """Combine the masses of the instances in one rigid body (mm, g in; kg, m out)."""
    tot, com, parts = 0.0, np.zeros(3), []
    for i in members:
        m = printed_mass(asm.bodies[i], rules)["mass_g"]
        c, inertia = mass_properties(asm.bodies[i].solid, m)
        r = rel[i][:3, :3]
        c = apply(rel[i], c)
        parts.append((m, c, r @ inertia @ r.T))
        tot += m
        com += m * c
    com /= tot
    full = np.zeros((3, 3))
    for m, c, inertia in parts:
        d = c - com
        full += inertia + m * ((d @ d) * np.eye(3) - np.outer(d, d))
    return tot * 1e-3, com * MM, full * 1e-9


def build_mjcf(asm: Assembly, rules: dict, payload: dict | None = None, mesh_dir: str = "meshes", timestep: float = 0.001) -> str:
    """payload: {"frame": "link.tip", "mass_g": 100}, set by the task, added at the tip."""
    pose0 = asm.fk({})                                  # all joints at 0 deg, i.e. MuJoCo qpos0
    groups: dict[str, list[str]] = {}
    for i, g in asm.group.items():
        groups.setdefault(g, []).append(i)
    entry: dict[str, Edge] = {e.child: e for e in asm.edges if e.joint.conn.type == "revolute"}
    children: dict[str, list[str]] = {}
    for g, e in entry.items():
        children.setdefault(asm.group[e.parent], []).append(g)
    meshes, out = {}, []
    sites: dict[str, list[str]] = {}
    for j in asm.closures:
        if j.conn.type != "revolute":
            continue
        for side, inst, fr in (("a", j.a, j.fa @ trans(0, 0, j.gap)), ("b", j.b, j.fb)):
            g = asm.group[inst]
            p = apply(inv(pose0[g]) @ pose0[inst] @ fr, [0, 0, 0]) * MM
            sites.setdefault(g, []).append(f'<site name={quoteattr(f"{j.id}__{side}")} pos="{_f(p)}" size="0.001"/>')

    def body(g: str, parent: str | None, ind: str) -> None:
        rel = {i: inv(pose0[g]) @ pose0[i] for i in groups[g]}
        t = pose0[g] if parent is None else inv(pose0[parent]) @ pose0[g]
        out.append(f'{ind}<body name={quoteattr(g)} pos="{_f(t[:3, 3] * MM)}" quat="{_f(quat(t))}">')
        e = entry.get(g)
        if e is not None:
            fr = e.joint.fb if e.forward else e.joint.fa @ trans(0, 0, e.joint.gap)
            # positive direction: b turns about the z of a. In the child frame, a's z = -fb's z; if the child is a, the axis flips
            axis = -fr[:3, 2]
            sp = servo_params(asm, e.joint.conn.actuator) if e.joint.conn.actuator else None
            dyn = f'armature="{sp["armature"]:.6g}" frictionloss="{sp["friction"]:.6g}"' if sp else 'armature="1e-5" damping="0.0005" frictionloss="0.001"'
            out.append(f'{ind}  <joint name={quoteattr(e.joint.id)} type="hinge" pos="{_f(fr[:3, 3] * MM)}" axis="{_f(axis)}" {dyn}/>')
        m, c, full = group_inertia(asm, groups[g], rel, rules)
        out.append(f'{ind}  <inertial mass="{m:.8g}" pos="{_f(c)}" fullinertia="{_f(full[0, 0], full[1, 1], full[2, 2], full[0, 1], full[0, 2], full[1, 2])}"/>')
        for i in groups[g]:
            src = asm.design.instances[i]
            mesh = mesh_name(src)
            meshes[mesh] = src.part or src.lib
            out.append(f'{ind}  <geom name={quoteattr(i)} type="mesh" mesh={quoteattr(mesh)} pos="{_f(rel[i][:3, 3] * MM)}" quat="{_f(quat(rel[i]))}" '
                       f'contype="0" conaffinity="0" mass="0"/>')
        for s in sites.get(g, []):
            out.append(f"{ind}  {s}")
        if payload:
            inst, fr = asm.frame(payload["frame"])
            if asm.group[inst] == g:
                p = apply(rel[inst] @ fr, [0, 0, 0]) * MM
                out.append(f'{ind}  <body name="__payload" pos="{_f(p)}"><inertial mass="{payload["mass_g"] * 1e-3:.6g}" pos="0 0 0" diaginertia="1e-7 1e-7 1e-7"/></body>')
        for ch in children.get(g, []):
            body(ch, g, ind + "  ")
        out.append(f"{ind}</body>")

    body(asm.group[asm.root], None, "    ")
    x = ['<?xml version="1.0" encoding="utf-8"?>', f'<mujoco model={quoteattr(asm.design.name)}>',
         f'  <compiler angle="radian" meshdir={quoteattr(mesh_dir)}/>',
         f'  <option timestep="{timestep}" integrator="implicitfast" gravity="0 0 -9.81"/>', "  <asset>"]
    x += [f'    <mesh name={quoteattr(m)} file={quoteattr(m + ".stl")}/>' for m in meshes]
    x += ["  </asset>", "  <worldbody>", *out, "  </worldbody>"]
    eq = [f'    <connect name={quoteattr(j.id)} site1={quoteattr(j.id + "__a")} site2={quoteattr(j.id + "__b")} solref="0.004 1" solimp="0.95 0.999 0.0001"/>'
          for j in asm.closures if j.conn.type == "revolute"]
    if eq:
        x += ["  <equality>", *eq, "  </equality>"]
    act = []
    for jid in asm.driven:
        sp = servo_params(asm, asm.joints[jid].conn.actuator)
        act.append(f'    <general name={quoteattr(jid)} joint={quoteattr(jid)} gaintype="fixed" biastype="affine" gainprm="{sp["kp"]:.6g}" '
                   f'biasprm="0 {-sp["kp"]:.6g} {-sp["kv"]:.6g}" forcelimited="true" forcerange="{-sp["stall"]:.6g} {sp["stall"]:.6g}"/>')
    if act:
        x += ["  <actuator>", *act, "  </actuator>"]
    x.append("</mujoco>")
    return "\n".join(x) + "\n"


def mesh_files(asm: Assembly) -> dict[str, object]:
    """Meshes referenced by the MJCF: file name -> Body. STLs are written in metres."""
    out = {}
    for i, inst in asm.design.instances.items():
        out[mesh_name(inst) + ".stl"] = asm.bodies[i]
    return out
