"""Design intermediate representation (IR). Modules exchange design information only through it.

Conventions
- Length mm, angle deg, mass g; each part has its own arbitrary coordinate system, the world frame has Z up.
- Anywhere a number is written, an expression string works too, e.g. "link_len/2 + 3"; variables come from params.
- Interface frame: origin on the mating face, z axis pointing out of the part, x axis fixes the orientation.
  When two interfaces mate, origins coincide, z axes oppose, x axes align (then rotate by angle about the z axis of a).
- At joint angle 0 the x axes of both sides align; positive is counter-clockwise about the z axis of a.
"""
from __future__ import annotations

import ast
import math
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from .msg import msg

Num = Union[float, int, str]
Vec3 = list[Num]


class IRError(ValueError):
    """The IR has a problem. "where" points at the exact location, for the report."""

    def __init__(self, message: str, where: dict | None = None):
        super().__init__(message)
        self.message = message
        self.where = where or {}


# ---------------------------------------------------------------- expressions
_FUNCS = {
    "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
    "tan": lambda d: math.tan(math.radians(d)), "sqrt": math.sqrt, "abs": abs, "min": min, "max": max,
}
_OPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b, ast.Pow: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b,
}


def evaluate(expr: Num, env: dict[str, float]) -> float:
    """Safe evaluation: only the four operations, power, a few functions and known parameter names. Trig functions use degrees."""
    if isinstance(expr, bool):
        raise IRError(msg("Expected a number, got the boolean {}", expr))
    if isinstance(expr, (int, float)):
        v = float(expr)
    else:
        if len(expr) > 200:
            raise IRError("The expression is too long")
        try:
            tree = ast.parse(expr.strip(), mode="eval")
        except SyntaxError as e:
            raise IRError(msg("Invalid expression: {}", repr(expr))) from e

        def ev(n: ast.AST) -> float:
            if isinstance(n, ast.Expression):
                return ev(n.body)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
                return float(n.value)
            if isinstance(n, ast.Name):
                if n.id == "pi":
                    return math.pi
                if n.id not in env:
                    raise IRError(msg("Expression {} uses parameter {}, which is not defined", repr(expr), repr(n.id)))
                return env[n.id]
            if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
                return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
            if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
                a, b = ev(n.left), ev(n.right)
                if isinstance(n.op, ast.Pow) and (abs(b) > 8 or abs(a) > 1e6):
                    raise IRError(msg("The power in expression {} is too large", repr(expr)))
                return _OPS[type(n.op)](a, b)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
                return float(_FUNCS[n.func.id](*[ev(a) for a in n.args]))
            raise IRError(msg("Expression {} contains unsupported syntax", repr(expr)))

        try:
            v = ev(tree)
        except (ZeroDivisionError, OverflowError, TypeError, ValueError) as e:
            if isinstance(e, IRError):
                raise
            raise IRError(msg("Cannot evaluate expression {}: {}", repr(expr), e)) from e
        if isinstance(v, complex):
            raise IRError(msg("Expression {} gives a complex number", repr(expr)))
    if not math.isfinite(v):
        raise IRError(msg("The result of expression {} is not finite", repr(expr)))
    return v


# ---------------------------------------------------------------- structure
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FrameSpec(Strict):
    at: Vec3 = Field(default_factory=lambda: [0, 0, 0], min_length=3, max_length=3)
    z: Vec3 = Field(default_factory=lambda: [0, 0, 1], min_length=3, max_length=3)
    x: Optional[Vec3] = Field(default=None, min_length=3, max_length=3)


class Feature(Strict):
    """One modelling feature. Local frame: origin at `at`, z is the feature axis, x fixes the orientation; may also be frame=<interface name>."""

    id: str
    op: Literal["add", "cut"] = "add"
    shape: Literal["box", "cylinder", "plate", "bar", "hole", "mount"]
    frame: Optional[str] = None
    at: Vec3 = Field(default_factory=lambda: [0, 0, 0], min_length=3, max_length=3)
    z: Vec3 = Field(default_factory=lambda: [0, 0, 1], min_length=3, max_length=3)
    x: Optional[Vec3] = Field(default=None, min_length=3, max_length=3)
    size: Optional[Vec3] = Field(default=None, min_length=3, max_length=3)   # box / plate
    r: Optional[Num] = None                                                  # plate corner radius
    d: Optional[Num] = None                                                  # cylinder / hole
    h: Optional[Num] = None                                                  # cylinder
    length: Optional[Num] = None                                             # bar: distance between the two end centres
    width: Optional[Num] = None                                              # bar
    thickness: Optional[Num] = None                                          # bar
    depth: Optional[Num] = None                                              # hole / mount: from `at` towards -z
    fit: Literal["exact", "slide", "press", "screw_clear", "screw_tap", "insert"] = "exact"
    screw: Optional[str] = None                                              # M2 / M2.5 / M3
    target: Optional[str] = Field(default=None, alias="for")                 # mount: library entry:interface

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _need(self) -> "Feature":
        need = {
            "box": ["size"], "plate": ["size"], "cylinder": ["d", "h"],
            "bar": ["length", "width", "thickness"], "hole": ["depth"], "mount": ["target", "depth"],
        }[self.shape]
        missing = [("for" if n == "target" else n) for n in need if getattr(self, n) is None]
        if missing:
            raise ValueError(msg("Feature {} ({}) is missing {}", self.id, self.shape, ', '.join(missing)))
        if self.shape in ("hole", "mount"):
            self.op = "cut"
        if self.shape == "hole":
            if self.fit in ("screw_clear", "screw_tap", "insert"):
                if not self.screw:
                    raise ValueError(msg("Feature {}: fit={} needs a screw, e.g. M2.5", self.id, self.fit))
            elif self.d is None:
                raise ValueError(msg("Feature {}: hole needs a diameter d", self.id))
        return self


