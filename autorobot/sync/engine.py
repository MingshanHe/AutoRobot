"""One sync: look at both sides, bring in what is new there, then upload what is new here in one commit.

For every file there are three versions: here, in the repository, and after the last sync (the base). A file that changed on one side only
goes to the other side. When both changed, rules.py says whether they are merged, or kept apart until the user decides.
Deleting writes a small file into deleted/. Nothing is ever deleted on another computer without it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import shutil
import time
import zipfile
from contextlib import contextmanager
from typing import Any

import yaml

from ..core import backup
from ..msg import msg
from ..paths import MODULES_DIR, home_dir, write_atomic
from ..settings import DEFAULTS
from ..settings import HEAD as SETTINGS_HEAD
from . import rules
from .conflicts import copy_dir, describe, put_folder
from .github import GitHub, GitHubError, git_sha
from .rules import how, under, unit

TRIES = 6                       # when another computer uploads at the same moment
INLINE = 1_000_000              # larger files, and files that are not plain text, need a request of their own
TREE_BYTES, TREE_FILES = 3_000_000, 400
ARCHIVE = 200                   # with more new files than this, one download of everything is faster and spares the request limit
BATCH_BYTES, BATCH_UNITS = 32_000_000, 200


class Book:
    """cache/sync/base.json: the base, the open conflicts and the last result."""

    def __init__(self) -> None:
        self.path = home_dir() / "cache" / "sync" / "base.json"
        self.d: dict[str, Any] = {}
        self.working = False
        self.load()

    def load(self) -> None:
        try:
            self.d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):               # without a base nothing is lost: both sides are put together
            self.d = {}

    def save(self) -> None:
        write_atomic(self.path, json.dumps(self.d, ensure_ascii=False, default=str))

    def put(self, **values: Any) -> None:
        """Change single values, also while a sync is running."""
        if not self.working:                        # restoring a backup writes a new file
            self.load()
        self.d |= values
        self.save()

    def reset(self, repo: str) -> None:
        """Another repository has another history."""
        if self.d.get("repo") != repo:
            self.d = {"repo": repo, "login": self.d.get("login", "")}

    @contextmanager
    def work(self):
        """A sync and restoring a backup change the same files, so only one of them runs."""
        if not backup.WORKSPACE.acquire(blocking=False):
            raise GitHubError(msg("A backup is being restored. The sync starts after it"), "limit", time.time() + 30)
        try:
            self.load()
            self.working = True
            yield
        finally:
            self.working = False
            backup.WORKSPACE.release()

    @property
    def files(self) -> dict[str, list[str]]:
        """path -> [sha here, sha in the repository]. They differ for files that are not uploaded as they are."""
        return self.d.setdefault("files", {})

    @property
    def conflicts(self) -> dict[str, dict]:
        return self.d.setdefault("conflicts", {})


def _units(paths: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p, x in paths.items():
        out.setdefault(unit(p), {})[p] = x
    return out


def _part(d: dict[str, Any], u: str) -> list[str]:
    """The files of one unit in a long list."""
    return [u] if u in d else [p for p in d if p.startswith(u + "/")] if u.startswith(("modules/", "snapshots/modules/")) else []


def _side(files: dict[str, list[str]], i: int) -> dict[str, str]:
    return {p: x[i] for p, x in files.items()}


def _rank(path: str) -> int:
    """A run shows up once its run.yaml is there, so that comes after its versions, and project.yaml at the end."""
    order = (r"snapshots/.+", r"(?!projects/|settings).+", r"projects/.+/(?!version\.yaml|run\.yaml|project\.yaml)[^/]+", r".+/version\.yaml", r".+/run\.yaml", r".+/project\.yaml")
    return next((n for n, p in enumerate(order) if re.fullmatch(p, path)), len(order))


class Pass:
    """One sync. The caller holds Book.work()."""

    def __init__(self, manager: Any, gh: GitHub, book: Book, repo: str, traces: bool, shas: dict):
        self.m, self.gh, self.book, self.repo, self.traces, self.shas = manager, gh, book, repo, traces, shas
        self.home = home_dir()
        self.known = backup.known_keys(manager.models)
        self.up = self.down = 0
        self.modules: set[str] = set(book.d.get("news") or [])      # modules that came from the repository. Kept in the book until a sync was complete and has told the user
        self.renamed: list[dict] = []
        self.skipped: list[dict] = []
        self.zip: zipfile.ZipFile | None = None

    # ------------------------------------------------------------ the whole thing
    async def run(self) -> dict:
        try:
            for n in range(TRIES):
                try:
                    await self._once()
                    break
                except GitHubError as e:
                    if e.kind != "moved" or n == TRIES - 1:
                        raise
                await asyncio.sleep(random.uniform(0.2, 0.8) * (n + 1) * self.gh.pause)
        finally:
            self._close_zip()
        self.book.d.pop("news", None)
        return {"at": time.time(), "up": self.up, "down": self.down, "skipped": self.skipped, "modules": sorted(self.modules), "renamed": self.renamed}

    async def _once(self) -> None:
        self.skipped = []
        self.kill: set[str] = set()                 # files and folders that leave the repository
        self.checked = False
        branch = await self._private()
        head = await self.gh.head(self.repo, branch)
        if head is None:
            try:
                await self.gh.first_file(self.repo, rules.MARKER, self._marker(), "Set up by AutoRobot")
            except GitHubError as e:                # another computer may have done the same a moment ago
                if e.kind not in ("bad", "moved"):
                    raise
            head = await self.gh.head(self.repo, branch)
            if head is None:
                raise GitHubError(msg("GitHub is still setting up the repository. AutoRobot tries again later"), "offline")
        tree = await self.gh.tree_of(self.repo, head)
        self.raw = await self.gh.tree(self.repo, tree)
        await self._ours()
        self.held: dict[str, str] = {}              # files and folders that are left alone this time
        self.theirs = self._accept()
        await asyncio.to_thread(self._scan)
        self.base = {p: x for p, x in self.book.files.items() if how(p, self.traces)}
        if self.m.settings.problem:                 # the file was damaged and started again from nothing. That is not the wish to reset the other computer too
            self.base.pop("settings.yaml", None)
        try:
            await self._deletions()
            await self._same_name()
            await self._pull(head)
        finally:                                    # what has arrived stays, even when the connection breaks now
            self._save()
            self._refresh()
        await self._push(branch, head, tree)
        self._save()

    def _save(self) -> None:
        keep = {p: x for p, x in self.book.files.items() if not how(p, self.traces) and p in self.raw}
        self.book.d |= {"files": {**keep, **self.base}, "repo": self.repo, "news": sorted(self.modules)}
        self.book.save()

    def _refresh(self) -> None:
        if self.down or self.renamed:
            from ..library import reload_library
            self.m.modules.scan()
            reload_library()

    def note(self, path: str, why: str) -> None:
        if all(s["path"] != path for s in self.skipped):
            self.skipped.append({"path": path, "why": why})

    # ------------------------------------------------------------ the repository
    async def _private(self) -> str:
        """Asked before every sync and again before every upload, because it can change at any time."""
        r = await self.gh.repo(self.repo)
        check_repo(r, self.repo)
        return r.get("default_branch") or "main"

    @staticmethod
    def _marker() -> bytes:
        return (json.dumps({"app": "AutoRobot", "format": rules.FORMAT}) + "\n").encode()

    async def _ours(self) -> None:
        """Only use a repository that is empty or that AutoRobot has written. Otherwise foreign files would become modules and library entries."""
        e = self.raw.get(rules.MARKER)
        if e is None:
            if any(p.split("/")[0] in rules.TOP or p in backup.FILES for p in self.raw):
                raise GitHubError(msg("{} already has files with the names that AutoRobot uses. Choose an empty repository", self.repo), "bad")
            return
        data = await self.gh.blob(self.repo, e["sha"])
        try:
            fmt = int(json.loads(data)["format"])
        except (ValueError, KeyError, TypeError):
            fmt = rules.FORMAT
        if fmt > rules.FORMAT:
            raise GitHubError(msg("{} was written by a newer version of AutoRobot. Update the app first", self.repo), "bad")

    def _accept(self) -> dict[str, str]:
        """path -> sha of the files that may come in. Names from the repository are checked here, before anything uses them."""
        out, seen = {}, set()
        for p, e in sorted(self.raw.items()):
            if p.split("/")[0] not in rules.TOP and p not in backup.FILES:
                continue                            # a README, for example. It is the user's and stays as it is
            if e["type"] != "blob" or e["mode"] not in ("100644", "100755") or not rules.safe(p) or p.lower() in seen:
                self.note(p, msg("This file in the repository has a name or a type that is not allowed. It was not downloaded"))
            elif how(p, self.traces) and (e.get("size") or 0) > rules.MAX_FILE:
                self.note(p, msg("Larger than {} MB", rules.MAX_FILE >> 20))
                self.held[unit(p)] = "size"
            elif how(p, self.traces):
                out[p] = e["sha"]
            seen.add(p.lower())
        return out

    async def _blobs(self, want: dict[str, str]) -> dict[str, bytes]:
        async def one(p: str, sha: str) -> tuple[str, bytes]:
            if self.zip:
                try:
                    data = self.zip.read(self.zip_top + p)
                    if git_sha(data) == sha:
                        return p, data
                except (KeyError, zipfile.BadZipFile):
                    pass
            return p, await self.gh.blob(self.repo, sha)
        jobs = [asyncio.ensure_future(one(p, s)) for p, s in want.items()]
        try:
            return dict(await asyncio.gather(*jobs))
        except BaseException:
            for j in jobs:
                j.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            raise

    async def _old(self, path: str) -> Any:
        """The content after the last sync. git keeps it. Without it the two sides are simply put together."""
        b = self.base.get(path)
        if not b or not b[1]:
            return {}
        try:
            data = await self.gh.blob(self.repo, b[1])
        except GitHubError as e:
            if e.kind in ("missing", "bad"):
                return {}
            raise
        try:
            return rules.parse(path, data)
        except ValueError:
            return {}

    # ------------------------------------------------------------ this computer
    def _sha(self, rel: str) -> str:
        """The sha of the file as it would be uploaded. Files that did not change are not read again."""
        st = (self.home / rel).stat()
        stamp = (st.st_mtime_ns, st.st_size, self.traces)
        hit = self.shas.get(rel)
        if not hit or hit[0] != stamp:
            hit = self.shas[rel] = (stamp, git_sha(self._read(rel)))
        return hit[1]

    def _read(self, rel: str) -> bytes:
        if rel == "settings.yaml":
            with self.m.settings.lock:
                return rules.dump(rel, rules.settings_out(self.m.settings.own))
        data = (self.home / rel).read_bytes()
        return rules.cut_events(data) if how(rel) == "events" and not self.traces else data

    def _scan(self) -> None:
        self.mine: dict[str, str] = {}
        for r in self.home.glob("projects/*/runs/*/run.yaml"):      # a run that is not over changes all the time, and only this computer can go on with it
            try:
                s = re.search(rb"^status: ['\"]?(\w+)", r.read_bytes(), re.M)
            except OSError:
                s = None
            if s is None or s[1].decode() in backup.OPEN:
                self.held[r.parent.relative_to(self.home).as_posix()] = "open"
        for top in rules.TOP:
            for _, rel in backup.walk(self.home / top):
                if not how(rel, self.traces):
                    continue
                if not rules.safe(rel):
                    self.note(rel, msg("This name does not work on every computer. Rename the file to sync it"))
                    self.held[unit(rel)] = "name"
                    continue
                self._look(rel)
        if rules.settings_out(self.m.settings.own) or "settings.yaml" in self.book.files:       # no settings any more is a change too
            self.mine["settings.yaml"] = git_sha(self._read("settings.yaml"))
        self.mine = {p: s for p, s in self.mine.items() if not self._is_held(p)}
        self.had = {p.name for p in (self.home / "modules").glob("*")}

    def _look(self, rel: str) -> None:
        try:
            if (self.home / rel).stat().st_size > rules.MAX_FILE:
                self.note(rel, msg("Larger than {} MB", rules.MAX_FILE >> 20))
                self.held[unit(rel)] = "size"
            else:
                self.mine[rel] = self._sha(rel)
        except FileNotFoundError:
            pass
        except OSError:
            self.note(rel, msg("The file could not be read"))
            self.held[unit(rel)] = "read"

    def _is_held(self, path: str) -> bool:
        parts = path.split("/")
        return any("/".join(parts[:n]) in self.held for n in range(1, len(parts) + 1))

    def _still(self, u: str) -> bool:
        """Is this still what the scan saw? If the user changed it in the meantime, the next sync looks at it again."""
        mine = {p: self.mine[p] for p in _part(self.mine, u)}
        here = self.home / u
        try:
            return all(self._sha(p) == s for p, s in mine.items()) if mine else not here.exists() or (here.is_dir() and not any(here.iterdir()))
        except OSError:
            return False

    # ------------------------------------------------------------ deletions
    async def _deletions(self) -> None:
        graves = [p for p in self.theirs if p.startswith("deleted/")]
        new = {g: self.theirs[g] for g in graves if g not in self.mine and g not in self.base}
        for g, data in (await self._blobs(new)).items():
            await asyncio.to_thread(self._bury, g, data)
        self.kill |= {g for g in graves if g not in self.mine and g in self.base}      # taken back here
        for g in [p for p in self.mine if p.startswith("deleted/")]:
            path = self._grave(g, (self.home / g).read_bytes())
            back = bool(path) and any(under(p, path) for p in self.mine)        # from the trash, or made again with the same name
            if back or (g in self.base and g not in self.theirs):               # or taken back on another computer
                (self.home / g).unlink(missing_ok=True)
                del self.mine[g]
                self._forget(g)
            if back:
                self._forget(path)
                self.kill.add(g)
        self.kill &= set(self.raw)
        self._gone_here()

    def _grave(self, name: str, data: bytes) -> str:
        """The path that a file in deleted/ stands for, or nothing when it does not make sense."""
        try:
            path = rules.parse(name, data).get("path")
        except (ValueError, AttributeError):
            return ""
        return path if rules.can_delete(path) and rules.grave(path) == name else ""

    def _bury(self, g: str, data: bytes) -> None:
        """Something was deleted on another computer. Here it goes into the trash."""
        path = self._grave(g, data)
        if not path:
            self.note(g, msg("This file in the repository is damaged. It was not used"))
            return
        if any(under(p, path) for p in self.theirs):            # somebody put it back
            self.kill.add(g)
            return
        if (self.home / path).exists():
            if self._is_held(path) or any(under(h, path) for h in self.held):
                self._busy(path)
                return
            known = any(under(p, path) for p in self.base)
            changed = known and any(self.base.get(p, [""])[0] != s for p, s in self.mine.items() if under(p, path))
            at = rules.parse(g, data).get("at")
            if changed or (isinstance(at, (int, float)) and at < self.book.d.get("restored", 0)):       # changed here, or just restored from a backup: it stays
                self._forget(path)
                self.kill.add(g)
                return
            try:
                backup.discard(path)
            except OSError:
                self._busy(path)
                return
            self.down += 1
            if path.startswith("modules/"):
                self.modules.add(path[8:])
        self.mine = {p: s for p, s in self.mine.items() if not under(p, path)}
        self._forget(path)
        write_atomic(self.home / g, data)
        self.mine[g] = self.theirs[g]
        self.base[g] = [self.theirs[g]] * 2

    def _busy(self, path: str) -> None:
        self.held[path] = "used"
        self.mine = {p: s for p, s in self.mine.items() if not under(p, path)}
        self.note(path, msg("It was deleted on another computer, but it is in use here"))

    def _forget(self, path: str) -> None:
        self.base = {p: x for p, x in self.base.items() if not under(p, path)}

    def _gone_here(self) -> None:
        """Known after the last sync, and not here any more."""
        have = set(_units(self.mine))
        items = set()
        for u in _units(self.base):
            if u in have or u.startswith(("deleted/", "snapshots/")) or self._is_held(u):
                continue
            item = self._item(u)
            if item:
                items.add(item)
            else:                                   # a part of something that is still here: it is downloaded again
                self._forget(u)
        for item in items:
            there = {p: s for p, s in self.theirs.items() if under(p, item)}
            if not there or any(self.base.get(p, ["", ""])[1] != s for p, s in there.items()):      # already gone there too, or changed there: then it comes back
                self._forget(item)
                continue
            g = rules.grave(item)
            if g not in self.mine:
                write_atomic(self.home / g, yaml.safe_dump({"path": item, "at": round(time.time())}, allow_unicode=True, sort_keys=False))
                self.mine[g] = self._sha(g)
            self.kill.add(item)

    def _item(self, u: str) -> str | None:
        """What the user deleted, as a whole. A missing top folder was not deleted in the app, so nothing follows from it."""
        parts = u.split("/")
        if not (self.home / parts[0]).exists():
            return None
        for n in (2, 4, len(parts)):
            p = "/".join(parts[:n])
            if n <= len(parts) and rules.can_delete(p) and not (self.home / p).exists():
                return p
        return None

    # ------------------------------------------------------------ two projects with one name
    async def _same_name(self) -> None:
        """Both computers made a project called arm. They are two projects, so the one here gets a free name."""
        for p in [p for p in self.mine if re.fullmatch(r"projects/[^/]+/project\.yaml", p)]:
            t = self.theirs.get(p)
            if t is None or t == self.mine[p] or self.base.get(p, ["", ""])[1] == t:
                continue
            data = await self.gh.blob(self.repo, t)
            try:
                a, b = rules.parse(p, (self.home / p).read_bytes()), rules.parse(p, data)
                same = a.get("created") == b.get("created") or not a.get("created") or not b.get("created")
            except (ValueError, OSError, AttributeError):
                continue
            if same:
                continue
            old = p.split("/")[1]
            n = 2
            while (self.home / "projects" / f"{old[:56]}-{n}").exists() or any(under(q, f"projects/{old[:56]}-{n}") for q in self.theirs):
                n += 1
            new = f"{old[:56]}-{n}"
            try:
                if any(under(h, f"projects/{old}") for h in self.held):
                    raise PermissionError
                (self.home / "projects" / old).rename(self.home / "projects" / new)
            except OSError:
                self.held[f"projects/{old}"] = "used"
                self.note(f"projects/{old}", msg("Another computer has a different project with this name. This one is renamed when none of its runs is open"))
                self.mine = {q: s for q, s in self.mine.items() if not under(q, f"projects/{old}")}
                continue
            self.mine = {(f"projects/{new}" + q[9 + len(old):] if under(q, f"projects/{old}") else q): s for q, s in self.mine.items()}
            self._forget(f"projects/{old}")
            self.renamed.append({"from": old, "to": new})

    # ------------------------------------------------------------ bringing in what is new there
    async def _pull(self, head: str) -> None:
        mine, theirs, base = _units(self.mine), _units(self.theirs), _units(self.base)
        todo: list[tuple[str, str]] = []
        undecided = set()
        for u, t in theirs.items():
            m, b = mine.get(u, {}), base.get(u, {})
            if self._is_held(u):
                continue
            if m == t:
                for p in _part(self.base, u):
                    del self.base[p]
                self.base.update({p: [s, s] for p, s in t.items()})
                continue
            if u.startswith("deleted/") or _side(b, 1) == t:    # nothing new there
                continue
            kind = how(next(iter(t)), self.traces)
            if not m or (b and _side(b, 0) == m):
                todo.append((u, "take"))
            elif kind == "pick":
                todo.append((u, "ask"))
            elif kind != "once":
                todo.append((u, "merge"))
        todo.sort(key=lambda x: (_rank(x[0]), x[0]))
        if sum(len(theirs[u]) for u, _ in todo) > ARCHIVE:
            await self._fetch_archive(head)
        while todo:
            batch, size = [], 0
            while todo and len(batch) < BATCH_UNITS and size < BATCH_BYTES:
                batch.append(todo.pop(0))
                size += sum(self.raw[p].get("size") or 0 for p in theirs[batch[-1][0]])
            got = await self._blobs({p: s for u, _ in batch for p, s in theirs[u].items()})
            for u, do in batch:
                data = {p: got[p] for p in theirs[u]}
                if do != "ask":
                    do = await self._bring(u, data, do == "merge")
                if do == "ask":
                    undecided.add(await asyncio.to_thread(self._conflict, u, data))
            self._save()
        for id in [i for i, c in self.book.conflicts.items() if i not in undecided and not self._is_held(c["path"])]:
            del self.book.conflicts[id]
            shutil.rmtree(copy_dir(id), ignore_errors=True)

    async def _fetch_archive(self, head: str) -> None:
        f = self.home / "cache" / "sync" / "archive.zip"
        f.parent.mkdir(parents=True, exist_ok=True)
        self._close_zip()
        try:
            await self.gh.archive(self.repo, head, f)
            self.zip = zipfile.ZipFile(f)
            self.zip_top = self.zip.namelist()[0].split("/")[0] + "/"
        except GitHubError as e:
            if e.kind not in ("missing", "bad"):
                raise
        except (zipfile.BadZipFile, IndexError, OSError):       # then every file is read on its own
            self._close_zip()

    def _close_zip(self) -> None:
        if self.zip:
            self.zip.close()
        self.zip = None
        (self.home / "cache" / "sync" / "archive.zip").unlink(missing_ok=True)

    async def _bring(self, u: str, data: dict[str, bytes], merge: bool) -> str:
        """Write one unit. Returns "ask" when the two versions cannot be merged."""
        kind = how(next(iter(data)), self.traces)
        old = await self._old(u) if merge and kind in ("settings", "fields") else None
        try:
            if kind == "settings":
                return self._settings(rules.parse(u, data[u]), old)
            if kind == "events":
                return await asyncio.to_thread(self._events, u, data[u])
            if merge:
                return await asyncio.to_thread(self._merge, u, data[u], old)
            return await asyncio.to_thread(self._write, u, data)
        except OSError as e:                        # in use, or a path that is too long for Windows
            self.held[u] = "write"
            self.note(u, msg("The file could not be written: {}", e.strerror or type(e).__name__))
            return ""
        except (ValueError, AttributeError, TypeError):
            if merge and kind == "fields":          # one of the two is damaged: the user decides
                return "ask"
            self.note(u, msg("This file in the repository is damaged. It was not used"))
            return ""

    def _write(self, u: str, data: dict[str, bytes]) -> str:
        if not self._still(u):
            return ""
        if u.startswith("snapshots/library/") and hashlib.sha256(data[u]).hexdigest()[:12] != u[18:30]:
            self.note(u, msg("This file in the repository was changed by hand. It was not used"))
            return ""
        if u in data:
            if how(u) == "fields":                  # a damaged file would replace a good one
                rules.parse(u, data[u])
            write_atomic(self.home / u, data[u])
        else:
            frozen = u.startswith("snapshots/")
            if not put_folder(self.home / u, {p[len(u) + 1:]: d for p, d in data.items()}, (lambda d: backup.frozen_ok(d, u)) if frozen else None):
                self.note(u, msg("This file in the repository was changed by hand. It was not used") if frozen else msg("The files are in use by another program. Close it and try again"))
                return ""
        for d in (self.mine, self.base):
            for p in _part(d, u):
                del d[p]
        for p in data:
            self.mine[p] = self._sha(p)
            self.base[p] = [self.mine[p], self.theirs[p]]
        self.down += len(data)
        if u.startswith("modules/"):
            self.modules.add(u[8:])
        return ""

    def _events(self, u: str, data: bytes) -> str:
        f = self.home / u
        raw = f.read_bytes() if f.exists() else b""
        both = rules.join_events(raw, data)
        if both != raw:
            write_atomic(f, both)
            self.down += 1
        self.mine[u] = self._sha(u)
        out = both if self.traces else rules.join_events(data, rules.cut_events(both))
        self.base[u] = [self.mine[u] if git_sha(out) == self.theirs[u] else "", self.theirs[u]]
        return ""

    def _merge(self, u: str, data: bytes, base: Any) -> str:
        with self.m.store._lock:                    # the same lock as every change of a project in this app
            if not self._still(u):
                return ""
            mine, theirs = rules.parse(u, (self.home / u).read_bytes()), rules.parse(u, data)
            if not isinstance(mine, (dict, list)) or type(mine) is not type(theirs):
                return "ask"
            both = rules.merge3(base, mine, theirs)
            if both != mine:
                write_atomic(self.home / u, data if both == theirs else rules.dump(u, both))
                self.down += 1
        self.mine[u] = self._sha(u)
        self.base[u] = [self.mine[u] if both == theirs else "", self.theirs[u]]
        return ""

    def _settings(self, theirs: dict, base: Any) -> str:
        """base None: nothing was changed here since the last sync."""
        if not isinstance(theirs, dict):
            raise ValueError
        s, name = self.m.settings, "settings.yaml"
        theirs = {k: v for k, v in theirs.items() if k not in rules.LOCAL_KEYS and (DEFAULTS.get(k) is None or _alike(v, DEFAULTS[k]))}
        with s.lock:
            mine = rules.settings_out(s.own)
            if (git_sha(rules.dump(name, mine)) != self.mine[name]) if name in self.mine else mine:     # changed since the scan
                return ""
            both = theirs if base is None else rules.merge3(base, mine, theirs)
            new = rules.settings_in(s.own, both, lambda id: id in self.had or (MODULES_DIR / id).exists())
            if new != s.own:
                s.own = new
                write_atomic(s.path, SETTINGS_HEAD + yaml.safe_dump(new, allow_unicode=True, sort_keys=False))
                self.down += 1
            out = rules.settings_out(new)
        self.mine[name] = git_sha(rules.dump(name, out))
        self.base[name] = [self.mine[name] if out == theirs else "", self.theirs[name]]
        return ""

    def _conflict(self, u: str, data: dict[str, bytes]) -> str:
        """Changed on both sides. This computer goes on with its own version, the repository keeps the other, and the user decides."""
        c = describe(u, {p: (self.home / p).read_bytes() for p in _part(self.mine, u)}, data)
        files = {p: self.theirs[p] for p in data}
        old = self.book.conflicts.get(c["id"])
        self.book.conflicts[c["id"]] = {**c, "time": old["time"] if old and old["files"] == files else time.time(), "files": files}
        return c["id"]

    # ------------------------------------------------------------ uploading what is new here
    async def _push(self, branch: str, head: str, tree: str) -> None:
        self.tree, self.entries, self.size = tree, [], 0
        done: dict[str, list[str] | None] = {}
        mine, theirs, base = _units(self.mine), _units(self.theirs), _units(self.base)
        blocked: set[str] = set()
        order = lambda u: (0 if u.endswith("/project.yaml") else 1 if u.endswith("/run.yaml") else 2, u)  # noqa: E731
        for u in sorted(mine, key=order):
            m, t, b = mine[u], theirs.get(u, {}), base.get(u, {})
            if self._is_held(u) or m == t or (t and (_side(b, 1) != t or _side(b, 0) == m)) or any(under(u, x) for x in blocked):
                continue
            files = await asyncio.to_thread(self._load, m)
            if files is None:                       # a run without its run.yaml would only confuse the other computer
                if u.endswith(("/project.yaml", "/run.yaml")):
                    blocked.add(u.rsplit("/", 1)[0])
                continue
            for p, d in files.items():
                here = git_sha(d)
                if how(p, self.traces) == "events" and p in self.theirs:
                    d = rules.join_events(await self.gh.blob(self.repo, self.theirs[p]), d)
                    if git_sha(d) == self.theirs[p]:
                        self.base[p] = [here, self.theirs[p]]
                        continue
                await self._add(p, d)
                done[p] = [here, git_sha(d)]
            for p in t.keys() - files.keys():
                await self._drop(p)
                done[p] = None
        for p in [p for p in self.raw if any(under(p, k) for k in self.kill)]:
            await self._drop(p)
            done[p] = None
        if rules.MARKER not in self.raw and done:
            await self._add(rules.MARKER, self._marker())
        await self._flush()
        if self.tree == tree:
            return
        gone = sum(x is None for x in done.values())
        commit = await self.gh.put_commit(self.repo, f"AutoRobot: {len(done) - gone} changed, {gone} deleted", self.tree, head)
        await self.gh.move(self.repo, branch, commit)
        for p, x in done.items():
            if x is None:
                self.base.pop(p, None)
            else:
                self.base[p] = x
        self.up += len(done)

    def _load(self, files: dict[str, str]) -> dict[str, bytes] | None:
        """The content to upload, or None. One file that must not leave this computer holds back everything it belongs to."""
        out = {}
        for p in files:
            try:
                out[p] = self._read(p)
            except OSError:                         # deleted a moment ago
                return None
            if rules.has_secret(out[p], self.known):
                self.note(p, msg("It looks like there is a key or a token in this file. It stays on this computer"))
                return None
        return out

    async def _add(self, path: str, data: bytes) -> None:
        e = {"path": path, "mode": "100644", "type": "blob"}
        text = None
        if len(data) <= INLINE and b"\0" not in data and b"\r" not in data and not data.startswith(b"\xef\xbb\xbf"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                pass
        if text is None:
            await self._sure()
            e["sha"] = await self.gh.put_blob(self.repo, data)
        else:                                       # text goes along with the list of files. That saves one request per file
            e["content"] = text
        self.entries.append(e)
        self.size += len(data)
        if self.size > TREE_BYTES or len(self.entries) >= TREE_FILES:
            await self._flush()

    async def _drop(self, path: str) -> None:
        self.entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
        if len(self.entries) >= TREE_FILES:
            await self._flush()

    async def _sure(self) -> None:
        if not self.checked:
            await self._private()
            self.checked = True

    async def _flush(self) -> None:
        if self.entries:
            await self._sure()
            self.tree = await self.gh.put_tree(self.repo, self.tree, self.entries)
            self.entries, self.size = [], 0


def check_repo(r: dict, name: str) -> None:
    if r.get("private") is not True or r.get("visibility", "private") != "private":
        raise GitHubError(msg("{} is not private, so other people could read your projects. Nothing was uploaded. Make it private, or choose another one", name), "public")
    if r.get("archived") or (r.get("permissions") or {}).get("push") is False:
        raise GitHubError(msg("This sign-in may only read {}", name), "forbidden")


def _alike(v: Any, default: Any) -> bool:
    """A damaged value must not reach code that expects another type."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    return type(v) is type(default) or (number(v) and number(default))


