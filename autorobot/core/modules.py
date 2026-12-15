"""Harness modules: find them, switch them on and off, edit copies, and freeze them for a run.

Built-in modules are in modules/. A user's own modules, and edited copies of built-in ones, are in <workspace>/modules/ and win over a
built-in module with the same id. The app itself knows only the five places, never a particular module.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Literal, Optional

import yaml
from pydantic import Field, ValidationError, model_validator

from .. import sdk
from ..ir import Strict
from ..msg import msg
from ..paths import MODULES_DIR, ROOT, home_dir, sub, write_atomic
from ..settings import Settings
from .templates import TEMPLATES

TEXT = {".py", ".md", ".yaml", ".txt", ".json", ".csv", ".ino", ".svg", ".html"}
FACTORY: dict[str, dict] = {
    "Standard": {"on": {}, "settings": {}},
    "Quick draft": {"on": {"simulation": False, "printability": False}, "settings": {"cost-limit": {"usd_per_run": 1.0}}},
}


class ModuleError(ValueError):
    pass


class Setting(Strict):
    type: Literal["number", "text", "long", "bool", "choice"] = "text"
    title: str = ""
    default: Any = None
    unit: str = ""
    help: str = ""
    options: Optional[list[str]] = None

    def clean(self, v: Any) -> Any:
        if self.type == "number":
            return float(v)
        if self.type == "bool":
            return bool(v)
        if self.type == "choice" and v not in (self.options or []):
            raise ModuleError(msg("There is no option {}", v))
        return str(v) if self.type in ("text", "long") else v


class Manifest(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")
    version: str = "1.0.0"
    api: int = sdk.API
    place: Literal["design", "context", "loop", "checks", "after"]
    title: str = Field(min_length=1, max_length=60)
    summary: str = ""
    needs: list[str] = Field(default_factory=list)          # capabilities, never module ids
    provides: list[str] = Field(default_factory=list)
    settings: dict[str, Setting] = Field(default_factory=dict)
    status: Literal["active", "planned"] = "active"
    enabled: bool = True
    order: int = 50
    caveat: str = ""
    source: str = ""                                        # where an installed module came from

    @model_validator(mode="after")
    def _titles(self) -> "Manifest":
        for k, s in self.settings.items():
            s.title = s.title or k.replace("_", " ").capitalize()
        return self


def _files(path: Path) -> list[Path]:
    return sorted(f for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts and not f.name.startswith("."))


def digest_files(files: list[Path], root: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(f.relative_to(root).as_posix().encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- loading
@dataclass
class Loaded:
    """What a module registered."""
    tools: list[sdk.Tool] = field(default_factory=list)
    checks: list[sdk.Check] = field(default_factory=list)
    context: list[sdk.ContextPiece] = field(default_factory=list)
    hooks: list[sdk.Hook] = field(default_factory=list)
    actions: list[sdk.Action] = field(default_factory=list)
    package: str = ""           # so that the tests of a module can import its files: from .helper import x


_cache: dict[tuple[str, str], Loaded] = {}
_lock = threading.RLock()


def load(path: Path) -> tuple[Manifest, Loaded]:
    """Read one module folder and run its Python files. The same content is loaded only once."""
    m = read_manifest(path)
    d = digest_files(_files(path), path)
    key = (m.id, d)
    with _lock:
        if key in _cache:
            return m, _cache[key]
        pkg = f"autorobot_module_{m.id.replace('-', '_')}_{d}"
        top = ModuleType(pkg)
        top.__path__ = [str(path)]          # lets the files of a module import each other: from .helper import x
        sys.modules[pkg] = top
        sdk._drain()
        try:
            for f in sorted(path.glob("*.py")):
                if f.name.startswith(("test_", "_")):
                    continue
                importlib.import_module(f"{pkg}.{f.stem}")
        except BaseException:
            for k in [k for k in sys.modules if k == pkg or k.startswith(pkg + ".")]:
                del sys.modules[k]
            sdk._drain()
            raise
        out = Loaded(package=pkg)
        kinds = {sdk.Tool: out.tools, sdk.Check: out.checks, sdk.ContextPiece: out.context, sdk.Hook: out.hooks, sdk.Action: out.actions}
        for x in sdk._drain():
            x.module = m.id
            kinds[type(x)].append(x)
        _cache[key] = out
        return m, out


def read_manifest(path: Path) -> Manifest:
    f = path / "module.yaml"
    if not f.exists():
        raise ModuleError(msg("{} has no module.yaml", path.name))
    try:
        return Manifest.model_validate(yaml.safe_load(f.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as e:
        from ..library import why
        raise ModuleError(msg("module.yaml: {}", why(e))) from e


def short_error(e: BaseException, path: Path | None = None) -> str:
    """One line with the file and line inside the module, when there is one."""
    if isinstance(e, SyntaxError):
        return f"{Path(e.filename or '').name}, line {e.lineno}: {e.msg}"
    if isinstance(e, ModuleError):
        return e.args[0]
    at = ""
    for fr in reversed(traceback.extract_tb(e.__traceback__)):
        if path and str(path) in fr.filename:
            at = f"{Path(fr.filename).name}, line {fr.lineno}: "
            break
    return f"{at}{type(e).__name__}: {e}"


@dataclass
class Module:
    path: Path
    manifest: Manifest
    origin: Path | None = None          # the built-in module that this one replaces
    mine: bool = False
    error: str = ""

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def digest(self) -> str:
        return digest_files(_files(self.path), self.path)

    def loaded(self) -> Loaded:
        """Never raises. A module that cannot be loaded offers nothing and says why."""
        if self.manifest.status == "planned" or self.error:
            return Loaded()
        try:
            return load(self.path)[1]
        except Exception as e:
            self.error = short_error(e, self.path)
            return Loaded()


# ---------------------------------------------------------------- all modules of this workspace
class Modules:
    def __init__(self, settings: Settings, builtin: Path = MODULES_DIR):
        self.settings, self.builtin = settings, builtin
        self.all: dict[str, Module] = {}
        self.problems: list[dict] = []
        self.scan()

    @property
    def user_dir(self) -> Path:
        return home_dir() / "modules"

    def scan(self) -> None:
        found: dict[str, Module] = {}
        self.problems = []
        for root, mine in ((self.builtin, False), (self.user_dir, True)):
            for d in sorted(p for p in root.glob("*") if p.is_dir() and not p.name.startswith((".", "_"))) if root.exists() else []:
                try:
                    m = read_manifest(d)
                    if m.id != d.name:
                        raise ModuleError(msg("The folder {} holds a module with the id {}. Both must be the same", d.name, m.id))
                    if m.api != sdk.API:
                        raise ModuleError(msg("{} was written for interface version {}. This app offers version {}", m.title, m.api, sdk.API))
                except ModuleError as e:        # a broken copy leaves the original in place
                    self.problems.append({"id": d.name, "path": str(d), "error": e.args[0]})
                    continue
                found[m.id] = Module(d, m, found[m.id].path if m.id in found else None, mine)
        self.all = dict(sorted(found.items(), key=lambda kv: (list(sdk.PLACES).index(kv[1].manifest.place), kv[1].manifest.order, kv[0])))

    # ------------------------------------------------------------ setups
    def setups(self) -> list[str]:
        return list(dict.fromkeys([*FACTORY, *self.settings.get("setups", {})]))

    def setup(self, name: str | None = None) -> dict:
        name = name or self.settings.get("setup")
        own = (self.settings.get("setups") or {}).get(name)
        if own is None and name not in FACTORY:
            raise ModuleError(msg("There is no setup {}", name))
        return own or FACTORY[name]

    def _change(self, name: str | None, f) -> None:
        name = name or self.settings.get("setup")
        s = json.loads(json.dumps(self.setup(name)))
        f(s)
        self.settings.set(f"setups/{name}", s)

    def switch(self, setup: str | None, id: str, on: bool) -> None:
        m = self.get(id)
        if m.manifest.status == "planned":
            raise ModuleError(msg("{} is planned and does not work yet", m.manifest.title))
        self._change(setup, lambda s: s.setdefault("on", {}).__setitem__(id, bool(on)))

    def set_value(self, setup: str | None, id: str, key: str, value: Any) -> None:
        spec = self.get(id).manifest.settings.get(key)
        if spec is None:
            raise ModuleError(msg("{} has no setting {}", id, key))
        try:
            v = spec.clean(value)
        except (TypeError, ValueError) as e:
            raise ModuleError(msg("“{}” must be a number", spec.title) if spec.type == "number" else str(e)) from e
        self._change(setup, lambda s: s.setdefault("settings", {}).setdefault(id, {}).__setitem__(key, v))

    def copy_setup(self, source: str, name: str) -> None:
        name = name.strip()
        if not name or "/" in name or len(name) > 40:
            raise ModuleError(msg("Give the setup a short name without a slash"))
        if name in self.setups():
            raise ModuleError(msg("There is already a setup called {}", name))
        self.settings.set(f"setups/{name}", self.setup(source))

    def reset_setup(self, name: str) -> None:
        """Back to the factory version, or remove one that the user made."""
        self.settings.set(f"setups/{name}", None)
        if name not in FACTORY and self.settings.get("setup") == name:
            self.settings.set("setup", "Standard")

    def is_on(self, id: str, setup: str | None = None) -> bool:
        m = self.all[id]
        if m.manifest.status == "planned":
            return False
        default = m.manifest.enabled and (not m.mine or m.origin is not None)       # the user's own modules start switched off
        return bool((self.setup(setup).get("on") or {}).get(id, default))

    def values(self, id: str, setup: str | None = None) -> dict:
        own = (self.setup(setup).get("settings") or {}).get(id) or {}
        return {k: own.get(k, s.default) for k, s in self.all[id].manifest.settings.items()}

    def active(self, setup: str | None = None) -> tuple[list[str], dict[str, str]]:
        """Modules that take part in a run, and for the others that are switched on, why they do not."""
        on = [i for i in self.all if self.is_on(i, setup)]
        idle: dict[str, str] = {}
        for i in list(on):
            self.all[i].loaded()
            if self.all[i].error:
                on.remove(i)
                idle[i] = self.all[i].error
        while True:
            have = {c for i in on for c in self.all[i].manifest.provides}
            lost = next((i for i in on if set(self.all[i].manifest.needs) - have), None)
            if lost is None:
                return on, idle
            on.remove(lost)
            idle[lost] = msg("Needs {}, which no active module provides", ", ".join(sorted(set(self.all[lost].manifest.needs) - have)))

    def warnings(self, setup: str | None = None) -> dict[str, str]:
        """What happens when a place has no active module."""
        used = {self.all[i].manifest.place for i in self.active(setup)[0]}
        return {p: text for p, (_, text) in sdk.PLACES.items() if p not in used}

    # ------------------------------------------------------------ freezing for a run
    def freeze(self, setup: str | None = None) -> list[dict]:
        """Copy the active modules. A run, and everything that continues it, uses these copies."""
        return [self._freeze(i, setup) for i in self.active(setup)[0]]

    def _freeze(self, i: str, setup: str | None) -> dict:
        m, d = self.all[i], self.all[i].digest
        dst = home_dir() / "snapshots" / "modules" / f"{i}-{d}"
        if not dst.exists():
            tmp = dst.with_name(dst.name + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.copytree(m.path, tmp, ignore=shutil.ignore_patterns("__pycache__", ".*"))
            try:
                tmp.rename(dst)
            except OSError:
                shutil.rmtree(tmp, ignore_errors=True)
                if not dst.exists():
                    raise
        return {"id": i, "digest": d, "version": m.manifest.version, "place": m.manifest.place, "edited": m.mine, "settings": self.values(i, setup)}

    # ------------------------------------------------------------ reading and editing
    def get(self, id: str) -> Module:
        if id not in self.all:
            raise ModuleError(msg("There is no module {}", id))
        return self.all[id]

    def files(self, id: str) -> list[dict]:
        m = self.get(id)
        order = {"module.yaml": 0, "prompt.md": 1}
        rows = [{"name": f.relative_to(m.path).as_posix(), "text": f.read_text(encoding="utf-8", errors="replace")} for f in _files(m.path) if f.suffix in TEXT]
        return sorted(rows, key=lambda r: (order.get(r["name"], 3 if r["name"].startswith("test_") else 2), r["name"]))

    def diff(self, id: str) -> str:
        m = self.get(id)
        if not m.origin:
            return ""
        out: list[str] = []
        names = sorted({f.relative_to(r).as_posix() for r in (m.origin, m.path) for f in _files(r) if f.suffix in TEXT})
        for n in names:
            a, b = ((r / n).read_text(encoding="utf-8").splitlines() if (r / n).exists() else [] for r in (m.origin, m.path))
            out += difflib.unified_diff(a, b, f"original/{n}", f"yours/{n}", lineterm="")
        return "\n".join(out)

    def save(self, id: str, files: dict[str, str]) -> dict:
        """Write files into the user's copy. Nothing changes unless it loads and its own tests pass."""
        m = self.get(id)
        for n in files:
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,80}", n) or ".." in n or Path(n).suffix not in TEXT:
                raise ModuleError(msg("{} is not a file name that a module can have", n))
        work = sub("cache", "module-edit") / id
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(m.path, work, ignore=shutil.ignore_patterns("__pycache__", ".*"))
        for n, text in files.items():
            write_atomic(work / n, text.replace("\r\n", "\n"))
        try:
            res = verify(work, id)
            if res["ok"]:
                dst = self.user_dir / id
                old = dst.with_name(f".{id}.old")
                shutil.rmtree(old, ignore_errors=True)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists():
                    dst.rename(old)
                shutil.copytree(work, dst, ignore=shutil.ignore_patterns("__pycache__"))
                shutil.rmtree(old, ignore_errors=True)
                self.scan()
            return res
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def restore(self, id: str) -> None:
        """Back to the built-in module, or remove the user's own. The copy goes to the trash."""
        m = self.get(id)
        if m.mine:
            trash(m.path, "module")
            self.scan()

    def create(self, template: str, title: str, id: str = "") -> str:
        if template not in TEMPLATES:
            raise ModuleError(msg("There is no template {}", template))
        id = re.sub(r"[^a-z0-9]+", "-", (id or title).lower()).strip("-")[:41]
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", id):
            raise ModuleError(msg("The id needs at least two characters: a-z, 0-9 and -"))
        if id in self.all or (self.user_dir / id).exists():
            raise ModuleError(msg("There is already a module called {}", id))
        for n, text in TEMPLATES[template]["files"].items():
            title = title.strip().replace('"', "'") or id
            write_atomic(self.user_dir / id / n, text.replace("@ID@", id).replace("@NAME@", id.replace("-", "_")).replace("@TITLE@", title))
        self.scan()
        return id

    def install(self, source: str, fetch=None) -> str:
        """Add a module from a folder or from a GitHub address. It stays off until the user switches it on."""
        work = sub("cache") / "module-install"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            if re.match(r"https?://", source):
                where = _github(source)
                src = _unzip((fetch or _download)(where["zip"]), work, where["path"])
            else:
                src = Path(source).expanduser()
                if not src.is_dir():
                    raise ModuleError(msg("{} is not a folder", source))
            m = read_manifest(src)
            if m.api != sdk.API:
                raise ModuleError(msg("{} was written for interface version {}. This app offers version {}", m.title, m.api, sdk.API))
            if m.id in self.all:
                raise ModuleError(msg("There is already a module called {}", m.id))
            dst = self.user_dir / m.id
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".*"))
            spec = yaml.safe_load((dst / "module.yaml").read_text(encoding="utf-8"))
            write_atomic(dst / "module.yaml", yaml.safe_dump({**spec, "source": source if "://" in source else "folder"}, allow_unicode=True, sort_keys=False))
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self.scan()
        return m.id

    # ------------------------------------------------------------ for the interface
    def describe(self, setup: str | None = None) -> dict:
        on, idle = self.active(setup)
        rows = []
        for i, m in self.all.items():
            x, f, v = m.loaded(), m.manifest, self.values(i, setup)
            rows.append({"id": i, "place": f.place, "title": f.title, "summary": f.summary, "version": f.version, "status": f.status, "caveat": f.caveat, "source": f.source,
                         "on": self.is_on(i, setup), "active": i in on, "why": m.error or idle.get(i, ""), "mine": m.mine, "edited": m.origin is not None, "needs": f.needs, "provides": f.provides,
                         "settings": [{"id": k, **s.model_dump(), "value": v[k]} for k, s in f.settings.items()],
                         "offers": {"tools": [t.name for t in x.tools], "checks": [{"id": c.id, "title": c.title, "stage": c.stage} for c in x.checks], "context": [c.title for c in x.context],
                                    "hooks": [h.event for h in x.hooks], "actions": [a.title for a in x.actions], "panel": (m.path / "panel" / "index.html").is_file()}})
        return {"setup": setup or self.settings.get("setup"), "setups": self.setups(), "factory": list(FACTORY), "changed": [n for n in FACTORY if n in (self.settings.get("setups") or {})],
                "places": [{"id": p, "title": t, "empty": e} for p, (t, e) in sdk.PLACES.items()], "warnings": self.warnings(setup), "modules": rows, "problems": self.problems,
                "templates": [{"id": k, "title": v["title"], "summary": v["summary"]} for k, v in TEMPLATES.items()], "checks_digest": self.checks_digest(setup), "dir": str(self.user_dir)}

    def panels(self) -> list[dict]:
        """Modules that bring a page of their own, with the setups in which they are on."""
        on = {s: self.active(s)[0] for s in self.setups()}
        return [{"id": i, "title": m.manifest.title, "setups": [s for s, l in on.items() if i in l]} for i, m in self.all.items() if (m.path / "panel" / "index.html").is_file()]

    def checks_digest(self, setup: str | None = None) -> str:
        """Changes whenever the checks, their settings, or the geometry and simulation behind them change."""
        return digest([core_digest(), [[i, self.all[i].digest, self.values(i, setup)] for i in self.active(setup)[0] if self.all[i].manifest.place == "checks"]])


