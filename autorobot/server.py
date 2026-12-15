"""The local service: the interface, its commands over a WebSocket, and the files of versions. Listens on 127.0.0.1 only.

Other web pages can send requests to 127.0.0.1 too. So every start makes a token: opening the page once with the token sets a cookie, and every
request after that needs the cookie. WebSocket and uploads also check Origin, and Host must match (against DNS rebinding).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import platform
import re
import secrets
import shutil
import sys
import time
import traceback
import uuid
import zipfile
from pathlib import Path
from typing import Any

import yaml
from aiohttp import WSMsgType, web
from pydantic import ValidationError

from . import __version__, goals, printers
from .core import assist, userlib
from .core.checks import funnel
from .core.compose import tokens
from .core.manager import Manager, open_folder
from .core.store import read_json
from .geometry.build import stl_bytes
from .ir import Design, IRError
from .library import KINDS, SCREW_KEYS, load_library, reload_library, user_dir
from .models.base import Attachment, ModelError
from .msg import error_text, msg, pack
from .paths import LOCALES_DIR, RENDERER_DIR, ROOT, home_dir, sub
from .runner import IMAGES, brief
from .sdk import STAGES, ActionError
from .settings import LANGUAGES, Settings

COOKIE = "autorobot"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data: blob:; "
       "connect-src 'self'; worker-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# The MuJoCo WASM bindings need new Function. Only the worker that runs them may use eval, never the page. No text from a model gets into the worker.
WORKER_CSP = "default-src 'none'; script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval'; connect-src 'self'"
# A panel of a module runs in a closed frame: its own scripts, but no network, no files, and nothing of the page around it
PANEL_CSP = "sandbox allow-scripts; default-src 'unsafe-inline' data: blob:; frame-ancestors 'self'"
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".woff2": "font/woff2", ".css": "text/css", ".html": "text/html", ".stl": "model/stl",
         ".3mf": "model/3mf", ".xml": "text/xml", ".json": "application/json", ".md": "text/markdown", ".csv": "text/csv", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".webp": "image/webp", ".pdf": "application/pdf", ".zip": "application/zip", ".txt": "text/plain"}
UPLOAD_MAX = 2_000_000_000
# What the interface may change directly. Everything else has a command of its own
PLAIN = {"language": lambda v: v in LANGUAGES, "theme": lambda v: v in ("light", "dark"), "text_size": lambda v: v in (100, 110, 125), "notify": lambda v: isinstance(v, bool), "check_updates": lambda v: isinstance(v, bool),
         "first_start_done": lambda v: isinstance(v, bool), "slicer": lambda v: isinstance(v, str) and len(v) < 500}


class Server:
    def __init__(self, manager: Manager, token: str):
        self.m, self.token = manager, token
        self.clients: set[web.WebSocketResponse] = set()
        self.port = 0
        self.previews: dict[str, bytes] = {}        # meshes of library entries that are not saved yet, by content
        self.parts: dict[str, Any] = {}
        self.moved: dict | None = None              # what came from version 0.1 at this start
        manager.listeners.append(self.broadcast)

    # The sync is only loaded when somebody opens it
    @property
    def sync(self):
        if "sync" not in self.parts:
            from .sync import Sync
            self.parts["sync"] = Sync(self.m)
        return self.parts["sync"]

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.guard], client_max_size=2**20)
        app.router.add_get("/ws", self.ws)
        app.router.add_post("/upload", self.upload)
        app.router.add_get("/files/{project}/{run}/v{n:\\d+}/{path:.+}", self.files)
        app.router.add_get("/attached/{project}/{path:[^/]+}", self.attached)
        app.router.add_get("/preview/{key:[0-9a-f]+}.stl", self.preview_mesh)
        app.router.add_get("/exports/{path:[^/]+}", self.export_file)
        app.router.add_get("/locales/{lang:[a-z]+}.json", self.locale)
        app.router.add_get("/panel/{module}/", self.panel)
        app.router.add_get("/{path:.*}", self.static)
        app.on_shutdown.append(self._close)
        return app

    # ------------------------------------------------------------ who may come in
    @web.middleware
    async def guard(self, req: web.Request, handler):
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if req.host not in hosts:
            raise web.HTTPForbidden(text="Wrong host")
        given = req.query.get("token", "")
        if req.path == "/" and given and hmac.compare_digest(given, self.token):
            r = web.HTTPFound("/")
            r.set_cookie(COOKIE, self.token, httponly=True, samesite="Strict", path="/")
            raise r
        if not hmac.compare_digest(req.cookies.get(COOKIE, ""), self.token):
            raise web.HTTPForbidden(text="No access. Open the full address that was printed at the start.")
        if (req.path == "/ws" or req.method != "GET") and req.headers.get("Origin") not in {f"http://{h}" for h in hosts}:
            raise web.HTTPForbidden(text="Wrong origin")
        resp = await handler(req)
        if not resp.prepared:
            resp.headers.update({"Content-Security-Policy": WORKER_CSP if req.path == "/js/sim-worker.js" else PANEL_CSP if req.path.startswith("/panel/") else CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache"})
        return resp

    # ------------------------------------------------------------ files
    @staticmethod
    def _send(root: Path, rel: str, download: bool = False) -> web.FileResponse:
        root = root.resolve()
        f = (root / rel).resolve()
        if not f.is_relative_to(root) or not f.is_file():
            raise web.HTTPNotFound(text="There is no such file")
        h = {"Content-Type": TYPES.get(f.suffix.lower(), "application/octet-stream")}
        if download:
            h["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "_", f.name)}"'
        return web.FileResponse(f, headers=h)

    async def static(self, req: web.Request):
        path = req.match_info["path"] or "index.html"
        if path == "index.html":                    # language and theme are in the page from the start, so nothing flashes
            s = self.m.settings
            html = (RENDERER_DIR / path).read_text(encoding="utf-8")
            html = html.replace('lang="en"', f'lang="{s.get("language")}"' + (" data-dark" if s.get("theme") == "dark" else ""), 1)
            return web.Response(text=html, content_type="text/html")
        return self._send(RENDERER_DIR, path)

    async def locale(self, req: web.Request):
        return self._send(LOCALES_DIR, f"{req.match_info['lang']}.json")

    async def panel(self, req: web.Request):
        m = self.m.modules.all.get(req.match_info["module"])
        if m is None:
            raise web.HTTPNotFound(text="There is no such module")
        return self._send(m.path / "panel", "index.html")

    async def files(self, req: web.Request):
        p, r, n = req.match_info["project"], req.match_info["run"], int(req.match_info["n"])
        try:
            d = self.m.store.version_dir(p, r, n)
        except ValueError as e:
            raise web.HTTPNotFound(text="There is no such version") from e
        return self._send(d, req.match_info["path"], "download" in req.query)

    async def attached(self, req: web.Request):
        try:
            d = self.m.store.dir(req.match_info["project"]) / "files"
        except ValueError as e:
            raise web.HTTPNotFound(text="There is no such project") from e
        return self._send(d, req.match_info["path"])

    async def export_file(self, req: web.Request):
        return self._send(sub("cache", "exports"), req.match_info["path"], True)

    async def preview_mesh(self, req: web.Request):
        key = req.match_info["key"]
        if key in self.previews:
            return web.Response(body=self.previews[key], content_type="model/stl")
        return self._send(sub("cache", "preview"), f"{key}.stl")

    async def upload(self, req: web.Request):
        """A file the user picked in the page. Commands then refer to it by its id."""
        folder = sub("cache", "uploads")
        for old in folder.glob("*"):
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink(missing_ok=True)
        id = uuid.uuid4().hex
        size = 0
        with open(folder / id, "wb") as h:
            async for chunk in req.content.iter_chunked(2**18):
                size += len(chunk)
                if size > UPLOAD_MAX:
                    break
                h.write(chunk)
        if size > UPLOAD_MAX:
            (folder / id).unlink()
            raise web.HTTPRequestEntityTooLarge(max_size=UPLOAD_MAX, actual_size=size)
        return web.json_response({"id": id, "size": size})

    @staticmethod
    def uploaded(id: str) -> Path:
        f = sub("cache", "uploads") / id
        if not re.fullmatch(r"[0-9a-f]{32}", id or "") or not f.is_file():
            raise ValueError(msg("The file has expired. Choose it again"))
        return f

    # ------------------------------------------------------------ WebSocket
    async def broadcast(self, kind: str, data: dict) -> None:
        if not self.clients:
            return
        s = json.dumps({"event": kind, "data": pack(data)}, ensure_ascii=False, default=float)
        for ws in list(self.clients):
            try:
                await ws.send_str(s)
            except (ConnectionError, RuntimeError):
                self.clients.discard(ws)

    async def _close(self, _app) -> None:
        for ws in list(self.clients):
            await ws.close()

    async def ws(self, req: web.Request):
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=32 * 1024 * 1024)
        await ws.prepare(req)
        self.clients.add(ws)
        jobs: set[asyncio.Task] = set()
        try:
            async for m in ws:
                if m.type == WSMsgType.TEXT:
                    t = asyncio.create_task(self._handle(ws, m.data))
                    jobs.add(t)
                    t.add_done_callback(jobs.discard)
        finally:
            self.clients.discard(ws)
        return ws

    async def _handle(self, ws: web.WebSocketResponse, raw: str) -> None:
        mid = None
        fail = lambda text: {"id": mid, "ok": False, **pack({"error": text})}  # noqa: E731
        try:
            m = json.loads(raw)
            mid = m["id"]
            fn = getattr(self, "cmd_" + str(m["cmd"]).replace(".", "_"), None)
            if fn is None:
                raise ValueError(msg("There is no command {}", m["cmd"]))
            args = m.get("args") or {}
            try:
                inspect.signature(fn).bind(**args)
            except TypeError as e:
                raise ValueError(f"{m['cmd']}: {e}") from e
            out = {"id": mid, "ok": True, "data": pack(await fn(**args))}
        except ValidationError as e:
            out = fail("; ".join(x["msg"].removeprefix("Value error, ") for x in e.errors()[:4]))
        except IRError as e:
            out = fail(e.message)
        except (ValueError, ActionError, ModelError, KeyError) as e:
            out = fail(error_text(e))
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            out = fail(f"{type(e).__name__}: {e}")
        if not ws.closed:
            try:
                await ws.send_str(json.dumps(out, ensure_ascii=False, default=float))
            except (ConnectionError, RuntimeError):
                pass

    # ------------------------------------------------------------ everything the frame of the app needs
    async def cmd_state(self) -> dict:
        m, s = self.m, self.m.settings
        return {"version": __version__, "languages": LANGUAGES, "settings": self._settings(), "problem": s.problem, "home": str(home_dir()), "moved": self.moved, "stages": STAGES, "projects": self.rows(), "examples": sorted(m.examples.values(), key=lambda e: e.get("order", 99)),
                "models": m.models.describe(), "printers": [{**{k: p[k] for k in ("id", "title", "process_kind", "mine")}, "measured": printers.rules(p)["profile_measured"]} for p in printers.all_profiles()], "setups": m.modules.setups(),
                "panels": m.modules.panels(), "lock": m.checks_lock(), "month_usd": round(m.month_usd(), 2), "forms": goals.FORMS, "kinds": KINDS}

    def _settings(self) -> dict:
        d = self.m.settings.data
        return {k: d[k] for k in (*PLAIN, "model", "limits", "printer", "setup")}

    def rows(self) -> list[dict]:
        """Projects for the sidebar, with the state that matters most."""
        out = []
        for p in self.m.store.projects():
            row = {k: p.get(k) for k in ("id", "title", "created", "problem", "example")}
            if p.get("problem"):
                out.append({**row, "state": "broken"})
                continue
            runs = self.m.store.runs(p["id"])
            last = next((r for r in reversed(runs) if r["kind"] == "model"), None)
            vs = self.m.store.versions(p["id"])
            state = "new"
            if vs:
                state = {"pass": "passed", "running": "working"}.get(vs[-1]["status"], "open")
            if last and last["status"] in ("running", "waiting", "paused"):
                state = "working" if last["status"] == "running" else "retry" if last.get("until") else "needs"
                row["run"] = last["id"]
            out.append({**row, "state": state, "versions": len(vs), "changed": max([p["created"], *(r.get("ended") or r["created"] for r in runs)])})
        return sorted(out, key=lambda r: -r.get("changed", 0))

    async def cmd_settings_set(self, key: str, value: Any) -> dict:
        s = self.m.settings
        if key in PLAIN:
            if not PLAIN[key](value):
                raise ValueError(msg("{} cannot be {}", key, value))
            s.set(key, value)
        elif key.startswith("limits/") and key[7:] in ("usd_per_run", "usd_per_month", "versions", "turns", "minutes", "output_tokens"):
            try:
                v = float(value)
            except (TypeError, ValueError) as e:
                raise ValueError(msg("A limit must be a number")) from e
            if not v > 0:
                raise ValueError(msg("A limit must be greater than 0"))
            if key == "limits/usd_per_run":                         # this one belongs to the module that enforces it
                self.m.modules.set_value(None, "cost-limit", "usd_per_run", v)
            s.set(key, v if "usd" in key else int(v))
        elif key == "model":
            self.m.models.get(value)
            s.set(key, value)
        elif key == "printer":
            printers.load(value)
            s.set(key, value)
        elif key == "setup":
            self.m.modules.setup(value)
            s.set(key, value)
        else:
            raise ValueError(msg("There is no setting {}", key))
        return self._settings()

    # ------------------------------------------------------------ projects
    async def cmd_project_new(self, **kw: Any) -> dict:
        if "goals" in kw:
            kw["goal_list"] = kw.pop("goals")
        files = kw.pop("files", None) or []
        p = self.m.new_project(**kw)
        for f in files:
            self._attach(p["id"], f["id"], f["name"])
        return p

    async def cmd_project_example(self, id: str, **choices: Any) -> dict:
        ex = self.m.examples.get(id)
        if ex is None:
            raise ValueError(msg("There is no example {}", id))
        return self.m.new_project(ex["title"], ex["prompt"], id, ex.get("goals"), contract=ex.get("contract"), **choices)

    async def cmd_project_get(self, id: str) -> dict:
        m = self.m
        p = m.store.project(id)
        vs = [{**v, "funnel": funnel(m.store.reports(id, v["run"], v["n"]))} for v in m.store.versions(id)]
        runs = [brief(r) for r in m.store.runs(id)]
        return {"project": {**p, "goal_texts": [{"text": goals.describe(g)} for g in p.get("goals") or []]}, "runs": runs, "versions": vs, "draft": m.store.draft(id), "made": m.made(id),
                "files": [f.name for f in m.store.files(id)], "events": {r["id"]: m.store.events(id, r["id"]) for r in runs if r["kind"] == "model"}}

    async def cmd_project_update(self, id: str, title: str | None = None, prompt: str | None = None, goals: list[dict] | None = None, notes: list[str] | None = None, use: list[str] | None = None, **choices: Any) -> dict:
        from .goals import validate
        p = self.m.store.project(id)
        f: dict[str, Any] = {}
        if title is not None:
            f["title"] = title.strip()[:80] or p["title"]
        if prompt is not None:
            if not prompt.strip():
                raise ValueError(msg("Describe what it should do first"))
            f["prompt"] = prompt.strip()
        if goals is not None:
            f["goals"] = validate(goals)
        if notes is not None:
            f["notes"] = [n.strip() for n in notes if n.strip()]
        if use is not None:
            self.m._parts(use)
            f["use"] = sorted(set(use))
        if choices:
            f |= self.m._choices({**{k: p.get(k) for k in ("model", "printer", "setup", "limits")}, **choices})
        return self.m.store.update_project(id, **f)

    async def cmd_project_copy(self, id: str, title: str) -> dict:
        return self.m.store.copy_project(id, title)

    async def cmd_project_delete(self, id: str) -> None:
        if any(k[0] == id for k in self.m.live):
            raise ValueError(msg("Stop the run first"))
        self.m.store.delete_project(id)

    async def cmd_project_export(self, id: str) -> dict:
        f = sub("cache", "exports") / f"{id}.autorobot"
        await asyncio.to_thread(self.m.store.export_project, id, f)
        return {"url": f"/exports/{f.name}", "name": f.name}

    async def cmd_project_import(self, upload: str) -> dict:
        return await asyncio.to_thread(self.m.store.import_project, self.uploaded(upload))

    def _attach(self, project: str, upload: str, name: str) -> str:
        f = self.uploaded(upload)
        suffix = Path(name).suffix.lower()
        if suffix not in IMAGES:
            raise ValueError(msg("Attach a PNG, JPG, WebP or PDF file"))
        if f.stat().st_size > 12_000_000:
            raise ValueError(msg("The file is larger than 12 MB"))
        d = self.m.store.dir(project) / "files"
        d.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(name).stem).strip("-")[:60] or "file"
        dst, n = d / f"{stem}{suffix}", 1
        while dst.exists():
            n += 1
            dst = d / f"{stem}-{n}{suffix}"
        shutil.copyfile(f, dst)
        return dst.name

    async def cmd_project_attach(self, id: str, upload: str, name: str) -> str:
        self.m.store.project(id)
        return self._attach(id, upload, name)

    async def cmd_project_detach(self, id: str, name: str) -> None:
        f = next((f for f in self.m.store.files(id) if f.name == name), None)
        if f:
            f.unlink()

    async def cmd_project_draft(self, id: str, draft: dict | None = None) -> None:
        self.m.store.project(id)
        self.m.store.save_draft(id, draft)

    async def cmd_project_made(self, id: str, run: str, n: int, result: str, part: str = "", note: str = "") -> dict:
        return self.m.record_made(id, run, n, result, part, note)

    # ------------------------------------------------------------ goals
    async def cmd_goals_describe(self, goals: list[dict]) -> list[dict]:
        from .goals import describe, validate
        return [{"goal": g, "text": describe(g)} for g in validate(goals)]

    async def cmd_goals_draft(self, text: str, model: str | None = None, files: list[dict] | None = None) -> dict:
        key = model or self.m.settings.get("model")
        att = [Attachment(f["name"], IMAGES[Path(f["name"]).suffix.lower()], _b64(self.uploaded(f["id"]))) for f in files or [] if Path(f["name"]).suffix.lower() in IMAGES]
        d, usage = await assist.draft_goals(self.m.models, key, text, att)
        return {**d, "texts": [{"text": goals.describe(g)} for g in d["goals"]], "usd": usage.cost(self.m.models.get(key).get("price"))}

    # ------------------------------------------------------------ runs
    async def cmd_run_start(self, project: str, feedback: str = "", parent: dict | None = None, model: str | None = None, limits: dict | None = None, use_draft: bool = False) -> dict:
        return brief(await self.m.start(project, feedback, parent, model, limits, use_draft=use_draft))

    async def cmd_run_fork(self, project: str, run: str, turn: int, feedback: str = "") -> dict:
        return brief(await self.m.start(project, feedback, fork={"run": run, "turn": turn}, limits=self.m.store.run(project, run)["limits_first"]))

    async def cmd_run_stop(self, project: str, run: str) -> None:
        await self.m.stop(project, run)

    async def cmd_run_say(self, project: str, run: str, text: str) -> None:
        if text.strip():
            await self.m.say(project, run, text.strip())

    async def cmd_run_answer(self, project: str, run: str, text: str) -> None:
        await self.m.answer(project, run, text)

    async def cmd_run_resume(self, project: str, run: str) -> None:
        await self.m.resume(project, run)

    async def cmd_run_delete(self, project: str, run: str) -> None:
        if (project, run) in self.m.live:
            raise ValueError(msg("Stop the run first"))
        self.m.store.delete_run(project, run)

    async def cmd_run_turns(self, project: str, run: str) -> dict:
        """The list on the left of the Steps window."""
        r = self.m.store.run(project, run)
        rows = []
        for t in self.m.store.turns(project, run):
            turn = t.get("turn") or {}
            rows.append({"n": t["n"], "at": t.get("at"), "text": (turn.get("text") or "")[:160], "tools": [c["name"] for c in turn.get("calls") or []], "usd": t.get("usd"), "seconds": t.get("seconds"),
                         "tokens": _used(turn.get("usage")), "errors": sum(bool(x.get("error")) for x in t.get("results") or []), "done": "after" in t, "restart": bool(t.get("restart"))})
        return {"turns": rows, "run": brief(r), "scripted": (r.get("entry") or {}).get("adapter") == "scripted"}

    async def cmd_run_turn(self, project: str, run: str, n: int) -> dict:
        """One turn in full: what went out, what came back, what the tools did."""
        t = read_json(self.m.store.turn_file(project, run, int(n)))
        if t is None:
            raise ValueError(msg("There is no turn {}", n))
        r = self.m.store.run(project, run)
        first = None
        if n == 1 or t.get("restart"):
            from .core.compose import compose
            from .core.modules import Frozen
            try:
                c = compose(Frozen(r["snapshot"]["modules"], ("design", "context", "loop")), r["task"], r["snapshot"]["rules"], r["limits_first"], r["snapshot"]["printer"], None, r.get("feedback") or "")
                first = {"system": c["system"], "tools": c["tools"]}
            except Exception as e:          # a frozen module that is gone does not hide the rest
                first = {"system": error_text(e), "tools": []}
        turn = t.get("turn") or {}
        return {"n": n, "first": first, "sent": t.get("sent"), "got": t.get("got"), "text": turn.get("text"), "thinking": turn.get("thinking"), "calls": turn.get("calls") or [], "results": t.get("results") or [], "usd": t.get("usd"), "seconds": t.get("seconds"),
                "usage": turn.get("usage"), "next": t.get("next")}

    async def cmd_run_export(self, project: str, run: str) -> dict:
        d = self.m.store.run_dir(project, run)
        out = sub("cache", "exports") / f"{project}-{run}-steps.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in [d / "run.yaml", d / "events.jsonl", *sorted((d / "turns").glob("*.json"))]:
                if f.exists():
                    z.write(f, f.relative_to(d).as_posix())
        return {"url": f"/exports/{out.name}", "name": out.name}

    # ------------------------------------------------------------ versions and edits
    async def cmd_version_get(self, project: str, run: str, n: int) -> dict:
        s = self.m.store
        v, design, reports, d = s.version(project, run, n), s.design(project, run, n), s.reports(project, run, n), s.version_dir(project, run, n)
        try:
            params = Design.model_validate(design).env()
        except ValueError:
            params = {}
        files = sorted(f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file())
        making = read_json(d / "making.json")
        replay = read_json(d / "replay.json")
        return {"version": v, "design": design, "params": params, "reports": reports, "funnel": funnel(reports), "files": files, "making": making, "servos": replay and replay["summary"], "extra": s.extra(project, run, n), "dir": str(d),
                "actions": self.m.actions(v["status"], s.project(project)["setup"]), "rebuilt": "scene.json" in files}

    async def cmd_version_rebuild(self, project: str, run: str, n: int) -> None:
        """Make deleted meshes and simulation data again. The result of the checks does not change."""
        from .core.evaluate import evaluate
        s = self.m.store
        r = s.run(project, run)
        await evaluate(s.design(project, run, n), r["task"], r["snapshot"], [x for x in ("structure", "geometry", "assembly", "print", "sim")], s.version_dir(project, run, n))

    async def cmd_version_check(self, project: str, design: dict, summary: str, parent: dict | None = None, by: str = "you") -> dict:
        return await self.m.check(project, design, summary.strip()[:200] or "Your change", parent, "fix" if by == "fix" else "you")

    async def cmd_version_recheck(self, project: str) -> dict:
        return await self.m.recheck(project)

    async def cmd_version_act(self, project: str, run: str, n: int, action: str, values: dict | None = None) -> dict:
        return await self.m.act(project, run, n, action, values or {})

    async def cmd_version_open(self, project: str, run: str, n: int) -> None:
        open_folder(self.m.store.version_dir(project, run, n))

    async def cmd_version_parts_csv(self, project: str, run: str, n: int) -> dict:
        """The shopping list as a file."""
        import csv
        mk = read_json(self.m.store.version_dir(project, run, n) / "making.json")
        if mk is None:
            raise ValueError(msg("The files of this version were deleted to free up space. Press Rebuild first"))
        out = sub("cache", "exports") / f"{project}-v{n}-parts.csv"
        with open(out, "w", newline="", encoding="utf-8-sig") as h:
            w = csv.writer(h)
            w.writerow(["Item", "Count", "Kind"])
            w.writerows([[b["title"], b["count"], "buy"] for b in mk["buy"]] + [[p["title"], p["count"], "print"] for p in mk["printed"]])
        return {"url": f"/exports/{out.name}", "name": out.name}

    async def cmd_edit_preview(self, project: str, design: dict, sim: bool = True) -> dict | None:
        return await self.m.preview(project, design, sim)

    async def cmd_edit_fixes(self, project: str, design: dict, tag: str = "") -> list[dict]:
        return await self.m.fixes(project, design, tag)

    async def cmd_edit_swaps(self, design: dict, old: str) -> list[dict]:
        return await self.m.swaps(design, old)

    async def cmd_edit_swap(self, project: str, design: dict, old: str, new: str) -> dict:
        return await self.m.swap(project, design, old, new)

    # ------------------------------------------------------------ library
    async def cmd_library_list(self) -> dict:
        """Reads the files again every time, so that a YAML file edited by hand shows up."""
        lib = reload_library()
        entries = [{"id": p.id, "title": p.title, "kind": p.kind, "category": p.category, "about": [{"message": x} for x in userlib.facts(p)], "dims_source": p.dims_source, "is_actuator": p.is_actuator, "mine": p.id in lib.mine,
                    "shadows": p.id in lib.shadows, "template": p.template is not None, "size": p.spec.get("size")} for p in lib.values()]
        return {"kinds": KINDS, "screw_keys": SCREW_KEYS, "entries": entries, "problems": lib.problems, "dir": str(user_dir())}

    async def cmd_library_get(self, id: str) -> dict:
        p = load_library().get(id)
        if p is None:
            raise ValueError(msg("{} is not in the library", id))
        return {**await self._look(p.dump(), id), "used": self.m.affected("library", id)}

    async def cmd_library_check(self, entry: dict | None = None, yaml: str | None = None, original: str | None = None) -> dict:
        """Check an entry that is not saved yet, with a preview. Either entry or yaml."""
        return await self._look(yaml if entry is None else entry, original)

    async def _look(self, data: dict | str | None, original: str | None) -> dict:
        p, body, errors, warnings = await asyncio.to_thread(userlib.check, data or "", original)
        out: dict[str, Any] = {"entry": None, "full": None, "yaml": None, "errors": errors, "warnings": warnings, "mesh": None, "frames": {}, "bbox": None}
        if p is not None:
            lib = load_library()
            out.update(entry=p.dump(), full=p.model_dump(mode="json", by_alias=True, exclude={"features", "template"}), yaml=userlib.to_yaml(p), about=[{"message": x} for x in userlib.facts(p)], mine=p.id in getattr(lib, "mine", ()), shadows=p.id in getattr(lib, "shadows", ()))
        if body is not None:
            stl = stl_bytes(body.solid, scale=1e-3)
            key = hashlib.sha256(stl).hexdigest()[:16]
            self.previews.pop(key, None)
            self.previews[key] = stl
            while len(self.previews) > 24:
                self.previews.pop(next(iter(self.previews)))
            box = body.bbox
            out.update(mesh=f"/preview/{key}.stl", bbox=(box[1] - box[0]).round(2).tolist(), frames={k: {"at": f[:3, 3].round(3).tolist(), "z": f[:3, 2].round(4).tolist(), "x": f[:3, 0].round(4).tolist()} for k, f in body.frames.items()})
        return out

    async def cmd_library_save(self, entry: dict | None = None, yaml: str | None = None, original: str | None = None) -> str:
        return (await asyncio.to_thread(userlib.save, yaml if entry is None else entry, original)).id

    async def cmd_library_delete(self, id: str) -> None:
        await asyncio.to_thread(userlib.delete, id)

    async def cmd_library_from_design(self, design: dict, part: str) -> dict:
        """A printed part of a design as a draft entry of the mechanical library. The user looks at it before saving."""
        return userlib.extract(design, part)

    async def cmd_library_datasheet(self, upload: str, name: str, model: str | None = None) -> dict:
        kind = IMAGES.get(Path(name).suffix.lower())
        if kind is None:
            raise ValueError(msg("Choose a PDF or a picture"))
        f = self.uploaded(upload)
        if f.stat().st_size > 24_000_000:
            raise ValueError(msg("The file is larger than 24 MB. Keep only the pages with the numbers"))
        key = model or self.m.settings.get("model")
        d, usage = await assist.read_datasheet(self.m.models, key, name, f.read_bytes(), kind)
        return {**d, "usd": usage.cost(self.m.models.get(key).get("price"))}

    # ------------------------------------------------------------ printers
    async def cmd_printers_list(self) -> dict:
        return {"profiles": printers.all_profiles(), "current": self.m.settings.get("printer"), "tolerances": printers.TOLERANCES}

    async def cmd_printers_save(self, id: str, data: dict) -> str:
        return printers.save(id, data)

    async def cmd_printers_delete(self, id: str) -> None:
        f = printers.user_dir() / f"{id}.yaml"
        if f.name != f"{Path(id).name}.yaml" or not f.exists():
            raise ValueError(msg("Built-in profiles cannot be deleted"))
        from .core.modules import trash
        trash(f, "printer")
        if self.m.settings.get("printer") == id:
            self.m.settings.set("printer", None)

    # ------------------------------------------------------------ Harness
    async def cmd_modules_list(self, setup: str | None = None) -> dict:
        return await asyncio.to_thread(lambda: (self.m.modules.scan(), {**self.m.modules.describe(setup), "lock": self.m.checks_lock(), "panels": self.m.modules.panels()})[1])

    async def cmd_design_tools(self, setup: str | None = None) -> dict:
        """Which tool makes the parts that come from scripts, and whether Fusion can be reached right now."""
        from importlib.metadata import version
        from .cad.fusion_client import Fusion, FusionError
        mods = self.m.modules
        if "script-design" not in mods.all or "script-design" not in mods.active(setup)[0]:
            return {"on": False, "choice": "", "fusion": 0, "url": "", "port": 0, "kernel": ""}
        v = mods.values("script-design", setup)
        port = int(v.get("port") or 0)

        def find() -> tuple[int, str]:
            try:
                x = Fusion(port)
                return x.port, x.url
            except FusionError:
                return 0, ""
        found, url = await asyncio.to_thread(find)
        return {"on": True, "choice": v.get("tool") or "auto", "fusion": found, "url": url, "port": port, "kernel": "manifold3d " + version("manifold3d")}

    async def cmd_design_tools_test(self, tool: str, setup: str | None = None) -> dict:
        """Make one small part in the tool, to show that it answers. In Fusion the script only reads: the open document stays as it is."""
        from .cad.fusion_client import FusionError
        from .cad.guard import ScriptError
        from .cad.run import make
        port = int(self.m.modules.values("script-design", setup).get("port") or 0)
        try:
            r = await asyncio.to_thread(make, "b = box(30, 20, 6)\nb = hole(b, at=(0, 0, 6), depth=6, d=5)\ndone(b)", tool, {}, port, 60)
        except (ScriptError, FusionError, ValueError) as e:
            return {"ok": False, "problem": str(e)}
        return {"ok": True, "seconds": r.seconds, "volume_mm3": round(r.volume_mm3, 1), "triangles": r.triangles}

    async def cmd_simulators(self, setup: str | None = None) -> dict:
        """The simulators there are, and the limits the simulation checks use."""
        from . import sim
        mods = self.m.modules
        on = "simulation" in mods.all and "simulation" in mods.active(setup)[0]
        specs = mods.get("simulation").manifest.settings if "simulation" in mods.all else {}
        v = mods.values("simulation", setup) if on else {}
        return {"on": on, "choice": sim.DEFAULT, "list": sim.describe(), "settings": [{"id": k, **x.model_dump(), "value": v.get(k)} for k, x in specs.items()] if on else []}

    async def cmd_simulators_test(self, id: str) -> dict:
        """Simulate the swing link that comes with the app, to show that the simulator answers."""
        from . import sim
        from .core.draft import design_assembly
        from .paths import TASKS_DIR

        def run() -> dict:
            s = json.loads((TASKS_DIR / "samples" / "swing-link.json").read_text(encoding="utf-8"))
            rules = printers.rules(printers.load(self.m.settings.get("printer")))
            t0 = time.monotonic()
            r = sim.simulate(design_assembly(s["design"], s["task"], rules), rules, None, id)
            return {"ok": r.ok, "problem": r.message, "seconds": round(time.monotonic() - t0, 2), "steps": int(len(r.t))}
        try:
            return await asyncio.to_thread(run)
        except (ValueError, ImportError, IRError) as e:
            return {"ok": False, "problem": str(e)}

    async def cmd_modules_switch(self, id: str, on: bool, setup: str | None = None) -> None:
        self.m.modules.switch(setup, id, on)

    async def cmd_modules_value(self, id: str, key: str, value: Any, setup: str | None = None) -> None:
        self.m.modules.set_value(setup, id, key, value)

    async def cmd_modules_files(self, id: str) -> dict:
        m = self.m.modules
        return {"files": m.files(id), "diff": m.diff(id), "path": str(m.get(id).path)}

    async def cmd_modules_save(self, id: str, files: dict[str, str]) -> dict:
        r = await asyncio.to_thread(self.m.modules.save, id, files)
        return r

    async def cmd_modules_restore(self, id: str) -> None:
        self.m.modules.restore(id)

    async def cmd_modules_create(self, template: str, title: str) -> str:
        return self.m.modules.create(template, title)

    async def cmd_modules_install(self, source: str) -> str:
        return await asyncio.to_thread(self.m.modules.install, source)

    async def cmd_modules_open(self, id: str) -> str:
        """Open the folder in VS Code when it is there, otherwise in the file manager. Built-in modules get a copy of their own first."""
        m = self.m.modules
        if not m.get(id).mine:
            dst = m.user_dir / id
            shutil.copytree(m.get(id).path, dst, ignore=shutil.ignore_patterns("__pycache__"))
            m.scan()
        path = m.get(id).path
        code = shutil.which("code")
        if code:
            p = await asyncio.create_subprocess_exec("cmd", "/c", code, str(path), stdin=asyncio.subprocess.DEVNULL) if sys.platform == "win32" else await asyncio.create_subprocess_exec(code, str(path))
            await p.wait()
            return "code"
        open_folder(path)
        return "folder"

    async def cmd_modules_setup_copy(self, source: str, name: str) -> None:
        self.m.modules.copy_setup(source, name)

    async def cmd_modules_setup_reset(self, name: str) -> None:
        self.m.modules.reset_setup(name)

    async def cmd_modules_prompt(self, project: str | None = None, setup: str | None = None) -> dict:
        return await asyncio.to_thread(self.m.prompt, project, setup)

    async def cmd_checks_lock(self, on: bool = True) -> dict:
        return self.m.lock_checks(on)

    # ------------------------------------------------------------ models
    async def cmd_models_list(self) -> dict:
        return {**self.m.models.describe(), "month_usd": round(self.m.month_usd(), 2)}

    async def cmd_models_key(self, provider: str, key: str) -> None:
        self.m.models.save_key(provider, key)

    async def cmd_models_key_delete(self, provider: str) -> None:
        self.m.models.delete_key(provider)

    async def cmd_models_test(self, provider: str) -> list[str]:
        return await self.m.models.test(provider)

    async def cmd_models_provider(self, provider: str, base_url: str | None = None, off: bool | None = None) -> None:
        if provider not in self.m.models.providers():
            raise ValueError(msg("There is no provider {}", provider))
        if base_url is not None:
            if base_url and not re.match(r"https?://[^\s@]+$", base_url.strip()):
                raise ValueError(msg("The address must start with http:// or https://"))
            self.m.settings.set(f"providers/{provider}/base_url", base_url.strip() or None)
        if off is not None:
            self.m.settings.set(f"providers/{provider}/off", bool(off))

    async def cmd_models_add(self, provider: str, model: str, title: str = "", price: dict | None = None, effort: str | None = None) -> str:
        return self.m.models.add(provider, model, title, _price(price), effort)

    async def cmd_models_change(self, key: str, effort: str | None = None, price: dict | None = None) -> None:
        self.m.models.get(key)
        if effort:
            if effort not in ("low", "medium", "high", "xhigh", "max"):
                raise ValueError(msg("There is no effort level {}", effort))
            self.m.settings.set(f"models/{key}/effort", effort)
        if price is not None:
            self.m.settings.set(f"models/{key}/price", _price(price))

    async def cmd_models_remove(self, key: str) -> None:
        self.m.models.remove(key)
        if self.m.settings.get("model") == key:
            self.m.settings.set("model", None)

    # ------------------------------------------------------------ GitHub
    async def cmd_sync_state(self) -> dict:
        return self.sync.state()

    async def cmd_sync_token(self, token: str) -> dict:
        return await self.sync.token(token)

    async def cmd_sync_login(self) -> dict:
        return await self.sync.login()

    async def cmd_sync_logout(self) -> dict:
        return await self.sync.logout()

    async def cmd_sync_repos(self) -> list[dict]:
        return await self.sync.repos()

    async def cmd_sync_choose(self, repo: str) -> dict:
        return await self.sync.choose(repo)

    async def cmd_sync_now(self) -> dict:
        return await self.sync.now()

    async def cmd_sync_resolve(self, id: str, keep: str) -> dict:
        return await self.sync.resolve(id, keep)

    async def cmd_sync_when(self, value: str) -> dict:
        return await self.sync.set_when(value)

    async def cmd_sync_traces(self, on: bool) -> dict:
        return await self.sync.set_traces(on)

    # ------------------------------------------------------------ storage
    async def cmd_storage_state(self) -> dict:
        from .core import backup
        return {"home": str(home_dir()), "rows": await asyncio.to_thread(self.m.storage), "trash": backup.trash_list()}

    async def cmd_storage_clean(self) -> int:
        from .core import backup
        return await asyncio.to_thread(backup.clean_cache)

    async def cmd_storage_backup(self, conversations: bool = False) -> dict:
        from .core import backup
        f = sub("cache", "exports") / f"autorobot-backup-{time.strftime('%Y%m%d-%H%M')}.zip"
        made = await asyncio.to_thread(backup.make, f, conversations)
        return {"url": f"/exports/{f.name}", "name": f.name, "skipped": made["skipped"]}

    async def cmd_storage_inspect(self, upload: str) -> dict:
        from .core import backup
        return await asyncio.to_thread(backup.inspect, self.uploaded(upload))

    async def cmd_storage_restore(self, upload: str) -> None:
        from .core import backup
        if self.m.live:
            raise ValueError(msg("Stop the runs first"))
        f = self.uploaded(upload)
        keep = sub("cache", "restore") / "backup.zip"           # the cache may be emptied while restoring
        shutil.copyfile(f, keep)
        await asyncio.to_thread(backup.restore, keep)
        self.m.settings.reload()
        self.m.modules.scan()
        reload_library()

    async def cmd_storage_untrash(self, id: str) -> None:
        from .core import backup
        if self.m.live and any(t["id"] == id and t["kind"] == "workspace" for t in backup.trash_list()):
            raise ValueError(msg("Stop the runs first"))
        await asyncio.to_thread(backup.trash_restore, id)
        self.m.settings.reload()
        self.m.modules.scan()
        reload_library()

    async def cmd_storage_open(self, what: str = "") -> None:
        if what not in ("", "projects", "library", "modules", "printers", "logs"):
            raise ValueError(msg("There is no folder {}", what))
        open_folder(sub(what) if what else home_dir())

    # ------------------------------------------------------------ about
    async def cmd_about_report(self) -> dict:
        """What helps to find a problem, without keys, names of folders or designs."""
        out = sub("cache", "exports") / "autorobot-report.zip"
        home = str(Path.home())
        clean = lambda s: re.sub(r"(sk-|AIza|gh[pousr]_|github_pat_)[\w-]+", "<key>", s.replace(home, "~").replace(home.replace("\\", "\\\\"), "~").replace(home.replace("\\", "/"), "~"))  # noqa: E731
        info = {"version": __version__, "python": sys.version, "system": platform.platform(), "modules": [{k: r[k] for k in ("id", "version", "active", "mine", "edited", "why")} for r in self.m.modules.describe()["modules"]],
                "settings": {k: v for k, v in self._settings().items() if k != "slicer"}, "problems": self.m.modules.problems}
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("about.json", clean(json.dumps(info, ensure_ascii=False, indent=1, default=str)))
            for f in sorted((home_dir() / "logs").glob("*.log")):
                z.writestr(f"logs/{f.name}", clean(f.read_text(encoding="utf-8", errors="replace")[-400_000:]))
            for p in self.m.store.projects()[:20]:
                for r in self.m.store.runs(p["id"])[-5:] if not p.get("problem") else []:
                    if r["outcome"] in ("app_error", "evaluator_error", "crash"):
                        z.writestr(f"errors/{r['id']}.yaml", clean(yaml.safe_dump({k: r.get(k) for k in ("id", "outcome", "detail", "model", "usage")}, allow_unicode=True)))
        return {"url": f"/exports/{out.name}", "name": out.name}

    async def cmd_about_notices(self) -> str:
        files = (ROOT / "NOTICE", RENDERER_DIR / "vendor" / "README.md")
        return "\n\n".join(f.read_text(encoding="utf-8").strip() for f in files if f.exists())


def _used(u: dict | None) -> int:
    return sum((u or {}).get(k) or 0 for k in ("input", "cache_read", "cache_write", "output"))


def _price(p: dict | None) -> dict | None:
    if not p or p.get("input") in (None, "") or p.get("output") in (None, ""):
        return None
    out = {}
    for k in ("input", "output", "cache_read", "cache_write"):
        if p.get(k) not in (None, ""):
            out[k] = float(p[k])
            if out[k] < 0:
                raise ValueError(msg("A price cannot be negative"))
    return out


def _b64(f: Path) -> str:
    import base64
    return base64.b64encode(f.read_bytes()).decode()


__all__ = ["Server", "serve", "tokens"]


class HomeLock:
    """Only one core may use a workspace. Two would overwrite each other's files."""

    def __init__(self) -> None:
        self.f = home_dir() / ".lock"
        self.f.parent.mkdir(parents=True, exist_ok=True)
        self.h = open(self.f, "a+b")

    def take(self) -> bool:
        try:
            if sys.platform == "win32":
                import msvcrt
                self.h.seek(0)
                msvcrt.locking(self.h.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.h, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def free(self) -> None:
        self.h.close()


async def serve(port: int, token: str | None = None, ready_line: bool = False, watch_stdin: bool = False) -> int:
    lock = HomeLock()
    if not lock.take():
        raise ValueError(f"AutoRobot is already running with this workspace: {home_dir()}")
    moved = None
    try:
        from .core.migrate import migrate_if_needed
        moved = await asyncio.to_thread(migrate_if_needed)
    except Exception:           # old data that cannot be read must not keep the app from starting
        traceback.print_exc(file=sys.stderr)
    m = Manager(Settings())
    m.recover()
    srv = Server(m, token or secrets.token_urlsafe(24))
    srv.moved = moved
    runner = web.AppRunner(srv.app(), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    srv.port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{srv.port}/?token={srv.token}"
    if ready_line:
        print("AUTOROBOT_READY " + json.dumps({"url": url, "moved": moved}), flush=True)
    else:
        print(f"AutoRobot is running\n  Interface: {url}\n  Workspace: {home_dir()}\nPress Ctrl+C to quit", flush=True)
    background = asyncio.create_task(_housekeeping(srv))
    try:
        if watch_stdin:                 # stdin closes when Electron quits or crashes, and the core follows
            from .core.stdio import closed
            await closed()
        else:
            await asyncio.Event().wait()
    finally:
        background.cancel()
        await m.shutdown()
        if "sync" in srv.parts:
            await srv.sync.close()
        await runner.cleanup()
        lock.free()
    return 0


async def _housekeeping(srv: Server) -> None:
    """Things that can wait until the page is up: empty old trash, then the first sync."""
    await asyncio.sleep(5)
    try:
        from .core import backup
        await asyncio.to_thread(backup.purge_trash)
        wanted = lambda: srv.m.settings.get("github/repo") and srv.m.settings.get("github/when") == "auto"  # noqa: E731

        async def after(kind: str, data: dict) -> None:         # the repository may also be chosen later
            if kind == "run" and data.get("status") in ("passed", "stopped") and wanted():
                srv.sync.later()
        srv.m.listeners.append(after)
        if wanted():
            srv.sync.later()
    except Exception:
        traceback.print_exc(file=sys.stderr)
