"""The run loop (autorobot.runner), in this process. The model is a stub that plays a list of answers, and the evaluator is a stub that
passes a design when its parameter `ok` is set. Real processes and the real evaluator are in test_manager.py."""
import asyncio
import copy
import itertools
import json
from dataclasses import dataclass, field

import pytest

from autorobot import runner
from autorobot.core.evaluate import EvaluatorError
from autorobot.core.manager import Manager
from autorobot.models.base import Adapter, Call, ModelError, Turn, Usage
from autorobot.runner import STOP, AgentRun, Closed, Inbox, attachments, brief, goal_rows, key_numbers

MODEL = "claude-opus-5-5"
MORE = ["Give it more", "Stop here"]
_ids = itertools.count(1)


# ---------------------------------------------------------------- answers the stub model can give
def T(*calls, text="", stop=None, usage=(1000, 100)) -> Turn:
    cs = [Call(f"c{next(_ids)}", n, a) for n, a in calls]
    return Turn(text, "", cs, stop or ("tools" if cs else "end"), usage=Usage(usage[0], 0, 0, usage[1]))


def put(**p):
    return ("set_params", {"params": p})


def submit(s="a version"):
    return ("submit_design", {"summary": s})


def bad(n=1, **kw) -> Turn:
    return T(put(n=n), submit(f"try {n}"), **kw)


def good(**kw) -> Turn:
    return T(put(ok=1), submit("it works"), **kw)


def fresh(make=bad):
    """An answer that is different every time, so that a version is never identical to the last one."""
    n = itertools.count(100)

    async def f(adapter):
        return make(next(n))
    return f


@dataclass
class Plan:
    script: list
    seen: list = field(default_factory=list)            # (results, text) of every message that went to the model
    files: list = field(default_factory=list)
    keys: list = field(default_factory=list)
    max_output: list = field(default_factory=list)
    raised: dict = field(default_factory=dict)
    inbox: Inbox | None = None


class Fake(Adapter):
    """Item i of the script answers the i-th time the model speaks, which a restart from the files finds again.

    A list [error, error, answer] raises each error once and then answers. A function gets the adapter and returns what to do.
    """

    def __init__(self, entry, system, tools, key, plan):
        super().__init__(entry, system, tools, key)
        self.plan = plan

    def add(self, results, text, files=()):
        self.plan.seen.append((list(results), text))
        self.plan.files.append([f.name for f in files])
        self.history.append({"role": "user", "results": [r.content for r in results], "text": text})

    async def reply(self, on_delta, max_output=None):
        p = self.plan
        p.max_output.append(max_output)
        i = sum(h["role"] == "assistant" for h in self.history)
        item = p.script[min(i, len(p.script) - 1)]
        if isinstance(item, list):
            k = p.raised.get(i, 0)
            p.raised[i] = k + 1
            item = item[k] if k < len(item) - 1 else item[-1]
        if callable(item):
            item = await item(self)
        if isinstance(item, Exception):
            raise item
        self.history.append({"role": "assistant", "step": i})
        turn = copy.deepcopy(item)
        if turn.text:
            await on_delta("text", turn.text)
        return turn


def report(ok: bool, stage="structure") -> dict:
    return {"check": f"{stage}.fake", "module": stage, "stage": stage, "title": "Fake check", "status": "pass" if ok else "fail", "summary": "", "ms": 1,
            "items": [] if ok else [{"level": "fail", "message": "Not good yet", "where": {}, "measured": 2.0, "limit": 1.0, "unit": "mm"}], "metrics": {"mass_g": 12.3} if ok else {}}


async def fake_evaluate(design, task, snapshot, stages, out, extra=None, artifacts=True, on_event=None):
    if not any(r["place"] == "checks" for r in snapshot["modules"]):
        return []
    r = report(bool((design.get("params") or {}).get("ok")))
    on_event({"running": r["check"], "title": r["title"], "stage": r["stage"]})
    on_event({"report": r})
    return [r]


class Handle:
    def __init__(self, env, project, run, inbox, agent):
        self.env, self.project, self.run_id, self.inbox, self.agent = env, project, run["id"], inbox, agent
        self.task = asyncio.ensure_future(agent.execute())

    @property
    def run(self) -> dict:
        return self.env.m.store.run(self.project, self.run_id)

    async def until(self, status: str, outcome: str | None = None, timeout: float = 20) -> dict:
        for _ in range(int(timeout / 0.01)):
            r = self.run
            if r["status"] == status and (outcome is None or r["outcome"] == outcome):
                return r
            await asyncio.sleep(0.01)
        raise AssertionError(f"waited for {status}/{outcome}, the run is {self.run['status']}/{self.run['outcome']}: {self.run['detail']}")

    async def end(self, timeout: float = 20) -> dict:
        await asyncio.wait_for(self.task, timeout)
        return self.run


