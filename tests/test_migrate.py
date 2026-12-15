"""Data of version 0.1: one SQLite database and a folder per version."""
import hashlib
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
import yaml

from autorobot import vault
from autorobot.core import migrate
from autorobot.core.store import Store
from autorobot.ir import Design
from autorobot.library import reload_library

SCHEMA = """
create table experiments(id text primary key, created real, name text, spec text);
create table runs(id text primary key, created real, ended real, experiment_id text, rep integer, task_id text, task text, model text,
  status text, outcome text, detail text, snapshot text, compare_key text, parent_version integer, feedback text, usage text, owner text);
create table versions(id integer primary key autoincrement, run_id text, seq integer, parent_id integer, created real, origin text, summary text, design text, status text);
create table reports(version_id integer, gate text, stage text, status text, report text, created real, primary key(version_id, gate));
create table events(id integer primary key autoincrement, run_id text, ts real, kind text, data text);
"""
T0 = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
TASK = {"id": "l1-swing-link", "level": "L1", "title": "单舵机摆杆", "prompt": "设计一个桌面摆杆。", "contract": {"ground": "base.ground", "tip": "link.tip"}, "servos": [1, 1],
        "payload": {"frame": "link.tip", "mass_g": 100}, "max_duration_s": 6, "checks": [{"kind": "radius", "frame": "tip", "mm": 120, "tol": 0.5}, {"kind": "joint_range", "min_deg": 120}, {"kind": "not_known"}]}
CUSTOM = {"id": "custom-ab12cd", "level": "自定义", "title": "Cup lifter", "status": "ready", "prompt": "Lift a cup"}
DESIGN = {"name": "a", "params": {"w": 10}, "parts": {"base": {"title": "底座", "features": [{"id": "b", "shape": "box", "size": ["w", 10, 10]}], "interfaces": {"ground": {"at": [0, 0, 0], "z": [0, 0, -1]}}}}}


class Old:
    """Writes a small data folder like version 0.1 did."""

    def __init__(self, root: Path):
        self.root = root
        (root / "versions").mkdir(parents=True)
        (root / "libraries").mkdir()
        self.db = sqlite3.connect(root / "autorobot.db", isolation_level=None)
        self.db.executescript(SCHEMA)
        raw = json.dumps({k: p.dump() for k, p in list(reload_library().items())[:3]}, sort_keys=True).encode()
        self.library = hashlib.sha256(raw).hexdigest()[:12]
        (root / "libraries" / f"{self.library}.json").write_bytes(raw)

    def put(self, table, **kw):
        row = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in kw.items()}
        return self.db.execute(f"insert into {table}({','.join(row)}) values({','.join('?' * len(row))})", list(row.values())).lastrowid

    def run(self, id, at, task=TASK, **kw):
        snap = {"enabled": ["design"], "configs": {"print": {"profile": "bambu-x1c_0.4mm_pla"}}, "evaluator": "ac5a", "library": self.library, "budget": {"max_turns": 60, "max_submissions": 10, "max_minutes": 30, "max_output_tokens": 60000},
                "versions": {"mujoco": "3.13.0"}}
        usage = {"turns": 5, "tool_calls": 16, "tool_errors": 1, "submissions": 3, "input": 10, "output": 20, "cost": 0.25, "seconds": 3.5}
        self.put("runs", **{**dict(id=id, created=T0 + at, ended=T0 + at + 60, rep=None, task_id=task["id"], task=task, model="claude-opus-5-5", status="done", outcome="passed", detail="", snapshot=snap, compare_key="k", usage=usage, feedback=""), **kw})
        self.put("events", run_id=id, ts=T0 + at + 1, kind="user", data={"text": "# 任务", "first": True})
        self.put("events", run_id=id, ts=T0 + at + 2, kind="assistant", data={"text": "看一下", "thinking": "", "stop": "tools", "calls": 1})
        return id

    def version(self, run, at, seq, parent=None, origin="agent", status="pass", extra=None, design=DESIGN):
        vid = self.put("versions", run_id=run, seq=seq, parent_id=parent, created=T0 + at, origin=origin, summary=f"第 {seq} 版", design=design, status=status)
        d = self.root / "versions" / str(vid)
        for f in ("parts/base.stl", "meshes/base.stl", "model.xml", "scene.json", "replay.json", "print/base.stl", "bench/log.csv", "fusion/view.png"):
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_bytes(f.encode())
        rows = [("mujoco.task", "sim", status, {"mass_g": 31.5}), ("design.structure", "ir", "pass", {}), ("print.printability", "print", "pass", {"total_g": 31.2, "total_min": 72})]
        for gate, stage, st, metrics in rows:
            items = [{"level": "fail", "message": "半径差 2 mm", "where": {"part": "link"}}] if st == "fail" else []
            self.put("reports", version_id=vid, gate=gate, stage=stage, status=st, created=T0, report={"gate": gate, "module": gate.split(".")[0], "stage": stage, "title": "任务指标", "status": st, "summary": "ok", "items": items, "metrics": metrics, "ms": 3})
        if extra:
            (d / "extra.json").write_text(json.dumps({"print": extra}, ensure_ascii=False), encoding="utf-8")
            self.put("events", run_id=run, ts=T0 + at + 30, kind="action", data={"version_id": vid, "seq": seq, "action": "print.record", "title": "记录打印结果", "message": "已记录", "files": []})
        return vid


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "new"
    h.mkdir()
    monkeypatch.setenv("AUTOROBOT_HOME", str(h))
    monkeypatch.setenv("AUTOROBOT_VAULT", "memory")
    monkeypatch.delenv("AUTOROBOT_DATA", raising=False)
    monkeypatch.setattr(vault, "_vault", None)
    reload_library()
    yield h
    reload_library()


