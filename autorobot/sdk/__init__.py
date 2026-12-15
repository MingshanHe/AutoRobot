"""Everything a module may import.

A module is a folder with module.yaml and Python files. Functions are registered with the decorators below:

    @tool           the model can call it. Tools change only the draft
    @check          runs on every submitted version, in its own process. The model sees only the report
    @context        text that the model reads at the start of a run
    @hook           decides when a run goes on, asks, pauses or stops
    @action         a button for the user after a design has passed

This interface is API version 1. Functions get a context object as their first argument; ctx.settings holds the module's own settings.
Texts that the user sees should be written with msg("Part {} is too thin", name), so they can be translated.
"""
from __future__ import annotations

import inspect
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from jsonschema import Draft202012Validator

from ..ir import Design, IRError, split_ref
from ..msg import Msg, msg

API = 1
PLACES = {
    "design": ("Design format", "Cannot start without one."),
    "context": ("Context", "The model only sees your message."),
    "loop": ("Loop", "Runs one turn, then stops."),
    "checks": ("Checks", "Results are marked Not checked."),
    "after": ("After a pass", "Designs are only saved."),
}
# Checks run level by level. When one level fails, the next ones are skipped.
STAGES: list[tuple[str, str]] = [("structure", "Structure"), ("geometry", "Geometry"), ("assembly", "Assembly"), ("print", "Printable"), ("sim", "Simulation"),
                                 ("fusion", "Fusion"), ("made", "Printed")]
STAGE_INDEX = {s: i for i, (s, _) in enumerate(STAGES)}
AUTO_STAGES = ["structure", "geometry", "assembly", "print", "sim"]         # decide whether a design passes
LATER_STAGES = ["fusion", "made"]                                           # only recorded on the version

_pending: list[Any] = []


def _drain() -> list[Any]:
    out = list(_pending)
    _pending.clear()
    return out


class ToolError(Exception):
    """The tool refuses, or the arguments are wrong. The text goes back to the model."""


class ActionError(Exception):
    """The action was not done. The text is shown to the user."""


# ---------------------------------------------------------------- tools
@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable
    module: str = ""
    seconds: float = 60

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "schema": self.schema}


def tool(name: str, description: str, properties: dict | None = None, required: list[str] | None = None, seconds: float = 60):
    """Offer a function to the model. `properties` is JSON Schema for its arguments."""
    schema = {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}
    Draft202012Validator.check_schema(schema)

    def deco(fn):
        _pending.append(Tool(name, " ".join(description.split()), schema, fn, seconds=seconds))
        return fn
    return deco


@dataclass
class ToolContext:
    """What a tool can reach. `draft` is a plain dict that the tool edits. Checks are not in this process."""
    draft: dict
    task: dict
    rules: dict[str, Any]
    settings: dict = field(default_factory=dict)
    printer: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)            # kept between calls of one run, for your own use


# ---------------------------------------------------------------- checks
@dataclass
class Item:
    """One line of a report. level: fail, warn or info."""
    level: str
    message: str
    where: dict[str, Any] = field(default_factory=dict)
    measured: float | None = None
    limit: float | None = None
    unit: str = ""
    suggest: str = ""
    goal: int | None = None         # index of the goal it belongs to


@dataclass
class Report:
    items: list[Item] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    skip: str = ""                  # not empty: the check does not apply, and why

    def fail(self, message: str, **kw) -> None:
        self.items.append(Item("fail", message, **kw))

    def warn(self, message: str, **kw) -> None:
        self.items.append(Item("warn", message, **kw))

    def info(self, message: str, **kw) -> None:
        self.items.append(Item("info", message, **kw))

    @property
    def status(self) -> str:
        if self.skip:
            return "skip"
        lv = {i.level for i in self.items}
        return "fail" if "fail" in lv else "warn" if "warn" in lv else "pass"


@dataclass
class Check:
    id: str
    stage: str
    title: str
    fn: Callable[["Context"], Report]
    module: str = ""