class Env:
    def __init__(self, m: Manager, monkeypatch):
        self.m, self.mp, self.events, self.launched = m, monkeypatch, [], []
        self.plan = Plan([])
        monkeypatch.setattr(runner, "emit", lambda event, /, **d: self.events.append((event, d)))
        monkeypatch.setattr(runner, "evaluate", fake_evaluate)
        monkeypatch.setattr(runner, "create", self.create)
        monkeypatch.setattr(Manager, "_launch", self.launch)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
        self.pid = ""

    def create(self, entry, system, tools, key):
        self.plan.keys.append(key)
        return Fake(entry, system, tools, key, self.plan)

    async def launch(self, run, say=""):
        self.launched.append((run, say))

    def setup(self, name: str, off: list[str] = (), on: list[str] = ()) -> str:
        self.m.modules.copy_setup("Standard", name)
        for i in off:
            self.m.modules.switch(name, i, False)
        for i in on:
            self.m.modules.switch(name, i, True)
        return name

    def project(self, title="A test", **kw) -> str:
        self.pid = self.m.new_project(title, "Make a link that swings.", model=kw.pop("model", MODEL), **kw)["id"]
        return self.pid

    async def begin(self, *script, project=None, inbox=None, limits=None, key=None, **start) -> Handle:
        self.plan = Plan(list(script))
        pid = project or self.pid or self.project()
        self.pid = pid
        run = await self.m.start(pid, limits=limits, **start)
        return self.again(run, inbox, key)

    def again(self, run: dict, inbox=None, key=None) -> Handle:
        self.plan.inbox = inbox = inbox or Inbox()
        run = self.m.store.update_run(run["project"], run["id"], status="running", outcome="", detail="", until=None)
        say = next((s for r, s in self.launched if r["id"] == run["id"]), "")
        if say:
            inbox.said.append(say)
        return Handle(self, run["project"], run, inbox, AgentRun(self.m.store, run, inbox, key))

    async def go(self, *script, **kw) -> dict:
        return await (await self.begin(*script, **kw)).end()

    def kinds(self, run: dict | None = None) -> list[str]:
        return [e["kind"] for e in self.m.store.events(self.pid, (run or self.m.store.runs(self.pid)[-1])["id"])]

    def versions(self, **kw) -> list[dict]:
        return self.m.store.versions(self.pid, **kw)


@pytest.fixture
async def env(manager, monkeypatch):
    return Env(manager, monkeypatch)


# ---------------------------------------------------------------- the normal way
async def test_a_passing_version_ends_the_run(env):
    r = await env.go(bad(1), good())
    assert (r["status"], r["outcome"], r["detail"]) == ("passed", "passed", "All checks passed") and r["ended"]
    vs = env.versions()
    assert [(v["n"], v["status"], v["by"]) for v in vs] == [(1, "fail", "model"), (2, "pass", "model")]
    assert vs[1]["parent"] == {"run": r["id"], "n": 1} and vs[0]["parent"] is None and vs[0]["metrics"]["failed"] == "Fake check" and vs[0]["metrics"]["why"] == "Not good yet"
    assert vs[1]["metrics"] == {"mass_g": 12.3} and env.m.store.reports(env.pid, r["id"], 2)[0]["status"] == "pass"
    assert env.m.store.design(env.pid, r["id"], 2)["params"] == {"n": 1, "ok": 1}
    u = r["usage"]
    assert (u["turns"], u["versions"], u["tool_calls"], u["tool_errors"], u["input"], u["output"]) == (2, 2, 4, 0, 2000, 200) and u["usd"] == pytest.approx(0.012)
    assert env.kinds()[:4] == ["user", "assistant", "tool_call", "tool_result"] and env.kinds()[-1] == "finish"
    turns = env.m.store.turns(env.pid, r["id"])
    assert [t["n"] for t in turns] == [1, 2] and "results" in turns[0] and "after_reply" in turns[1]
    first = env.m.store.events(env.pid, r["id"])[0]
    assert first["first"] and "# Task: A test" in first["text"]
    assert {e for e, _ in env.events} >= {"run", "event", "usage", "version", "check"}


async def test_the_model_sees_the_report_and_the_versions_left(env):
    await env.go(bad(1), good(), limits={"versions": 5})
    results, text = env.plan.seen[1]
    rep = json.loads(results[1].content)
    assert rep["passed"] is False and rep["versions_left"] == 4 and rep["version"] == 1
    assert rep["checks"][0]["check"] == "structure.fake" and rep["checks"][0]["items"][0]["message"] == "Not good yet"
    assert results[0].content.startswith("{") and not results[0].error and text == ""