class PrintHint(Strict):
    up: Literal["auto", "+x", "-x", "+y", "-y", "+z", "-z"] = "auto"


class Shape(Strict):
    """A part drawn by a script in a design tool. The solid is kept as a mesh under its hash, so a version always rebuilds from the same bytes."""
    tool: str                                   # kernel, fusion, ...
    script: str
    mesh: str = Field(pattern=r"^[0-9a-f]{64}$")


class Part(Strict):
    """A printed part: a list of features, or a shape that a script made in a design tool."""
    title: str = ""
    features: list[Feature] = Field(default_factory=list)
    shape: Optional[Shape] = None
    interfaces: dict[str, FrameSpec] = Field(default_factory=dict)
    print: PrintHint = Field(default_factory=PrintHint)

    @field_validator("features")
    @classmethod
    def _unique(cls, v: list[Feature]) -> list[Feature]:
        ids = [f.id for f in v]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(msg("Duplicate feature ID: {}", ', '.join(sorted(dup))))
        if v and v[0].op != "add":
            raise ValueError("The first feature must be add")
        return v

    @model_validator(mode="after")
    def _one_source(self) -> "Part":
        if bool(self.features) == bool(self.shape):
            raise ValueError("A part needs features or a shape made by a script, and not both")
        return self


class Instance(Strict):
    part: Optional[str] = None   # id of a self-drawn part
    lib: Optional[str] = None    # standard library id

    @model_validator(mode="after")
    def _one(self) -> "Instance":
        if bool(self.part) == bool(self.lib):
            raise ValueError("An instance must have either part or lib, not both")
        return self


class Connection(Strict):
    type: Literal["fixed", "revolute"]
    a: str                                  # "instance.interface"
    b: str
    angle: Num = 0                          # mounting angle about the z axis of a
    gap: Num = 0                            # gap left along the z axis of a
    limits: Optional[list[Num]] = Field(default=None, min_length=2, max_length=2)
    actuator: Optional[str] = None          # servo instance that drives it; if absent the joint is passive
    guess: Num = 0                          # initial guess angle of a passive joint, used by the closed-chain solver

    @field_validator("a", "b")
    @classmethod
    def _ref(cls, v: str) -> str:
        if v.count(".") != 1:
            raise ValueError(msg("An interface reference must look like 'instance.interface', got {}", repr(v)))
        return v


class Motion(Strict):
    """Target trajectory of each active joint: [[time s, angle deg], ...], smoothly interpolated in between."""

    duration: float = Field(gt=0, le=60)
    tracks: dict[str, list[list[float]]] = Field(default_factory=dict)
    plan: Optional[dict[str, Any]] = None       # what plan_motion was asked for, so the tracks can be solved again


class Design(Strict):
    name: str = "untitled"
    params: dict[str, Num] = Field(default_factory=dict)
    parts: dict[str, Part] = Field(default_factory=dict)
    instances: dict[str, Instance] = Field(default_factory=dict)
    connections: dict[str, Connection] = Field(default_factory=dict)
    motion: Optional[Motion] = None

    def env(self) -> dict[str, float]:
        """Evaluate the parameters one by one in dependency order."""
        out: dict[str, float] = {}
        todo = dict(self.params)
        for _ in range(len(todo) + 1):
            if not todo:
                return out
            progressed = False
            last: IRError | None = None
            for k, e in list(todo.items()):
                try:
                    out[k] = evaluate(e, out)
                except IRError as err:
                    last = err
                    continue
                del todo[k]
                progressed = True
            if not progressed:
                raise IRError(msg("Cannot evaluate parameter {}: {}", ', '.join(todo), last), {"params": list(todo)})
        return out

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_defaults=True)


def split_ref(ref: str) -> tuple[str, str]:
    inst, iface = ref.split(".", 1)
    return inst, iface
