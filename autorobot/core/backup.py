"""Backup, restore, the trash and the cache.

A backup is a zip file with everything the user made. It has no keys (they are not in the workspace), no cache and no trash.
Restoring first moves the present content into the trash in one piece, so it can be taken back.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any

import yaml

from .. import __version__
from ..msg import msg
from ..paths import home_dir, sub, write_atomic
from ..sync import rules
from .store import OPEN, is_rebuildable, read_json, read_yaml

FORMAT = 1
HEAD = "autorobot-backup.json"
FILES = ("settings.yaml",)
FOLDERS = rules.TOP
RETIRED = ("bench", "measured.yaml")       # what version 1.0 kept for its test bench. A backup from then still opens, without them
MAX_BYTES = 20 * 2**30
DAYS = 30
# Held while a sync or a restore runs. A sync that started with the old content must not go on with the new one
WORKSPACE = threading.Lock()


# ---------------------------------------------------------------- backup
def walk(top: Path):
    """Files of the workspace with their relative path. Hidden files, caches and links are left out."""
    for d, names, files in os.walk(top):
        names[:] = sorted(n for n in names if not n.startswith(".") and n != "__pycache__" and not _link(Path(d, n)))
        for n in sorted(files):
            f = Path(d, n)
            if not n.startswith(".") and not _link(f):
                yield f, f.relative_to(home_dir()).as_posix()


def _link(p: Path) -> bool:
    """Links and Windows junctions lead out of the workspace."""
    return p.is_symlink() or p.is_junction()


def make(path: Path | str, conversations: bool = False) -> dict:
    """Write a backup. Returns its size and the files that were left out because they seem to hold a key."""
    out, skipped, n = Path(path), [], 0
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    known = known_keys()
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(HEAD, json.dumps({"format": FORMAT, "version": __version__, "created": round(time.time()), "conversations": conversations}))
            for f, rel in (x for top in FOLDERS for x in walk(home_dir() / top)):
                inner = Path(*Path(rel).parts[2:])
                if rel.startswith("projects/") and (is_rebuildable(inner) or (not conversations and "turns" in inner.parts[:-1])):
                    continue
                try:
                    data = f.read_bytes()
                except OSError:                     # deleted or locked at this moment
                    skipped.append({"path": rel, "why": msg("The file could not be read")})
                    continue
                if rules.has_secret(data, known):
                    skipped.append({"path": rel, "why": msg("It looks like there is a key or a token in this file")})
                    continue
                z.writestr(_entry(rel, f), rules.cut_events(data) if rel.endswith("/events.jsonl") and not conversations else data)
                n += 1
            for name in FILES:
                f = home_dir() / name
                if f.exists():
                    data = f.read_bytes() if name != "settings.yaml" else _clean_settings(f)
                    if rules.has_secret(data, known):
                        skipped.append({"path": name, "why": msg("It looks like there is a key or a token in this file")})
                        continue
                    z.writestr(_entry(name, f), data)
                    n += 1
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return {"path": str(out), "bytes": out.stat().st_size, "files": n, "skipped": skipped}


def _entry(rel: str, f: Path) -> zipfile.ZipInfo:
    t = max(time.localtime(f.stat().st_mtime)[:6], (1980, 1, 1, 0, 0, 0)) if f.exists() else (1980, 1, 1, 0, 0, 0)
    z = zipfile.ZipInfo(f"workspace/{rel}", t)
    z.compress_type = zipfile.ZIP_DEFLATED
    return z


def _clean_settings(f: Path) -> bytes:
    """The settings without addresses that have a password in them."""
    try:
        d = read_yaml(f)
        for p in (d.get("providers") or {}).values():
            if isinstance(p, dict) and rules.private_url(p.get("base_url")):
                p.pop("base_url", None)
        return yaml.safe_dump(d, allow_unicode=True, sort_keys=False).encode()
    except (yaml.YAMLError, AttributeError):
        return b""


def known_keys(catalog: Any = None) -> list[str]:
    """The keys of this computer, only to make sure that none of them is in a file."""
    from ..models.catalog import Catalog
    from ..settings import Settings
    from ..vault import vault
    try:
        c = catalog or Catalog(Settings())
        keys = [c.key(p) for p in c.providers()]
    except (OSError, ValueError, KeyError):
        keys = []
    return [k for k in (*keys, vault().get("github/token"), vault().get("github/refresh")) if k and len(k) >= 8]


# ---------------------------------------------------------------- restore
def _open(path: Path | str) -> tuple[zipfile.ZipFile, dict, list[zipfile.ZipInfo]]:
    """Open a backup and check every name in it before anything is written."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ValueError(msg("This is not an AutoRobot backup")) from e
    try:
        head = json.loads(z.read(HEAD))
        if not isinstance(head.get("format"), int):
            raise ValueError
    except (KeyError, ValueError, AttributeError, zipfile.BadZipFile) as e:
        z.close()
        raise ValueError(msg("This is not an AutoRobot backup")) from e
    rows = [i for i in z.infolist() if not i.is_dir() and i.filename != HEAD and i.filename.removeprefix("workspace/").split("/")[0] not in RETIRED]
    problem = ""
    if head["format"] > FORMAT:
        problem = msg("This backup was made by a newer version of AutoRobot. Update the app first")
    for i in rows:
        rel = i.filename.removeprefix("workspace/")
        if not i.filename.startswith("workspace/") or not rules.safe(rel) or not (rel in FILES or (rel.split("/")[0] in FOLDERS and "/" in rel)) or (i.external_attr >> 16) & 0o170000 == 0o120000:
            problem = problem or msg("The archive has a file name that leaves its folder")
    if len({i.filename.lower() for i in rows}) != len(rows):
        problem = problem or msg("The archive has a file twice")
    if sum(i.file_size for i in rows) > MAX_BYTES:
        problem = problem or msg("This file is too large")
    if problem:
        z.close()
        raise ValueError(problem)
    return z, head, rows