async def test_a_second_run_in_the_project_cannot_start_while_one_is_open(env):
    h = await env.begin(fresh(), limits={"versions": 1})
    await h.until("waiting")
    with pytest.raises(ValueError, match="already has a run"):
        await env.m.start(env.pid)
    h.inbox.answers.put_nowait(STOP)
    await h.end()


# ---------------------------------------------------------------- limits
@pytest.mark.parametrize("limit,asked,text", [
    ({"versions": 2}, "versions", "All 2 versions are used"), ({"turns": 2}, "turns", "All 2 turns are used"), ({"output_tokens": 150}, "output_tokens", "The model has written 150 tokens"),
])
async def test_a_limit_asks_and_give_it_more_extends_it(env, limit, asked, text):
    h = await env.begin(bad(1), bad(2), good(), limits=limit)
    r = await h.until("waiting", asked)
    assert text in r["detail"] and r["options"] == MORE
    assert env.m.store.events(env.pid, r["id"])[-1]["kind"] == "ask"
    h.inbox.answers.put_nowait(MORE[0])
    r = await h.end()
    (key, first), = limit.items()
    assert r["limits"][key] == first * 2 and (r["status"], r["outcome"]) == ("passed", "passed")
    assert "ask" in env.kinds() and "answer" in env.kinds()


async def test_stop_here_ends_the_run_at_a_limit(env):
    h = await env.begin(bad(1), bad(2), good(), limits={"versions": 1})
    await h.until("waiting", "versions")
    h.inbox.answers.put_nowait(STOP)
    r = await h.end()
    assert (r["status"], r["outcome"], r["detail"]) == ("stopped", "limit", "Stopped by you") and len(env.versions()) == 1


async def test_an_answer_in_words_extends_a_little_and_goes_to_the_model(env):
    h = await env.begin(bad(1), bad(2), good(), limits={"versions": 2})
    await h.until("waiting", "versions")
    h.inbox.answers.put_nowait("make the link wider")
    r = await h.end()
    assert r["limits"]["versions"] == 3 and env.plan.seen[2][1] == "The user says: make the link wider"


async def test_the_minutes_limit_asks_when_the_time_is_over(env, monkeypatch):
    orig = AgentRun.tick

    def tick(self):
        orig(self)
        self.counts["seconds"] += 100
    monkeypatch.setattr(AgentRun, "tick", tick)
    h = await env.begin(bad(1), good(), limits={"minutes": 1})
    r = await h.until("waiting", "minutes")
    assert "The 1 minutes are over" in r["detail"]
    h.inbox.answers.put_nowait(STOP)
    assert (await h.end())["outcome"] == "limit"


async def test_the_money_limit_asks_and_a_dollar_more_is_one_dollar(env):
    h = await env.begin(T(put(n=1), submit(), usage=(1000, 150_000)), good())       # 3 dollars of output
    r = await h.until("waiting", "usd")
    assert "This run has cost $3.00 of $3.00" in r["detail"] and r["options"] == ["Allow $1 more", "Stop here"]
    h.inbox.answers.put_nowait("Allow $1 more")
    r = await h.end()
    assert r["limits"]["usd_per_run"] == 4.0 and r["outcome"] == "passed" and r["usage"]["usd"] == pytest.approx(3.01)


async def test_a_turn_that_could_go_over_the_money_limit_asks_first(env):
    h = await env.begin(bad(1), good(), limits={"usd_per_run": 0.05})
    r = await h.until("waiting", "usd")
    assert "The next turn could go over the limit of $0.05" in r["detail"] and r["usage"]["usd"] < 0.05
    h.inbox.answers.put_nowait(STOP)
    await h.end()


async def test_the_last_answer_is_shortened_to_fit_the_money_limit(env):
    await env.go(bad(1), good(), limits={"usd_per_run": 3})
    first, second = env.plan.max_output
    assert first == 150_000 and 1024 <= second < first
    env.plan.max_output.clear()
    await env.go(good(), project=env.project(setup=env.setup("no money limit", off=["cost-limit"])))
    assert env.plan.max_output == [None]


async def test_a_model_without_a_price_is_limited_by_tokens_only(env):
    env.m.settings.set("custom_models", [{"key": "free", "title": "Free local", "provider": "anthropic", "model": "x"}])
    env.project(model="free")
    r = await env.go(bad(1), good(), limits={"usd_per_run": 0.0001})
    assert r["outcome"] == "passed" and r["usage"]["usd"] is None
    assert env.plan.max_output == [None, None]


