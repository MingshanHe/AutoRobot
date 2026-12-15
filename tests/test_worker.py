"""The helper process for quick answers while editing: preview, part swaps, suggested fixes, and the JSON-line protocol around them."""
import asyncio
import copy
import json
import sys

import pytest
from conftest import ROOT, rules, sample

from autorobot.core import worker
from autorobot.core.modules import Modules
from autorobot.paths import sub
from autorobot.settings import Settings

SERVO = "robotis/xc330-m288-t"
WEAKER = "robotis/xl330-m288-t"


def snap() -> dict:
    return {"modules": Modules(Settings()).freeze("Standard"), "rules": rules()}


def too_long(length: int = 270) -> tuple[dict, dict]:
    s = sample("swing-link")
    d = copy.deepcopy(s["design"])
    d["params"]["link_len"] = length
    return d, s["task"]


# ---------------------------------------------------------------- preview
@pytest.mark.parametrize("name", ["swing-link", "planar-arm", "gripper"])
def test_a_preview_has_the_shape_the_weight_and_the_motion(name):
    s = sample(name)
    p = worker.preview(s["design"], s["task"], rules())
    assert "problem" not in p and p["mass_g"] > 5 and 0 < p["print_g"] < p["mass_g"] and p["minutes"] > 1 and p["ms"] >= 0
    assert p["params"].keys() == s["design"]["params"].keys() and all(isinstance(v, (int, float)) for v in p["params"].values()) and p["servos"] and p["replay"]
    assert p["scene"]["instances"] and all((sub("cache", "preview") / i["mesh"]).stat().st_size > 100 for i in p["scene"]["instances"])
    assert {k: v["count"] for k, v in p["parts"].items()} and all(v["minutes"] > 0 for v in p["parts"].values())


def test_a_preview_without_the_simulation_is_quicker_and_has_no_servos():
    s = sample("swing-link")
    p = worker.preview(s["design"], s["task"], rules(), sim=False)
    assert "servos" not in p and "replay" not in p and p["mass_g"] > 0


def test_meshes_are_named_by_their_content():
    s = sample("swing-link")
    a = worker.preview(s["design"], s["task"], rules(), sim=False)
    b = worker.preview(s["design"], s["task"], rules(), sim=False)
    assert [i["mesh"] for i in a["scene"]["instances"]] == [i["mesh"] for i in b["scene"]["instances"]]
    d, _ = too_long(150)
    c = worker.preview(d, s["task"], rules(), sim=False)
    assert {i["mesh"] for i in c["scene"]["instances"]} != {i["mesh"] for i in a["scene"]["instances"]}
    assert len(list(sub("cache", "preview").glob("*.stl"))) >= 3


def test_a_broken_draft_gives_a_problem_and_not_an_exception():
    s = sample("swing-link")
    d = copy.deepcopy(s["design"])
    d["instances"]["base"]["part"] = "no_such_part"
    assert "no_such_part" in worker.preview(d, s["task"], rules())["problem"]
    d = copy.deepcopy(s["design"])
    d["params"]["link_len"] = "(oops"
    assert worker.preview(d, s["task"], rules())["problem"]


def test_settle_solves_a_planned_path_again_after_a_length_changed():
    s = sample("planar-arm")
    assert (s["design"].get("motion") or {}).get("plan") and worker.settle(s["design"], s["task"], rules()) == s["design"], "an unchanged design keeps its motion"
    d = copy.deepcopy(s["design"])
    d["params"]["upper_len"] = 72
    now = worker.settle(d, s["task"], rules())
    assert now["params"] == d["params"] and now["motion"]["tracks"] != d["motion"]["tracks"] and d["motion"] == s["design"]["motion"], "new angles for the shorter arm; the draft is not changed"
    plain = sample("swing-link")
    assert worker.settle(plain["design"], plain["task"], rules()) is plain["design"]


# ---------------------------------------------------------------- swapping
def test_swapping_a_part_follows_into_the_screw_patterns():
    s = sample("swing-link")
    d = worker.swap(s["design"], SERVO, WEAKER)
    assert d["instances"]["servo"]["lib"] == WEAKER and s["design"]["instances"]["servo"]["lib"] == SERVO, "the draft is not changed in place"
    flat = json.dumps(d)
    assert SERVO not in flat and flat.count(WEAKER) == json.dumps(s["design"]).count(SERVO)
    assert worker.swap(s["design"], "nothing", WEAKER) == s["design"]


def test_swaps_lists_parts_of_the_same_kind_with_the_interfaces_in_use():
    s = sample("swing-link")
    got = worker.swaps(s["design"], SERVO)
    assert [x["id"] for x in got] == [WEAKER] and got[0]["stall"] < 1 and got[0]["title"] and got[0]["estimate"] is True
    assert worker.swaps(s["design"], "nothing") == []
    ids = [x["id"] for x in worker.swaps(s["design"], WEAKER)]
    assert SERVO in ids and WEAKER not in ids, "no interface is in use for a part the design does not have, so every servo qualifies"


