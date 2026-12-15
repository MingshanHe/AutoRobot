"""Bring the runs of AutoRobot 0.1 into the workspace.

Version 0.1 kept everything in one SQLite database next to a folder with the files of each version. Now every project is a folder.
The old folder is only read: the database is copied first, because opening it would already write files next to it.
All projects are built in the cache, counted, and then moved into the workspace together. Either everything arrives or nothing.
Text that the old version wrote in Chinese stays as it is.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import traceback
import uuid
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import goals, printers
from ..library import LibPart, save_snapshot
from ..models.catalog import Catalog
from ..msg import msg
from ..paths import home_dir, sub, write_atomic
from ..runner import goal_rows, key_numbers
from ..sdk import STAGE_INDEX
from ..settings import Settings
from .modules import Modules
from .store import Store, dump_yaml, read_json, read_yaml, slug

DB = "autorobot.db"
EXAMPLES = {"l1-swing-link": "swing-link", "l2-planar-arm": "planar-arm", "l3-fourbar-gripper": "gripper", "l4-walking-leg": "walking-leg", "l5-small-robot": "small-robot"}
STAGE = {"ir": "structure", "native": "fusion", "build": "made"}
CHECK = {"design.structure": "structure.references", "design.solid": "structure.solids", "design.closure": "assembly.closure", "design.overlap": "assembly.overlap",
         "library.interface_fit": "assembly.interface_fit", "library.provenance": "assembly.provenance", "mujoco.motion": "structure.motion", "mujoco.tracking": "simulation.tracking",
         "mujoco.torque": "simulation.torque", "mujoco.self_collision": "simulation.self_collision", "mujoco.task": "simulation.goals", "print.printability": "printability.printability",
         "print.fit_check": "printability.fit_check", "print.print_result": "print-files.print_result"}
ACTION = {"print.export": "print-files.export", "print.record": "print-files.record"}
OUTCOME = {"budget": "limit", "gave_up": "ended", "api_error": "service", "interrupted": "closed"}       # the others kept their name
LIMIT = {"max_turns": "turns", "max_submissions": "versions", "max_minutes": "minutes", "max_output_tokens": "output_tokens"}
SAME = ("structure", "assembly", "printability", "simulation")      # the modules that took over the checks
COLUMNS = {"spec", "task", "snapshot", "usage", "design", "report", "data"}     # these hold JSON


# ---------------------------------------------------------------- once, at the first start
def migrate_if_needed() -> dict | None:
    """Move the old data if there is any that was not moved yet. Returns what migrate_v01 returns, or None when there was nothing to do."""
    marker = home_dir() / "migrated.yaml"
    try:
        done = read_yaml(marker) if marker.exists() else {}
    except Exception:                               # never move everything a second time because of a damaged note
        return None
    for old in dict.fromkeys(Path(p).resolve() for p in (os.environ.get("AUTOROBOT_DATA"), home_dir() / "data") if p):
        if str(old) in done or not (old / DB).is_file():
            continue
        try:
            out = migrate_v01(old)
        except Exception as e:                      # nothing has changed, so the next start tries again
            traceback.print_exc(file=sys.stderr)
            return {"projects": 0, "runs": 0, "versions": 0, "library": 0, "backup": "", "problem": msg("The data of version 0.1 could not be moved: {}", f"{type(e).__name__}: {e}"[:300])}
        done[str(old)] = {"at": round(time.time()), **out}
        write_atomic(marker, "# Data of older versions that is already in this workspace\n" + dump_yaml(done))
        if out["projects"] or out.get("problem"):
            return out
    return None


def migrate_v01(old_root: Path) -> dict:
    """Returns {projects, runs, versions, library, backup} and, when something could not be read, {lost, problem}."""
    old_root = Path(old_root)
    work = sub("cache") / f"migrate-{uuid.uuid4().hex[:8]}"
    work.mkdir()
    undo: list[Path] = []
    snapshots = lambda: set((home_dir() / "snapshots").glob("*/*"))  # noqa: E731
    before = snapshots()
    try:
        backup = _backup(old_root, work)
        undo.append(backup)
        old = _Old(backup, work)
        m = _Move(old, old_root, Store(work))
        m.build()
        want = {"projects": len(m.projects), "runs": len(m.runs), "versions": len(m.versions)}
        _check(Store(work), m.projects, want)
        for f in m.snapshots:
            if not (sub("snapshots", "library") / f.name).exists():
                shutil.copyfile(f, sub("snapshots", "library") / f.name)
        here = sub("projects")
        for id in m.projects:
            (work / "projects" / id).rename(here / id)
            undo.append(here / id)
        _check(Store(), m.projects, want)
        undo, before = [], snapshots()
        lost = old.lost + m.lost
        return {**want, "library": sum(1 for _ in (home_dir() / "library").rglob("*.yaml")), "backup": str(backup),
                **({"lost": lost, "problem": msg("{} damaged records of version 0.1 could not be read. A copy of the old database is in the folder backups", lost)} if lost else {}),
                **({"problem": msg("The database of version 0.1 is damaged and could not be read. A copy of it is in the folder backups")} if old.dead else {})}
    finally:
        for p in [*undo, *(snapshots() - before)]:  # something went wrong: the workspace is again as it was
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def _check(s: Store, ids: list[str], want: dict) -> None:
    have = {"projects": sum((s.dir(i) / "project.yaml").exists() and not s.project(i).get("problem") for i in ids), "runs": sum(len(s.runs(i)) for i in ids), "versions": sum(len(s.versions(i)) for i in ids)}
    if have != want:
        raise ValueError(f"expected {want}, found {have}")


# ---------------------------------------------------------------- reading the old database
def _backup(old_root: Path, work: Path) -> Path:
    """A copy of the database in one file. Changes that are still in the -wal file are in it."""
    names = [n for n in (DB, DB + "-wal") if (old_root / n).exists()]
    stamp = lambda: [((old_root / n).stat().st_mtime_ns, (old_root / n).stat().st_size) for n in names]  # noqa: E731
    for _ in range(5):                              # version 0.1 may still be running
        before = stamp()
        for n in names:
            shutil.copyfile(old_root / n, work / n)
        if stamp() == before:
            break
        time.sleep(0.2)
    dst = sub("backups") / f"autorobot-0.1-{time.strftime('%Y%m%d-%H%M%S')}.db"
    raw = [(work / n).read_bytes() for n in names]
    try:
        with closing(sqlite3.connect(work / DB)) as a, closing(sqlite3.connect(dst)) as b:
            a.backup(b)
            b.execute("pragma journal_mode=delete")
    except sqlite3.DatabaseError:                   # damaged: keep the bytes as they are
        dst.write_bytes(raw[0])
    return dst


class _Old:
    """The rows of the old tables. Damaged rows are left out and counted."""

    def __init__(self, db: Path, work: Path):
        self.lost, self.dead = 0, False
        shutil.copyfile(db, work / "read.db")       # reading must not touch the backup either
        with closing(sqlite3.connect(work / "read.db")) as con:
            con.row_factory = sqlite3.Row
            con.text_factory = lambda b: b.decode("utf-8", "replace")
            try:
                tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            except sqlite3.DatabaseError:
                tables, self.dead = set(), True
            self.runs, self.versions, self.reports, self.events = (self._rows(con, t) if t in tables else [] for t in ("runs", "versions", "reports", "events"))

    def _rows(self, con: sqlite3.Connection, table: str) -> list[dict]:
        try:
            rows = con.execute(f"select * from {table} order by rowid").fetchall()
        except sqlite3.DatabaseError:               # a damaged page: take the rows one by one
            rows = []
            try:
                last = con.execute(f"select max(rowid) from {table}").fetchone()[0] or 0
            except sqlite3.DatabaseError:
                last = 100_000
            for i in range(1, min(last, 1_000_000) + 1):
                try:
                    rows += con.execute(f"select * from {table} where rowid=?", (i,)).fetchall()
                except sqlite3.DatabaseError:
                    self.lost += 1
        return [{k: _json(r[k]) if k in COLUMNS else r[k] for k in r.keys()} for r in rows]


def _json(v: Any) -> Any:
    try:
        return json.loads(v) if v else None
    except (ValueError, TypeError):
        return None


def _num(v: Any, default: Any = None) -> Any:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


# ---------------------------------------------------------------- building the projects
class _Move:
    def __init__(self, old: _Old, root: Path, store: Store):
        self.old, self.root, self.store = old, root, store
        self.settings = Settings()
        self.models = Catalog(self.settings).models()
        mods = Modules(self.settings)
        self.modules = [mods._freeze(i, None) for i in SAME if old.runs and i in mods.all and not mods.all[i].mine]
        self.projects: list[str] = []
        self.runs: dict[str, tuple[str, str]] = {}          # old id -> project, new id
        self.versions: dict[int, tuple[str, str, int]] = {}         # old id -> project, run, number
        self.snapshots: list[Path] = []
        self.lost = 0

    def build(self) -> None:
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in sorted(self.old.runs, key=lambda r: _num(r["created"], 0)):
            if r["id"]:
                groups[str(r["task_id"] or "project")].append(r)
        versions = defaultdict(list)
        for v in sorted(self.old.versions, key=lambda v: (_num(v["created"], 0), v["id"])):
            versions[v["run_id"]].append(v)
        known = {r["id"] for r in self.old.runs}
        self.lost += sum(len(vs) for rid, vs in versions.items() if rid not in known)
        self.by_version, self.by_run = defaultdict(list), defaultdict(list)
        for x in self.old.reports:
            self.by_version[x["version_id"]].append(x)
        for e in self.old.events:
            self.by_run[e["run_id"]].append(e)
        for task_id, rows in groups.items():
            project = self._project(task_id, rows)
            for r in rows:
                self.runs[r["id"]] = (project, f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(_num(r['created'], 0)))}-{slug(str(r['id']))[:12]}")
            n = 0
            for v in sorted((v for r in rows for v in versions[r["id"]]), key=lambda v: (_num(v["created"], 0), v["id"])):
                v["design"] = v["design"] if isinstance(v["design"], dict) else _read(self.root / "versions" / str(v["id"]) / "design.json")
                if not isinstance(v["design"], dict):
                    self.lost += 1
                    continue
                n += 1                              # versions are now numbered over the whole project
                self.versions[v["id"]] = (*self.runs[v["run_id"]], n)
            for r in rows:
                self._run(r)
                for v in versions[r["id"]]:
                    if v["id"] in self.versions:
                        self._version(v)

    def _project(self, task_id: str, rows: list[dict]) -> str:
        last = rows[-1]
        task = next((r["task"] for r in reversed(rows) if isinstance(r["task"], dict)), {})
        example = EXAMPLES.get(task_id, "")
        title = str(task.get("title") or example or task_id)
        base, n = example or (slug(title) if slug(title) != "project" else slug(task_id)), 1
        id = base
        while id in self.projects or Store().dir(id).exists():
            n += 1
            id = f"{base}-{n}"
        self.projects.append(id)
        profile = _dict(_dict(_dict(last["snapshot"]).get("configs")).get("print")).get("profile")
        p = {"title": title[:80], "created": _num(rows[0]["created"], time.time()), **self._task(task, example, True), "model": last["model"] if last["model"] in self.models else self.settings.get("model"),
             "printer": profile if self._printer(profile) else self.settings.get("printer"), "setup": "Standard", "limits": {}}
        write_atomic(self.store.dir(id) / "project.yaml", dump_yaml(p))
        return id

    @staticmethod
    def _printer(id: Any) -> dict | None:
        try:
            return printers.load(id)
        except (ValueError, KeyError, TypeError, OSError):
            return None

    def _task(self, t: dict, example: str, count: bool = False) -> dict:
        """The old fields for servos, load and time are goals like all others now."""
        contract = {str(k): str(v) for k, v in _dict(t.get("contract")).items()}
        role = {v: k for k, v in contract.items()}
        rows: list[dict] = []
        if isinstance(t.get("servos"), list) and len(t["servos"]) == 2:
            rows.append({"kind": "servos", "min": t["servos"][0], "max": t["servos"][1]})
        if isinstance(t.get("payload"), dict):
            rows.append({"kind": "payload", "frame": role.get(t["payload"].get("frame"), t["payload"].get("frame")), "mass_g": t["payload"].get("mass_g")})
        rows += [c for c in t.get("checks") or [] if isinstance(c, dict)]
        if t.get("max_duration_s"):
            rows.append({"kind": "duration", "max_s": t["max_duration_s"]})
        clean = []
        for g in rows:
            try:
                clean += goals.validate([g])
            except (ValueError, TypeError, AttributeError):
                self.lost += count                  # once per project, not again for each of its runs
        return {"prompt": str(t.get("prompt") or ""), "example": example, "goals": clean, "notes": [], "use": [str(u) for u in t.get("use") or []], "contract": contract}

    def _library(self, name: Any) -> str:
        """The frozen library of the run, if it is complete. Otherwise the present one, so that the version can still be opened."""
        f = self.root / "libraries" / f"{name}.json"
        if f in self.snapshots:
            return str(name)
        if re.fullmatch(r"[0-9a-f]{12}", str(name)) and f.is_file():
            raw = f.read_bytes()
            try:
                if hashlib.sha256(raw).hexdigest()[:12] == name and all(LibPart.model_validate(p) for p in json.loads(raw).values()):
                    self.snapshots.append(f)
                    return name
            except (ValueError, AttributeError):
                pass
        return save_snapshot()

    def _run(self, r: dict) -> None:
        project, id = self.runs[r["id"]]
        snap, use, p = _dict(r["snapshot"]), _dict(r["usage"]), self.store.project(project)
        task = {"id": project, "title": p["title"], **self._task(_dict(r["task"]), p["example"]), "made": []}
        prof = self._printer(_dict(_dict(snap.get("configs")).get("print")).get("profile")) or printers.load(p["printer"])
        entry = self.models.get(r["model"]) or {"key": r["model"], "title": r["model"], "provider": "", "adapter": "", "model": r["model"]}
        over = r["status"] == "done"
        outcome = OUTCOME.get(r["outcome"], r["outcome"]) if over and r["outcome"] else "closed"
        limits = {new: _num(_dict(snap.get("budget")).get(old)) for old, new in LIMIT.items() if _num(_dict(snap.get("budget")).get(old))}
        library, versions = self._library(snap.get("library")), _dict(snap.get("versions"))
        rules = printers.rules(prof)
        run = {"kind": "model", "created": _num(r["created"], 0), "ended": _num(r["ended"]) or self._end(r), "status": "passed" if outcome == "passed" else "stopped", "outcome": outcome, "detail": r["detail"] or "",
               "model": r["model"], "title": entry["title"], "entry": entry, "setup": "Standard", "task": task,
               # The old modules are gone. These are needed to make the meshes and the replay of a version again
               "snapshot": {"modules": self.modules, "rules": rules, "printer": {k: prof[k] for k in ("id", "title", "process_kind")}, "library": library, "checks": "", "versions": {"autorobot": "0.1", **versions}},
               "limits": limits, "limits_first": dict(limits), "parent": self._parent(r["parent_version"]), "feedback": r["feedback"] or "", "draft": None,
               "custom_checks": False,
               "usage": {**{k: _num(use.get(k), 0) for k in ("turns", "tool_calls", "tool_errors", "input", "cache_read", "cache_write", "output", "reasoning", "seconds")}, "versions": _num(use.get("submissions"), 0),
                         "usd": _num(use.get("cost"))},
               "old": {"id": r["id"], "task": r["task_id"], "experiment": r["experiment_id"] or "", "rep": _num(r["rep"], 0)}}
        write_atomic(self.store.run_dir(project, id) / "run.yaml", dump_yaml(run))
        lines = [json.dumps(self._event(e), ensure_ascii=False) for e in self.by_run[r["id"]] if isinstance(e["data"], dict) and _num(e["ts"])]
        self.lost += len(self.by_run[r["id"]]) - len(lines)
        write_atomic(self.store.run_dir(project, id) / "events.jsonl", "".join(x + "\n" for x in lines))

    def _end(self, r: dict) -> float:
        return max((_num(e["ts"], 0) for e in self.by_run[r["id"]]), default=_num(r["created"], 0))

    def _parent(self, version: Any) -> dict | None:
        v = self.versions.get(version)
        return {"run": v[1], "n": v[2]} if v else None

    def _event(self, e: dict) -> dict:
        d = {"t": round(e["ts"], 3), "kind": e["kind"], **e["data"]}
        if e["kind"] == "finish":
            d |= {"status": "passed" if d.get("outcome") == "passed" else "stopped", "outcome": OUTCOME.get(d.get("outcome"), d.get("outcome"))}
        if e["kind"] == "action":
            v = self.versions.get(d.pop("version_id", None))
            seq = d.pop("seq", None)
            d |= {"n": v[2] if v else seq, "action": ACTION.get(d.get("action"), d.get("action"))}
        return d

    def _version(self, v: dict) -> None:
        project, run, n = self.versions[v["id"]]
        d, old = self.store.version_dir(project, run, n), self.root / "versions" / str(v["id"])
        rows = [x["report"] for x in self.by_version[v["id"]] if isinstance(x["report"], dict)] or [x for x in _read(old / "reports.json") or [] if isinstance(x, dict)]
        reports = sorted((self._report(x) for x in rows if x.get("gate")), key=lambda x: STAGE_INDEX.get(x["stage"], 99))
        parent = self._parent(v["parent_id"])
        write_atomic(d / "design.json", json.dumps(v["design"], ensure_ascii=False, indent=1))
        write_atomic(d / "version.yaml", dump_yaml({"n": n, "created": _num(v["created"], 0), "by": "you" if v["origin"] == "human" else "model", "summary": v["summary"] or "", "parent": parent,
                                                    "status": "error" if v["status"] in ("running", None) else v["status"], "metrics": key_numbers(reports), "goals": goal_rows(reports), "old": {"id": v["id"], "n": v["seq"]}}))
        if reports:
            self.store.save_reports(project, run, n, reports)
        for name in ("print", "bench", "fusion"):   # files that the user made or may have opened. Meshes and replays are made again when they are needed
            if (old / name).is_dir():
                shutil.copytree(old / name, d / name)
        extra = _dict(_read(old / "extra.json"))
        if extra:
            self._printed(extra, project, run, n, v["id"], old / "extra.json")
            self.store.save_extra(project, run, n, extra)

    @staticmethod
    def _report(x: dict) -> dict:
        check = CHECK.get(x["gate"], x["gate"])
        items = [{"level": "info", "message": "", "where": {}, "measured": None, "limit": None, "unit": "", "suggest": "", **i} for i in x.get("items") or [] if isinstance(i, dict)]
        return {"check": check, "module": check.split(".")[0], "stage": STAGE.get(x.get("stage"), x.get("stage") or "structure"), "title": x.get("title") or check, "status": x.get("status") or "error",
                "summary": x.get("summary") or "", "items": items, "metrics": _dict(x.get("metrics")), "ms": _num(x.get("ms"), 0)}

    def _printed(self, extra: dict, project: str, run: str, n: int, vid: int, f: Path) -> None:
        """A recorded print also counts for the project, so that the next run reads it."""
        d = _dict(extra.get("print"))
        if not d.get("result"):
            return
        fits = d.get("assembled")
        result = "The print failed" if d["result"] != "成功" else "Something does not fit" if fits == "不能" else "It all fits"
        sure = result != "It all fits" or fits == "能"          # printed, but nobody tried to put it together
        note = str(d.get("notes") or "").strip()
        extra["print"] = {**{k: x for k, x in d.items() if k not in ("assembled", "notes")}, "result": result, "notes": note if sure else " ".join(x for x in (note, "(Not put together yet)") if x)}
        at = max((e["ts"] for e in self.by_run[next(k for k, x in self.runs.items() if x == (project, run))] if e["kind"] == "action" and _dict(e["data"]).get("action") == "print.record"
                  and _dict(e["data"]).get("version_id") == vid and _num(e["ts"])), default=f.stat().st_mtime)
        if not sure:
            return
        kind, text = ("ok", "It fits and moves") if result == "It all fits" else ("other", result)
        folder, name, k = self.store.dir(project) / "made", time.strftime("%Y%m%d-%H%M%S", time.localtime(at)), 1
        while (folder / f"{name}.yaml").exists():
            k += 1
            name = f"{name.split('~')[0]}~{k}"
        write_atomic(folder / f"{name}.yaml", dump_yaml({"at": at, "run": run, "n": n, "result": kind, "part": "", "note": note, "sentence": f"Version {n} was printed and built. {text}." + (f" {note}" if note else "")}))


def _read(f: Path) -> Any:
    try:
        return read_json(f)
    except (OSError, ValueError):
        return None