# ---------------------------------------------------------------- talking
async def test_the_model_can_ask_and_gets_the_answer(env):
    h = await env.begin(T(("ask_user", {"question": "Left or right?", "options": ["Left", "Right", "Both", "Neither"]})), good())
    r = await h.until("waiting", "question")
    assert r["detail"] == "Left or right?" and r["options"] == ["Left", "Right", "Both"], "three options at most"
    h.inbox.answers.put_nowait("Right")
    r = await h.end()
    assert env.plan.seen[1][0][0].content == "The user answers: Right" and r["outcome"] == "passed"
    assert "Right" in [e["text"] for e in env.m.store.events(env.pid, r["id"]) if e["kind"] == "answer"]


async def test_an_empty_question_goes_back_to_the_model(env):
    r = await env.go(T(("ask_user", {"question": " "})), good())
    assert env.plan.seen[1][0][0].error and "question is missing" in env.plan.seen[1][0][0].content and r["outcome"] == "passed"


async def test_what_the_user_says_reaches_the_next_turn(env):
    async def first(adapter):
        adapter.plan.inbox.said += ["make it wider", "and shorter"]
        return bad(1)
    r = await env.go(first, good())
    assert env.plan.seen[1][1] == "The user says: make it wider\nand shorter"
    said = [e["text"] for e in env.m.store.events(env.pid, r["id"]) if e["kind"] == "user" and not e.get("first")]
    assert said == ["make it wider", "and shorter"]


async def test_stop_in_the_middle_of_an_answer(env):
    async def hang(adapter):
        adapter.plan.inbox.stop.set()
        await asyncio.sleep(30)
    r = await env.go(hang)
    assert (r["status"], r["outcome"], r["detail"]) == ("stopped", "stopped", "Stopped by you") and r["ended"]


async def test_the_app_closing_pauses_the_run_and_it_asks_again_when_it_comes_back(env):
    h = await env.begin(bad(1), good(), limits={"versions": 1})
    await h.until("waiting", "versions")
    h.inbox.closed.set()
    r = await h.end()
    assert (r["status"], r["outcome"]) == ("paused", "closed") and not r.get("ended")
    h = env.again(r)
    await h.until("waiting", "versions")
    assert "resume" in env.kinds()
    h.inbox.answers.put_nowait(MORE[0])
    assert (await h.end())["outcome"] == "passed"


async def test_the_inbox_reads_lines_from_the_core():
    async def lines():
        for m in ({"say": "hello"}, {"answer": "Right"}, {"resume": True, "key": "k2"}, {"stop": True}):
            yield json.dumps(m)
    box = Inbox()
    await box.listen(lines())
    assert box.said == ["hello"] and box.stop.is_set() and box.closed.is_set() and box.wake.is_set()
    assert [box.answers.get_nowait() for _ in range(2)] == ["Right", {"resume": True, "key": "k2"}]


# ---------------------------------------------------------------- the model does not do as it should
async def test_text_only_answers_get_reminders_and_then_the_run_gives_up(env):
    r = await env.go(T(text="I cannot do this"))
    assert (r["status"], r["outcome"], r["detail"]) == ("stopped", "gave_up", "I cannot do this") and r["usage"]["turns"] == 3
    assert env.plan.seen[1][1].startswith("Not every check has passed yet. Go on and call submit_design") and env.plan.seen[1][1] == env.plan.seen[2][1]
    assert env.kinds().count("nudge") == 2


async def test_a_tool_call_resets_the_count_of_reminders(env):
    r = await env.go(T(text="hm"), T(text="hm"), T(put(n=1)), T(text="hm"), T(text="hm"), T(text="done"))
    assert r["usage"]["turns"] == 6 and r["outcome"] == "gave_up" and r["detail"] == "done"


async def test_without_the_until_it_passes_rule_a_text_answer_ends_the_run(env):
    env.project(setup=env.setup("only cost", off=["until-passes", "pause-and-retry"]))
    r = await env.go(T(text="Here is my answer"))
    assert (r["outcome"], r["detail"]) == ("ended", "Here is my answer") and r["usage"]["turns"] == 1


async def test_a_refusal_ends_the_run_with_its_own_outcome(env):
    r = await env.go(T(stop="refusal", text="no"))
    assert (r["status"], r["outcome"]) == ("stopped", "refusal") and "declined" in r["detail"]
    r = await env.go(Turn(stop="refusal", detail="cyber"), project=env.project())
    assert "(cyber)" in r["detail"]


