"""Projects, runs and versions as plain files.

projects/<project>/
  project.yaml            description, goals, choices
  draft.json              changes that were not checked yet
  files/                  sketches and photos
  made/<time>.yaml        how a print turned out
  runs/<run>/
    run.yaml              model, limits, frozen modules, state
    events.jsonl          every step, for people
    turns/001.json        every step, exactly as sent and received
    v7/                   design.json, version.yaml, reports.json, meshes, print files

A version belongs to one run, but its number counts up over the whole project. Runs and versions are only ever added, which makes syncing safe.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import yaml

from ..msg import msg, pack
from ..paths import home_dir, write_atomic

Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
OPEN = ("running", "waiting", "paused")                    # states in which a run is not over
# Files that can be made again. They are not exported or synced, and Settings can delete them
REBUILD = ("meshes/*", "model.xml", "scene.json", "replay.json", "making.json")


def now() -> float:
    return round(time.time(), 3)


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")
    return s or "project"


def read_yaml(f: Path) -> dict:
    return yaml.load(f.read_text(encoding="utf-8"), Loader) or {}


def dump_yaml(d: dict) -> str:
    return yaml.safe_dump(json.loads(json.dumps(pack(d), ensure_ascii=False, default=str)), allow_unicode=True, sort_keys=False, width=140)


def read_json(f: Path, default: Any = None) -> Any:
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def dump_json(d: Any) -> str:
    return json.dumps(pack(d), ensure_ascii=False, default=float, separators=(",", ":"))


def merge(old: dict, fields: dict) -> dict:
    """Change some fields, and forget the translation data of the old values."""
    out = {**old, **fields}
    tr = {k: v for k, v in (old.get("tr") or {}).items() if k not in fields} | (fields.get("tr") or {})
    out.pop("tr", None)
    return out | ({"tr": tr} if tr else {})


class Store:
    def __init__(self, root: Path | None = None):
        self._root = root
        self._cache: dict[Path, tuple[tuple, dict]] = {}
        self._lock = threading.RLock()

    @property
    def root(self) -> Path:
        return (self._root or home_dir()) / "projects"

    def _yaml(self, f: Path) -> dict:
        """Read a YAML file, again only when it has changed."""
        st = f.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        with self._lock:
            hit = self._cache.get(f)
            if not hit or hit[0] != stamp:
                hit = self._cache[f] = (stamp, read_yaml(f))
            return copy.deepcopy(hit[1])

    # ------------------------------------------------------------ projects
    def dir(self, project: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", project or ""):
            raise ValueError(msg("There is no project {}", project))
        return self.root / project

    def projects(self) -> list[dict]:
        out = []
        for f in self.root.glob("*/project.yaml"):
            try:
                out.append({**self._yaml(f), "id": f.parent.name})
            except (OSError, yaml.YAMLError) as e:
                out.append({"id": f.parent.name, "title": f.parent.name, "created": 0, "problem": f"{type(e).__name__}: {e}"})
        return sorted(out, key=lambda p: -p.get("created", 0))

    def project(self, id: str) -> dict:
        f = self.dir(id) / "project.yaml"
        if not f.exists():
            raise ValueError(msg("There is no project {}", id))
        return {**self._yaml(f), "id": id}

    def add_project(self, **fields: Any) -> dict:
        title = (fields.get("title") or "").strip()[:80]
        base, n = slug(title), 1
        id = base
        while self.dir(id).exists():
            n += 1
            id = f"{base}-{n}"
        p = {"title": title or id, "created": now(), **{k: v for k, v in fields.items() if k != "title"}}
        write_atomic(self.dir(id) / "project.yaml", dump_yaml(p))
        return {**p, "id": id}

    def update_project(self, id: str, **fields: Any) -> dict:
        with self._lock:
            p = merge(self.project(id), fields)
            p.pop("id")
            write_atomic(self.dir(id) / "project.yaml", dump_yaml(p))
        return {**p, "id": id}

    def copy_project(self, id: str, title: str) -> dict:
        """A copy starts with the same description and, as its draft, the newest design."""
        p = self.project(id)
        vs = self.versions(id)
        new = self.add_project(**{**{k: v for k, v in p.items() if k not in ("id", "created")}, "title": title})
        src = self.dir(id) / "files"
        if src.exists():
            shutil.copytree(src, self.dir(new["id"]) / "files")
        if vs:
            self.save_draft(new["id"], {"design": self.design(id, vs[-1]["run"], vs[-1]["n"]), "base": None, "why": "copy"})
        return new

    def export_project(self, id: str, out: Path) -> Path:
        """One file with everything except what can be made again. Full conversations are included."""
        d = self.dir(id)
        self.project(id)
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("autorobot.json", json.dumps({"format": 1, "project": id}))
            for f in sorted(d.rglob("*")):
                rel = f.relative_to(d)
                if f.is_file() and not f.name.startswith(".") and not is_rebuildable(rel):
                    z.write(f, f"project/{rel.as_posix()}")
        return out

    def import_project(self, f: Path) -> dict:
        try:
            z = zipfile.ZipFile(f)
            head = json.loads(z.read("autorobot.json"))
        except (zipfile.BadZipFile, KeyError, OSError, json.JSONDecodeError) as e:
            raise ValueError(msg("This is not an AutoRobot project file")) from e
        with z:
            if head.get("format") != 1:
                raise ValueError(msg("This file was made by a newer version of AutoRobot"))
            names = [n for n in z.namelist() if n.startswith("project/") and not n.endswith("/")]
            if "project/project.yaml" not in names:
                raise ValueError(msg("This is not an AutoRobot project file"))
            if sum(z.getinfo(n).file_size for n in names) > 2_000_000_000:
                raise ValueError(msg("This file is too large"))
            id, n = slug(str(head["project"])), 1
            while self.dir(id).exists():
                n += 1
                id = f"{slug(str(head['project']))}-{n}"
            d = self.dir(id)
            for name in names:
                rel = Path(name[8:])
                if rel.is_absolute() or rel.anchor or ".." in rel.parts or ":" in name or "\\" in name:
                    shutil.rmtree(d, ignore_errors=True)
                    raise ValueError(msg("The archive has a file name that leaves its folder"))
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_bytes(z.read(name))
        return self.project(id)

    def delete_project(self, id: str) -> Path:
        from .modules import trash
        self.project(id)
        return trash(self.dir(id), "project")

    # ------------------------------------------------------------ the draft and the files of a project
    def draft(self, project: str) -> dict | None:
        return read_json(self.dir(project) / "draft.json")

    def save_draft(self, project: str, d: dict | None) -> None:
        f = self.dir(project) / "draft.json"
        if d is None:
            f.unlink(missing_ok=True)
        else:
            write_atomic(f, dump_json(d))

    def files(self, project: str) -> list[Path]:
        d = self.dir(project) / "files"
        return sorted(f for f in d.iterdir() if f.is_file() and not f.name.startswith(".")) if d.exists() else []

    # ------------------------------------------------------------ runs
    def run_dir(self, project: str, run: str) -> Path:
        if not re.fullmatch(r"[0-9a-z-]{6,40}", run or ""):
            raise ValueError(msg("There is no run {}", run))
        return self.dir(project) / "runs" / run

    def add_run(self, project: str, **fields: Any) -> dict:
        t = now()
        id = time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + "-" + uuid.uuid4().hex[:4]
        r = {"kind": "model", "created": t, "ended": None, "status": "running", "outcome": "", "detail": "", **fields}
        write_atomic(self.run_dir(project, id) / "run.yaml", dump_yaml(r))
        return {**r, "id": id, "project": project}

    def run(self, project: str, run: str) -> dict:
        f = self.run_dir(project, run) / "run.yaml"
        if not f.exists():
            raise ValueError(msg("There is no run {}", run))
        return {**self._yaml(f), "id": run, "project": project}

    def update_run(self, project: str, run: str, **fields: Any) -> dict:
        with self._lock:
            r = merge(self.run(project, run), fields)
            id, pr = r.pop("id"), r.pop("project")
            write_atomic(self.run_dir(project, run) / "run.yaml", dump_yaml(r))
        return {**r, "id": id, "project": pr}

    def runs(self, project: str) -> list[dict]:
        out = []
        for f in sorted((self.dir(project) / "runs").glob("*/run.yaml")):
            try:
                out.append({**self._yaml(f), "id": f.parent.name, "project": project})
            except (OSError, yaml.YAMLError):
                continue
        return out

    def delete_run(self, project: str, run: str) -> Path:
        from .modules import trash
        self.run(project, run)
        d = self.run_dir(project, run)
        named = d.with_name(f"{project}~{run}")                 # the trash shows where it came from
        d.rename(named)
        return trash(named, "run")

    # ------------------------------------------------------------ events and turns
    def add_event(self, project: str, run: str, kind: str, data: dict) -> dict:
        e = {"t": now(), "kind": kind, **pack(data)}
        f = self.run_dir(project, run) / "events.jsonl"
        with open(f, "ab+") as h:
            h.seek(0, 2)
            cut = h.tell() > 0 and (h.seek(-1, 2), h.read(1))[1] != b"\n"        # a crash cut the last line: end it, so the new event does not stick to it
            h.write((b"\n" if cut else b"") + (json.dumps(e, ensure_ascii=False, default=float) + "\n").encode("utf-8"))
        return e

    def events(self, project: str, run: str) -> list[dict]:
        f = self.run_dir(project, run) / "events.jsonl"
        out = []
        for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:            # the last line can be cut off after a crash
                continue
        return out

    def turn_file(self, project: str, run: str, n: int) -> Path:
        return self.run_dir(project, run) / "turns" / f"{n:03d}.json"

    def turns(self, project: str, run: str) -> list[dict]:
        out = []
        for f in sorted((self.run_dir(project, run) / "turns").glob("*.json")):
            out.append({**read_json(f), "n": int(f.stem)})
        return out

    # ------------------------------------------------------------ versions
    def version_dir(self, project: str, run: str, n: int) -> Path:
        return self.run_dir(project, run) / f"v{int(n)}"

    def versions(self, project: str, run: str | None = None) -> list[dict]:
        out = []
        for f in (self.dir(project) / "runs").glob(f"{run or '*'}/v*/version.yaml"):
            try:
                out.append({**self._yaml(f), "run": f.parent.parent.name, "project": project})
            except (OSError, yaml.YAMLError):
                continue
        return sorted(out, key=lambda v: (v["created"], v["n"]))

    def add_version(self, project: str, run: str, design: dict, summary: str, parent: dict | None, by: str, **more: Any) -> dict:
        """by: model, you, or fix."""
        with self._lock:
            n = 1 + max((int(d.name[1:]) for d in (self.dir(project) / "runs").glob("*/v*") if d.name[1:].isdigit()), default=0)
            d = self.version_dir(project, run, n)
            d.mkdir(parents=True)
        v = {"n": n, "created": now(), "by": by, "summary": summary, "parent": parent, "status": "running", **more}
        write_atomic(d / "design.json", json.dumps(design, ensure_ascii=False, indent=1))
        write_atomic(d / "version.yaml", dump_yaml(v))
        return {**v, "run": run, "project": project}

    def version(self, project: str, run: str, n: int) -> dict:
        f = self.version_dir(project, run, n) / "version.yaml"
        if not f.exists():
            raise ValueError(msg("There is no version {}", n))
        return {**self._yaml(f), "run": run, "project": project}

    def update_version(self, project: str, run: str, n: int, **fields: Any) -> dict:
        with self._lock:
            v = merge(self.version(project, run, n), fields)
            v.pop("run"), v.pop("project")
            write_atomic(self.version_dir(project, run, n) / "version.yaml", dump_yaml(v))
        return {**v, "run": run, "project": project}

    def design(self, project: str, run: str, n: int) -> dict:
        d = read_json(self.version_dir(project, run, n) / "design.json")
        if d is None:
            raise ValueError(msg("There is no version {}", n))
        return d

    def reports(self, project: str, run: str, n: int) -> list[dict]:
        return read_json(self.version_dir(project, run, n) / "reports.json", [])

    def save_reports(self, project: str, run: str, n: int, reports: list[dict]) -> None:
        write_atomic(self.version_dir(project, run, n) / "reports.json", json.dumps(reports, ensure_ascii=False, indent=1, default=float))

    def extra(self, project: str, run: str, n: int) -> dict:
        return read_json(self.version_dir(project, run, n) / "extra.json", {})

    def save_extra(self, project: str, run: str, n: int, extra: dict) -> None:
        write_atomic(self.version_dir(project, run, n) / "extra.json", json.dumps(extra, ensure_ascii=False, indent=1, default=float))


def is_rebuildable(rel: Path) -> bool:
    """rel: a path inside a project folder, like runs/<run>/v3/meshes/link.stl."""
    if len(rel.parts) < 4 or rel.parts[0] != "runs" or not re.fullmatch(r"v\d+", rel.parts[2]):
        return False
    inner = Path(*rel.parts[3:])
    return any(inner.match(p) and len(inner.parts) == len(Path(p).parts) for p in REBUILD)
