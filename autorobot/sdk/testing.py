"""For tests inside a module. The app runs every test_*.py of a module before it uses an edited copy.

    from autorobot.sdk.testing import sample

    def test_light_enough():
        assert sample("swing-link").check("my_check", max_grams=1000).status == "pass"
"""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
from typing import Any

from . import ActionContext, ActionResult, Context, Decision, LoopContext, PromptContext, Report, ToolContext, check_fields, go
from ..paths import ROOT

current: Any = None             # (manifest, Loaded) of the module under test, set by autorobot.core.modtest


def samples() -> list[str]:
    return sorted(f.stem for f in (ROOT / "tasks" / "samples").glob("*.json"))


def _settings(given: dict) -> dict:
    m = current[0]
    unknown = set(given) - set(m.settings)
    if unknown:
        raise AssertionError(f"The module has no setting {', '.join(sorted(unknown))}")
    return {k: s.default for k, s in m.settings.items()} | given


def _find(kind: str, id: str, key: str = "id") -> Any:
    xs = getattr(current[1], kind)
    x = next((x for x in xs if getattr(x, key) == id), None)
    if x is None:
        raise AssertionError(f"The module has no {kind.rstrip('s')} called {id}. It has: {', '.join(getattr(x, key) for x in xs) or 'none'}")
    return x


class Sample:
    """A finished design that passes every built-in check. Change `design`, `task` or `rules` to make it fail."""

    def __init__(self, name: str):
        from ..printers import load, rules
        d = json.loads((ROOT / "tasks" / "samples" / f"{name}.json").read_text(encoding="utf-8"))
        self.design, self.task = d["design"], d["task"]
        self.printer = load("bambu-x1c_0.4mm_pla")
        self.rules = rules(self.printer)
        self.extra: dict = {}

    def check(self, id: str, **settings) -> Report:
        return _find("checks", id).fn(Context(self.design, self.task, self.rules, Path(tempfile.mkdtemp()), _settings(settings), self.extra))

    def tool(self, name: str, settings: dict | None = None, **args) -> Any:
        """Call a tool on a copy of the design. The changed draft is in `self.draft`."""
        self.draft = copy.deepcopy(self.design)
        return _find("tools", name, "name").fn(ToolContext(self.draft, self.task, self.rules, _settings(settings or {}), self.printer), **args)

    def context(self, id: str, **settings) -> str:
        return _find("context", id).fn(PromptContext(self.task, self.rules, {"usd_per_run": 3, "versions": 12, "turns": 100, "minutes": 45, "output_tokens": 200_000}, _settings(settings), self.printer))

    def action(self, id: str, values: dict | None = None, **settings) -> ActionResult:
        a = _find("actions", id)
        ctx = ActionContext({"run": "sample", "seq": 1, "summary": ""}, self.design, self.task, self.rules, Path(tempfile.mkdtemp()), lambda text: None, _settings(settings), self.printer)
        r = a.fn(ctx, check_fields(a, values or {}))
        for f in r.files:
            assert (ctx.dir / f).exists(), f"The action names {f}, but did not write it"
        return r


def sample(name: str) -> Sample:
    return Sample(name)


def loop(event: str, passed: bool | None = None, checked: bool = True, called_tools: bool = True, text: str = "", error: Any = None, attempt: int = 0, limits: dict | None = None,
         memory: dict | None = None, next_turn_usd: float | None = None, **rest) -> Decision:
    """Run the module's rules for one event. Counts are given by name: versions, turns, seconds, usd, output_tokens. Other names are settings."""
    counts = {"turns": 0, "versions": 0, "seconds": 0.0, "output_tokens": 0, "usd": 0.0}
    counts |= {k: rest.pop(k) for k in list(rest) if k in counts}
    lim = {"usd_per_run": 3.0, "versions": 12, "turns": 100, "minutes": 45, "output_tokens": 200_000} | (limits or {})
    for h in current[1].hooks:
        if h.event == event:
            d = h.fn(LoopContext(lim, counts, _settings(rest), passed, checked, called_tools, False, text, error, attempt, next_turn_usd, memory if memory is not None else {}))
            if d and d.kind != "go":
                return d
    return go