async def test_an_answer_cut_off_by_the_length_limit_runs_nothing(env):
    r = await env.go(T(put(a=1), submit(), stop="max_tokens"), T(("get_design", {})), T(text="stop"))
    cut = env.plan.seen[1][0]
    assert [x.error for x in cut] == [True, True] and "cut off" in cut[0].content and "length limit" in env.plan.seen[1][1]
    assert env.versions() == [] and "a" not in json.loads(env.plan.seen[2][0][0].content)["design"].get("params", {})
    assert r["usage"]["tool_calls"] == 1 and r["usage"]["versions"] == 0


async def test_bad_calls_go_back_to_the_model_one_by_one(env):
    turn = T(("nope", {}), ("set_params", {"params": 3}), ("set_params", {}), ("remove", {"kind": "parts", "ids": ["x"]}), ("set_params", {"params": {"x": 1}}))
    turn.calls.append(Call("c98", "set_params", None, "{bad"))
    turn.calls.append(Call("c99", "set_params", [1, 2]))
    r = await env.go(turn, good())
    res = env.plan.seen[1][0]
    assert [x.error for x in res] == [True, True, True, True, False, True, True]
    assert "There is no tool called nope" in res[0].content and res[1].content.startswith("Wrong arguments") and "params" in res[2].content
    assert "parts has no x" in res[3].content and "INVALID_JSON" in res[5].content and "not a JSON object" in res[6].content
    assert r["usage"]["tool_errors"] == 6 and r["outcome"] == "passed"
    assert [e["error"] for e in env.m.store.events(env.pid, r["id"]) if e["kind"] == "tool_result"][:7] == [True, True, True, True, False, True, True]


def broken_tools(env) -> str:
    d = env.m.modules.user_dir / "crashy"
    d.mkdir(parents=True)
    (d / "module.yaml").write_text("id: crashy\nversion: 1.0.0\napi: 1\nplace: design\ntitle: Crashy\n", encoding="utf-8")
    (d / "tools.py").write_text('''import asyncio
from autorobot.sdk import tool


@tool("explode", "Always fails")
def explode(ctx):
    raise RuntimeError("boom")


@tool("sleepy", "Takes too long", seconds=0.05)
async def sleepy(ctx):
    await asyncio.sleep(5)


@tool("big", "A long result")
def big(ctx):
    return "x" * 30000
''', encoding="utf-8")
    env.m.modules.scan()
    return env.setup("with crashy", on=["crashy"])


async def test_a_bug_inside_a_tool_does_not_end_the_run(env):
    env.project(setup=broken_tools(env))
    r = await env.go(T(("explode", {}), ("sleepy", {}), ("big", {})), good())
    res = env.plan.seen[1][0]
    assert res[0].error and res[0].content == "Internal error in this tool: RuntimeError: boom"
    assert res[1].error and "sleepy took longer than 0.05 s" in res[1].content
    assert not res[2].error and 24_000 < len(res[2].content) < 24_200 and "characters left out" in res[2].content
    bug = next(e for e in env.m.store.events(env.pid, r["id"]) if e["kind"] == "bug")
    assert bug["module"] == "crashy" and "boom" in bug["text"] and bug["tr"]["text"]["k"].startswith("The tool {} has a bug")
    assert r["outcome"] == "passed" and r["usage"]["tool_errors"] == 2


async def test_a_bug_in_the_app_ends_the_run_but_not_the_app(env, monkeypatch, capsys):
    async def broken(self, turn):
        raise ZeroDivisionError("oops")
    monkeypatch.setattr(AgentRun, "_calls", broken)
    r = await env.go(good())
    assert (r["status"], r["outcome"]) == ("stopped", "app_error") and "Internal error: ZeroDivisionError: oops" in r["detail"] and r["ended"]
    assert "ZeroDivisionError" in capsys.readouterr().err


async def test_the_same_draft_is_not_submitted_twice(env):
    r = await env.go(bad(1), T(submit("again")), good())
    res = env.plan.seen[2][0][0]
    assert res.error and "exactly the same as the last version" in res.content
    assert [v["n"] for v in env.versions()] == [1, 2] and r["usage"]["versions"] == 2
    r = await env.go(T(("submit_design", {"summary": " "})), good(), project=env.project())
    assert "one sentence" in env.plan.seen[1][0][0].content and r["outcome"] == "passed"


async def test_a_run_without_a_loop_module_ends_after_one_turn(env):
    env.project(setup=env.setup("no loop", off=["until-passes", "cost-limit", "pause-and-retry"]))
    r = await env.go(T(put(n=1)), good())
    assert (r["status"], r["outcome"]) == ("stopped", "one_turn") and r["usage"]["turns"] == 1 and "No loop module" in r["detail"]