def check(id: str, stage: str, title: str):
    if stage not in STAGE_INDEX:
        raise ValueError(msg("No such stage: {}", stage))

    def deco(fn):
        _pending.append(Check(id, stage, title, fn))
        return fn
    return deco


@dataclass
class Context:
    """What a check can read. The model controls only the design. Goals, rules and limits come from the user.

    The assembly and the simulation are worked out once and shared by all checks of a version.
    """
    raw: dict
    task: dict
    rules: dict[str, Any]
    out: Path
    settings: dict = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)         # data from actions: Fusion, print results, measurements
    shared: dict[str, Any] = field(default_factory=dict)

    def _once(self, key: str, make: Callable[[], Any]) -> Any:
        if key not in self.shared:
            self.shared[key] = make()
        return self.shared[key]

    @property
    def design(self) -> Design:
        return self._once("design", lambda: Design.model_validate(self.raw))

    @property
    def resolved(self) -> dict:
        """The task with the real instance names of this design in `contract` and `payload`."""
        from ..goals import resolve
        return self._once("resolved", lambda: resolve(self.design, self.task))

    @property
    def contract(self) -> dict[str, str]:
        return self.resolved["contract"]

    @property
    def asm(self):
        """The assembled robot: bodies, joints, poses, overlaps."""
        from ..geometry.assembly import Assembly
        return self._once("asm", lambda: Assembly(self.design, self.rules, ground=self.contract["ground"]))

    @property
    def home_pose(self):
        return self._once("home_pose", lambda: self.asm.fk(self.asm.home()))

    @property
    def sim(self):
        """The simulated motion."""
        from ..sim import simulate
        return self._once("sim", lambda: simulate(self.asm, self.rules, self.resolved["payload"]))

    @property
    def parts(self) -> dict[str, Any]:
        """Printed parts by name, as solids with .bbox, .frames and .holes."""
        return self.asm.parts

    @property
    def total_mass_g(self) -> float:
        from ..geometry.mass import printed_mass
        return sum(printed_mass(b, self.rules)["mass_g"] for b in self.asm.bodies.values())


# ---------------------------------------------------------------- context
@dataclass
class ContextPiece:
    id: str
    title: str
    fn: Callable[["PromptContext"], str]
    where: Literal["system", "first"] = "system"
    module: str = ""


def context(id: str, title: str, where: Literal["system", "first"] = "system"):
    """Text for the model. `system` is the same for every run with these settings, `first` depends on the project."""
    def deco(fn):
        _pending.append(ContextPiece(id, title, fn, where))
        return fn
    return deco


@dataclass
class PromptContext:
    task: dict
    rules: dict[str, Any]
    limits: dict
    settings: dict = field(default_factory=dict)
    printer: dict = field(default_factory=dict)
    parent: dict | None = None          # the version that this run continues from
    feedback: str = ""                  # what the user asked for this time


# ---------------------------------------------------------------- loop
EVENTS = ("before_turn", "after_turn", "after_version", "on_error")


@dataclass
class Decision:
    """What happens next. The strongest one wins: stop, then ask, then pause, then go."""
    kind: Literal["go", "ask", "pause", "stop"] = "go"
    text: str = ""
    outcome: str = ""                                   # for stop: passed, budget, gave_up, stopped
    options: list[str] = field(default_factory=list)    # for ask: ready-made answers
    seconds: float | None = None                        # for pause: try again after this long
    reason: str = ""                                    # short machine name: versions, cost, rate_limit ...


go = Decision()


def remind(text: str) -> Decision:
    """Go on, and tell the model this."""
    return Decision("go", text)


def ask(text: str, options: list[str] | None = None, reason: str = "") -> Decision:
    return Decision("ask", text, options=options or [], reason=reason)


def pause(text: str, seconds: float | None = None, reason: str = "") -> Decision:
    return Decision("pause", text, seconds=seconds, reason=reason)


def stop(text: str, outcome: str = "stopped") -> Decision:
    return Decision("stop", text, outcome)


@dataclass
class Hook:
    event: str
    fn: Callable[["LoopContext"], Decision | None]
    module: str = ""