@pytest.fixture
def old(home, tmp_path):
    o = Old(tmp_path / "old")
    yield o
    o.db.close()


def fill(o: Old):
    o.put("experiments", id="e1", created=T0, name="Compare", spec={})
    o.run("raaaa1111", 0, experiment_id="e1", rep=1)
    a = o.version("raaaa1111", 10, 1, status="fail")
    b = o.version("raaaa1111", 20, 2, parent=a, extra={"result": "成功", "assembled": "能", "notes": "孔有点紧", "minutes": 80, "mass_g": None})
    o.put("events", run_id="raaaa1111", ts=T0 + 40, kind="finish", data={"outcome": "passed", "detail": ""})
    o.run("rbbbb2222", 100, parent_version=b, feedback="再轻一点", outcome="budget", detail="轮数用完（60）", model="my-own-model")
    o.version("rbbbb2222", 110, 1, parent=b, extra={"result": "失败", "assembled": "没试", "notes": "翘边", "minutes": None, "mass_g": None})
    o.version("raaaa1111", 200, 3, parent=b, origin="human", extra={"result": "成功", "assembled": "没试", "notes": "", "minutes": None, "mass_g": None})
    o.run("rcccc3333", 300, task=CUSTOM, status="running", outcome=None, ended=None, usage=None)
    o.version("rcccc3333", 310, 1, status="running")
    o.run("rdddd4444", 400, outcome="gave_up")


def tree(d: Path) -> dict[str, tuple]:
    return {f.relative_to(d).as_posix(): (f.stat().st_mtime_ns, f.stat().st_size, hashlib.sha1(f.read_bytes()).hexdigest() if f.is_file() and not f.name.endswith("-shm") else "") for f in sorted(d.rglob("*"))}


