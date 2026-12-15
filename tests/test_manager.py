"""The core that owns projects and runs: real run processes with the scripted model, versions the user makes, and actions after a pass."""
import asyncio
import time

import pytest
from conftest import passed_version

from autorobot.core.manager import Manager
from autorobot.sdk import ActionError

MODEL = "claude-opus-5-5"


async def scripted(m: Manager, task: str = "swing-link") -> tuple[dict, dict]:
    ex = m.examples[task]
    p = m.new_project(ex["title"], ex["prompt"], task, ex.get("goals"), contract=ex.get("contract"), model="scripted")
    return p, await m.start(p["id"])


# ---------------------------------------------------------------- real processes
async def test_a_scripted_run_goes_from_start_to_a_pass(manager):
    seen = []

    async def listen(kind, data):
        seen.append(kind)
    manager.listeners.append(listen)
    p, r = await scripted(manager)
    with pytest.raises(ValueError, match="already has a run"):
        await manager.start(p["id"])
    r = await manager.wait(p["id"], r["id"])
    assert (r["status"], r["outcome"]) == ("passed", "passed") and r["usage"]["versions"] == 3 and r["usage"]["usd"] in (None, 0)
    vs = manager.store.versions(p["id"])
    assert [v["status"] for v in vs][-1] == "pass" and all(v["by"] == "model" for v in vs)
    kinds = [e["kind"] for e in manager.store.events(p["id"], r["id"])]
    assert kinds[0] == "user" and kinds[-1] == "finish" and kinds.index("assistant") < kinds.index("tool_call") < kinds.index("finish")
    assert {"run", "event", "usage", "version", "check"} <= set(seen) and seen.index("run") < seen.index("version")
    assert not manager.live and (p["id"], r["id"]) not in manager.live
    with pytest.raises(ValueError, match="has ended"):
        await manager.say(p["id"], r["id"], "hello")
    with pytest.raises(ValueError, match="has ended"):
        await manager.resume(p["id"], r["id"])


async def test_stop_ends_a_run_that_is_going(manager):
    p, r = await scripted(manager)
    await manager.stop(p["id"], r["id"])
    r = await manager.wait(p["id"], r["id"])
    assert (r["status"], r["outcome"]) == ("stopped", "stopped") and r["ended"]


async def test_closing_the_app_pauses_a_run_and_the_next_start_goes_on(manager):
    p, r = await scripted(manager)
    await asyncio.sleep(1.5)
    await manager.shutdown()
    r = manager.store.run(p["id"], r["id"])
    assert (r["status"], r["outcome"]) == ("paused", "closed") and not r.get("ended")
    again = Manager()
    assert again.recover() == 0, "a run that said goodbye is already paused"
    await again.resume(p["id"], r["id"])
    r = await again.wait(p["id"], r["id"])
    assert (r["status"], r["outcome"]) == ("passed", "passed")
    ns = [v["n"] for v in again.store.versions(p["id"])]
    assert ns == sorted(set(ns)) and ns[-1] == 3 and "resume" in [e["kind"] for e in again.store.events(p["id"], r["id"])]
    await again.shutdown()


async def test_a_run_whose_process_dies_can_be_resumed(manager):
    p, r = await scripted(manager)
    await asyncio.sleep(1.5)
    manager.live[p["id"], r["id"]].proc.kill()
    r = await manager.wait(p["id"], r["id"])
    assert (r["status"], r["outcome"]) == ("paused", "crash") and "Press Resume" in str(r["detail"])
    await manager.resume(p["id"], r["id"])
    assert (await manager.wait(p["id"], r["id"]))["outcome"] == "passed"