async def test_a_version_without_any_check_is_unchecked_and_never_a_pass(env):
    env.project(setup=env.setup("no checks", off=["structure", "assembly", "printability", "simulation"]))
    r = await env.go(good(), good())
    assert env.versions()[0]["status"] == "unchecked"
    assert (r["status"], r["outcome"]) == ("stopped", "unchecked") and r["detail"].startswith("Saved. No check is switched on")


async def test_the_evaluator_breaking_does_not_count_against_the_model(env, monkeypatch):
    async def crash(*a, **k):
        raise EvaluatorError("it crashed")
    monkeypatch.setattr(runner, "evaluate", crash)
    r = await env.go(bad(1), good())
    assert (r["status"], r["outcome"], r["detail"]) == ("stopped", "evaluator_error", "it crashed")
    assert env.versions()[0]["status"] == "error" and env.versions()[0]["problem"] == "it crashed"

    async def one_error(design, task, snap, stages, out, extra=None, artifacts=True, on_event=None):
        rep = {**report(False), "status": "error", "title": "Weight", "items": [{"level": "fail", "message": "Internal evaluator error: KeyError: 3"}]}
        on_event({"report": rep})
        return [rep]
    monkeypatch.setattr(runner, "evaluate", one_error)
    r = await env.go(bad(1), project=env.project())
    assert r["outcome"] == "evaluator_error" and "The check Weight broke: Internal evaluator error" in r["detail"] and env.m.store.versions(env.pid)[0]["status"] == "error"


# ---------------------------------------------------------------- the service
async def test_rate_limits_are_retried_and_then_the_run_waits_for_you(env):
    err = ModelError("slow down", "rate_limit", 0.01)
    h = await env.begin([err] * 6 + [good()])
    r = await h.until("paused", "rate_limit")
    for _ in range(300):
        if r["until"] is None and r["detail"] == "slow down":
            break
        await asyncio.sleep(0.01)
        r = h.run
    assert r["detail"] == "slow down" and r["until"] is None, "after five tries it waits for you"
    pauses = [e for e in env.m.store.events(env.pid, r["id"]) if e["kind"] == "pause"]
    assert len(pauses) == 6 and [p["seconds"] for p in pauses[:5]] == [0.01] * 5 and pauses[0]["text"] == "The provider is limiting requests" and pauses[5]["seconds"] is None
    h.inbox.answers.put_nowait({"resume": True, "key": None})
    r = await h.end()
    assert r["outcome"] == "passed" and r["usage"]["turns"] == 1, "failed answers are not turns"


async def test_a_pause_sets_the_time_it_ends(env):
    h = await env.begin([ModelError("busy", "server", 0.3), good()])
    r = await h.until("paused", "server")
    assert r["until"] and r["detail"] == "The provider has a problem"
    assert (await h.end())["outcome"] == "passed"


async def test_a_wrong_key_pauses_until_a_new_one_is_given(env):
    h = await env.begin([ModelError("The provider does not accept the key: bad", "auth"), good()], key="old-key")
    r = await h.until("paused", "auth")
    assert "does not accept the key" in r["detail"]
    h.inbox.answers.put_nowait({"resume": True, "key": "new-key"})
    r = await h.end()
    assert r["outcome"] == "passed" and env.plan.keys == ["old-key", "new-key"]
    assert len(env.plan.seen) == 1, "the new adapter got the history and was not told the first message again"


async def test_without_a_retry_rule_a_service_error_ends_the_run(env):
    env.project(setup=env.setup("no retry", off=["pause-and-retry"]))
    r = await env.go(ModelError("The provider has a problem (500): down", "server"))
    assert (r["status"], r["outcome"]) == ("stopped", "service") and "down" in r["detail"]


# ---------------------------------------------------------------- a conversation that gets too long
def tiny(env):
    env.m.settings.set("custom_models", [{"key": "tiny", "title": "Tiny", "provider": "anthropic", "model": "x", "context": 1000, "price": {"input": 1, "output": 1}}])
    env.project(model="tiny")


async def test_a_nearly_full_conversation_starts_again_with_a_summary(env):
    tiny(env)
    r = await env.go([T(put(n=1), submit("first try"), usage=(800, 100)), good()])
    t2 = env.m.store.turns(env.pid, r["id"])[1]
    assert t2["restart"] and len(t2["sent"]) == 1
    text = t2["sent"][0]["text"]
    assert "# Task: A test" in text and "# Where you are" in text and "- version 1: first try (fail)" in text and "The last report:" in text and '"n": 1' in text
    assert "restart" in env.kinds() and r["outcome"] == "passed"
    assert env.plan.seen[-1][1] == text, "the model got the summary instead of the plain message"