def test_everything_arrives(home, old, tmp_path):
    fill(old)
    before = tree(old.root)
    res = migrate.migrate_v01(old.root)
    assert tree(old.root) == before                         # not even a file next to the old database
    assert (res["projects"], res["runs"], res["versions"], res["library"]) == (2, 4, 5, 0)
    assert res["lost"] == 1                                 # the goal that does not exist
    with sqlite3.connect(res["backup"]) as db:
        assert db.execute("select count(*) from runs").fetchone()[0] == 4
    db.close()
    s = Store()
    assert {p["id"]: p["title"] for p in s.projects()} == {"swing-link": "单舵机摆杆", "cup-lifter": "Cup lifter"}
    p = s.project("swing-link")
    assert p["created"] == T0 and p["prompt"] == "设计一个桌面摆杆。" and p["example"] == "swing-link" and p["printer"] == "bambu-x1c_0.4mm_pla" and p["model"] == "claude-opus-5-5"
    assert [g["kind"] for g in p["goals"]] == ["servos", "payload", "radius", "joint_range", "duration"] and p["goals"][1] == {"kind": "payload", "frame": "tip", "mass_g": 100}
    r1, r2, r4 = s.runs("swing-link")
    assert r1["id"] == time.strftime("%Y%m%d-%H%M%S", time.localtime(T0)) + "-raaaa1111" and (r1["created"], r1["ended"]) == (T0, T0 + 60)
    assert (r1["status"], r1["outcome"], r1["old"]["experiment"], r1["old"]["rep"], r1["title"]) == ("passed", "passed", "e1", 1, "Claude Opus 5.5")
    assert r1["usage"]["versions"] == 3 and r1["usage"]["usd"] == 0.25 and r1["limits"] == {"turns": 60, "versions": 10, "minutes": 30, "output_tokens": 60000}
    assert (r2["status"], r2["outcome"], r2["detail"], r2["title"], r2["feedback"], r2["parent"]) == ("stopped", "limit", "轮数用完（60）", "my-own-model", "再轻一点", {"run": r1["id"], "n": 2})
    assert (r4["status"], r4["outcome"]) == ("stopped", "ended")
    vs = s.versions("swing-link")
    assert [(v["n"], v["run"], v["by"], v["status"]) for v in vs] == [(1, r1["id"], "model", "fail"), (2, r1["id"], "model", "pass"), (3, r2["id"], "model", "pass"), (4, r1["id"], "you", "pass")]
    assert vs[1]["parent"] == {"run": r1["id"], "n": 1} and vs[2]["parent"] == {"run": r1["id"], "n": 2} and vs[1]["created"] == T0 + 20
    assert {k: vs[0]["metrics"][k] for k in ("total_g", "mass_g", "failed", "why")} == {"total_g": 31.2, "mass_g": 31.5, "failed": "任务指标", "why": "半径差 2 mm"}
    assert Design.model_validate(s.design("swing-link", r1["id"], 1)).env()["w"] == 10
    reports = s.reports("swing-link", r1["id"], 1)
    assert [(x["check"], x["module"], x["stage"]) for x in reports] == [("structure.references", "structure", "structure"), ("printability.printability", "printability", "print"), ("simulation.goals", "simulation", "sim")]
    d = s.version_dir("swing-link", r1["id"], 2)
    assert sorted(f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file()) == ["bench/log.csv", "design.json", "extra.json", "fusion/view.png", "print/base.stl", "reports.json", "version.yaml"]
    assert s.extra("swing-link", r1["id"], 2)["print"] == {"result": "It all fits", "notes": "孔有点紧", "minutes": 80, "mass_g": None}
    assert s.extra("swing-link", r2["id"], 3)["print"]["result"] == "The print failed" and "Not put together" in s.extra("swing-link", r1["id"], 4)["print"]["notes"]
    made = [yaml.safe_load(f.read_text(encoding="utf-8")) for f in sorted((home / "projects" / "swing-link" / "made").iterdir())]
    assert [(m["n"], m["result"]) for m in made] == [(2, "ok"), (3, "other")] and made[0]["sentence"] == "Version 2 was printed and built. It fits and moves. 孔有点紧" and made[0]["at"] == T0 + 50
    ev = s.events("swing-link", r1["id"])
    assert ev[0] == {"t": T0 + 1, "kind": "user", "text": "# 任务", "first": True}
    act = [e for e in ev if e["kind"] == "action"]
    assert [(e["n"], e["action"]) for e in act] == [(2, "print-files.record"), (4, "print-files.record")] and "version_id" not in act[0]
    assert [e for e in ev if e["kind"] == "finish"][0]["status"] == "passed"
    c, = s.runs("cup-lifter")
    assert (c["status"], c["outcome"], c["ended"]) == ("stopped", "closed", T0 + 302) and s.versions("cup-lifter")[0]["status"] == "error"
    assert [x["id"] for x in r1["snapshot"]["modules"]] == ["structure", "assembly", "printability", "simulation"]
    assert r1["snapshot"]["library"] == old.library and (home / "snapshots" / "library" / f"{old.library}.json").exists()
    assert not list((home / "cache").glob("migrate-*"))


