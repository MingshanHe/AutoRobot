import math

import numpy as np
import pytest
from conftest import assembly

from autorobot.ir import Design
from autorobot.geometry.assembly import Assembly
from autorobot.ir import IRError
from autorobot.sim.mjcf import build_mjcf
from autorobot.sim.plan import solve
from autorobot.sim.run import instance_poses, reference, simulate, summarize, to_replay


@pytest.mark.parametrize("task", ["swing-link", "planar-arm", "gripper"])
def test_simulated_pose_matches_kinematics(task):
    """The simulated pose equals forward kinematics at the same joint angles, so the MJCF frame conversion is right."""
    asm, rules = assembly(task)
    r = simulate(asm, rules)
    assert r.ok, r.message
    k = len(r.t) // 3
    sim = instance_poses(asm, r, k)
    fk = asm.fk({j: float(v[k]) for j, v in r.q.items()})
    for i in sim:
        assert np.abs(sim[i][:3, 3] - fk[i][:3, 3]).max() < 1e-2
        assert np.abs(sim[i][:3, :3] - fk[i][:3, :3]).max() < 1e-4


def test_holding_torque_matches_hand_calculation():
    """With the link held horizontal, servo torque = link weight + payload times lever arm.

    90 deg is exactly the declared limit. A limit is not a physical stop, so it must not carry weight for the servo.
    """
    asm, rules = assembly("swing-link")
    d = asm.design.model_copy(deep=True)
    d.motion.tracks = {"swing": [[0, 90]]}
    asm = Assembly(Design.model_validate(d.dump()), rules, ground="base.ground")
    load = 0.1
    with_load, without = (simulate(asm, rules, p) for p in ({"frame": "link.tip", "mass_g": load * 1000}, None))
    diff = abs(float(with_load.tau["swing"][-1])) - abs(float(without.tau["swing"][-1]))
    assert diff == pytest.approx(load * 9.81 * 0.12, rel=0.05)
    assert math.copysign(1, with_load.tau["swing"][-1]) == math.copysign(1, without.tau["swing"][-1])


def test_motion_starts_and_ends_at_rest():
    """Velocity starts at zero, so the torque curve has no spike at the start from a velocity step."""
    asm, rules = assembly("swing-link")
    r = simulate(asm, rules)
    tau = np.abs(r.tau["swing"])
    head = r.t < 0.3
    assert tau[head].max() < 1.5 * tau[~head].max()


def test_mjcf_has_explicit_inertia_and_no_joint_limits():
    asm, rules = assembly("swing-link")
    xml = build_mjcf(asm, rules)
    assert "<inertial" in xml and "<mesh" in xml
    assert "range=" not in xml.split("<actuator")[0], "limits are checked by the gates, never written into the model"


def test_reference_motion_is_checked():
    asm, _ = assembly("swing-link")
    t = np.linspace(0, 5, 11)
    ref = reference(asm, t)
    assert len(ref["swing"]) == 11 and ref["swing"][0] == pytest.approx(asm.design.motion.tracks["swing"][0][1])
    bad = asm.design.model_copy(deep=True)
    bad.motion.tracks = {"nope": [[0, 0], [1, 10]]}
    with pytest.raises(IRError, match="not a driven joint"):
        reference(Assembly(Design.model_validate(bad.dump()), assembly("swing-link")[1], ground="base.ground"), t)
    bad.motion.tracks = {"swing": [[0, 0], [0, 10]]}
    with pytest.raises(IRError, match="must increase"):
        reference(Assembly(Design.model_validate(bad.dump()), assembly("swing-link")[1], ground="base.ground"), t)


def test_summary_and_replay_are_json_friendly():
    import json
    asm, rules = assembly("swing-link")
    r = simulate(asm, rules)
    s = summarize(asm, r)
    assert 0 < s["swing"]["peak_torque"] and s["swing"]["rms_torque"] <= s["swing"]["peak_torque"]
    rep = to_replay(asm, r)
    assert json.dumps(rep)


def test_a_planned_path_is_solved_within_the_limits():
    """The arm sample's tip follows the circle of its task with a small error, and the joints stay inside their limits."""
    asm, _ = assembly("planar-arm")
    req = asm.design.motion.plan
    assert req, "the sample was made with plan_motion"
    out = solve(asm, req, asm.design.motion.duration, n=13)
    assert out["max_error"] < 1.0
    for j, tr in out["tracks"].items():
        lo, hi = asm.joints[j].limits
        assert all(lo - 1e-6 <= a <= hi + 1e-6 for _, a in tr)
