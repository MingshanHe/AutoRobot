"""The library: three kinds of entries, entries the user adds, a copy fixed for each run, and designs that use another servo."""
import copy
import json

import pytest
import yaml
from conftest import passed_version, rules, sample

from autorobot import library
from autorobot.core import userlib
from autorobot.core.manager import Manager
from autorobot.geometry.assembly import Assembly
from autorobot.geometry.making import plan
from autorobot.ir import Design, IRError
from autorobot.library import KINDS, LibPart, builtin, current, load_library, reload_library
from autorobot.printers import load
from autorobot.sdk import ToolContext, ToolError
from autorobot.core.modules import Modules
from autorobot.settings import Settings

SERVO = "robotis/xc330-m288-t"

# A servo with ears, and with sizes that differ from the built-in ones
EARED = {
    "id": "my/eared", "title": "Eared servo", "kind": "hardware", "category": "servo", "mass_g": 60, "dims_source": "measured",
    "features": [{"id": "body", "shape": "box", "size": [40, 20, 36], "at": [-10, 0, -43]}, {"id": "ears", "shape": "box", "size": [54, 20, 2.5], "at": [-10, 0, -15]},
                 {"id": "shaft", "shape": "cylinder", "d": 6, "h": 4, "at": [0, 0, -8]}, {"id": "horn", "shape": "cylinder", "d": 20, "h": 5, "at": [0, 0, -5]}],
    "interfaces": {"output": {"rotates": True, "x": [1, 0, 0], "holes": {"screw": "M3", "at": [[7, 0], [0, 7], [-7, 0], [0, -7]], "max_depth": 5, "center_relief_d": 7}},
                   "ears": {"at": [-10, 0, -15], "z": [0, 0, -1], "x": [1, 0, 0], "holes": {"screw": "M4", "at": [[24, 5], [24, -5], [-24, 5], [-24, -5]], "kind": "through", "max_depth": 2.5}}},
    "sim": {"stall_torque_nm": 1.2, "no_load_rpm": 60},
}


def l1_with(servo: str, mount: str) -> dict:
    """The swing link, built on another servo: the bracket wall has an opening that the servo body goes through."""
    hole = lambda i, x, z, w, h: {"id": i, "shape": "box", "op": "cut", "size": [w, 20, h], "at": [x, 0, z]}  # noqa: E731
    return {
        "name": "eared", "params": {"axis_h": 60, "link_len": 120, "link_t": 4},
        "parts": {
            "base": {"features": [
                {"id": "foot", "shape": "plate", "size": [90, 90, 4], "r": 6, "at": [0, 0, 0]}, {"id": "wall", "shape": "box", "size": [70, 5, "axis_h + 14"], "at": [0, -2.5, 0]},
                hole("window", 0, "axis_h - 10.3", 40.6, 20.6), {"id": "holes", "shape": "mount", "frame": "servo", "for": f"{servo}:{mount}", "depth": 5}],
                "interfaces": {"ground": {"at": [0, 0, 0], "z": [0, 0, -1]}, "servo": {"at": [0, 0, "axis_h"], "z": [0, 1, 0], "x": [1, 0, 0]}}},
            "link": {"features": [{"id": "bar", "shape": "bar", "length": "link_len", "width": 24, "thickness": "link_t"}, {"id": "holes", "shape": "mount", "frame": "hub", "for": f"{servo}:output", "depth": "link_t"}],
                     "interfaces": {"hub": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "tip": {"at": ["link_len", 0, "link_t"], "z": [0, 0, 1]}}}},
        "instances": {"base": {"part": "base"}, "link": {"part": "link"}, "servo": {"lib": servo}},
        "connections": {"mount": {"type": "fixed", "a": "base.servo", "b": f"servo.{mount}"},
                        "swing": {"type": "revolute", "a": "servo.output", "b": "link.hub", "angle": -90, "limits": [-90, 90], "actuator": "servo"}},
        "motion": {"duration": 5, "tracks": {"swing": [[0, -62], [2.5, 62], [5, -62]]}},
    }


def tools(task: dict | None = None):
    """The tools of the library module, called on a copy of a sample design. Returns (context, call)."""
    s = sample("swing-link")
    ts = {t.name: t for t in Modules(Settings()).all["library-catalog"].loaded().tools}
    ctx = ToolContext(copy.deepcopy(s["design"]), task or s["task"], rules(), {}, load("bambu-x1c_0.4mm_pla"))
    return ctx, lambda name, **a: ts[name].fn(ctx, **a)