def test_runs_once(home, old, monkeypatch):
    assert migrate.migrate_if_needed() is None
    fill(old)
    monkeypatch.setenv("AUTOROBOT_DATA", str(old.root))
    res = migrate.migrate_if_needed()
    assert res["projects"] == 2 and json.dumps(res)
    assert migrate.migrate_if_needed() is None and len(Store().projects()) == 2
    Store().delete_project("swing-link")
    assert migrate.migrate_if_needed() is None and len(Store().projects()) == 1
    assert str(old.root.resolve()) in yaml.safe_load((home / "migrated.yaml").read_text(encoding="utf-8"))


def test_default_place_is_in_the_workspace(home, tmp_path):
    o = Old(home / "data")
    o.run("raaaa1111", 0)
    o.db.close()
    before = tree(home / "data")
    assert migrate.migrate_if_needed()["runs"] == 1 and tree(home / "data") == before


def test_names_that_are_taken(home, old):
    fill(old)
    Store().add_project(title="Swing link", prompt="mine")
    migrate.migrate_v01(old.root)
    assert {p["id"] for p in Store().projects()} == {"swing-link", "swing-link-2", "cup-lifter"} and Store().project("swing-link")["prompt"] == "mine"


def test_empty_database(home, old, monkeypatch):
    monkeypatch.setenv("AUTOROBOT_DATA", str(old.root))
    assert migrate.migrate_if_needed() is None and (home / "migrated.yaml").exists() and Store().projects() == [] and not list((home / "snapshots").glob("*/*"))


@pytest.mark.parametrize("data", [b"", b"this is not a database" * 100, b"SQLite format 3\0" + b"\xff" * 5000])
def test_not_a_database(home, tmp_path, monkeypatch, data):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "autorobot.db").write_bytes(data)
    monkeypatch.setenv("AUTOROBOT_DATA", str(d))
    res = migrate.migrate_if_needed()
    if data:
        assert res["projects"] == 0 and "damaged" in res["problem"] and Path(res["backup"]).read_bytes() == data
    assert (d / "autorobot.db").read_bytes() == data and migrate.migrate_if_needed() is None and Store().projects() == []