def core_digest() -> str:
    core = ROOT / "autorobot"
    return digest_files([core / "ir.py", core / "library.py", core / "printers.py", core / "goals.py", core / "core" / "checks.py", core / "core" / "evaluator.py",
                         *(core / "geometry").glob("*.py"), *(core / "sim").glob("*.py")], core)


# ---------------------------------------------------------------- the modules of one run
RETIRED = ("bench-tests", "bench-log")          # modules of version 1.0 that are gone. Runs made with it still name them


class Frozen:
    """Modules loaded from their frozen copies."""

    def __init__(self, rows: list[dict], places: tuple[str, ...] | None = None):
        self.rows = [r for r in rows if (places is None or r["place"] in places) and r["id"] not in RETIRED]
        self.parts = [(r, *load(self.path(r))) for r in self.rows]

    @staticmethod
    def path(r: dict) -> Path:
        return home_dir() / "snapshots" / "modules" / f"{r['id']}-{r['digest']}"

    def each(self, kind: str) -> list[tuple[Any, dict]]:
        """(registered object, settings of its module) for tools, checks, context, hooks, actions ..."""
        return [(x, r["settings"]) for r, _, got in self.parts for x in getattr(got, kind)]

    def tools(self) -> dict[str, tuple[sdk.Tool, dict]]:
        out: dict[str, tuple[sdk.Tool, dict]] = {}
        for t, s in self.each("tools"):
            if t.name in out:
                raise ModuleError(msg("Two modules offer a tool called {}: {} and {}", t.name, out[t.name][0].module, t.module))
            out[t.name] = (t, s)
        return out

    def prompts(self) -> list[dict]:
        """prompt.md of every module, with its settings filled in."""
        out = []
        for r, m, _ in self.parts:
            f = self.path(r) / "prompt.md"
            if f.exists():
                text = re.sub(r"\{settings\.(\w+)\}", lambda k: str(r["settings"].get(k[1], k[0])), f.read_text(encoding="utf-8")).strip()
                if text:
                    out.append({"module": r["id"], "title": m.title, "text": text})
        return out