def inspect(path: Path | str) -> dict:
    """What is in a backup, before the user decides."""
    z, head, rows = _open(path)
    with z:
        names = [i.filename.removeprefix("workspace/") for i in rows]
        titles = []
        for n in names:
            if re.fullmatch(r"projects/[^/]+/project\.yaml", n):
                try:
                    titles.append(str((yaml.safe_load(z.read(f"workspace/{n}")) or {}).get("title") or n.split("/")[1]))
                except (yaml.YAMLError, AttributeError, UnicodeDecodeError, zipfile.BadZipFile, zlib.error, EOFError):
                    titles.append(n.split("/")[1])
        count = lambda p: len({m[0] for n in names if (m := re.match(p, n))})  # noqa: E731
        return {"created": head.get("created"), "version": str(head.get("version") or ""), "conversations": bool(head.get("conversations")), "projects": len(titles), "titles": sorted(titles),
                "runs": count(r"projects/[^/]+/runs/[^/]+/"), "versions": count(r"projects/[^/]+/runs/[^/]+/v\d+/"), "library": count(r"library/.+\.yaml"),
                "modules": sorted({n.split("/")[1] for n in names if n.startswith("modules/")}),        # modules are programs, so the user should know them
                "files": len(rows), "bytes": sum(i.file_size for i in rows)}


