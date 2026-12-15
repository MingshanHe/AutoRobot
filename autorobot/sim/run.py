"""Run the design's trajectory in the Python MuJoCo, recording joint angles, torques and the pose of every rigid body.

The gates and the agent's simulate tool use the same code; replay in the app uses the poses recorded here, without re-integrating.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import mujoco
import numpy as np
from scipy.interpolate import CubicHermiteSpline, PchipInterpolator

from ..geometry.assembly import Assembly
from ..geometry.build import stl_bytes
from ..ir import IRError
from .mjcf import build_mjcf, mesh_files, servo_params
from ..msg import msg


@dataclass
class SimResult:
    ok: bool
    mjcf: str
    message: str = ""
    t: np.ndarray = field(default_factory=lambda: np.zeros(0))
    q_ref: dict[str, np.ndarray] = field(default_factory=dict)    # deg
    q: dict[str, np.ndarray] = field(default_factory=dict)        # deg, all hinges
    tau: dict[str, np.ndarray] = field(default_factory=dict)      # N m, active joints
    speed: dict[str, np.ndarray] = field(default_factory=dict)    # rad/s
    pose: dict[str, np.ndarray] = field(default_factory=dict)     # rigid body -> (n, 4, 4), mm
    closure_mm: np.ndarray = field(default_factory=lambda: np.zeros(0))


def reference(asm: Assembly, t: np.ndarray) -> dict[str, np.ndarray]:
    m = asm.design.motion
    if m is None or not m.tracks:
        raise IRError("The design has no motion, so the simulation does not know how to move", {"motion": True})
    unknown = [j for j in m.tracks if j not in asm.driven]
    if unknown:
        raise IRError(msg("{} in motion is not a driven joint. Driven joints: {}", ', '.join(unknown), ', '.join(asm.driven) or "none"), {"motion": True})
    out = {}
    for j in asm.driven:
        tr = m.tracks.get(j)
        if not tr:
            raise IRError(msg("Driven joint {} has no track", j), {"connection": j})
        a = np.array(tr, float)
        if a.ndim != 2 or a.shape[1] != 2:
            raise IRError(msg("The track for joint {} must look like [[time, angle], ...]", j), {"connection": j})
        if len(a) > 1 and np.any(np.diff(a[:, 0]) <= 0):
            raise IRError(msg("Times in the track for joint {} must increase", j), {"connection": j})
        if len(a) == 1:
            out[j] = np.full_like(t, a[0, 1])
            continue
        v = PchipInterpolator(a[:, 0], a[:, 1]).derivative()(a[:, 0])
        v[0] = v[-1] = 0                      # start at rest and end at rest; otherwise the velocity step at the start would cause a false torque spike
        out[j] = CubicHermiteSpline(a[:, 0], a[:, 1], v)(np.clip(t, a[0, 0], a[-1, 0]))
    return out


def simulate(asm: Assembly, rules: dict, payload: dict | None = None, fps: int = 50, settle: float = 0.4) -> SimResult:
    xml = build_mjcf(asm, rules, payload)
    assets = {n: stl_bytes(b.solid, scale=1e-3) for n, b in mesh_files(asm).items()}
    try:
        model = mujoco.MjModel.from_xml_string(xml, assets)
    except ValueError as e:
        return SimResult(False, xml, msg("MuJoCo rejected this model: {}", e))
    data = mujoco.MjData(model)
    motion = asm.design.motion
    if motion is None:
        raise IRError("The design has no motion, so the simulation does not know how to move", {"motion": True})
    dt = model.opt.timestep
    dur = float(motion.duration)
    tt = np.arange(0, dur + dt / 2, dt)
    ref = reference(asm, tt)
    q0 = asm.solve({j: float(ref[j][0]) for j in asm.driven})
    for e in asm.edges:
        if e.joint.conn.type == "revolute":
            data.qpos[model.joint(e.joint.id).qposadr[0]] = np.radians(q0[e.joint.id])
    ctrl = {j: model.actuator(j).id for j in asm.driven}
    for j, a in ctrl.items():
        data.ctrl[a] = np.radians(ref[j][0])
    for _ in range(int(settle / dt)):                 # settle at the start point first, to remove the initial gravity transient
        mujoco.mj_step(model, data)
    every = max(1, round(1 / fps / dt))
    hinge = [e.joint.id for e in asm.edges if e.joint.conn.type == "revolute"]
    groups = sorted(set(asm.group.values()))
    rec = {"t": [], "q": {j: [] for j in hinge}, "tau": {j: [] for j in ctrl}, "w": {j: [] for j in ctrl}, "pose": {g: [] for g in groups}, "cl": []}
    qa = {j: model.joint(j).qposadr[0] for j in hinge}
    va = {j: model.joint(j).dofadr[0] for j in hinge}
    bid = {g: model.body(g).id for g in groups}
    cl = [(model.site(f"{j.id}__a").id, model.site(f"{j.id}__b").id) for j in asm.closures if j.conn.type == "revolute"]
    for k, t in enumerate(tt):
        for j, a in ctrl.items():
            data.ctrl[a] = np.radians(ref[j][k])
        mujoco.mj_step(model, data)
        if not np.all(np.isfinite(data.qpos)) or data.warning[mujoco.mjtWarning.mjWARN_BADQACC].number:
            return SimResult(False, xml, msg("The simulation diverged at t = {} s. Usually a closed loop does not fit together or an inertia is wrong", f"{t:.2f}"))
        if k % every:
            continue
        mujoco.mj_kinematics(model, data)              # after mj_step the poses are still from the previous step; recompute so they match qpos
        rec["t"].append(t)
        for j in hinge:
            rec["q"][j].append(np.degrees(data.qpos[qa[j]]))
        for j, a in ctrl.items():
            rec["tau"][j].append(data.actuator_force[a])
            rec["w"][j].append(data.qvel[va[j]])
        for g, b in bid.items():
            p = np.eye(4)
            p[:3, :3] = data.xmat[b].reshape(3, 3)
            p[:3, 3] = data.xpos[b] * 1e3
            rec["pose"][g].append(p)
        rec["cl"].append(max((np.linalg.norm(data.site_xpos[a] - data.site_xpos[b]) * 1e3 for a, b in cl), default=0.0))
    t = np.array(rec["t"])
    return SimResult(True, xml, "", t, {j: np.interp(t, tt, r) for j, r in ref.items()},
                     {j: np.array(v) for j, v in rec["q"].items()}, {j: np.array(v) for j, v in rec["tau"].items()},
                     {j: np.array(v) for j, v in rec["w"].items()}, {g: np.array(v) for g, v in rec["pose"].items()}, np.array(rec["cl"]))


def instance_poses(asm: Assembly, res: SimResult, k: int) -> dict[str, np.ndarray]:
    """World pose of every instance at frame k."""
    from ..geometry.frames import inv
    p0 = asm.fk({})
    return {i: res.pose[g][k] @ inv(p0[g]) @ p0[i] for i, g in asm.group.items()}


def summarize(asm: Assembly, res: SimResult) -> dict:
    """Key numbers of each servo."""
    out = {}
    for j in asm.driven:
        sp = servo_params(asm, asm.joints[j].conn.actuator)
        err = res.q[j] - res.q_ref[j]
        tau, w = res.tau[j], res.speed[j]
        env = sp["stall"] * np.clip(1 - np.abs(w) / sp["w0"], 0, None)
        out[j] = {"servo": asm.joints[j].conn.actuator, "rmse_deg": float(np.sqrt(np.mean(err ** 2))), "max_err_deg": float(np.abs(err).max()),
                  "rms_torque": float(np.sqrt(np.mean(tau ** 2))), "peak_torque": float(np.abs(tau).max()), "budget": sp["budget"], "stall": sp["stall"],
                  "peak_rpm": float(np.abs(w).max() * 60 / 2 / np.pi), "no_load_rpm": sp["w0"] * 60 / 2 / np.pi,
                  "min_margin": float(np.min(np.where(env > 1e-6, 1 - np.abs(tau) / np.maximum(env, 1e-6), -1))),
                  "range_deg": [float(res.q[j].min()), float(res.q[j].max())], "calibrated": sp["calibrated"]}
    return out


def to_replay(asm: Assembly, res: SimResult) -> dict:
    """Compact JSON for app replay."""
    from ..geometry.frames import inv, quat
    p0 = asm.fk({})
    inst = {}
    for i, g in asm.group.items():
        rel = inv(p0[g]) @ p0[i]
        inst[i] = [[*np.round((m @ rel)[:3, 3], 3).tolist(), *np.round(quat(m @ rel), 5).tolist()] for m in res.pose[g]]
    r = lambda a, n=4: np.round(a, n).tolist()  # noqa: E731
    return {"t": r(res.t, 3), "poses": inst, "q": {j: r(v, 3) for j, v in res.q.items()}, "q_ref": {j: r(v, 3) for j, v in res.q_ref.items()},
            "tau": {j: r(v, 5) for j, v in res.tau.items()}, "summary": summarize(asm, res)}