# ---------------------------------------------------------------- the entries
def test_builtin_entries_are_clean_and_survive_a_round_trip():
    assert {p.kind for p in builtin().values()} == set(KINDS)
    for p in builtin().values():
        _, body, errors, warnings = userlib.check(p.dump(), p.id)
        assert not errors and not warnings, (p.id, errors, warnings)
        assert LibPart.model_validate(p.dump()) == p and LibPart.model_validate(yaml.safe_load(userlib.to_yaml(p))) == p
        assert (body is None) == (p.category in ("screw", "nut"))
        assert userlib.brief(p) and userlib.kind_title(p)


def test_no_entry_has_anything_but_english_in_it():
    import re
    cjk = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
    for p in builtin().values():
        assert not cjk.search(json.dumps(p.dump(), ensure_ascii=False)), p.id


def test_a_user_entry_is_saved_renamed_and_deleted(sandbox):
    p = userlib.save(EARED)
    f = sandbox / "library" / "hardware" / "my__eared.yaml"
    assert f.exists() and load_library()[p.id].sim.stall_torque_nm == 1.2 and p.id in current().mine
    with pytest.raises(ValueError, match="already used by another of your entries"):
        userlib.save(EARED)
    userlib.save({**EARED, "id": "my/renamed", "mass_g": 61}, original="my/eared")
    assert not f.exists() and "my/eared" not in load_library() and load_library()["my/renamed"].mass_g == 61
    userlib.delete("my/renamed")
    assert "my/renamed" not in load_library()
    with pytest.raises(ValueError, match="Built-in entries cannot be deleted"):
        userlib.delete("fastener/m3")


def test_a_user_entry_can_replace_a_builtin_one_and_deleting_it_brings_the_original_back():
    mine = builtin()[SERVO].dump()
    mine.update(dims_source="measured", mass_g=23.4)
    userlib.save(mine, original=mine["id"])
    assert load_library()[mine["id"]].mass_g == 23.4 and mine["id"] in current().shadows
    userlib.delete(mine["id"])
    assert load_library()[mine["id"]].mass_g == 23 and not current().shadows


def test_a_bad_user_file_does_not_break_the_library(sandbox):
    d = sandbox / "library"
    d.mkdir()
    (d / "bad.yaml").write_text("id: my/x\ntitle: x\nkind: hardware\ncategory: spaceship\n", encoding="utf-8")
    (d / "worse.yaml").write_text("id: [", encoding="utf-8")
    two = [{"id": f"my/b{i}", "title": "b", "kind": "standard", "category": "bearing", "spec": {"bore_d": 4, "outer_d": 13, "width": 5}} for i in (1, 2)]
    (d / "two.yaml").write_text(yaml.safe_dump_all(two), encoding="utf-8")
    lib = reload_library()
    assert len(lib.problems) == 2 and {"my/b1", "my/b2"} <= set(lib) and all(x["error"] for x in lib.problems)
    assert any("spaceship" in x["error"] or "category" in x["error"].lower() for x in lib.problems)
    userlib.delete("my/b1")                 # the other entry in the same file stays
    assert "my/b2" in load_library() and "my/b1" not in load_library()


@pytest.mark.parametrize("change, why", [
    ({"id": "../../evil/x"}, "must look like my/name"), ({"id": "x"}, "must look like my/name"), ({"title": " "}, "Enter a name"), ({"mass_g": "heavy"}, "Mass: must be a number"),
    ({"kind": "standard"}, "has no category 'servo'"), ({"sim": None}, "stall torque"), ({"interfaces": {"output": {"rotates": False}}}, "at least one interface that rotates"),
    ({"interfaces": {"output": {"rotates": True, "holes": {"screw": "M7", "at": [[1, 1]]}}}}, "uses screw M7, which is not in the library"),
    ({"features": [{"id": "a", "shape": "box", "size": [1, "oops", 1]}]}, "oops"), ({"sim": {"stall_torque_nm": -1, "no_load_rpm": 5}}, "must be greater than 0"),
    ({"sim": {"stall_torque_nm": 1}}, "No-load speed: is missing"), ({"kind": "gadget"}, "must be one of"), ({"colour": "red"}, "no such field"),
])
def test_errors_are_explained(change, why):
    _, _, errors, _ = userlib.check({**EARED, **change})
    assert why in "; ".join(errors)
    with pytest.raises(ValueError):
        userlib.save({**EARED, **change})
    assert why in "; ".join(userlib.check(yaml.safe_dump({**EARED, **change}))[2]), "the same text written as YAML gives the same explanation"