def test_damaged_pages(home, old):
    for i in range(40):
        rid = old.run(f"r{i:08d}", i * 10)
        old.version(rid, i * 10 + 5, 1)
    old.db.execute("pragma wal_checkpoint(truncate)")
    old.db.close()
    f = old.root / "autorobot.db"
    raw = bytearray(f.read_bytes())
    page = int.from_bytes(raw[16:18], "big")
    hits = [i for i in range(1, len(raw) // page) if raw[i * page] == 13 and b"r000000" in raw[i * page:(i + 1) * page] and b"evaluator" in raw[i * page:(i + 1) * page]]
    raw[hits[len(hits) // 2] * page:(hits[len(hits) // 2] + 1) * page] = b"\xff" * page          # one page with a few runs is gone
    f.write_bytes(raw)
    res = migrate.migrate_v01(old.root)
    s = Store()
    assert 20 < res["runs"] < 40 and res["lost"] > 0 and "damaged records" in res["problem"]
    assert len(s.runs("swing-link")) == res["runs"] and res["versions"] == len(s.versions("swing-link")) >= res["runs"]


def test_damaged_fields(home, old):
    fill(old)
    old.db.execute("update versions set design='{\"cut' where id in (1, 2)")
    (old.root / "versions" / "1" / "design.json").write_text(json.dumps(DESIGN), encoding="utf-8")       # the folder still has it
    old.db.execute("update runs set task='nonsense', snapshot=null, usage='[1]' where id='rbbbb2222'")
    old.db.execute("update events set data='{' where kind='assistant'")
    old.db.execute("drop table reports")
    res = migrate.migrate_v01(old.root)
    s = Store()
    assert res["runs"] == 4 and res["versions"] == 4 and res["lost"] >= 5
    assert s.runs("swing-link")[1]["outcome"] == "limit" and s.design("swing-link", s.versions("swing-link")[0]["run"], 1) == DESIGN


def test_nothing_changes_when_it_fails(home, old, monkeypatch):
    fill(old)
    (home / "settings.yaml").write_text("theme: dark\n", encoding="utf-8")
    mine = Store().add_project(title="Mine", prompt="x")["id"]
    before = {k: v[1:] for k, v in tree(home).items() if not k.startswith("cache")}
    monkeypatch.setenv("AUTOROBOT_DATA", str(old.root))
    real, calls = Path.rename, []

    def rename(self, dst):
        if self.parent.name == "projects":
            calls.append(self.name)
            if len(calls) == 2:
                raise PermissionError("in use")
        return real(self, dst)
    monkeypatch.setattr(Path, "rename", rename)
    res = migrate.migrate_if_needed()
    assert "in use" in res["problem"] and res["projects"] == 0 and len(calls) == 2
    assert [p["id"] for p in Store().projects()] == [mine] and not (home / "migrated.yaml").exists() and not list((home / "backups").iterdir()) and not list((home / "snapshots").glob("*/*")) and not list((home / "cache").glob("migrate-*"))
    assert {k: v for k, v in before.items() if "." in k.split("/")[-1]} == {k: v[1:] for k, v in tree(home).items() if not k.startswith("cache") and "." in k.split("/")[-1]}
    monkeypatch.setattr(Path, "rename", real)
    assert migrate.migrate_if_needed()["projects"] == 2     # the next start


REAL = Path.home() / ".autorobot" / "data"


@pytest.mark.skipif(not (REAL / "autorobot.db").exists(), reason="no data of version 0.1 on this computer")
def test_real_data_of_this_computer(home, tmp_path):
    """Works on a copy. The real folder is only read."""
    d = tmp_path / "copy"
    shutil.copytree(REAL, d, ignore=shutil.ignore_patterns("locks", "*-shm"))
    with sqlite3.connect(d / "autorobot.db") as db:
        want = [db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("runs", "versions")]
    db.close()
    res = migrate.migrate_v01(d)
    assert [res["runs"], res["versions"]] == want and "problem" not in res


OLD = os.environ.get("AUTOROBOT_TEST_V01")


@pytest.mark.skipif(not OLD, reason="AUTOROBOT_TEST_V01 is not set to a data folder that version 0.1 made")
async def test_data_made_by_the_real_old_version(home):
    """The versions can be shown, built again and checked."""
    from autorobot.core.manager import Manager
    from autorobot.server import Server
    res = migrate.migrate_v01(Path(OLD))
    assert "problem" not in res and res["versions"] > 0
    m = Manager()
    srv = Server(m, "t")
    try:
        assert m.recover() == 0
        for p in m.store.projects():
            d = await srv.cmd_project_get(p["id"])
            assert d["versions"] and all(d["events"].values()) and all(p["goals"] for _ in d["runs"])
            for v in d["versions"]:
                at = (p["id"], v["run"], v["n"])
                assert not (await srv.cmd_version_get(*at))["rebuilt"]
                assert (await srv.cmd_run_turns(*at[:2]))["turns"] == [] and (await srv.cmd_run_export(*at[:2]))["url"]
                if v["status"] == "pass":
                    await srv.cmd_version_rebuild(*at)
                    x = await srv.cmd_version_get(*at)
                    assert x["rebuilt"] and x["servos"] and x["making"] and x["version"]["status"] == "pass"
                    again = await m.check(p["id"], x["design"], "again", {"run": v["run"], "n": v["n"]}, wait=True)
                    assert again["status"] == "pass", (p["id"], again)
    finally:
        await m.shutdown()
