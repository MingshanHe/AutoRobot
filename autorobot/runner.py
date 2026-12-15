"""One run, in a process of its own: python -m autorobot.runner

The core sends {"start": ...} as the first line on stdin, later say, answer, resume and stop. This process writes the files of the run and
reports every step on stdout, one JSON object per line.

Each turn is written to turns/NNN.json before it is sent and again when the answer is there, exactly as the provider got and returned it.
When the app closes in the middle, the run goes on from the same turn.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .core.calls import call_tool, shorten
from .core.checks import for_model, funnel, verdict
from .core.compose import ASK, SUBMIT, compose
from .core.evaluate import EvaluatorError, evaluate
from .core.modules import Frozen, digest
from .core.stdio import lines
from .core.store import Store, dump_json, read_json
from .library import pin
from .models.base import Adapter, Attachment, Call, ModelError, Result, Turn, Usage
from .models.catalog import create
from .msg import error_text, msg, pack
from .paths import write_atomic
from .sdk import AUTO_STAGES, EVENTS, Decision, LoopContext, ToolContext, ToolError

STOP = "Stop here"
USEFUL = 8000               # output tokens a turn needs to get anything done
EXTEND = ("versions", "turns", "minutes", "output_tokens")
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".pdf": "application/pdf"}


class Finish(Exception):
    """The run is over. status: passed or stopped."""

    def __init__(self, status: str, outcome: str, detail: str = ""):
        self.status, self.outcome, self.detail = status, outcome, detail


class Closed(Exception):
    """The app has closed. The run stays paused."""


def emit(event: str, /, **data: Any) -> None:
    sys.stdout.write(json.dumps({"event": event, "data": pack(data)}, ensure_ascii=False, default=float) + "\n")
    sys.stdout.flush()


def attachments(folder: Path) -> list[Attachment]:
    out = []
    for f in sorted(folder.glob("*")) if folder.exists() else []:
        kind = IMAGES.get(f.suffix.lower())
        if kind and f.stat().st_size < 12_000_000:
            out.append(Attachment(f.name, kind, base64.b64encode(f.read_bytes()).decode()))
    return out


class Inbox:
    """Lines from the core. What the user says waits here until the next turn."""

    def __init__(self) -> None:
        self.said: list[str] = []
        self.answers: asyncio.Queue = asyncio.Queue()
        self.stop = asyncio.Event()
        self.closed = asyncio.Event()
        self.wake = asyncio.Event()

    async def listen(self, source) -> None:
        async for line in source:
            m = json.loads(line)
            if "say" in m:
                self.said.append(m["say"])
                self.wake.set()
            if "answer" in m:
                self.answers.put_nowait(m["answer"])
            if "resume" in m:
                self.answers.put_nowait({"resume": True, "key": m.get("key")})
            if m.get("stop"):
                self.stop.set()
        self.closed.set()

    async def race(self, job) -> Any:
        """Wait for `job`, but give up when the user stops the run or the app closes."""
        task = asyncio.ensure_future(job)
        flags = [asyncio.ensure_future(e.wait()) for e in (self.stop, self.closed)]
        try:
            await asyncio.wait([task, *flags], return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.stop.is_set():
                raise Finish("stopped", "stopped", msg("Stopped by you"))
            raise Closed
        finally:
            for f in flags:
                f.cancel()


class AgentRun:
    def __init__(self, store: Store, run: dict, inbox: Inbox, key: str | None):
        self.store, self.run, self.inbox, self.key = store, run, inbox, key
        self.project, self.id = run["project"], run["id"]
        self.snap, self.task, self.entry = run["snapshot"], run["task"], run["entry"]
        self.limits = dict(run["limits"])
        self.frozen = Frozen(self.snap["modules"], ("design", "context", "loop"))
        self.tools = self.frozen.tools()
        pin(self.snap["library"])
        self.parent = run.get("parent")
        start = self.store.design(self.project, self.parent["run"], self.parent["n"]) if self.parent else run.get("draft") or {"name": self.project}
        self.ctx = ToolContext(copy.deepcopy(start), self.task, self.snap["rules"], {}, self.snap["printer"])
        self.usage = Usage()
        self.usd: float | None = 0.0 if self.entry.get("price") else None
        self.counts = {"turns": 0, "versions": 0, "tool_calls": 0, "tool_errors": 0, "seconds": 0.0}
        self.memory: dict = {}
        self.last_version: dict | None = {k: self.parent[k] for k in ("run", "n")} if self.parent else None
        self.last_hash = digest(start) if self.parent else ""
        self.last_report: dict | None = None
        self.context = 0                                    # tokens of the last request and its answer
        self.turn = 0
        self.mark = time.monotonic()
        self.composed = compose(self.frozen, self.task, self.snap["rules"], self.limits, self.snap["printer"], self._parent(), run.get("feedback") or "")
        self.adapter: Adapter = self._adapter()

    def _adapter(self) -> Adapter:
        return create(self.entry, self.composed["system"], self.composed["tools"], self.key)

    def _parent(self) -> dict | None:
        if not self.parent:
            return None
        rep = self.store.reports(self.project, self.parent["run"], self.parent["n"])
        return {"seq": self.parent["n"], "report": for_model([r for r in rep if r["stage"] in AUTO_STAGES]) if rep else None}

    # ------------------------------------------------------------ records
    def note(self, kind: str, **data: Any) -> None:
        emit("event", project=self.project, run=self.id, **self.store.add_event(self.project, self.id, kind, data))

    def update(self, **fields: Any) -> None:
        self.run = self.store.update_run(self.project, self.id, **fields)
        emit("run", **brief(self.run))

    async def _delta(self, kind: str, text: str) -> None:
        emit("delta", project=self.project, run=self.id, kind=kind, text=text)

    def tick(self) -> None:
        t = time.monotonic()
        self.counts["seconds"] += t - self.mark
        self.mark = t

    def totals(self) -> dict:
        self.tick()
        return {**self.counts, "seconds": round(self.counts["seconds"], 1), **asdict(self.usage), "usd": None if self.usd is None else round(self.usd, 5), "context": self.context}

    def journal(self, d: dict) -> None:
        write_atomic(self.store.turn_file(self.project, self.id, self.turn), dump_json(d))

    def state(self) -> dict:
        self.tick()
        return {"draft": copy.deepcopy(self.ctx.draft), "counts": dict(self.counts), "usage": asdict(self.usage), "usd": self.usd, "memory": copy.deepcopy(self.memory), "data": self.ctx.data,
                "last_version": self.last_version, "last_hash": self.last_hash, "last_report": self.last_report, "context": self.context, "limits": self.limits}

    def restore(self, s: dict) -> None:
        self.ctx.draft = copy.deepcopy(s["draft"])
        self.counts, self.usage, self.usd, self.memory = dict(s["counts"]), Usage(**s["usage"]), s["usd"], copy.deepcopy(s["memory"])
        self.ctx.data, self.last_version, self.last_hash, self.last_report, self.context = s["data"], s["last_version"], s["last_hash"], s["last_report"], s["context"]
        self.limits = {**s["limits"], **{k: max(v, s["limits"].get(k, 0)) for k, v in self.limits.items() if v is not None}}

    # ------------------------------------------------------------ the loop
    async def execute(self) -> None:
        outcome: dict = {}
        try:
            await self._loop()
        except Finish as f:
            outcome = {"status": f.status, "outcome": f.outcome, "detail": f.detail}
        except Closed:
            self.update(status="paused", outcome="closed", detail=msg("The app was closed"), usage=self.totals())
            return
        except EvaluatorError as e:
            outcome = {"status": "stopped", "outcome": "evaluator_error", "detail": error_text(e)}
        except Exception as e:          # a bug in the app or in a module. The run ends, the app does not
            import traceback
            traceback.print_exc(file=sys.stderr)
            outcome = {"status": "stopped", "outcome": "app_error", "detail": msg("Internal error: {}: {}", type(e).__name__, e)}
        finally:
            await self.adapter.close()
        self.note("finish", **outcome)
        self.update(**outcome, ended=time.time(), usage=self.totals())

    async def _loop(self) -> None:
        results: list[Result] = []
        text, files = self.composed["first"], attachments(self.store.dir(self.project) / "files")
        pending: dict | None = None
        old = self.store.turns(self.project, self.id)
        if old:
            results, text, files, pending = self._resume(old)
        else:
            self.note("user", text=text, first=True, files=[f.name for f in files], feedback=self.run.get("feedback") or "")
        base = self.state()
        while True:
            if pending is None:
                text = await self._before(text, results)
                self.turn += 1
                rec = {"at": time.time(), "state": base, "sent": self._add(results, text, files)}
                if self._full():
                    rec = {**rec, "restart": True, "sent": self._restart(text)}
                files = []
                self.journal(rec)
            else:
                rec, pending = pending, None
            if "turn" not in rec:
                before, t0 = len(self.adapter.history), time.monotonic()
                turn = await self._reply()
                self.counts["turns"] += 1
                self.usage.add(turn.usage)
                self.context = turn.usage.context + turn.usage.output
                cost = turn.usage.cost(self.entry.get("price"))
                self.usd = None if cost is None or self.usd is None else self.usd + cost
                rec |= {"got": self.adapter.history[before:], "turn": asdict(turn), "seconds": round(time.monotonic() - t0, 2), "usd": cost, "after_reply": self.state()}
                self.journal(rec)
                self.note("assistant", text=turn.text, thinking=turn.thinking, stop=turn.stop, calls=len(turn.calls), turn=self.turn)
                emit("usage", project=self.project, run=self.id, usage=self.totals(), limits=self.limits)
            else:
                turn = Turn.load(rec["turn"])
            if turn.stop == "refusal":
                raise Finish("stopped", "refusal", msg("The model declined to go on{}. Rephrase the request or use another model", f" ({turn.detail})" if turn.detail else ""))
            submitted = self.counts["versions"]
            results, decision = await self._calls(turn)
            notes = []
            if turn.stop == "max_tokens":
                notes.append("Your last answer reached the length limit and was cut off. Its tool calls were not executed. Do it in smaller steps.")
            d = decision if decision and decision.kind != "go" else self._ask_hooks("after_turn", called_tools=bool(turn.calls), submitted=self.counts["versions"] > submitted, text=turn.text) or decision
            notes += await self._follow(d)
            if not results and not notes and not self.inbox.said:       # the model said something, and nobody has an answer to it
                raise Finish("stopped", "ended", turn.text.strip()[:500])
            if d and d.kind == "go" and d.text:
                self.note("nudge", text=d.text)
            notes += self._said()
            text = "\n\n".join(notes)
            base = self.state()
            rec |= {"results": [asdict(r) for r in results], "next": text, "after": base}
            self.journal(rec)
            self.update(usage=self.totals(), limits=self.limits)
            if not any(x["hooks"] for x in self._loop_modules()):
                raise Finish("stopped", "one_turn", msg("No loop module is switched on, so the run ends after one turn"))

    def _loop_modules(self) -> list[dict]:
        return [{"id": r["id"], "hooks": got.hooks} for r, _, got in self.frozen.parts if r["place"] == "loop"] or [{"id": "", "hooks": []}]

    def _said(self) -> list[str]:
        said, self.inbox.said = self.inbox.said, []
        for s in said:
            self.note("user", text=s)
        return ["The user says: " + "\n".join(said)] if said else []

    def _add(self, results: list[Result], text: str, files: list[Attachment]) -> list[dict]:
        n = len(self.adapter.history)
        self.adapter.add(results, text, files)
        return self.adapter.history[n:]

    # ------------------------------------------------------------ continuing after a break
    def _resume(self, old: list[dict]) -> tuple[list[Result], str, list, dict | None]:
        last = old[-1]
        self.turn = last["n"]
        history: list[dict] = []
        for t in old:
            if t.get("restart"):
                history = []
            history += [*t["sent"], *t.get("got", [])]
        self.adapter.history = history
        if "after" in last:
            self.restore(last["after"])
            self.note("resume", turn=self.turn + 1)
            return [Result.load(r) for r in last["results"]], last["next"], [], None
        # the break came in the middle of a turn. Tools change only the draft, so running them again is safe
        self.restore(last.get("after_reply") or last["state"])
        self._drop_unfinished()
        self.note("resume", turn=self.turn)
        return [], "", [], {k: v for k, v in last.items() if k != "n"}

    def _drop_unfinished(self) -> None:
        """Versions of the broken turn are made again, with the same content."""
        import shutil
        own = self.counts["versions"] - (self.run.get("fork") or {}).get("versions", 0)     # a fork also counts versions of the first run
        for v in self.store.versions(self.project, self.id)[own:]:
            shutil.rmtree(self.store.version_dir(self.project, self.id, v["n"]), ignore_errors=True)

    # ------------------------------------------------------------ a conversation that gets too long
    def _full(self) -> bool:
        top = self.entry.get("context") or 200_000
        return self.context + min(2 * USEFUL, 0.15 * top) > 0.9 * top

    def _restart(self, text: str) -> list[dict]:
        vs = self.store.versions(self.project, self.id)
        lines = [self.composed["first"], "", "# Where you are", "", "This conversation was getting too long, so it starts again here. You have already worked on this task."]
        if vs:
            lines += ["Your versions so far:", *[f"- version {v['n']}: {v['summary']} ({v['status']})" for v in vs[-8:]]]
        if self.last_report:
            lines += ["", "The last report:", json.dumps(self.last_report, ensure_ascii=False, default=float)]
        lines += ["", "The current draft:", json.dumps(self.ctx.draft, ensure_ascii=False)]
        if text:
            lines += ["", text]
        self.adapter.history = []
        self.context = 0
        self.note("restart", text=msg("The conversation was nearly full. It goes on in a new one with the goals, the draft and the last report"))
        self.adapter.add([], "\n".join(lines))
        return list(self.adapter.history)

    # ------------------------------------------------------------ decisions
    def _ask_hooks(self, event: str, **kw: Any) -> Decision | None:
        """The strongest decision of all loop modules."""
        assert event in EVENTS
        self.tick()
        order = {"stop": 3, "ask": 2, "pause": 1, "go": 0}
        best: Decision | None = None
        for h, settings in self.frozen.each("hooks"):
            if h.event != event:
                continue
            counts = {"turns": self.counts["turns"], "versions": self.counts["versions"], "seconds": self.counts["seconds"], "output_tokens": self.usage.output, "usd": self.usd}
            d = h.fn(LoopContext(self.limits, counts, settings, memory=self.memory.setdefault(h.module, {}), **kw))
            if d and (best is None or order[d.kind] > order[best.kind] or (best.kind == "go" and not best.text)):
                best = d
        return best

    async def _before(self, text: str, results: list[Result]) -> str:
        """Limits first. Also adds what the user said in the meantime."""
        while True:
            d = self._ask_hooks("before_turn", next_turn_usd=self._estimate(text, results))
            if d is None or d.kind == "go":
                break
            notes = await self._follow(d)
            text = "\n\n".join(x for x in (text, *notes) if x)
        return "\n\n".join(x for x in (text, *self._said()) if x)

    def _price(self, kind: str) -> float:
        p = self.entry["price"]
        return (p.get(kind) if p.get(kind) is not None else p["input"]) / 1e6

    def _estimate_input(self, text: str, results: list[Result]) -> float:
        from .core.compose import tokens
        new = tokens(text) + sum(tokens(r.content) for r in results)
        if not self.context:
            new += tokens(self.composed["system"]) + tokens(json.dumps(self.composed["tools"]))
        return self.context * self._price("cache_read") + new * self._price("cache_write")

    def _estimate(self, text: str, results: list[Result]) -> float | None:
        if self.usd is None or self.adapter.scripted:
            return None
        return self._estimate_input(text, results) + USEFUL * self._price("output")

    def _max_output(self) -> int | None:
        """The last answer is cut short rather than going over the money limit."""
        limit = self.limits.get("usd_per_run")
        if self.usd is None or self.adapter.scripted or limit is None or not any(r["id"] == "cost-limit" for r in self.frozen.rows):
            return None
        left = limit - self.usd - self.context * self._price("cache_read")
        return max(1024, int(left / self._price("output")))

    async def _follow(self, d: Decision | None) -> list[str]:
        """Carry out a decision. Returns text for the model."""
        if d is None or d.kind == "go":
            return [d.text] if d and d.text else []
        if d.kind == "stop":
            raise Finish("passed" if d.outcome == "passed" else "stopped", d.outcome or "stopped", d.text)
        if d.kind == "pause":
            await self._pause(d)
            return []
        a = await self._question(d.text, d.options, d.reason)
        if a == STOP:
            raise Finish("stopped", "limit" if d.reason in (*EXTEND, "usd") else "stopped", msg("Stopped by you"))
        if d.reason == "usd":
            self.limits["usd_per_run"] += 1.0
        elif d.reason in EXTEND:
            self.limits[d.reason] += self.run["limits_first"][d.reason] if d.options and a == d.options[0] else max(1, round(self.run["limits_first"][d.reason] / 4))
        self.update(limits=self.limits)
        return [] if d.options and a == d.options[0] else ["The user says: " + a]

    async def _question(self, text: str, options: list[str], reason: str = "") -> str:
        self.note("ask", text=text, options=options, reason=reason)
        self.update(status="waiting", outcome=reason or "question", detail=text, options=options, usage=self.totals())
        while not self.inbox.answers.empty():
            self.inbox.answers.get_nowait()
        a = await self.inbox.race(self.inbox.answers.get())
        self.mark = time.monotonic()                        # waiting for a person does not use up the time limit
        a = a if isinstance(a, str) else (options[0] if options else "Go on")
        self.note("answer", text=a)
        self.update(status="running", outcome="", detail="", options=[])
        return a

    async def _pause(self, d: Decision) -> None:
        self.note("pause", text=d.text, reason=d.reason, seconds=d.seconds)
        self.update(status="paused", outcome=d.reason or "paused", detail=d.text, until=time.time() + d.seconds if d.seconds else None, usage=self.totals())
        try:
            a = await self.inbox.race(asyncio.wait_for(self.inbox.answers.get(), d.seconds))
        except asyncio.TimeoutError:
            a = None
        self.mark = time.monotonic()
        if isinstance(a, dict) and a.get("key"):
            self.key = a["key"]
            history = self.adapter.history
            await self.adapter.close()
            self.adapter = self._adapter()
            self.adapter.history = history
        self.update(status="running", outcome="", detail="", until=None)

    async def _reply(self) -> Turn:
        attempt = 0
        while True:
            n = len(self.adapter.history)
            try:
                return await self.inbox.race(self.adapter.reply(self._delta, self._max_output()))
            except ModelError as e:
                del self.adapter.history[n:]
                d = self._ask_hooks("on_error", error=e, attempt=attempt)
                attempt += 1
                if d is None or d.kind == "go":             # nobody handles errors
                    raise Finish("stopped", "service", error_text(e)) from e
                await self._follow(d)

    # ------------------------------------------------------------ tool calls
    async def _calls(self, turn: Turn) -> tuple[list[Result], Decision | None]:
        out: list[Result] = []
        decision: Decision | None = None
        for c in turn.calls:
            if turn.stop == "max_tokens":
                out.append(Result(c, "The answer was cut off, so this call was not executed", True))
                continue
            self.counts["tool_calls"] += 1
            t0 = time.monotonic()
            self.note("tool_call", id=c.id, name=c.name, args=c.args, turn=self.turn)
            err = False
            try:
                value = await self.inbox.race(self._one(c))
                if isinstance(value, tuple):
                    value, decision = value
                content = shorten(value if isinstance(value, str) else json.dumps(pack(value), ensure_ascii=False, default=float), c.name)
            except ToolError as e:
                content, err = str(e), True
                self.counts["tool_errors"] += 1
            self.note("tool_result", id=c.id, name=c.name, error=err, content=content[:20_000], ms=round((time.monotonic() - t0) * 1000))
            out.append(Result(c, content, err))
            if decision and decision.kind == "stop":
                await self._follow(decision)
        return out, decision

    async def _one(self, c: Call) -> Any:
        if c.error or c.args is None:
            raise ToolError("The arguments are not valid JSON: " + json.dumps({"INVALID_JSON": c.error[:500]}, ensure_ascii=False))
        if c.name == SUBMIT["name"]:
            summary = c.args.get("summary") if isinstance(c.args, dict) else None
            if not isinstance(summary, str) or not summary.strip():
                raise ToolError("summary must be one sentence about what changed")
            return await self._submit(summary.strip())
        if c.name == ASK["name"]:
            q = str((c.args or {}).get("question") or "").strip()
            if not q:
                raise ToolError("question is missing")
            return "The user answers: " + await self._question(q, [str(o) for o in c.args.get("options") or []][:3])
        if c.name not in self.tools:
            raise ToolError(f"There is no tool called {c.name}")
        t, settings = self.tools[c.name]
        self.ctx.settings = settings
        try:
            return await call_tool(t, c.args, self.ctx)
        except ToolError:
            raise
        except Exception as e:          # a bug in the tool: the model learns that it did not work, and a record stays
            self.note("bug", text=msg("The tool {} has a bug: {}: {}", c.name, type(e).__name__, e), module=t.module)
            raise ToolError(f"Internal error in this tool: {type(e).__name__}: {e}") from e

    async def _submit(self, summary: str) -> tuple[dict, Decision | None]:
        h = digest(self.ctx.draft)
        if h == self.last_hash:
            raise ToolError("The draft is exactly the same as the last version, so it was not submitted")
        v = self.store.add_version(self.project, self.id, self.ctx.draft, summary, self.last_version, "model", turn=self.turn)
        reports = await check_version(self.store, v, self.task, self.snap, AUTO_STAGES, on=emit)
        self.counts["versions"] += 1
        self.last_version, self.last_hash = {"run": self.id, "n": v["n"]}, h
        status = verdict(reports)
        if status == "error":
            bad = next(r for r in reports if r["status"] == "error")
            raise Finish("stopped", "evaluator_error", msg("The check {} broke: {}. This does not count against the model", bad["title"], bad["items"][0]["message"]))
        self.last_report = {"version": v["n"], **for_model(reports), "versions_left": max(0, int(self.limits["versions"] - self.counts["versions"]))}
        return self.last_report, self._ask_hooks("after_version", passed=status == "pass", checked=status != "unchecked")


async def check_version(store: Store, v: dict, task: dict, snap: dict, stages: list[str], extra: dict | None = None, on=emit) -> list[dict]:
    """Evaluate a version and report every check as it finishes. Later stages are added to the existing report."""
    p, r, n = v["project"], v["run"], v["n"]
    on("version", **{**v, "funnel": []})
    every = {x["check"]: x for x in store.reports(p, r, n)} if stages != AUTO_STAGES else {}

    def progress(m: dict) -> None:
        if "running" in m:
            on("check", project=p, run=r, n=n, running=m["running"], title=m["title"], stage=m["stage"])
        elif "report" in m:
            every[m["report"]["check"]] = m["report"]
            on("check", project=p, run=r, n=n, report=m["report"])
    try:
        reports = await evaluate(store.design(p, r, n), task, snap, stages, store.version_dir(p, r, n), extra, artifacts=stages == AUTO_STAGES, on_event=progress)
    except BaseException as e:
        store.update_version(p, r, n, status="error", problem=error_text(e) if isinstance(e, EvaluatorError) else msg("The check was interrupted"))
        raise
    rows = list(every.values())
    store.save_reports(p, r, n, rows)
    v = store.update_version(p, r, n, status=verdict(rows), metrics=key_numbers(rows), goals=goal_rows(rows))
    on("version", **v, funnel=funnel(rows))
    return reports


def key_numbers(reports: list[dict]) -> dict:
    """A few numbers for lists, so that they do not have to open the full report."""
    out: dict[str, Any] = {}
    for r in reports:
        m = r["metrics"]
        for k in ("mass_g", "minutes", "total_g", "total_min"):
            if isinstance(m.get(k), (int, float)):
                out[k] = round(float(m[k]), 2)
    bad = next((r for r in reports if r["status"] in ("fail", "error")), None)
    if bad:
        item = next((i for i in bad["items"] if i["level"] == "fail"), None)
        out |= {"failed": bad["title"], "why": item and item["message"], "tr": {k: v for k, v in (("why", (item or {}).get("tr", {}).get("message")),) if v}}
    return out


def goal_rows(reports: list[dict]) -> list[dict]:
    return next((r["metrics"]["goals"] for r in reports if isinstance(r["metrics"].get("goals"), list)), [])


def brief(r: dict) -> dict:
    """A run without its task and snapshot, for lists and events."""
    keep = ("id", "project", "kind", "created", "ended", "status", "outcome", "detail", "tr", "options", "until", "model", "title", "parent", "feedback", "usage", "limits", "setup", "fork", "custom_checks")
    return {k: r[k] for k in keep if k in r}


async def main() -> int:
    inbox = Inbox()
    source = lines()
    start = json.loads(await anext(source))["start"]
    store = Store()
    listener = asyncio.create_task(inbox.listen(source))
    run = store.update_run(start["project"], start["run"], status="running", outcome="", detail="", until=None)
    try:
        agent = AgentRun(store, run, inbox, start.get("key"))
    except Exception as e:
        out = {"status": "stopped", "outcome": "app_error", "detail": error_text(e), "ended": time.time()}
        emit("event", project=run["project"], run=run["id"], **store.add_event(run["project"], run["id"], "finish", out))
        emit("run", **brief(store.update_run(run["project"], run["id"], **out)))
        return 1
    agent.update()
    await agent.execute()
    listener.cancel()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(asyncio.run(main()))
