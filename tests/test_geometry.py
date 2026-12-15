import math

import numpy as np
import pytest
from conftest import SAMPLES, assembly

from autorobot.geometry.assembly import Assembly
from autorobot.geometry.build import NEUTRAL_RULES, build_part, mass_properties, mesh_arrays, measure_bore, stl_bytes
from autorobot.geometry.making import plan
from autorobot.geometry.mass import printed_mass
from autorobot.geometry.printing import UPS, estimate, overhang, thin_spots
from autorobot.ir import Design, IRError, Part, evaluate


def part(*features, **interfaces):
    return Part.model_validate({"features": list(features), "interfaces": interfaces})


def test_expressions():
    assert evaluate("a/2 + 3*sin(30)", {"a": 10}) == pytest.approx(6.5)
    for bad in ("__import__('os')", "a.b", "9**99", "1/0", "[1]", "x"):
        with pytest.raises(IRError):
            evaluate(bad, {})


def test_params_resolve_in_any_order_and_report_cycles():
    assert Design(params={"b": "a*2", "a": 3}).env() == {"a": 3, "b": 6}
    with pytest.raises(IRError, match="Cannot evaluate parameter"):
        Design(params={"a": "b", "b": "a"}).env()


def test_box_volume_and_inertia():
    b = build_part("p", part({"id": "b", "shape": "box", "size": [10, 20, 30]}), {}, NEUTRAL_RULES)
    assert b.solid.volume() == pytest.approx(6000)
    c, inertia = mass_properties(b.solid, 12)
    assert c == pytest.approx([0, 0, 15])
    assert np.diag(inertia) == pytest.approx([20**2 + 30**2, 10**2 + 30**2, 10**2 + 20**2])


@pytest.mark.parametrize("fit,want", [("exact", 4.0), ("slide", 4 + 0.4 + 0.2), ("press", 4 - 0.1 + 0.2)])
def test_holes_follow_printer_rules(fit, want):
    rules = {"hole_compensation": 0.2, "clearance_slide": 0.2, "clearance_press": 0.1}
    b = build_part("p", part({"id": "b", "shape": "box", "size": [20, 20, 6]}, {"id": "h", "shape": "hole", "at": [0, 0, 6], "d": 4, "depth": 6, "fit": fit}), {}, rules)
    f = np.eye(4)
    f[2, 3] = 6
    assert measure_bore(b.solid, f, 3) == pytest.approx(want, abs=0.02)


def test_mate_convention():
    """Origins coincide, z axes oppose, x axes align; a joint angle turns counter-clockwise about the z axis of a."""
    plate = {"features": [{"id": "p", "shape": "box", "size": [10, 10, 2]}], "interfaces": {"top": {"at": [0, 0, 2]}, "end": {"at": [0, 0, 0], "z": [0, 0, -1]}}}
    arm = {"features": [{"id": "p", "shape": "box", "size": [40, 4, 2], "at": [20, 0, 0]}], "interfaces": {"hub": {"z": [0, 0, -1]}, "tip": {"at": [40, 0, 0]}}}
    d = {"parts": {"base": plate, "arm": arm}, "instances": {"b": {"part": "base"}, "a": {"part": "arm"}}, "connections": {"j": {"type": "revolute", "a": "b.top", "b": "a.hub"}}}
    asm = Assembly(Design.model_validate(d), NEUTRAL_RULES, ground="b.end")
    for q in (0, 30, 90):
        p = asm.world_frame("a.tip", asm.fk({"j": q}))[:3, 3]
        assert p == pytest.approx([40 * math.cos(math.radians(q)), 40 * math.sin(math.radians(q)), 2], abs=1e-6)


def test_fourbar_closes_over_the_whole_stroke():
    asm, _ = assembly("gripper")
    assert asm.closures and asm.passive
    q = asm.home()
    j = asm.driven[0]
    for a in np.linspace(*[v[1] for v in (asm.design.motion.tracks[j][0], asm.design.motion.tracks[j][1])], 9):
        q = asm.solve({j: float(a)}, q)
        assert all(mm < 0.01 for mm, _ in asm.closure_error(asm.fk(q)).values())


