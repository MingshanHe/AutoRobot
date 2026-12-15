"""The core: projects, runs, versions the user makes, and actions after a pass.

Runs happen in their own processes (autorobot.runner). This process owns the settings and the keys, and passes events on to the interface.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import time
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any, Awaitable, Callable

from .. import __version__, goals, printers
from ..ir import Design
from ..library import load_library, pinned, reload_library, save_snapshot
from ..models.catalog import Catalog, supports
from ..msg import error_text, msg, pack
from ..paths import ROOT, home_dir, write_atomic
from ..runner import brief, check_version
from ..sdk import AUTO_STAGES, ActionContext, ActionError, ActionResult, check_fields
from ..settings import Settings
from .compose import compose, tokens
from .evaluate import NO_WINDOW, EvaluatorError, child_env, load_tasks
from .modules import Frozen, ModuleError, Modules
from .store import OPEN, Store, dump_yaml, read_yaml

LIMITS = ("usd_per_run", "versions", "turns", "minutes", "output_tokens")


class Live:
    """A run whose process is alive."""

    def __init__(self, proc: asyncio.subprocess.Process):
        self.proc, self.job = proc, None

    async def send(self, **m: Any) -> None:
        try:
            self.proc.stdin.write((json.dumps(m, ensure_ascii=False) + "\n").encode())
            await self.proc.stdin.drain()
        except (ConnectionError, RuntimeError) as e:
            raise ValueError(msg("This run has just ended")) from e


class Helper:
    """The process behind previews and suggested fixes. Started when it is first needed, and again after a crash."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.waiting: dict[int, tuple[asyncio.Future, Callable | None]] = {}
        self.n = 0
        self.lock = asyncio.Lock()

    async def ask(self, do: str, on_part: Callable[[dict], Awaitable[None]] | None = None, **args: Any) -> Any:
        async with self.lock:
            if self.proc is None or self.proc.returncode is not None:
                self.proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "autorobot.core.worker", cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                                 stderr=asyncio.subprocess.DEVNULL, limit=64 * 2**20, creationflags=NO_WINDOW, env=child_env())
                asyncio.create_task(self._read(self.proc))
        self.n += 1
        f = asyncio.get_running_loop().create_future()
        self.waiting[self.n] = (f, on_part)
        self.proc.stdin.write((json.dumps({"id": self.n, "do": do, "args": args}, ensure_ascii=False, default=str) + "\n").encode())
        return await f

    async def _read(self, p: asyncio.subprocess.Process) -> None:
        async for line in p.stdout:
            m = json.loads(line)
            f, on_part = self.waiting.get(m["id"], (None, None))
            if f is None or f.done():
                continue
            if "part" in m:
                if on_part:
                    await on_part(m["part"])
                continue
            del self.waiting[m["id"]]
            if "error" in m:
                f.set_exception(ValueError(m["error"]))
            else:
                f.set_result(None if m.get("skipped") else m["result"])
        for f, _ in self.waiting.values():
            if not f.done():
                f.set_exception(ValueError(msg("The helper process stopped. Try again")))
        self.waiting.clear()

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()