# ---------------------------------------------------------------- fixes
def test_a_fix_for_a_part_that_is_too_long_moves_the_design_on_even_when_it_is_not_all_solved():
    d, task = too_long()
    fixes = worker.fixes(d, task, snap(), seconds=20)
    f = fixes[0]
    assert f["params"] == {"link_len": 216.0} and "link_len" in f["title"] and f["unit"] == "mm" and f["before"] == 290 and f["limit"] == 256 and f["mass_g"] < 0
    assert f["passes"] is False and f["left"] == 1 and "required 120" in f["next"], "the printer is happy now, but the goal that the tip is at 120 mm is not"
    assert d["params"]["link_len"] == 270 and f["design"]["params"]["link_len"] == 216, "the draft is not changed"
    assert not any(x["check"] == "printability.printability" for x in worker._fails(worker.Checker(task, snap()).run(f["design"])))
    assert all(g["score"] >= f["score"] for g in fixes)


def test_nothing_is_suggested_for_a_design_that_has_no_problem():
    s = sample("swing-link")
    assert worker.fixes(s["design"], s["task"], snap(), seconds=5) == []


def test_the_checker_stops_after_the_first_stage_that_fails():
    d, task = too_long()
    reports = worker.Checker(task, snap()).run(d)
    assert any(r["status"] == "fail" for r in reports) and {r["stage"] for r in reports} == {"structure", "geometry", "assembly", "print"}
    ok = worker.Checker(task, snap()).run(sample("swing-link")["design"])
    assert "sim" in {r["stage"] for r in ok} and not any(r["status"] == "fail" for r in ok)
    assert [r["check"] for r in worker.Checker(task, snap()).run(sample("swing-link")["design"], upto="structure.motion")][-1] == "structure.motion"


def test_a_score_prefers_further_along_then_fewer_and_smaller_failures():
    ok = [{"status": "pass", "stage": "sim", "items": []}]
    f = lambda stage, n, m: [{"status": "fail", "stage": stage, "check": "c", "title": "t", "items": [{"level": "fail", "measured": m, "limit": 1.0} for _ in range(n)]}]  # noqa: E731
    assert worker._score(ok) < worker._score(f("sim", 1, 2))
    assert worker._score(f("sim", 1, 2)) < worker._score(f("print", 1, 2)), "a later stage is better"
    assert worker._score(f("print", 1, 2)) < worker._score(f("print", 2, 2)) and worker._score(f("print", 1, 1.5)) < worker._score(f("print", 1, 3))


# ---------------------------------------------------------------- the process
class Worker:
    def __init__(self, proc):
        self.proc = proc

    async def send(self, *msgs: dict) -> None:
        self.proc.stdin.write(b"".join((json.dumps(m) + "\n").encode() for m in msgs))
        await self.proc.stdin.drain()

    async def read(self, n: int) -> list[dict]:
        return [json.loads(await asyncio.wait_for(self.proc.stdout.readline(), 60)) for _ in range(n)]


@pytest.fixture
async def process():
    proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "autorobot.core.worker", cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    yield Worker(proc)
    if proc.returncode is None:
        proc.stdin.close()
        await asyncio.wait_for(proc.wait(), 20)


async def test_the_process_answers_json_lines_skips_old_previews_and_survives_errors(process):
    s = sample("swing-link")
    pv = {"design": s["design"], "task": s["task"], "rules": rules(), "sim": False}
    await process.send({"id": 1, "do": "preview", "args": pv}, {"id": 2, "do": "preview", "args": pv}, {"id": 3, "do": "swaps", "args": {"design": s["design"], "old": SERVO}})
    got = {m["id"]: m for m in await process.read(3)}
    assert got[1] == {"id": 1, "skipped": True}, "an older preview is skipped when a newer one waits"
    assert got[2]["result"]["mass_g"] > 0 and [x["id"] for x in got[3]["result"]] == [WEAKER]
    await process.send({"id": 4, "do": "nonsense", "args": {}}, {"id": 5, "do": "preview", "args": {**pv, "design": {"name": "x"}}})
    got = {m["id"]: m for m in await process.read(2)}
    assert got[4]["error"] == "nonsense" and got[5]["result"]["problem"] == "The design has no instances yet", "a broken request is an answer, and the process goes on"
    await process.send({"id": 6, "do": "swap", "args": {"design": s["design"], "old": SERVO, "new": WEAKER, "task": s["task"], "rules": rules()}})
    (m,) = await process.read(1)
    assert m["result"]["instances"]["servo"]["lib"] == WEAKER


async def test_the_process_answers_a_fix_request_with_a_list(process):
    d, task = too_long()
    await process.send({"id": 1, "do": "fixes", "args": {"design": d, "task": task, "snap": snap(), "seconds": 20}})
    (m,) = await process.read(1)
    assert m["id"] == 1 and m["result"][0]["params"] == {"link_len": 216.0} and m["result"][0]["design"]["params"]["link_len"] == 216.0


async def test_the_manager_talks_to_the_helper(manager):
    s = sample("swing-link")
    p = manager.new_project("T", "x", "swing-link", model="scripted")
    got = await manager.preview(p["id"], s["design"], sim=False)
    assert got["mass_g"] > 0 and "servos" not in got
    assert [x["id"] for x in await manager.swaps(s["design"], SERVO)] == [WEAKER]
    assert (await manager.swap(p["id"], s["design"], SERVO, WEAKER))["instances"]["servo"]["lib"] == WEAKER
    d, _ = too_long()
    fx = await manager.fixes(p["id"], d, tag="t1")
    assert fx and fx[0]["params"] == {"link_len": 216.0}
    assert manager.helper.proc.returncode is None
    manager.helper.proc.kill()
    await manager.helper.proc.wait()
    assert (await manager.preview(p["id"], s["design"], sim=False))["mass_g"] > 0, "a helper that died is started again"