def test_text_that_is_not_yaml_is_explained():
    assert userlib.check("a: [1")[2][0].startswith("This is not valid YAML")
    assert userlib.check(yaml.safe_dump(EARED))[2] == []


def test_warnings():
    warn = lambda **kw: "; ".join(userlib.check({**copy.deepcopy(EARED), **kw})[3])  # noqa: E731
    assert warn() == ""
    assert "kg·cm" in warn(sim={"stall_torque_nm": 9.4, "no_load_rpm": 60})
    assert "No mass given" in warn(mass_g=None)
    far = copy.deepcopy(EARED["interfaces"])
    far["ears"]["at"] = [-10, 0, -60]
    assert "Interface ears is not on the surface" in warn(interfaces=far)
    assert "Same ID as the built-in entry" in warn(id=SERVO)


# ---------------------------------------------------------------- what the model can do with it
def test_the_model_can_search_and_read_the_library():
    ctx, call = tools()
    assert [x["id"] for x in call("library_search", kind="mechanical")] == ["link/two-hole", "bracket/l", "spacer/standoff", "base/plate", "drive/gt2-pulley-20"]
    found = call("library_search", query="link")
    assert [x["id"] for x in found] == ["link/two-hole"] and "print template" in found[0]["about"]
    assert {x["id"] for x in call("library_search", category="servo")} == {"towerpro/mg996r", SERVO, "robotis/xl330-m288-t"} and call("library_search", query="no such thing") == []
    got = call("library_get", id=SERVO)
    assert got["sim"]["stall_torque_nm"] > 0 and "output" in got["interfaces"] and "sources" not in got
    with pytest.raises(ToolError, match="The library has no 'nope'"):
        call("library_get", id="nope")


def test_a_template_goes_into_the_draft_with_its_own_parameters():
    ctx, call = tools()
    ctx.draft["params"]["reach"] = 80
    r = call("library_insert", id="link/two-hole", part_id="rod", params={"length": "reach + 5"})
    assert r["params"]["rod_length"] == "reach + 5" and r["bbox_max"][0] == pytest.approx(85 + 7, abs=0.1)
    assert all(h["d_cad"] > 5 for h in r["holes"]), "holes are made larger by the printer rules"
    call("library_insert", id="link/two-hole", part_id="rod2")
    assert ctx.draft["params"]["rod2_length"] == 60 and ctx.draft["params"]["rod_length"] == "reach + 5"
    for kw, why, err in (({"id": "link/two-hole", "part_id": "rod"}, "already has a part rod", ToolError), ({"id": "link/two-hole", "part_id": "a-b"}, "letters, digits and underscores", IRError),
                         ({"id": "link/two-hole", "part_id": "c", "params": {"nope": 1}}, "has no parameter nope", IRError), ({"id": "towerpro/mg996r", "part_id": "c"}, "is not a print template", IRError)):
        with pytest.raises(err, match=why):
            call("library_insert", **kw)


def test_a_part_becomes_a_template_and_a_template_becomes_a_part():
    s = sample("gripper")
    e = userlib.extract(s["design"], "coupler")
    assert set(e["template"]["params"]) == {"coupler_len", "ground_len", "rocker_len", "crank_len", "pin_d"}, "values it uses only indirectly come along"
    p = userlib.save(e)
    body = userlib.build_entry(p)
    ps, part = userlib.instantiate(p, "c2")
    assert part["features"][1]["d"] == "c2_pin_d" and "c2_ground_len" in ps["c2_coupler_len"] and "sqrt" in ps["c2_coupler_len"]
    assert (body.bbox[1] - body.bbox[0])[1] == pytest.approx(12, abs=0.01)
    with pytest.raises(ValueError):
        userlib.extract(s["design"], "no_such_part")


# ---------------------------------------------------------------- a design that uses another servo
async def check_design(m: Manager, design: dict, **choices) -> tuple[dict, dict]:
    p = m.new_project("T", "Make a link that swings.", "swing-link", model="scripted", **choices)
    return p, await m.check(p["id"], design, "a design", wait=True)