class Manager:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self.store = Store()
        self.modules = Modules(self.settings)
        self.models = Catalog(self.settings)
        self.examples = load_tasks()
        self.live: dict[tuple[str, str], Live] = {}
        self.checking: set[asyncio.Task] = set()
        self.listeners: list[Callable[[str, dict], Awaitable[None]]] = []
        self.helper = Helper()
        self.resources: dict[str, asyncio.Lock] = {}
        self.closing = False

    async def emit(self, kind: str, data: dict) -> None:
        for f in list(self.listeners):
            await f(kind, data)

    def emit_soon(self, event: str, /, **data: Any) -> None:
        asyncio.get_running_loop().create_task(self.emit(event, pack(data)))

    def recover(self) -> int:
        """Runs that were open when the app closed or crashed wait for the user."""
        n = 0
        for p in self.store.projects():
            for r in self.store.runs(p["id"]):
                if r["status"] == "running" and r.get("kind") == "check":
                    self.store.update_run(p["id"], r["id"], status="stopped", outcome="closed", detail=msg("The app was closed"))
                elif r["status"] in ("running", "waiting") or (r["status"] == "paused" and r.get("until")):
                    self.store.update_run(p["id"], r["id"], status="paused", outcome="closed", detail=msg("The app was closed"), until=None, options=[])
                    n += 1
            for v in self.store.versions(p["id"]):
                if v["status"] == "running":
                    self.store.update_version(p["id"], v["run"], v["n"], status="error", problem=msg("The app was closed during the check"))
        return n

    # ------------------------------------------------------------ projects
    def new_project(self, title: str = "", prompt: str = "", example: str = "", goal_list: list[dict] | None = None, notes: list[str] | None = None, use: list[str] | None = None,
                    contract: dict | None = None, **choices: Any) -> dict:
        prompt = prompt.strip()
        if not prompt:
            raise ValueError(msg("Describe what it should do first"))
        if example and self.examples.get(example, {}).get("status") == "planned":
            raise ValueError(msg("{} cannot run yet", self.examples[example]["title"]))
        clean = goals.validate(goal_list or [])
        if use:
            self._parts(use)
        c = self._choices(choices)
        return self.store.add_project(title=title.strip() or prompt.splitlines()[0][:48], prompt=prompt, example=example, goals=clean, notes=[n.strip() for n in notes or [] if n.strip()],
                                      use=sorted(set(use or [])), contract=contract or {}, **c)

    def _parts(self, ids: list[str]) -> None:
        lib = reload_library()
        bad = [x for x in ids if x not in lib]
        if bad:
            raise ValueError(msg("The library has no {}", ", ".join(map(str, bad))))

    def _choices(self, c: dict) -> dict:
        """Model, printer, setup and limits, with the last choices as defaults."""
        out = {"model": c.get("model") or self.settings.get("model"), "printer": c.get("printer") or self.settings.get("printer"), "setup": c.get("setup") or self.settings.get("setup")}
        self.models.get(out["model"]), printers.load(out["printer"]), self.modules.setup(out["setup"])
        out["limits"] = self.clean_limits(c.get("limits") or {}, out["setup"])
        return out

    def clean_limits(self, given: dict, setup: str | None = None) -> dict:
        base = {k: self.settings.get(f"limits/{k}") for k in LIMITS}
        if "cost-limit" in self.modules.all:
            base["usd_per_run"] = self.modules.values("cost-limit", setup)["usd_per_run"]
        for k, v in given.items():
            if k not in LIMITS:
                raise ValueError(msg("There is no limit {}", k))
            try:
                base[k] = float(v) if k == "usd_per_run" else int(float(v))
            except (TypeError, ValueError) as e:
                raise ValueError(msg("A limit must be a number")) from e
            if not base[k] > 0:
                raise ValueError(msg("A limit must be greater than 0"))
        return base

    def task(self, p: dict) -> dict:
        """What a run needs to know about a project."""
        return {**{k: p.get(k) for k in ("id", "title", "prompt", "goals", "notes", "use", "contract", "example")}, "made": [m["sentence"] for m in self.made(p["id"])][-6:] if p.get("id") else []}

    RESULTS = {"ok": "It fits and moves", "tight": "Holes are too tight", "loose": "Something is loose", "broke": "A part broke", "other": "Something else"}

    def made(self, project: str) -> list[dict]:
        d = self.store.dir(project) / "made"
        return [read_yaml(f) for f in sorted(d.glob("*.yaml"))] if d.exists() else []

    def record_made(self, project: str, run: str, n: int, result: str, part: str = "", note: str = "") -> dict:
        """How a print turned out. Kept with the project, and the next run reads it."""
        if result not in self.RESULTS:
            raise ValueError(msg("There is no result {}", result))
        self.store.version(project, run, n)
        text = f"Version {n} was printed and built. {self.RESULTS[result]}" + (f", at {part}" if part else "") + "." + (f" {note.strip()}" if note.strip() else "")
        rec = {"at": time.time(), "run": run, "n": n, "result": result, "part": part, "note": note.strip(), "sentence": text}
        write_atomic(self.store.dir(project) / "made" / f"{time.strftime('%Y%m%d-%H%M%S')}.yaml", dump_yaml(rec))
        return rec

    # ------------------------------------------------------------ the conditions of a run
    def snapshot(self, p: dict) -> dict:
        """Everything that decides the result, fixed at the start."""
        prof = printers.load(p["printer"])
        return {"modules": self.modules.freeze(p["setup"]), "rules": printers.rules(prof), "printer": {k: prof[k] for k in ("id", "title", "process_kind")}, "library": save_snapshot(),
                "checks": self.modules.checks_digest(p["setup"]), "versions": {"autorobot": __version__, "mujoco": pkg_version("mujoco"), "manifold3d": pkg_version("manifold3d")}}

    def month_usd(self) -> float:
        """What runs have cost since the first of this month."""
        t = time.localtime()
        since = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
        return sum((r.get("usage") or {}).get("usd") or 0 for p in self.store.projects() for r in self.store.runs(p["id"]) if r["created"] >= since)

    # ------------------------------------------------------------ runs
    def _ready(self, model: str, task: dict) -> dict:
        entry = self.models.get(model)
        ok, why = self.models.ready(model)
        if not ok:
            raise ValueError(why)
        if not supports(entry, task.get("example")):
            raise ValueError(msg("Scripted replay only works with the examples Swing link, Planar arm and Four-bar gripper. Choose a model for anything else"))
        return {**entry, "demo": task["example"]} if entry["adapter"] == "scripted" else entry

    async def start(self, project: str, feedback: str = "", parent: dict | None = None, model: str | None = None, limits: dict | None = None, fork: dict | None = None,
                    use_draft: bool = False) -> dict:
        """parent: {run, n}, the version to continue from. fork: {run, turn}, keep the conversation up to that turn."""
        p = self.store.project(project)
        if any(r["status"] in OPEN for r in self.store.runs(project) if r["kind"] == "model"):
            raise ValueError(msg("This project already has a run. Stop it first, or wait until it has finished"))
        task = self.task(p)
        entry = self._ready(model or p["model"], task)
        if entry["adapter"] == "scripted" and (parent or fork or use_draft):
            raise ValueError(msg("Scripted replay always plays from the start. Choose a model to continue from a version"))
        if entry["adapter"] == "scripted" and task.get("use"):
            raise ValueError(msg("Scripted replay has fixed designs, so it cannot use the parts you chose"))
        lim = self.clean_limits({**(p.get("limits") or {}), **(limits or {})}, p["setup"])
        left = self.settings.get("limits/usd_per_month") - self.month_usd()
        if entry.get("price"):
            if left <= 0:
                raise ValueError(msg("The limit of ${} for this month is used up. You can change it in Settings, AI models", f"{self.settings.get('limits/usd_per_month'):g}"))
            lim["usd_per_run"] = round(min(lim["usd_per_run"], left), 2)
        snap = self.snapshot(p)
        Frozen(snap["modules"], ("design", "context", "loop")).tools()                      # two tools with one name would break the run
        draft = None
        if use_draft:
            draft = (self.store.draft(project) or {}).get("design")
        elif parent:
            self.store.version(project, parent["run"], parent["n"])
        fields: dict[str, Any] = {"model": entry["key"], "title": entry["title"], "entry": entry, "setup": p["setup"], "task": task, "snapshot": snap, "limits": lim, "limits_first": dict(lim),
                                  "parent": {k: parent[k] for k in ("run", "n")} if parent else None, "feedback": feedback.strip(), "draft": draft,
                                  "custom_checks": any(r["edited"] for r in snap["modules"] if r["place"] == "checks")}
        if fork:
            fields |= self._fork_fields(project, fork)
        run = self.store.add_run(project, **fields)
        if fork:
            self._copy_turns(project, fork, run)
        if model:
            self.store.update_project(project, model=entry["key"])
        if use_draft or parent:
            self.store.save_draft(project, None)
        await self._launch(run, say=feedback if fork else "")
        return run

    def _fork_fields(self, project: str, fork: dict) -> dict:
        """A fork keeps the modules, the model and the rules of the first run, because the conversation was made with them."""
        old = self.store.run(project, fork["run"])
        ts = [t for t in self.store.turns(project, fork["run"]) if t["n"] <= int(fork["turn"])]
        if not ts or "after" not in ts[-1]:
            raise ValueError(msg("This step cannot be continued. Choose an earlier one"))
        self._ready(old["model"], old["task"])
        keep = ("model", "title", "entry", "setup", "task", "snapshot", "parent", "custom_checks", "limits_first")
        return {**{k: old[k] for k in keep}, "fork": {"run": fork["run"], "turn": int(fork["turn"]), "versions": ts[-1]["after"]["counts"]["versions"]}}

    def _copy_turns(self, project: str, fork: dict, run: dict) -> None:
        import shutil
        for t in self.store.turns(project, fork["run"]):
            if t["n"] <= int(fork["turn"]):
                dst = self.store.turn_file(project, run["id"], t["n"])
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.store.turn_file(project, fork["run"], t["n"]), dst)

    async def _launch(self, run: dict, say: str = "") -> None:
        key = (run["project"], run["id"])
        env = child_env()
        a = run["entry"]["adapter"]
        if a == "anthropic" and not self.models.key("anthropic"):           # signed in with a profile: the SDK finds it by itself
            env |= {k: v for k, v in os.environ.items() if k.startswith("ANTHROPIC_")}
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", "autorobot.runner", cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                 limit=64 * 2**20, creationflags=NO_WINDOW, env=env)
        live = self.live[key] = Live(p)
        live.job = asyncio.create_task(self._follow(key, live))
        await live.send(start={"project": run["project"], "run": run["id"], "key": None if a == "scripted" else self.models.key(run["entry"]["provider"])})
        if say:
            await live.send(say=say)

    async def _follow(self, key: tuple[str, str], live: Live) -> None:
        """Pass on what the run reports. When its process dies without a word, close the run properly."""
        err = asyncio.create_task(live.proc.stderr.read())
        async for line in live.proc.stdout:
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            await self.emit(m["event"], m["data"])
        await live.proc.wait()
        self.live.pop(key, None)
        try:
            r = self.store.run(*key)
        except ValueError:              # deleted in the meantime
            return
        if r["status"] in ("running", "waiting"):
            if self.closing:
                r = self.store.update_run(*key, status="paused", outcome="closed", detail=msg("The app was closed"))
            else:
                tail = (await err).decode("utf-8", "replace").strip()[-800:]
                r = self.store.update_run(*key, status="paused", outcome="crash", detail=msg("The process of this run stopped. Press Resume to go on from the last step. {}", tail))
            await self.emit("run", pack(brief(r)))

    def running(self, project: str, run: str) -> Live:
        live = self.live.get((project, run))
        if live is None:
            raise ValueError(msg("This run has ended. Continue from one of its versions"))
        return live

    async def stop(self, project: str, run: str) -> None:
        if (project, run) in self.live:
            await self.live[project, run].send(stop=True)
            return
        r = self.store.run(project, run)
        if r["status"] in OPEN:
            await self.emit("event", {"project": project, "run": run, **self.store.add_event(project, run, "finish", {"status": "stopped", "outcome": "stopped", "detail": msg("Stopped by you")})})
            await self.emit("run", pack(brief(self.store.update_run(project, run, status="stopped", outcome="stopped", detail=msg("Stopped by you"), ended=time.time()))))

    async def say(self, project: str, run: str, text: str) -> None:
        await self.running(project, run).send(say=text)

    async def answer(self, project: str, run: str, text: str) -> None:
        if (project, run) not in self.live:             # the question was asked before the app closed. The run asks it again
            await self.resume(project, run)
            return
        await self.live[project, run].send(answer=text)

    async def resume(self, project: str, run: str) -> None:
        r = self.store.run(project, run)
        if (project, run) in self.live:
            await self.live[project, run].send(resume=True, key=self.models.key(r["entry"]["provider"]) if r["entry"]["adapter"] != "scripted" else None)
            return
        if r["status"] not in OPEN:
            raise ValueError(msg("This run has ended. Continue from one of its versions"))
        self._ready(r["model"], r["task"])
        await self._launch(r)

    async def wait(self, project: str, run: str) -> dict:
        while live := self.live.get((project, run)):
            await asyncio.wait([live.job])
        return self.store.run(project, run)

    async def shutdown(self) -> None:
        self.closing = True
        jobs = []
        for live in list(self.live.values()):
            if live.proc.returncode is None:
                live.proc.stdin.close()                 # the run sees this and writes its state
            jobs.append(live.job)
        if jobs:
            _, late = await asyncio.wait(jobs, timeout=6)
            for live in list(self.live.values()):
                if live.job in late and live.proc.returncode is None:
                    live.proc.kill()
            if late:
                await asyncio.wait(late, timeout=3)
        for t in list(self.checking):
            t.cancel()
        await asyncio.gather(*self.checking, return_exceptions=True)
        await self.helper.close()

    # ------------------------------------------------------------ what the model sees
    def prompt(self, project: str | None = None, setup: str | None = None) -> dict:
        """The pieces a run would start with, with their size."""
        p = self.store.project(project) if project else {**self.examples["planar-arm"], "printer": self.settings.get("printer"), "setup": setup or self.settings.get("setup")}
        setup = setup or p["setup"]
        prof = printers.load(p["printer"])
        rows = self.modules.freeze(setup)
        r = compose(Frozen(rows, ("design", "context", "loop")), self.task(p), printers.rules(prof), self.clean_limits(p.get("limits") or {}, setup), prof)
        pieces = [{**x, "tokens": tokens(x["text"]) + (tokens(json.dumps(x["schema"])) if x.get("schema") else 0)} for x in r["pieces"]]
        return {"pieces": pieces, "tokens": sum(x["tokens"] for x in pieces), "project": p["title"]}

    # ------------------------------------------------------------ versions that the user makes
    async def check(self, project: str, design: dict, summary: str, parent: dict | None = None, by: str = "you", wait: bool = False) -> dict:
        """Check a design that the user changed. It becomes a version in a run of its own, with the current modules, printer and library."""
        p = self.store.project(project)
        Design.model_validate(design).env()
        snap = self.snapshot(p)
        task = self.task(p)
        run = self.store.add_run(project, kind="check", model="", title="You" if by == "you" else "Suggested fix", entry=None, setup=p["setup"], task=task, snapshot=snap, limits={},
                                 parent={k: parent[k] for k in ("run", "n")} if parent else None, feedback="",
                                 custom_checks=any(r["edited"] for r in snap["modules"] if r["place"] == "checks"))
        v = self.store.add_version(project, run["id"], design, summary, run["parent"], by)
        await self.emit("run", pack(brief(run)))
        t = asyncio.create_task(self._check(run, v, task, snap))
        self.checking.add(t)
        t.add_done_callback(self.checking.discard)
        if wait:
            await t
            return self.store.version(project, run["id"], v["n"])
        return v

    async def _check(self, run: dict, v: dict, task: dict, snap: dict) -> None:
        p, r = run["project"], run["id"]
        out: dict[str, Any] = {"status": "stopped", "outcome": "stopped"}
        try:
            await check_version(self.store, v, task, snap, AUTO_STAGES, on=self.emit_soon)
            out = {"status": "done", "outcome": self.store.version(p, r, v["n"])["status"]}
        except EvaluatorError as e:
            out = {"status": "stopped", "outcome": "evaluator_error", "detail": error_text(e)}
            await self.emit("version", pack({**self.store.version(p, r, v["n"]), "funnel": []}))
        except asyncio.CancelledError:
            out |= {"detail": msg("The app was closed")}
        finally:
            run = self.store.update_run(p, r, **out, ended=time.time())
        await self.emit("run", pack(brief(run)))

    async def recheck(self, project: str) -> dict:
        """Check the newest design again, with the current library and printer."""
        vs = self.store.versions(project)
        if not vs:
            raise ValueError(msg("This project has no version yet"))
        v = vs[-1]
        return await self.check(project, self.store.design(project, v["run"], v["n"]), msg("Checked again with the current library and printer"), v)

    # ------------------------------------------------------------ editing helpers
    def rules_of(self, project: str) -> dict:
        return printers.rules(printers.load(self.store.project(project)["printer"]))

    async def preview(self, project: str, design: dict, sim: bool = True) -> dict | None:
        return await self.helper.ask("preview", design=design, task=self.task(self.store.project(project)), rules=self.rules_of(project), sim=sim)

    async def fixes(self, project: str, design: dict, tag: str = "") -> list[dict]:
        p = self.store.project(project)

        async def part(f: dict) -> None:
            await self.emit("fix", {"project": project, "tag": tag, "fix": f})
        return await self.helper.ask("fixes", part, design=design, task=self.task(p), snap={"modules": self.modules.freeze(p["setup"]), "rules": self.rules_of(project)})

    async def swaps(self, design: dict, old: str) -> list[dict]:
        return await self.helper.ask("swaps", design=design, old=old)

    async def swap(self, project: str, design: dict, old: str, new: str) -> dict:
        return await self.helper.ask("swap", design=design, old=old, new=new, task=self.task(self.store.project(project)), rules=self.rules_of(project))

    # ------------------------------------------------------------ actions
    def actions(self, status: str, setup: str | None = None) -> list[dict]:
        out = []
        for i in self.modules.active(setup)[0]:
            for a in self.modules.all[i].loaded().actions:
                out.append({**a.describe(), "blocked": msg("This version has not passed yet") if a.needs_pass and status != "pass" else ""})
        return out

    async def act(self, project: str, run: str, n: int, key: str, values: dict) -> dict:
        p, r, v = self.store.project(project), self.store.run(project, run), self.store.version(project, run, n)
        mod, _, name = key.partition(".")
        m = self.modules.all.get(mod)
        a = next((x for x in m.loaded().actions if x.id == name), None) if m and mod in self.modules.active(p["setup"])[0] else None
        if a is None:
            raise ActionError(msg("There is no action {}", key))
        if a.needs_pass and v["status"] != "pass":
            raise ActionError(msg("This version has not passed yet"))
        # geometry keeps the conditions of the run, the module itself uses its current settings
        snap = copy.deepcopy(r["snapshot"])
        snap["modules"] = [x for x in snap["modules"] if x["id"] != mod] + [x for x in self.modules.freeze(p["setup"]) if x["id"] == mod]
        d = self.store.version_dir(project, run, n)
        extra = self.store.extra(project, run, n)
        loop = asyncio.get_running_loop()

        def say(text: str) -> None:
            asyncio.run_coroutine_threadsafe(self.emit("action", pack({"project": project, "run": run, "n": n, "action": key, "text": text})), loop)
        ctx = ActionContext({"run": run, "seq": n, "summary": v["summary"]}, self.store.design(project, run, n), r["task"], snap["rules"], d, say, self.modules.values(mod, p["setup"]),
                            {**printers.load(p["printer"]), **snap["printer"]}, extra, self.settings.get("language"))
        lock = self.resources.setdefault(a.exclusive, asyncio.Lock()) if a.exclusive else asyncio.Lock()
        if lock.locked():
            say(msg("Another action is using {}. Waiting", a.exclusive))
        async with lock:
            with pinned(snap.get("library")):
                res: ActionResult = await asyncio.to_thread(a.fn, ctx, check_fields(a, values))
        if res.extra:
            extra.update(pack(res.extra))
            self.store.save_extra(project, run, n, extra)
        await self.emit("event", {"project": project, "run": run, **self.store.add_event(project, run, "action", {"n": n, "action": key, "title": a.title, "message": res.message, "files": res.files})})
        if a.stage:
            try:
                await check_version(self.store, v, r["task"], snap, [a.stage], extra, on=self.emit_soon)
            except EvaluatorError as e:
                raise ActionError(msg("The action is done, but the check afterwards failed: {}", error_text(e))) from e
        return pack({"message": res.message, "files": res.files})

    # ------------------------------------------------------------ what a change touches
    def affected(self, group: str, item: str) -> list[dict]:
        """Projects whose newest version used this library part or printer."""
        out = []
        for p in self.store.projects():
            if p.get("problem"):
                continue
            vs = self.store.versions(p["id"])
            if not vs:
                continue
            v = vs[-1]
            uses = p.get("printer") == item if group == "printer" else item in json.dumps(self.store.design(p["id"], v["run"], v["n"]))
            if uses:
                out.append({"id": p["id"], "title": p["title"], "n": v["n"], "run": v["run"], "status": v["status"], "created": v["created"]})
        return out

    # ------------------------------------------------------------ the lock on the checks
    def checks_lock(self) -> dict:
        now, lock = self.modules.checks_digest(), self.settings.get("checks_lock")
        return {"current": now, "locked": lock and lock["digest"], "date": lock and lock["date"], "ok": bool(lock) and lock["digest"] == now}

    def lock_checks(self, on: bool = True) -> dict:
        self.settings.set("checks_lock", {"digest": self.modules.checks_digest(), "date": time.strftime("%Y-%m-%d")} if on else None)
        return self.checks_lock()

    # ------------------------------------------------------------ storage
    def storage(self) -> list[dict]:
        out = []
        for name in ("projects", "library", "modules", "printers", "snapshots", "trash", "cache"):
            d = home_dir() / name
            files = [f for f in d.rglob("*") if f.is_file()] if d.exists() else []
            out.append({"id": name, "bytes": sum(f.stat().st_size for f in files), "files": len(files)})
        return out


def library_ids() -> list[str]:
    return list(load_library())


def open_folder(path: Path) -> None:
    """Show a folder of the workspace in the file manager."""
    if os.name == "nt":
        os.startfile(path)
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


__all__ = ["Manager", "ModuleError", "open_folder"]