def restore(path: Path | str) -> dict:
    """Replace the workspace with a backup. What is there now goes into the trash."""
    info = inspect(path)
    if not WORKSPACE.acquire(blocking=False):
        raise ValueError(msg("A sync is running. Try again when it has finished"))
    new = sub("cache", "restore") / uuid.uuid4().hex
    try:
        z, _, rows = _open(path)
        with z:
            if shutil.disk_usage(home_dir()).free < sum(i.file_size for i in rows) + 2**27:
                raise ValueError(msg("There is not enough space on the disk"))
            for i in rows:
                f = new / i.filename.removeprefix("workspace/")
                f.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with z.open(i) as src, open(f, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                except (zipfile.BadZipFile, zlib.error, EOFError) as e:
                    raise ValueError(msg("The backup is damaged: {}", i.filename)) from e
        old = _swap(new)
    finally:
        WORKSPACE.release()
        shutil.rmtree(new, ignore_errors=True)
    return {**info, "trash": old.name}


def _swap(new: Path) -> Path:
    """Put the folder `new` in place of the present content. All of it, or nothing."""
    for d in (new / "snapshots" / "modules").glob("*"):         # a frozen module that was changed would be run under a wrong name
        if not frozen_ok(d):
            shutil.rmtree(d)
    for f in (new / "snapshots" / "library").glob("*"):
        if not frozen_ok(f):
            f.unlink()
    _keep_local(new / "settings.yaml")
    old = _free(f"{time.strftime('%Y%m%d-%H%M%S')}-workspace-before-restore")
    old.mkdir()
    done: list[tuple[Path, Path]] = []
    try:
        for src, dst in ((home_dir(), old), (new, home_dir())):
            for name in (*FOLDERS, *FILES):
                if (src / name).exists():
                    (src / name).rename(dst / name)
                    done.append((src / name, dst / name))
    except OSError as e:
        for src, dst in reversed(done):
            dst.rename(src)
        old.rmdir()
        raise ValueError(msg("Some files are in use. Stop all runs, close other programs that use the folder, and try again")) from e
    # A sync compares with the state after the last sync. That state is gone, and nothing that is missing now was deleted on purpose
    f = home_dir() / "cache" / "sync" / "base.json"
    try:
        d = read_json(f, {})
    except ValueError:
        d = {}
    write_atomic(f, json.dumps({k: d[k] for k in ("repo", "login") if k in d} | {"restored": time.time()}))
    return old


def _keep_local(f: Path) -> None:
    """The repository and the slicer belong to this computer, not to the backup.

    So does the address of a model provider whose key is saved here. Otherwise a backup from somebody else could send the key anywhere.
    """
    from ..models.catalog import Catalog
    from ..settings import Settings
    rows = []
    for x in (home_dir() / "settings.yaml", f):
        try:
            d = read_yaml(x)
        except (OSError, ValueError, yaml.YAMLError):
            d = {}
        rows.append(d if isinstance(d, dict) else {})
    here, new = rows
    out = {k: v for k, v in new.items() if k not in rules.LOCAL_KEYS} | {k: here[k] for k in rules.LOCAL_KEYS if k in here}
    c = Catalog(Settings(home_dir() / "cache" / "no-settings.yaml"))
    for id in c.providers():
        mine, theirs = ((x.get("providers") or {}).get(id) or {} for x in (here, out))
        if mine.get("base_url") != theirs.get("base_url") and c.key_source(id):
            p = {**{k: v for k, v in theirs.items() if k != "base_url"}, **({"base_url": mine["base_url"]} if mine.get("base_url") else {})}
            out["providers"] = {**(out.get("providers") or {}), id: p}
    if out != new:
        write_atomic(f, yaml.safe_dump(out, allow_unicode=True, sort_keys=False))


def frozen_ok(p: Path, name: str = "") -> bool:
    """Runs use frozen modules and libraries by name. The name ends in a hash of the content, and it has to match."""
    from .modules import _files, digest_files
    if p.parent.name == "library":
        import hashlib
        return p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()[:12] == p.stem
    return p.is_dir() and digest_files(_files(p), p) == (name or p.name)[-12:]


# ---------------------------------------------------------------- the trash
# Names: <time>-<kind>-<name>. For files that were deeper down, ~ stands for / in the name
_NAME = re.compile(r"(\d{8}-\d{6})-([a-z]+)-(.+)", re.S)
_TOPS = {"project": "projects", "module": "modules", "library": "library", "printer": "printers", "task": "tasks"}


def _free(name: str) -> Path:
    dst, n = sub("trash") / name, 1
    while dst.exists():
        n += 1
        dst = dst.with_name(f"{name}~{n}")
    return dst


def discard(rel: str) -> Path | None:
    """Move a file or folder of the workspace into the trash, named so that it can be put back."""
    src = home_dir() / rel
    top, *rest = rel.split("/")
    if not src.exists() or not rest:
        return None
    if re.fullmatch(r"projects/[^/]+/runs/[^/]+", rel):
        kind, name = "run", f"{rest[0]}~{rest[2]}"
    elif top == "projects" and len(rest) > 1:
        kind, name = "file", "~".join(rest)
    else:
        kind, name = next(k for k, t in _TOPS.items() if t == top), "~".join(rest)
    dst = _free(f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{name}")
    src.rename(dst)
    return dst


def _when(stamp: str) -> float:
    try:
        return time.mktime(time.strptime(stamp, "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return 0.0


def trash_list() -> list[dict]:
    """Newest first. `until` is when it is deleted for good."""
    out = []
    d = home_dir() / "trash"
    for p in d.iterdir() if d.exists() else []:
        m = _NAME.fullmatch(p.name)
        if m and _when(m[1]):
            out.append({"id": p.name, "kind": m[2], "title": _title(p, m[2], m[3]), "at": _when(m[1]), "until": _when(m[1]) + DAYS * 86400})
    return sorted(out, key=lambda r: (-r["at"], r["id"]))


def _title(p: Path, kind: str, name: str) -> str:
    name = re.sub(r"~\d{1,3}$", "", name)
    try:
        if kind == "project":
            return str(read_yaml(p / "project.yaml").get("title") or name)
        if kind == "module":
            return str(read_yaml(p / "module.yaml").get("title") or name)
        if kind == "run":
            project, _, run = name.partition("~")
            f = home_dir() / "projects" / project / "project.yaml"
            return f"{read_yaml(f).get('title') if f.exists() else project}, {read_yaml(p / 'run.yaml').get('title') or run}"
        if kind in ("library", "printer", "task") and p.is_file():
            rows = [x for x in yaml.safe_load_all(p.read_text(encoding="utf-8")) if isinstance(x, dict)]
            return ", ".join(str(x.get("title") or x.get("id")) for x in rows) or name
        if kind == "workspace":
            return msg("Everything from before a backup was restored")
    except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError):
        pass
    return name.split("~")[-1]


def trash_restore(id: str) -> str:
    """Put something back where it was. Returns its path in the workspace."""
    m = _NAME.fullmatch(id or "")
    src = home_dir() / "trash" / id if m and rules.safe(id) and "/" not in id else None
    if src is None or not src.exists():
        raise ValueError(msg("This is not in the trash any more"))
    kind, name = m[2], m[3]
    if not re.search(r"\.[a-z0-9]+$", name, re.I) or kind in ("project", "run", "module"):
        name = re.sub(r"~\d{1,3}$", "", name)       # the number that keeps two names in the trash apart
    if kind == "workspace":
        if not WORKSPACE.acquire(blocking=False):
            raise ValueError(msg("A sync is running. Try again when it has finished"))
        try:
            _swap(src)
            shutil.rmtree(src, ignore_errors=True)
        finally:
            WORKSPACE.release()
        return ""
    rel = _origin(src, kind, name)
    dst = home_dir() / rel
    if kind == "project":
        n = 1
        while dst.exists():                         # a new project can have the same name by now
            n += 1
            dst = dst.with_name(f"{name}-{n}")
    if dst.exists():
        raise ValueError(msg("There is already something with this name: {}", rel))
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        src.rename(dst)
    except OSError as e:
        raise ValueError(msg("The files are in use by another program. Close it and try again")) from e
    return dst.relative_to(home_dir()).as_posix()


def _origin(src: Path, kind: str, name: str) -> str:
    if kind == "run":
        project, _, run = name.partition("~")
        if not (home_dir() / "projects" / project / "project.yaml").exists():
            raise ValueError(msg("The project of this run was deleted too. Put the project back first"))
        rel = f"projects/{project}/runs/{run}"
    elif kind == "file":
        rel = "projects/" + name.replace("~", "/")
    elif kind in _TOPS:
        if "~" not in name and src.is_file() and kind == "library":         # entries are kept in one folder per kind
            try:
                first = next((x for x in yaml.safe_load_all(src.read_text(encoding="utf-8")) if x), {})
                name = f"{first['kind']}~{name}" if first.get("kind") in ("standard", "hardware", "mechanical") else name
            except (yaml.YAMLError, AttributeError, OSError, ValueError):
                pass
        rel = f"{_TOPS[kind]}/{name.replace('~', '/')}"
    else:
        raise ValueError(msg("AutoRobot does not know where this belongs. It is in the folder trash"))
    if not rules.safe(rel):
        raise ValueError(msg("AutoRobot does not know where this belongs. It is in the folder trash"))
    return rel


def purge_trash(days: float = DAYS) -> int:
    """Delete for good what was in the trash for this long. Only things with a name that the app gave them."""
    d, n = home_dir() / "trash", 0
    for p in list(d.iterdir()) if d.exists() else []:
        m = _NAME.fullmatch(p.name)
        if m and 0 < _when(m[1]) < time.time() - days * 86400:
            _remove(p)
            n += not p.exists()
    return n


def _remove(p: Path) -> None:
    if p.is_dir() and not _link(p):
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            p.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- the cache
def _size(p: Path) -> int:
    try:
        return p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    except OSError:
        return 0


def clean_cache() -> int:
    """Delete what can be made again. Returns how many bytes became free.

    The newest version of every project keeps its files, so opening a project stays fast. Projects with an open run are left alone.
    """
    free = 0

    def drop(p: Path) -> None:
        nonlocal free
        n = _size(p)
        _remove(p)
        free += n - (_size(p) if p.exists() else 0)

    cache = home_dir() / "cache"
    for p in list(cache.iterdir()) if cache.exists() else []:
        if p.name == "sync":                        # without it, the next sync could not tell what changed on which side
            continue
        for x in list(p.iterdir()) if p.name in ("exports", "uploads", "restore", "module-edit", "module-install") else [p]:
            if x is p or time.time() - x.stat().st_mtime > 3600:            # it can still be in use
                drop(x)
    for d in (home_dir() / "projects").glob("*"):
        runs = [r for r in d.glob("runs/*") if r.is_dir()]
        if any(_open_run(r) for r in runs):
            continue
        vs = [(_created(v), int(v.name[1:]), v) for r in runs for v in r.glob("v*") if v.name[1:].isdigit()]
        for _, _, v in sorted(vs, key=lambda x: x[:2])[:-1]:
            for f in [f for f in v.rglob("*") if f.is_file() and is_rebuildable(f.relative_to(d))]:
                drop(f)
            if (v / "meshes").is_dir() and not any((v / "meshes").iterdir()):
                (v / "meshes").rmdir()
    return free


def _open_run(r: Path) -> bool:
    try:
        return read_yaml(r / "run.yaml").get("status") in OPEN
    except (OSError, AttributeError, yaml.YAMLError):
        return False


def _created(v: Path) -> float:
    try:
        return float(read_yaml(v / "version.yaml").get("created") or 0)
    except (OSError, TypeError, ValueError, AttributeError, yaml.YAMLError):
        return 0.0


__all__: list[Any] = ["WORKSPACE", "clean_cache", "discard", "frozen_ok", "inspect", "known_keys", "make", "purge_trash", "restore", "trash_list", "trash_restore", "walk"]