def test_thin_wall_is_found_and_named_after_its_feature():
    thin = build_part("p", part({"id": "slab", "shape": "box", "size": [30, 30, 0.8]}, {"id": "block", "shape": "box", "size": [30, 30, 10], "at": [0, 0, 5]}), {}, NEUTRAL_RULES)
    r = thin_spots(thin, 1.2)
    assert r["min"] < 1.2 and r["spots"] and r["spots"][0]["feature"] in ("slab", "block")
    solid = build_part("q", part({"id": "b", "shape": "box", "size": [20, 20, 20]}), {}, NEUTRAL_RULES)
    assert thin_spots(solid, 1.2)["spots"] == []


def test_overhang_and_orientation():
    """A plate with a bar underneath it needs support one way up and none the other way."""
    t = build_part("t", part({"id": "plate", "shape": "box", "size": [40, 40, 4], "at": [0, 0, 20]}, {"id": "leg", "shape": "box", "size": [6, 6, 20]}), {}, NEUTRAL_RULES)
    up, down = overhang(t, UPS["+z"], 45), overhang(t, UPS["-z"], 45)
    assert up > 1000 and down < 1
    rules = {"max_overhang_deg": 45, "shell_mm": 1.2, "infill": 0.2, "density_g_cm3": 1.24, "layer_height": 0.2, "flow_mm3_s": 10, "seconds_per_layer": 0}
    assert estimate(t, rules)["up"] == "-z"
    assert estimate(t, rules, "+z")["up"] == "+z"


def test_printed_mass_follows_infill_and_library_mass():
    b = build_part("p", part({"id": "b", "shape": "box", "size": [20, 20, 20]}), {}, NEUTRAL_RULES)
    hollow, full = (printed_mass(b, {"shell_mm": 1.2, "infill": i, "density_g_cm3": 1.0})["mass_g"] for i in (0.0, 1.0))
    assert full == pytest.approx(8.0) and 0.5 < hollow < full / 2
    asm, _ = assembly("swing-link")
    servo = next(i for i, x in asm.design.instances.items() if x.lib)
    assert printed_mass(asm.bodies[servo], {})["mass_g"] == pytest.approx(asm.lib[servo].mass_g)


def test_stl_has_the_right_size_and_unit():
    b = build_part("p", part({"id": "b", "shape": "box", "size": [10, 20, 30]}), {}, NEUTRAL_RULES)
    data = stl_bytes(b.solid, scale=1e-3)
    n = int.from_bytes(data[80:84], "little")
    assert len(data) == 84 + 50 * n and n == 12
    v, f = mesh_arrays(b.solid)
    assert np.ptp(v, axis=0) == pytest.approx([10, 20, 30])


@pytest.mark.parametrize("name", SAMPLES)
def test_samples_are_clean_assemblies(name):
    asm, _ = assembly(name)
    pose = asm.fk(asm.home())
    assert asm.overlaps(pose) == [] and all(mm < 0.05 for mm, _ in asm.closure_error(pose).values())
    assert asm.driven and set(asm.parts) == set(asm.design.parts)


def test_making_plan_for_the_swing_link():
    """Screw lengths follow the clamped thickness, and the first step puts the part on the ground on the table."""
    asm, rules = assembly("swing-link")
    m = plan(asm, rules)
    assert {p["part"] for p in m["printed"]} == {"base", "link"} and m["mass_g"] > 0 and m["minutes"] > 0
    assert m["steps"][0]["instance"] == asm.root and m["steps"][0]["pull"] == [0, 0, 0]
    assert all(s["length"] for s in m["screws"]) and sum(s["count"] for s in m["screws"]) == 8
    assert any(s["zero"] for s in m["steps"]), "the servo has to be at its 0 position before the horn goes on"
    assert all(isinstance(s["text"], str) for s in m["steps"]) and any(b["kind"] == "hardware" for b in m["buy"])


def test_expressions_are_safe_and_angles_are_degrees():
    assert evaluate("sin(90) + cos(0) + sqrt(16)", {}) == pytest.approx(6)
    for bad in ("open('x')", "lambda: 1", "a if b else c", "10**10", "[x for x in y]"):
        with pytest.raises(IRError):
            evaluate(bad, {"a": 1, "b": 2, "c": 3})


def test_unknown_fields_in_a_design_are_refused():
    with pytest.raises(Exception, match="rules"):
        Design.model_validate({"rules": {"min_wall": 0.01}})
