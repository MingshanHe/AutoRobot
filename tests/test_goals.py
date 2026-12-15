"""Goals: forms, plain-English descriptions, roles of interfaces, and measuring them on simulated motion."""
import copy

import numpy as np
import pytest
from conftest import SAMPLES, assembly, sample

from autorobot import goals
from autorobot.goals import FORMS, describe, measure, resolve, roles, validate
from autorobot.ir import Design, IRError
from autorobot.msg import Msg
from autorobot.sim.run import simulate

_sims: dict = {}


def run(name: str, tweak=None):
    """(asm, sim, resolved task) of a sample. The simulation is shared between tests; `tweak` changes the task's goals."""
    asm, rules = assembly(name)
    task = copy.deepcopy(sample(name)["task"])
    if tweak:
        tweak(task["goals"])
    res = resolve(asm.design, task)
    if name not in _sims:
        _sims[name] = simulate(asm, rules, resolve(asm.design, sample(name)["task"])["payload"])
    return asm, _sims[name], res


def rows(name: str, tweak=None) -> list[dict]:
    asm, sim, task = run(name, tweak)
    return measure(asm, sim, task)


def set_goal(kind: str, **kw):
    def f(gs):
        g = next(x for x in gs if x["kind"] == kind)
        for k, v in kw.items():
            if "." in k:
                a, b = k.split(".")
                g[a][b] = v
            else:
                g[k] = v
    return f


# ---------------------------------------------------------------- forms
def test_every_form_validates_with_its_defaults_and_describes_itself():
    for kind, form in FORMS.items():
        (g,) = validate([{"kind": kind}])
        assert g["kind"] == kind
        s = describe(g)
        assert isinstance(s, Msg) and s.strip() and "{" not in s, (kind, s)
        assert validate([g]) == [g], "a clean goal stays as it is"


def test_validate_cleans_numbers_and_refuses_nonsense():
    (g,) = validate([{"kind": "mass", "max_g": "250.0"}])
    assert g == {"kind": "mass", "max_g": 250} and isinstance(g["max_g"], int)
    assert validate([{"kind": "mass", "max_g": 2.5}])[0]["max_g"] == 2.5
    for bad, why in (({"kind": "mass", "max_g": "heavy"}, "a number"), ({"kind": "mass", "max_g": float("nan")}, "a number"), ({"kind": "size", "max_mm": [1, 2]}, "three numbers"),
                     ({"kind": "gap", "force_n": [1]}, "two numbers"), ({"kind": "path", "plane": "xz", "path": {"shape": "points", "points": [[1, 2]]}}, "two or more points"),
                     ({"kind": "path", "plane": "ab"}, "a value"), ({"kind": "teleport"}, "no goal of the kind"), ({}, "no goal of the kind")):
        with pytest.raises(ValueError, match=why):
            validate([bad])


def test_servos_range_is_put_in_order_and_unused_fields_are_dropped():
    assert validate([{"kind": "servos", "min": 3, "max": 1}])[0] == {"kind": "servos", "min": 1, "max": 3}
    (g,) = validate([{"kind": "path", "frame": "tip", "plane": "xz", "path": {"shape": "circle", "center": [1, 2], "r": 3, "points": [[0, 0], [1, 1]]}, "tol": 1}])
    assert "points" not in g["path"] and g["path"]["center"] == [1, 2]
    (g,) = validate([{"kind": "path", "path": {"shape": "points", "points": [[0, 0], [10, 0]]}}])
    assert "center" not in g["path"] and describe(g).startswith("Tip follows 2 points")


def test_descriptions_use_plurals_and_numbers():
    assert describe({"kind": "servos", "min": 1, "max": 1}) == "Uses 1 servo"
    assert describe({"kind": "servos", "min": 2, "max": 2}) == "Uses 2 servos"
    assert describe({"kind": "servos", "min": 1, "max": 2}) == "Uses 1 to 2 servos"
    assert describe(validate([{"kind": "joint_range", "min_deg": 120}])[0]) == "Travels at least 120°"
    assert describe(validate([{"kind": "formula", "label": "Wide", "expr": "size_x", "op": ">=", "value": 60, "unit": "mm"}])[0]) == "Wide: size_x ≥ 60 mm"


def test_formula_goal_is_checked_when_saved():
    (g,) = validate([{"kind": "formula", "expr": "tip_x_max - tip_x_min + 2*mass_g"}])
    assert g["op"] == ">="
    for expr in ("__import__('os')", "1 +", "a.b"):
        with pytest.raises(ValueError):
            validate([{"kind": "formula", "expr": expr}])


# ---------------------------------------------------------------- roles
def test_roles_cover_every_interface_a_goal_names():
    r = roles({"goals": [{"kind": "reach", "frame": "hand"}, {"kind": "gap"}], "contract": {"ground": "base.bottom"}})
    assert r == {"ground": "base.bottom", "hand": "*.hand", "tip": "*.tip", "jaw": "*.jaw"}
    assert roles({"goals": [{"kind": "reach", "frame": "arm.tip"}]})["arm.tip"] == "arm.tip"
    assert roles({}) == {"ground": "*.ground"}


def test_resolve_finds_the_one_instance_with_the_interface():
    asm, _ = assembly("swing-link")
    t = resolve(asm.design, {"goals": sample("swing-link")["task"]["goals"], "contract": {"ground": "base.ground"}})
    assert t["contract"] == {"ground": "base.ground", "tip": "link.tip"}
    assert t["payload"] == {"frame": "link.tip", "mass_g": 100}
    assert resolve(asm.design, {"goals": []})["payload"] is None