async def test_a_run_goes_on_after_a_break_that_follows_a_restart(env, monkeypatch):
    tiny(env)
    h = await env.begin([T(put(n=1), submit("first try"), usage=(800, 100)), T(put(n=2), submit("second"), usage=(100, 10))], good())
    done = []
    orig = AgentRun._calls

    async def close_once(self, turn):
        if self.turn == 3 and not done:
            done.append(1)
            raise Closed
        return await orig(self, turn)
    monkeypatch.setattr(AgentRun, "_calls", close_once)
    r = await h.end()
    assert r["status"] == "paused" and env.m.store.turns(env.pid, r["id"])[1]["restart"]
    r = await env.again(r).end()
    assert r["outcome"] == "passed" and [v["n"] for v in env.versions()] == [1, 2, 3]


# ---------------------------------------------------------------- continuing after a break
async def last_design(env, project) -> dict:
    v = env.m.store.versions(project)[-1]
    return env.m.store.design(project, v["run"], v["n"])


@pytest.mark.parametrize("point", ["before_reply", "after_reply", "after_tools", "between_turns"])
async def test_a_run_goes_on_after_a_break_and_ends_with_the_same_design(env, monkeypatch, point):
    ref = await env.go(bad(1), bad(2), good(), project=env.project("Reference"))
    want = await last_design(env, "reference")
    flag = {"n": 0}
    orig_calls, orig_before = AgentRun._calls, AgentRun._before

    async def calls(self, turn):
        if point == "after_reply" and self.turn == 2 and not flag["n"]:
            flag["n"] = 1
            raise Closed
        out = await orig_calls(self, turn)
        if point == "after_tools" and self.turn == 2 and not flag["n"]:
            flag["n"] = 1
            raise Closed
        return out

    async def before(self, text, results):
        if point == "between_turns" and self.turn == 2 and not flag["n"]:
            flag["n"] = 1
            raise Closed
        return await orig_before(self, text, results)

    async def hang(adapter):
        if not flag["n"]:
            flag["n"] = 1
            adapter.plan.inbox.closed.set()
            await asyncio.sleep(30)
        return bad(2)
    monkeypatch.setattr(AgentRun, "_calls", calls)
    monkeypatch.setattr(AgentRun, "_before", before)
    h = await env.begin(bad(1), hang if point == "before_reply" else bad(2), good(), project=env.project("Broken"))
    r = await h.end()
    assert (r["status"], r["outcome"]) == ("paused", "closed") and flag["n"] == 1, "the break happened"
    r = await env.again(r).end()
    assert (r["status"], r["outcome"]) == ("passed", "passed") and "resume" in env.kinds(r)
    assert {**await last_design(env, "broken"), "name": ""} == {**want, "name": ""}
    vs = env.m.store.versions("broken")
    assert [v["n"] for v in vs] == [1, 2, 3] and [v["status"] for v in vs] == ["fail", "fail", "pass"], "no version twice, none missing"
    assert len(list(env.m.store.run_dir("broken", r["id"]).glob("v*"))) == 3
    assert [v["summary"] for v in vs] == [v["summary"] for v in env.m.store.versions("reference")]
    assert r["usage"]["turns"] == ref["usage"]["turns"] == 3 and r["usage"]["versions"] == 3 and r["usage"]["tool_calls"] == 6
    turns = env.m.store.turns("broken", r["id"])
    assert [t["n"] for t in turns] == [1, 2, 3] and turns[1]["results"], "the broken turn was written again in full"


async def test_the_history_is_rebuilt_from_the_files(env):
    h = await env.begin(bad(1), bad(2), good())
    r = await h.end()
    rebuilt = []
    for t in env.m.store.turns(env.pid, r["id"]):
        rebuilt += [*t["sent"], *t.get("got", [])]
    assert rebuilt == h.agent.adapter.history


# ---------------------------------------------------------------- continuing from a version, forking, drafts
async def test_a_run_can_continue_from_a_version_with_the_users_words(env):
    r0 = await env.go(bad(1), good())
    env.plan = Plan([])
    parent = {"run": r0["id"], "n": 2}
    r = await env.go(T(submit("no change")), T(put(n=5), submit("wider")), parent=parent, feedback="make it wider")
    first = env.plan.seen[0][1]
    assert "You continue from version 2" in first and '"passed": true' in first and "The user asks: make it wider" in first
    assert "exactly the same as the last version" in env.plan.seen[1][0][0].content, "the design of the version it continues from is not a new version"
    own = env.versions(run=r["id"])
    assert own[0]["parent"] == parent and own[0]["n"] == 3 and env.m.store.design(env.pid, r["id"], 3)["params"]["n"] == 5
    assert r["parent"] == parent and r["feedback"] == "make it wider" and r["outcome"] == "passed"