def hook(event: str):
    if event not in EVENTS:
        raise ValueError(f"No such loop event: {event}")

    def deco(fn):
        _pending.append(Hook(event, fn))
        return fn
    return deco


@dataclass
class LoopContext:
    limits: dict                        # usd_per_run, versions, turns, minutes, output_tokens
    counts: dict                        # turns, versions, seconds, output_tokens, usd (None when the price is unknown)
    settings: dict = field(default_factory=dict)
    passed: bool | None = None          # after_version: did every check pass
    checked: bool = True                # after_version: False when no check was switched on
    called_tools: bool = True           # after_turn: False when the model only answered with text
    submitted: bool = False             # after_turn: True when this turn submitted a version
    text: str = ""                      # after_turn: what the model said
    error: Any = None                   # on_error: ModelError with .kind and .retry_after
    attempt: int = 0                    # on_error: how often this turn has failed
    next_turn_usd: float | None = None  # before_turn: what a useful next turn costs at least, or None when no price is known
    memory: dict = field(default_factory=dict)              # kept for the whole run, also after a restart


# ---------------------------------------------------------------- actions
@dataclass
class Field:
    id: str
    title: str
    type: Literal["text", "number", "bool", "choice", "file"] = "text"
    default: Any = None
    options: list[str] | None = None
    help: str = ""
    required: bool = False


@dataclass
class Action:
    id: str
    title: str
    description: str
    fields: list[Field]
    stage: str                      # check this stage again afterwards
    needs_pass: bool
    fn: Callable
    exclusive: str = ""             # only one action at a time may use this program
    module: str = ""

    def describe(self) -> dict:
        d = asdict(self) | {"key": f"{self.module}.{self.id}"}
        d.pop("fn")
        return d


def action(id: str, title: str, description: str, fields: list[Field] | None = None, stage: str = "", needs_pass: bool = False, exclusive: str = ""):
    if stage and stage not in STAGE_INDEX:
        raise ValueError(msg("No such stage: {}", stage))

    def deco(fn):
        _pending.append(Action(id, title, " ".join(description.split()), fields or [], stage, needs_pass, fn, exclusive))
        return fn
    return deco


@dataclass
class ActionContext:
    version: dict                           # {run, seq, summary}
    design: dict
    task: dict
    rules: dict[str, Any]
    dir: Path                               # files of this version
    say: Callable[[str], None]              # report progress
    settings: dict = field(default_factory=dict)
    printer: dict = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    language: str = "en"


@dataclass
class ActionResult:
    message: str
    files: list[str] = field(default_factory=list)          # relative to the version folder
    extra: dict[str, Any] = field(default_factory=dict)     # data for later checks


def check_fields(a: Action, values: dict) -> dict:
    out = {}
    unknown = set(values) - {f.id for f in a.fields}
    if unknown:
        raise ActionError(msg("No such fields: {}", ", ".join(sorted(unknown))))
    for f in a.fields:
        v = values.get(f.id, f.default)
        if v in (None, ""):
            if f.required:
                raise ActionError(msg("Fill in “{}”", f.title))
            out[f.id] = None
            continue
        try:
            v = float(v) if f.type == "number" else bool(v) if f.type == "bool" else str(v)
        except (TypeError, ValueError) as e:
            raise ActionError(msg("“{}” must be a number", f.title)) from e
        if f.type == "choice" and v not in (f.options or []):
            raise ActionError(msg("“{}” has no option {}", f.title, v))
        out[f.id] = v
    return out


def _is_module_function(x: Any) -> bool:
    return inspect.isfunction(x) or inspect.isclass(x)


__all__ = ["API", "AUTO_STAGES", "Action", "ActionContext", "ActionError", "ActionResult", "Check", "Context", "Decision", "Design", "Field", "IRError", "Item",
           "LATER_STAGES", "LoopContext", "Msg", "PLACES", "PromptContext", "Report", "STAGES", "STAGE_INDEX", "Tool", "ToolContext", "ToolError",
           "action", "ask", "check", "check_fields", "context", "go", "hook", "msg", "pause", "remind", "split_ref", "stop", "tool"]