async def test_the_swing_link_passes_with_the_servo_a_user_added(manager):
    userlib.save(EARED)
    p, v = await check_design(manager, l1_with("my/eared", "ears"))
    bad = [(r["check"], r["items"]) for r in manager.store.reports(p["id"], v["run"], v["n"]) if r["status"] in ("fail", "error")]
    assert v["status"] == "pass", bad
    fit = next(r for r in manager.store.reports(p["id"], v["run"], v["n"]) if r["check"] == "assembly.interface_fit")
    assert fit["metrics"]["holes"] == 8
    d = l1_with("my/eared", "ears")
    d["parts"]["base"]["features"].pop(2)
    _, w = await check_design(manager, d)
    assert w["status"] == "fail" and "overlap" in w["metrics"]["why"], "without the opening the servo body is inside the wall"


async def test_the_task_can_ask_for_one_model_and_the_check_holds_the_design_to_it(manager):
    userlib.save(EARED)
    _, v = await check_design(manager, l1_with("my/eared", "ears"), use=[SERVO])
    assert v["status"] == "fail" and v["metrics"]["why"] == f"servo uses my/eared, but this run requires {SERVO}"
    with pytest.raises(ValueError, match="The library has no"):
        manager.new_project("T", "x", use=["nothing/here"])


async def test_the_chosen_parts_are_told_to_the_model(manager):
    p = manager.new_project("T", "Make a link that swings.", "swing-link", model="claude-opus-5-5", use=[SERVO])
    text = "\n".join(x["text"] for x in manager.prompt(p["id"])["pieces"])
    assert f"The user wants these parts and no other servo: {SERVO} (" in text
    assert "no other servo" not in "\n".join(x["text"] for x in manager.prompt(manager.new_project("U", "x", model="claude-opus-5-5")["id"])["pieces"])


async def test_bolts_through_ears_get_nuts_and_a_longer_screw(manager):
    userlib.save(EARED)
    asm = Assembly(Design.model_validate(l1_with("my/eared", "ears")), rules(), ground="base.ground")
    making = plan(asm, rules())
    ear = next(s["screw"] for s in making["steps"] if s["screw"] and s["screw"]["screw"] == "M4")
    assert ear["nut"] and ear["length"] == 12 and ear["count"] == 4, "5 + 2.5 mm, a nut of 3.2 and 0.5 spare is 11.2, so 12"
    assert ear["note"] == "Passes through 5.0 + 2.5 mm, with an M4 nut on the other end"
    assert {b["title"] for b in making["buy"]} >= {"M4×12 screw", "M4 nut", "M3×8 screw", "Eared servo"}
    p, v = await check_design(manager, l1_with("my/eared", "ears"))
    await manager.act(p["id"], v["run"], v["n"], "print-files.export", {})
    d = manager.store.version_dir(p["id"], v["run"], v["n"]) / "print"
    bom, notes = ((d / f).read_text(encoding="utf-8-sig") for f in ("BOM.csv", "Assembly.md"))
    assert "Standard part,M4 nut,4" in bom and "Hardware,Eared servo,1" in bom and "Fasten servo with 4 × M4×12" in notes
    assert "mounting dimensions" not in notes, "dimensions that the user measured are not written as estimates"


async def test_a_run_keeps_the_library_it_started_with(manager):
    """When the library changes after a version was made, that version is still judged and exported with the library of its time."""
    p, v = await passed_version(manager)
    before = manager.store.run(p["id"], v["run"])
    moved = builtin()[SERVO].dump()
    moved["interfaces"]["output"]["holes"]["at"] = [[5, 0], [0, 5], [-5, 0], [0, -5]]
    moved["sim"]["stall_torque_nm"] = 0.1
    userlib.save(moved, original=SERVO)
    now = manager.snapshot(manager.store.project(p["id"]))
    assert now["library"] != before["snapshot"]["library"]
    out = await manager.act(p["id"], v["run"], v["n"], "print-files.export", {})
    assert "print/BOM.csv" in out["files"], "the old version can still be exported"
    again = await manager.recheck(p["id"])
    assert again["status"] != "pass", "a new check uses the changed library"
    assert manager.store.version(p["id"], v["run"], v["n"])["status"] == "pass"