async def test_the_draft_of_a_project_is_the_start_of_a_run(env):
    pid = env.project()
    env.m.store.save_draft(pid, {"design": {"name": "mine", "params": {"ok": 1, "n": 7}}, "base": None})
    h = await env.begin(T(submit("as it is")), use_draft=True)
    r = await h.end()
    assert h.agent.ctx.draft["params"]["n"] == 7 and env.m.store.draft(pid) is None
    assert r["draft"]["params"]["n"] == 7 and env.versions()[0]["status"] == "pass" and r["outcome"] == "passed"


async def test_a_fork_goes_on_from_an_earlier_turn_with_the_old_modules(env):
    a = await env.go(bad(1), bad(2), good())
    env.plan = Plan([None, good()])
    run = await env.m.start(env.pid, fork={"run": a["id"], "turn": 1}, feedback="try a wider link")
    assert run["fork"] == {"run": a["id"], "turn": 1, "versions": 1} and run["snapshot"] == a["snapshot"]
    assert [t["n"] for t in env.m.store.turns(env.pid, run["id"])] == [1] and env.launched[-1][1] == "try a wider link"
    b = await env.again(run).end()
    assert env.plan.seen[0][1] == "The user says: try a wider link" and env.plan.seen[0][0][0].content.startswith("{"), "the answers of turn 1 are repeated to the model"
    assert (b["status"], b["outcome"]) == ("passed", "passed") and b["usage"]["versions"] == 2 and b["usage"]["turns"] == 2
    own = env.versions(run=b["id"])
    assert [v["n"] for v in own] == [4] and own[0]["parent"] == {"run": a["id"], "n": 1}, "numbers go on counting over the whole project"
    assert "resume" in env.kinds(b)
    with pytest.raises(ValueError, match="cannot be continued"):
        await env.m.start(env.pid, fork={"run": a["id"], "turn": 9})


async def test_pictures_go_with_the_first_message(env):
    pid = env.project()
    (env.m.store.dir(pid) / "files").mkdir()
    (env.m.store.dir(pid) / "files" / "sketch.png").write_bytes(b"\x89PNG")
    (env.m.store.dir(pid) / "files" / "notes.txt").write_text("x", encoding="utf-8")
    r = await env.go(good())
    assert env.plan.files == [["sketch.png"]] and env.m.store.events(pid, r["id"])[0]["files"] == ["sketch.png"]


# ---------------------------------------------------------------- small functions
def test_attachments_take_pictures_and_pdfs_only(tmp_path):
    for n, size in (("a.PNG", 3), ("b.jpg", 3), ("c.pdf", 3), ("d.txt", 3), ("e.png", 12_000_001)):
        (tmp_path / n).write_bytes(b"x" * size)
    got = attachments(tmp_path)
    assert [(a.name, a.media_type) for a in got] == [("a.PNG", "image/png"), ("b.jpg", "image/jpeg"), ("c.pdf", "application/pdf")] and got[0].data == "eHh4"
    assert attachments(tmp_path / "missing") == []


def test_key_numbers_and_goal_rows():
    rep = [{"status": "pass", "title": "Print", "metrics": {"mass_g": 31.04, "minutes": 70, "other": 1}, "items": []},
           {"status": "fail", "title": "Goals", "metrics": {"goals": [{"x": 1}]}, "items": [{"level": "warn", "message": "meh"}, {"level": "fail", "message": "Too short", "tr": {"message": {"k": "Too {}", "a": ["short"]}}}]}]
    assert key_numbers(rep) == {"mass_g": 31.04, "minutes": 70.0, "failed": "Goals", "why": "Too short", "tr": {"why": {"k": "Too {}", "a": ["short"]}}}
    assert goal_rows(rep) == [{"x": 1}] and goal_rows([]) == [] and key_numbers([]) == {}


def test_brief_leaves_out_the_big_parts_of_a_run():
    r = {"id": "x", "project": "p", "task": {"big": 1}, "snapshot": {"big": 1}, "entry": {"adapter": "a"}, "status": "running", "usage": {"turns": 1}, "limits": {"turns": 5}, "fork": None}
    assert brief(r) == {"id": "x", "project": "p", "status": "running", "usage": {"turns": 1}, "limits": {"turns": 5}, "fork": None}


def test_long_tool_results_are_cut_and_say_what_to_do():
    from autorobot.core.calls import shorten
    assert shorten("short", "get_design") == "short"
    out = shorten("x" * 30_000, "get_design", 24_000)
    assert out.startswith("x" * 24_000) and "6000 of 30000 characters left out. Ask for single parts" in out
    assert "Narrow the search" in shorten("x" * 50, "library_search", 10) and "Ask for less" in shorten("x" * 50, "anything", 10)