# ---------------------------------------------------------------- testing a module
def verify(path: Path, id: str) -> dict:
    """Syntax, then load, then the module's own tests. Everything that runs its code is in another process."""
    bad = lambda step, error, file="", line=None: {"ok": False, "step": step, "error": error, "file": file, "line": line, "tests": []}  # noqa: E731
    for f in sorted(path.rglob("*.py")):
        try:
            ast.parse(f.read_text(encoding="utf-8"), f.name)
        except SyntaxError as e:
            return bad("syntax", short_error(e), f.name, e.lineno)
    try:
        if read_manifest(path).id != id:
            raise ModuleError(msg("Keep the id {}. To make another module, create a new one", id))
    except ModuleError as e:
        return bad("manifest", e.args[0], "module.yaml")
    try:
        p = subprocess.run([sys.executable, "-X", "utf8", "-m", "autorobot.core.modtest", str(path)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(p.stdout.strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        return bad("tests", msg("The tests took longer than {} s", 120))
    except (IndexError, json.JSONDecodeError):
        return bad("load", (p.stderr or "").strip()[-600:] or msg("The module stopped the test process"))


def trash(path: Path, kind: str) -> Path:
    """Move something into the trash, where it stays for 30 days."""
    base = f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{path.name}"
    dst, n = sub("trash") / base, 1
    while dst.exists():
        n += 1
        dst = dst.with_name(f"{base}~{n}")
    shutil.move(str(path), str(dst))
    return dst


# ---------------------------------------------------------------- installing from GitHub
def _github(url: str) -> dict:
    m = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/tree/([^/]+)(?:/(.+?))?)?/?", url.strip())
    if not m:
        raise ModuleError(msg("Give an address like https://github.com/name/repository or .../tree/main/folder"))
    return {"zip": f"https://codeload.github.com/{m[1]}/{m[2]}/zip/{m[3] or 'HEAD'}", "path": m[4] or ""}


def _download(url: str) -> bytes:
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AutoRobot"}), timeout=60) as r:
        data = r.read(50_000_001)
    if len(data) > 50_000_000:
        raise ModuleError(msg("The download is larger than 50 MB"))
    return data


def _unzip(data: bytes, work: Path, inside: str) -> Path:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = z.namelist()[0].split("/")[0]
        want = f"{root}/{inside}".rstrip("/") + "/"
        total = 0
        for n in z.infolist():
            if not n.filename.startswith(want) or n.is_dir():
                continue
            rel = Path(n.filename[len(want):])
            if rel.is_absolute() or rel.anchor or ".." in rel.parts or ":" in str(rel):
                raise ModuleError(msg("The archive has a file name that leaves its folder"))
            total += n.file_size
            if total > 50_000_000:
                raise ModuleError(msg("The module is larger than 50 MB"))
            out = work / "module" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(n))
    if not (work / "module").exists():
        raise ModuleError(msg("There is no such folder in this repository"))
    return work / "module"
