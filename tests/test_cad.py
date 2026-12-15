"""Design tools: a part script runs in the built-in kernel or in Fusion, and the solid goes on to assembly, simulation and print files."""
import json

import numpy as np
import pytest
from conftest import rules
from fake_fusion import FakeFusion

from autorobot.cad import fusion_client, run as cad
from autorobot.cad.guard import ScriptError
from autorobot.cad.meshes import read_stl, solid, solid_from_stl
from autorobot.geometry.build import stl_bytes
from autorobot.ir import Design, IRError
from autorobot.models.demos import LINK_SCRIPT

BRACKET = '''
import math
b = join(box(40, 30, 4), cyl(12, 20, at=(0, 0, 4)))
b = hole(b, at=(0, 0, 24), depth=24, d=3, fit="slide")
b = mount(b, "robotis/xc330-m288-t:output", at=(12, 0, 4), depth=4)
b = join(b, bar(30, 8, 3, at=(0, 0, 21), z=(0, 1, 0)), turn(box(6, 6, 10, at=(-14, 0, 4)), 30, about=(-14, 0, 0)))
interface("ground", at=(0, 0, 0), z=(0, 0, -1))
interface("top", at=(0, 0, 24))
print("checked", round(math.pi, 2))
done(b, up="+z")
'''


@pytest.fixture
def simulated_fusion(monkeypatch):
    """The Fusion design tool, with a simulated Fusion behind it. It proves units, frames and the hand-over, not Fusion's own behaviour."""
    class Client:
        def __init__(self, port=0, ports=None):
            self.port = port

        def run(self, script, read_only=False, timeout=0):
            assert read_only, "a part script must never ask to change a document"
            return FakeFusion().run(script)
    monkeypatch.setattr(cad, "Fusion", Client)


def test_a_script_gives_a_closed_solid_with_its_interfaces():
    m = cad.make(BRACKET, "kernel", rules())
    s = solid(m.mesh)
    assert m.tool == "kernel" and m.up == "+z" and set(m.interfaces) == {"ground", "top"} and m.printed == "checked 3.14"
    assert len(s.decompose()) == 1 and abs(s.volume() - m.volume_mm3) < 0.01 and m.bbox[2] == 0
    assert cad.make(BRACKET, "kernel", rules()).mesh == m.mesh, "the same script gives the same bytes"


def test_fits_follow_the_printer_as_they_do_for_features():
    r = {"hole_compensation": 0.15, "clearance_slide": 0.2, "clearance_press": 0.05}
    size = lambda fit, **kw: float(cad.make(f"print(hole_d(fit={fit!r}, **{kw!r}))\ndone(box(1, 1, 1))", "kernel", r).printed)  # noqa: E731
    assert size("exact", d=3) == 3 and size("slide", d=3) == pytest.approx(3.55) and size("press", d=3) == pytest.approx(3.1)
    assert size("screw_clear", screw="M3") > size("screw_tap", screw="M3") > 2


def test_fusion_gives_the_same_part_as_the_kernel(simulated_fusion):
    a, b = cad.make(BRACKET, "kernel", rules()), cad.make(BRACKET, "fusion", rules())
    assert b.tool == "fusion" and b.interfaces == a.interfaces
    assert b.volume_mm3 == pytest.approx(a.volume_mm3, rel=2e-3) and np.allclose(a.bbox, b.bbox, atol=0.02)
    assert (solid(a.mesh) - solid(b.mesh)).volume() < 0.002 * a.volume_mm3, "and it is in the same place"
    assert "def run(_context" in b.text and "TemporaryBRepManager" in b.text


@pytest.mark.parametrize("script, line, why", [
    ("import os\ndone(box(1, 1, 1))", 1, "import os is not allowed"),
    ("b = box(1, 1, 1)\nb.__class__\ndone(b)", 2, "__class__"),
    ("done(box(1, 1, 1))\nopen('x', 'w')", 2, "open is not available"),
    ("b = box(1, 1, 1)\nb.saveAs('x')", 2, "saveAs"),
    ("x = 1\ny = x / 0\ndone(box(1, 1, 1))", 2, "ZeroDivisionError"),
    ("b = box(10, 10, -1)\ndone(b)", 1, "sz must be greater than 0"),
    ("b = box(1, 1, 1)", None, "without done"),
    ("done(cut(box(2, 2, 2), box(4, 4, 4, at=(0, 0, -1))))", None, "empty"),
    ("b = mount(box(9, 9, 2), 'nobody/nothing:face', at=(0, 0, 2), depth=2)\ndone(b)", 1, "no interface"),
    ("def f(:\n  pass", 1, "Syntax error"),
])
def test_a_bad_script_is_refused_with_its_own_line(script, line, why):
    with pytest.raises(ScriptError, match=why) as e:
        cad.make(script, "kernel", rules())
    assert e.value.line == line