def test_resolve_explains_missing_and_double_interfaces():
    d = copy.deepcopy(sample("swing-link")["design"])
    task = {"goals": [{"kind": "reach", "frame": "hand", "min_mm": 10}]}
    with pytest.raises(IRError, match="No instance has an interface called hand") as e:
        resolve(Design.model_validate(d), task)
    assert e.value.where == {"ref": "*.hand", "role": "hand"}
    d["instances"]["link2"] = {"part": "link"}
    with pytest.raises(IRError, match=r"2 instances have an interface called tip: link, link2"):
        resolve(Design.model_validate(d), {"goals": [{"kind": "reach", "frame": "tip", "min_mm": 10}]})
    t = resolve(Design.model_validate(d), {"goals": [], "contract": {"tip": "link2.tip", "ground": "base.ground"}})
    assert t["contract"]["tip"] == "link2.tip", "a contract that names the instance is never ambiguous"


# ---------------------------------------------------------------- measuring
@pytest.mark.parametrize("name", SAMPLES)
def test_samples_meet_their_goals(name):
    out = rows(name)
    assert out and all(r["level"] != "fail" for r in out), [r for r in out if r["level"] == "fail"]
    assert {r["goal"] for r in out} <= set(range(len(sample(name)["task"]["goals"])))
    assert all(isinstance(r["message"], Msg) for r in out)


def test_conditions_have_no_result_line_of_their_own():
    kinds = [g["kind"] for g in sample("swing-link")["task"]["goals"]]
    assert "servos" in kinds and "payload" in kinds
    assert {r["goal"] for r in rows("swing-link")}.isdisjoint({kinds.index("servos"), kinds.index("payload")})


@pytest.mark.parametrize("name,kind,change,unit", [
    ("swing-link", "radius", {"mm": 100}, "mm"), ("swing-link", "joint_range", {"min_deg": 300}, "°"), ("swing-link", "axis_horizontal", {"tol_deg": -1}, "°"),
    ("swing-link", "duration", {"max_s": 1}, "s"), ("planar-arm", "path", {"tol": 0.01}, "mm"), ("planar-arm", "path", {"path.center": [200, 110]}, "mm"),
    ("gripper", "gap", {"closed_mm": 1}, "mm"), ("gripper", "gap", {"open_mm": 500}, "mm"), ("gripper", "gap", {"object_mm": 200}, "mm"), ("gripper", "gap", {"force_n": [100, 200]}, "N"),
])
def test_a_goal_that_is_not_met_fails_with_numbers(name, kind, change, unit):
    out = rows(name, set_goal(kind, **change))
    bad = [r for r in out if r["level"] == "fail"]
    assert bad and any(r["unit"] == unit for r in bad), out
    assert all(r["measured"] is not None and r["where"] for r in bad if r["unit"])


def test_added_goals_mass_size_reach_and_formula():
    base = sample("swing-link")["task"]["goals"]

    def add(*gs):
        return lambda goals: goals.extend(gs)
    assert [r["level"] for r in rows("swing-link", add({"kind": "mass", "max_g": 1000}, {"kind": "size", "max_mm": [400, 400, 400]}, {"kind": "reach", "frame": "tip", "min_mm": 100}))][-3:] == ["info"] * 3
    out = rows("swing-link", add({"kind": "mass", "max_g": 5}, {"kind": "size", "max_mm": [20, 20, 20]}, {"kind": "reach", "frame": "tip", "min_mm": 5000}))[len(base) - 2:]
    assert [r["level"] for r in out][-3:] == ["fail"] * 3
    f = rows("swing-link", add({"kind": "formula", "label": "Sweep", "expr": "tip_x_max - tip_x_min", "op": ">=", "value": 100, "unit": "mm"}))[-1]
    g = rows("swing-link", add({"kind": "formula", "label": "Sweep", "expr": "tip_x_max - tip_x_min", "op": "<=", "value": 1, "unit": "mm"}))[-1]
    assert f["level"] == "info" and g["level"] == "fail" and f["measured"] == pytest.approx(g["measured"]) and f["measured"] > 100
    h = rows("swing-link", add({"kind": "formula", "label": "Heavy servo", "expr": "swing_peak_nm", "op": "<=", "value": 100, "unit": "N·m"}))[-1]
    assert h["level"] == "info" and h["measured"] > 0, "joint torque is available by name"


def test_unknown_names_in_a_formula_are_an_ir_error():
    with pytest.raises(IRError):
        rows("swing-link", lambda gs: gs.append({"kind": "formula", "label": "x", "expr": "nonsense_name + 1", "op": ">=", "value": 1, "unit": ""}))


def test_the_tip_path_follows_the_declared_plane():
    asm, sim, task = run("planar-arm")
    p = goals.track(asm, sim, task["contract"]["tip"])
    assert p.shape == (len(sim.t), 3) and np.ptp(p[:, 1]) < 1.0, "the arm moves in the xz plane"
    pts = goals.path_points({"path": {"shape": "points", "points": [[0, 0], [10, 0], [10, 10]]}}, 41)
    assert pts[0].tolist() == [0, 0] and pts[-1].tolist() == [10, 10] and len(pts) == 41