# ---------------------------------------------------------------- the rules for starting
async def test_the_rules_for_starting_a_run(manager, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    started = []

    async def launch(self, run, say=""):
        started.append(run)
    monkeypatch.setattr(Manager, "_launch", launch)
    p = manager.new_project("T", "Make a link.", "swing-link", model=MODEL, limits={"usd_per_run": 2})
    with pytest.raises(ValueError, match="There is no limit"):
        manager.new_project("T", "x", limits={"lines": 1})
    with pytest.raises(ValueError, match="Describe what it should do"):
        manager.new_project("T", " ")
    with pytest.raises(ValueError, match="greater than 0"):
        await manager.start(p["id"], limits={"turns": 0})
    r = await manager.start(p["id"], limits={"turns": "7"})
    assert r["limits"]["turns"] == 7 and r["limits"]["usd_per_run"] == 2 and r["limits_first"] == r["limits"] and started == [r]
    with pytest.raises(ValueError, match="already has a run"):
        await manager.start(p["id"])
    await manager.stop(p["id"], r["id"])
    assert manager.store.run(p["id"], r["id"])["status"] == "stopped", "a run without a process is closed in the files"
    with pytest.raises(ValueError, match="no key|key"):
        monkeypatch.delenv("ANTHROPIC_API_KEY")
        await manager.start(p["id"])


async def test_scripted_replay_only_plays_from_the_start(manager):
    p = manager.new_project("T", "Make a link.", "swing-link", model="scripted")
    for kw in ({"parent": {"run": "x", "n": 1}}, {"use_draft": True}, {"fork": {"run": "x", "turn": 1}}):
        with pytest.raises(ValueError, match="Scripted replay always plays from the start"):
            await manager.start(p["id"], **kw)
    q = manager.new_project("T", "Make a link.", "", model="scripted")
    with pytest.raises(ValueError, match="only works with the examples"):
        await manager.start(q["id"])
    u = manager.new_project("T", "x", "swing-link", use=["robotis/xc330-m288-t"], model="scripted")
    with pytest.raises(ValueError, match="cannot use the parts you chose"):
        await manager.start(u["id"])


async def test_the_monthly_limit_stops_runs_that_cost_money(manager, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(Manager, "_launch", lambda self, run, say="": asyncio.sleep(0))
    manager.settings.set("limits/usd_per_month", 5)
    p = manager.new_project("T", "Make a link.", "swing-link", model=MODEL)
    old = manager.store.add_run(p["id"], status="passed", usage={"usd": 4.0})
    manager.store.update_run(p["id"], old["id"], created=time.time() - 60)
    assert manager.month_usd() == 4.0
    r = await manager.start(p["id"])
    assert r["limits"]["usd_per_run"] == 1.0, "a run cannot cost more than what is left of the month"
    manager.store.update_run(p["id"], r["id"], status="stopped", usage={"usd": 1.0})
    with pytest.raises(ValueError, match="limit of \\$5 for this month is used up"):
        await manager.start(p["id"])
    long_ago = manager.store.add_run(p["id"], status="passed", usage={"usd": 100}, created=time.mktime((2020, 1, 15, 0, 0, 0, 0, 0, -1)))
    assert long_ago and manager.month_usd() == 5.0, "earlier months do not count"


async def test_recover_pauses_runs_that_were_open_when_the_app_closed(manager):
    p = manager.new_project("T", "Make a link.", "swing-link", model="scripted")
    ids = {s: manager.store.add_run(p["id"], status=s)["id"] for s in ("running", "waiting", "passed")}
    chk = manager.store.add_run(p["id"], kind="check", status="running")["id"]
    waiting_clock = manager.store.add_run(p["id"], status="paused", until=time.time() + 60)["id"]
    v = manager.store.add_version(p["id"], ids["running"], {"name": "x"}, "s", None, "model")
    manager.store.update_version(p["id"], ids["running"], v["n"], status="running")
    assert manager.recover() == 3
    got = {s: manager.store.run(p["id"], i) for s, i in ids.items()}
    assert [got[s]["status"] for s in ("running", "waiting", "passed")] == ["paused", "paused", "passed"] and got["running"]["outcome"] == "closed"
    assert manager.store.run(p["id"], chk)["status"] == "stopped" and manager.store.run(p["id"], waiting_clock)["until"] is None
    assert manager.store.version(p["id"], ids["running"], v["n"])["status"] == "error"


# ---------------------------------------------------------------- versions that the user makes
async def test_a_changed_design_becomes_a_version_made_by_you(manager):
    p, v = await passed_version(manager)
    assert (v["status"], v["by"]) == ("pass", "you") and v["n"] == 1
    run = manager.store.run(p["id"], v["run"])
    assert run["kind"] == "check" and run["title"] == "You" and run["status"] == "done" and run["outcome"] == "pass"
    design = manager.store.design(p["id"], v["run"], 1)
    design["params"] = {**design.get("params", {}), "added_by_a_test": 1}
    w = await manager.check(p["id"], design, "changed", parent={"run": v["run"], "n": 1}, wait=True)
    assert w["n"] == 2 and w["parent"] == {"run": v["run"], "n": 1} and w["by"] == "you"
    again = await manager.recheck(p["id"])
    assert again["n"] == 3 and again["parent"]["n"] == 2 and again["summary"].startswith("Checked again")
    with pytest.raises(ValueError):
        await manager.check(p["id"], {"not": "a design"}, "x")
    with pytest.raises(ValueError, match="no version yet"):
        await manager.recheck(manager.new_project("Empty", "x", model=MODEL)["id"])


async def test_actions_are_blocked_until_a_version_has_passed(manager):
    p, v = await passed_version(manager)
    rows = manager.actions("pass")
    assert {a["id"] for a in rows} >= {"export", "record"} and not any(a["blocked"] for a in rows)
    blocked = manager.actions("fail")
    assert blocked and all(a["blocked"] == "This version has not passed yet" for a in blocked if a.get("needs_pass"))
    manager.store.update_version(p["id"], v["run"], v["n"], status="fail")
    with pytest.raises(ActionError, match="has not passed yet"):
        await manager.act(p["id"], v["run"], v["n"], "print-files.export", {})
    with pytest.raises(ActionError, match="There is no action"):
        await manager.act(p["id"], v["run"], v["n"], "print-files.nothing", {})
    with pytest.raises(ActionError, match="There is no action"):
        await manager.act(p["id"], v["run"], v["n"], "nothing.export", {})


async def test_affected_finds_projects_that_use_a_part_or_a_printer(manager):
    p, v = await passed_version(manager)
    other = manager.new_project("Other", "Make a link.", model=MODEL, printer="bambu-x1c_0.4mm_pla")
    assert manager.affected("printer", "bambu-x1c_0.4mm_pla") == [{"id": p["id"], "title": p["title"], "n": 1, "run": v["run"], "status": "pass", "created": v["created"]}]
    assert manager.affected("printer", "nothing") == [] and other["id"] not in [x["id"] for x in manager.affected("printer", "bambu-x1c_0.4mm_pla")], "no version, nothing to redo"
    assert [x["id"] for x in manager.affected("part", "robotis/xc330-m288-t")] == [p["id"]] and manager.affected("part", "no-such-part") == []


async def test_how_a_print_turned_out_is_kept_for_the_next_run(manager):
    p, v = await passed_version(manager)
    rec = manager.record_made(p["id"], v["run"], 1, "tight", "the hinge", " pins too thick ")
    assert rec["sentence"] == "Version 1 was printed and built. Holes are too tight, at the hinge. pins too thick"
    assert manager.task(manager.store.project(p["id"]))["made"] == [rec["sentence"]] and manager.made(p["id"])[0]["result"] == "tight"
    with pytest.raises(ValueError, match="no result"):
        manager.record_made(p["id"], v["run"], 1, "great")
    with pytest.raises(ValueError):
        manager.record_made(p["id"], v["run"], 9, "ok")


# ---------------------------------------------------------------- small things
async def test_the_lock_on_the_checks_notices_a_change(manager):
    assert manager.checks_lock()["ok"] is False and manager.checks_lock()["locked"] is None
    on = manager.lock_checks()
    assert on["ok"] and on["locked"] == on["current"] and on["date"] == time.strftime("%Y-%m-%d")
    assert manager.lock_checks(False)["locked"] is None


async def test_the_prompt_and_the_storage_lists(manager):
    pr = manager.prompt()
    assert pr["tokens"] == sum(x["tokens"] for x in pr["pieces"]) > 100 and pr["pieces"][0]["text"]
    p = manager.new_project("My", "x", model=MODEL)
    assert manager.prompt(p["id"])["project"] == "My"
    s = {x["id"]: x for x in manager.storage()}
    assert set(s) >= {"projects", "library", "modules", "printers"} and s["projects"]["files"] >= 1