def test_a_script_that_never_ends_is_stopped():
    with pytest.raises(ScriptError, match="longer than"):
        cad.make("while True:\n    pass", "kernel", seconds=3)


def test_auto_takes_fusion_only_when_it_is_there(monkeypatch, simulated_fusion):
    assert cad.pick("auto") == "fusion" and cad.pick("kernel") == "kernel"
    monkeypatch.setattr(cad, "Fusion", fusion_client.Fusion)
    monkeypatch.setattr(fusion_client, "PORTS", [])
    assert cad.pick("auto") == "kernel"
    with pytest.raises(ValueError, match="no design tool"):
        cad.pick("solidworks")


def test_only_one_closed_solid_becomes_a_part():
    import manifold3d as m3
    cube = stl_bytes(m3.Manifold.cube([10, 10, 10]))
    v, f = read_stl(cube)
    assert len(v) == 8 and len(f) == 12 and solid_from_stl(cube).volume() == pytest.approx(1000)
    with pytest.raises(IRError, match="not one closed solid"):
        solid_from_stl(cube[:80] + (11).to_bytes(4, "little") + cube[84:84 + 50 * 11])       # one triangle missing
    with pytest.raises(IRError, match="not an STL"):
        solid_from_stl(b"hello")


def test_a_part_is_features_or_a_script_shape():
    shape = {"tool": "kernel", "script": "done(box(1, 1, 1))", "mesh": "0" * 64}
    assert Design.model_validate({"parts": {"a": {"shape": shape}}}).parts["a"].features == []
    for bad in ({}, {"shape": shape, "features": [{"id": "b", "shape": "box", "size": [1, 1, 1]}]}, {"shape": {**shape, "mesh": "../x"}}):
        with pytest.raises(ValueError):
            Design.model_validate({"parts": {"a": bad}})


async def test_from_a_description_to_print_files(manager):
    """The whole way with the scripted model: design with a script part, checks and simulation, then the print files."""
    from autorobot.pipeline import create
    r = await create(manager, "A link that one servo swings from side to side. The base lies flat on the desk.", model="scripted", tool="kernel", demo="swing-link-script")
    assert r["status"] == "passed" and r["tools"] == ["kernel"] and r["versions"] == 1
    by = {x["check"]: x["status"] for x in r["reports"]}
    assert by["assembly.interface_fit"] == "pass" and by["simulation.torque"] == "pass" and by["simulation.self_collision"] == "pass", by
    assert {"print/base.stl", "print/link.stl", "print/plate.3mf"} <= set(r["files"])
    link = solid_from_stl((manager.store.version_dir(r["project"], r["run"], r["version"]) / "print" / "link.stl").read_bytes())
    assert link.volume() == pytest.approx(cad.make(LINK_SCRIPT, "kernel", manager.rules_of(r["project"])).volume_mm3, rel=1e-3)


async def test_finished_runs_reach_an_improver_and_nothing_is_applied(manager, sandbox, monkeypatch):
    from autorobot import evolve
    from autorobot.pipeline import create
    r = await create(manager, "A link that one servo swings.", model="scripted", tool="kernel", demo="swing-link-script")
    seen = []

    def idea(records):
        seen.extend(records)
        return [evolve.Proposal("script-design", {"settings": {"tool": "fusion"}}, "try the other tool")]
    monkeypatch.setattr(evolve, "IMPROVERS", {"idea": idea})
    before = manager.modules.values("script-design")
    out = evolve.propose(manager.store)
    assert [(x.run, x.status, x.stopped_at, x.versions) for x in seen] == [(r["run"], "passed", "", 1)]
    assert any(m["id"] == "script-design" for m in seen[0].harness)
    assert out[0].by == "idea" and manager.modules.values("script-design") == before
    assert json.loads((sandbox / "evolve" / "proposals.jsonl").read_text(encoding="utf-8"))["module"] == "script-design"
