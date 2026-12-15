"""Standard library: things a design can use directly, in three kinds.

  standard    standard parts: bought by standard and size, any supplier will do. Screws, nuts, bearings, pins.
  hardware    hardware library: bought by model, with electrical or simulation parameters. Servos, motors, boards, sensors, power supplies.
  mechanical  mechanical library: structural and transmission parts. Either bought, or printable templates whose parameters you can change.

Built-in entries live in modules/library/parts/, the user's own in ~/.autorobot/library/, one YAML per entry.
When a user entry and a built-in one share an id, the user's wins, so you can override a built-in estimate with your own measurement.

An entry can be written in three ways:
  spec only                 screws, nuts: not placed in the assembly on their own; holes and screw length are derived from them
  features + interfaces     bought parts: put in the assembly with lib=<id> in a design
  template                  printable template in the mechanical library: copied into a self-drawn part, then follows the print rules
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Literal, Optional

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from .ir import Feature, FrameSpec, Num, Part, Strict
from .msg import error_text, msg
from .paths import ROOT, home_dir, write_atomic

PARTS_DIR = ROOT / "library"

KINDS: dict[str, dict[str, Any]] = {
    "standard": {"title": "Standard parts", "text": "Bought by standard and size. Any maker will do",
                 "categories": {"screw": "Screw", "nut": "Nut", "bearing": "Bearing", "pin": "Pin or shaft", "other": "Other standard part"}},
    "hardware": {"title": "Hardware", "text": "Bought by model, with electrical or simulation data",
                 "categories": {"servo": "Servo", "motor": "Motor", "board": "Controller board", "sensor": "Sensor", "power": "Power supply", "other": "Other hardware"}},
    "mechanical": {"title": "Mechanical", "text": "Structural and transmission parts, bought or printed",
                   "categories": {"link": "Link", "bracket": "Bracket", "spacer": "Standoff", "base": "Base or enclosure", "drive": "Transmission part", "other": "Other mechanical part"}},
}
ACTUATORS = ("servo", "motor")
SCREW_KEYS = {"major_d": "major diameter", "clear_d": "clearance hole", "tap_plastic_d": "pilot hole in plastic", "insert_hole_d": "heat-set insert hole", "head_d": "head diameter"}


class HolePattern(Strict):
    """Screw hole on an interface. Coordinates are in the xy plane of the interface frame."""
    screw: str
    at: list[list[float]] = Field(min_length=1)
    kind: Literal["tapped", "through"] = "tapped"
    max_depth: float = Field(default=0, ge=0)          # tapped: how deep a screw can go in; through: plate thickness here
    center_relief_d: float = Field(default=0, ge=0)    # diameter to keep clear in the centre (servo horn centre screw)

    @field_validator("at")
    @classmethod
    def _xy(cls, v: list[list[float]]) -> list[list[float]]:
        if any(len(p) != 2 for p in v):
            raise ValueError("Screw hole positions must be [x, y]")
        return v


class LibInterface(FrameSpec):
    title: str = ""
    holes: Optional[HolePattern] = None
    rotates: bool = False           # output shaft: parts attached to it rotate


class Sim(Strict):
    """Simulation parameters of a servo or geared motor. The first two are required, the rest fall back to conservative defaults."""
    stall_torque_nm: float = Field(gt=0)
    no_load_rpm: float = Field(gt=0)
    continuous_ratio: float = Field(default=0.2, gt=0, le=1)      # share of stall torque that can be output continuously
    kp_nm_per_rad: Optional[float] = Field(default=None, gt=0)    # position-loop stiffness; if absent, estimated as full torque at 3 deg offset
    armature: float = Field(default=0.001, ge=0)
    frictionloss_nm: float = Field(default=0.0, ge=0)
    calibrated: bool = False


class Source(Strict):
    what: str
    ref: str


class Template(Strict):
    """A printable template: one self-drawn part plus the parameters it uses."""
    params: dict[str, Num] = Field(default_factory=dict)
    part: Part


class LibPart(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$", max_length=80)
    title: str = Field(min_length=1, max_length=80)
    kind: Literal["standard", "hardware", "mechanical"]
    category: str
    features: list[Feature] = Field(default_factory=list)
    template: Optional[Template] = None
    mass_g: Optional[float] = Field(default=None, ge=0)
    color: str = Field(default="#3b3f46", pattern=r"^#[0-9a-fA-F]{6}$")
    interfaces: dict[str, LibInterface] = Field(default_factory=dict)
    sim: Optional[Sim] = None
    electrical: dict[str, Any] = Field(default_factory=dict)
    spec: dict[str, Any] = Field(default_factory=dict)
    dims_source: Literal["official", "measured", "estimate"] = "estimate"
    verified: bool = False          # set to true only after it has been assembled successfully on the real part
    notes: str = ""
    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _derive(cls, d: Any) -> Any:
        """For bearings and pins the spec is enough; shape and interfaces are derived from it."""
        if not isinstance(d, dict) or d.get("features") or d.get("kind") != "standard":
            return d
        s, cat = d.get("spec") or {}, d.get("category")
        try:
            if cat == "bearing":
                bore, outer, h = (float(s[k]) for k in ("bore_d", "outer_d", "width"))
                feats = [{"id": "ring", "shape": "cylinder", "d": outer, "h": h}, {"id": "bore", "shape": "hole", "d": bore, "depth": h, "at": [0, 0, h]}]
            elif cat == "pin":
                h = float(s["length"])
                feats = [{"id": "pin", "shape": "cylinder", "d": float(s["d"]), "h": h}]
            else:
                return d
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError({"bearing": "A bearing needs the sizes bore_d, outer_d and width", "pin": "A pin needs the sizes d and length"}[cat]) from e
        ends = {"face_a": {"title": "End face A", "at": [0, 0, h], "z": [0, 0, 1]}, "face_b": {"title": "End face B", "at": [0, 0, 0], "z": [0, 0, -1]}}
        return {**d, "features": feats, "interfaces": d.get("interfaces") or ends}

    @model_validator(mode="after")
    def _check(self) -> "LibPart":
        cats = KINDS[self.kind]["categories"]
        if self.category not in cats:
            raise ValueError(msg("{} has no category {}. Available: {}", KINDS[self.kind]['title'], repr(self.category), ', '.join(cats)))
        if self.template and (self.kind != "mechanical" or self.features):
            raise ValueError("Only Mechanical entries can have template, and not together with features")
        if self.interfaces and not self.features:
            raise ValueError("An entry with interfaces also needs a shape in features")
        need = [k for k in ("size", *SCREW_KEYS) if not self.spec.get(k)] if self.category == "screw" else \
               [k for k in ("size", "width", "height") if not self.spec.get(k)] if self.category == "nut" else []
        if need:
            raise ValueError(msg("Missing from the size of {}: {}", cats[self.category], ', '.join(need)))
        if self.category in ("screw", "nut"):
            bad = [k for k, v in self.spec.items() if k in (*SCREW_KEYS, "width", "height") and not (isinstance(v, (int, float)) and v > 0)]
            if bad:
                raise ValueError(msg("Size {1} of {0} must be a number greater than 0", cats[self.category], ', '.join(bad)))
        if self.is_actuator:
            if not self.sim:
                raise ValueError(msg("{} needs sim: stall torque stall_torque_nm and no-load speed no_load_rpm", cats[self.category]))
            if not any(i.rotates for i in self.interfaces.values()):
                raise ValueError(msg("{} needs at least one interface that rotates (rotates: true), so parts can be mounted on the output shaft", cats[self.category]))
        elif self.sim:
            raise ValueError("Only servos and motors can have sim")
        return self

    @property
    def is_actuator(self) -> bool:
        return self.kind == "hardware" and self.category in ACTUATORS

    @property
    def guess_density(self) -> float:
        """Density in g/cm3 used when no mass is given: standard parts as steel, everything else as a plastic housing."""
        return 7.8 if self.kind == "standard" else 1.2

    def dump(self) -> dict[str, Any]:
        """For writing YAML: drops default values and any shape that can be derived from the spec."""
        d = self.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        if self.kind == "standard" and self.category in ("bearing", "pin"):
            bare = type(self).model_validate({k: v for k, v in d.items() if k not in ("features", "interfaces")})
            d = {k: v for k, v in d.items() if k not in ("features", "interfaces") or getattr(bare, k) != getattr(self, k)}
            if "features" in d:
                d["interfaces"] = self.model_dump(mode="json", by_alias=True, exclude_defaults=True)["interfaces"]
        return d


# ---------------------------------------------------------------- reading
def user_dir() -> Path:
    return home_dir() / "library"


_WORDS = {"title": "Name", "id": "ID", "mass_g": "Mass", "stall_torque_nm": "Stall torque", "no_load_rpm": "No-load speed", "continuous_ratio": "Continuous torque ratio", "kp_nm_per_rad": "Position stiffness",
          "features": "Shape", "interfaces": "Interfaces", "holes": "Screw holes", "max_depth": "Depth", "center_relief_d": "Centre relief", "at": "Position", "sim": "Simulation parameters", "kind": "Group", "category": "Category"}


def _say(x: dict) -> str:
    t, c, loc = x["type"], x.get("ctx") or {}, x["loc"]
    where = " / ".join(_WORDS.get(str(k), str(k + 1) if isinstance(k, int) else str(k)) for k in loc if k not in ("float", "int", "str"))
    n = f"{next(iter(c.values())):g}" if t.startswith(("greater_than", "less_than")) else ""
    if loc == ("id",) and t != "missing":
        text = "must look like my/name: lowercase letters, digits and . _ - only, with one / in the middle"
    elif t in ("missing", "string_too_short"):
        text = "is missing"
    elif t == "extra_forbidden":
        text = "no such field"
    elif t.startswith("greater_than"):
        text = f"must be at least {n}" if t.endswith("equal") else f"must be greater than {n}"
    elif t.startswith("less_than"):
        text = f"must be at most {n}" if t.endswith("equal") else f"must be less than {n}"
    elif t in ("float_parsing", "int_parsing", "float_type", "int_type"):
        text = f"must be a number, got {x['input']!r}"
    elif t == "literal_error":
        text = f"must be one of {c['expected'].replace(' or ', ', ')}"
    else:
        text = x["msg"].removeprefix("Value error, ")
    return f"{where}: {text}" if where else text


def why(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(dict.fromkeys(_say(x) for x in e.errors()[:6]))
    if isinstance(e, yaml.YAMLError):
        return "This is not valid YAML: " + " ".join(str(e).split())[:200]
    return error_text(e)


class Library(dict):
    """id -> LibPart. `mine` are the user entry files, `shadows` the built-in ids hidden by user entries, `problems` the user files that could not be read."""

    def __init__(self, parts: dict[str, LibPart], mine: dict[str, Path] | None = None, shadows: set[str] | None = None, problems: list[dict] | None = None):
        super().__init__(parts)
        self.mine, self.shadows, self.problems = mine or {}, shadows or set(), problems or []


@lru_cache(maxsize=1)
def builtin() -> dict[str, LibPart]:
    out: dict[str, LibPart] = {}
    for f in sorted(PARTS_DIR.rglob("*.yaml")):
        for d in yaml.safe_load_all(f.read_text(encoding="utf-8")):
            if not d:
                continue
            try:
                p = LibPart.model_validate(d)
            except ValidationError as e:
                raise ValueError(msg("Built-in entry {} is malformed: {}", f.name, why(e))) from e
            if p.id in out:
                raise ValueError(msg("Duplicate built-in entry ID: {}", p.id))
            out[p.id] = p
    return out


@lru_cache(maxsize=1)
def current() -> Library:
    """Built-in plus user entries. A broken user file is only recorded and does not affect other entries."""
    parts, mine, problems = dict(builtin()), {}, []
    for f in sorted(user_dir().rglob("*.yaml")):
        try:
            for d in yaml.safe_load_all(f.read_text(encoding="utf-8")):
                if not d:
                    continue
                p = LibPart.model_validate(d)
                if p.id in mine:
                    raise ValueError(msg("ID {} duplicates {}", p.id, mine[p.id].name))
                parts[p.id], mine[p.id] = p, f
        except (ValueError, OSError, yaml.YAMLError) as e:
            problems.append({"file": str(f), "error": why(e)})
    order = {k: n for n, k in enumerate((kind, c) for kind, v in KINDS.items() for c in v["categories"])}
    parts = dict(sorted(parts.items(), key=lambda kv: order[kv[1].kind, kv[1].category]))
    return Library(parts, mine, set(mine) & set(builtin()), problems)


def reload_library() -> Library:
    current.cache_clear()
    return current()


# ---------------------------------------------------------------- pinning one copy
# A run uses the same library from start to end. The user editing entries mid-run, or fixing sizes afterwards, does not change how existing versions were evaluated.
_pinned: ContextVar[Optional[dict[str, LibPart]]] = ContextVar("library", default=None)


def load_library() -> dict[str, LibPart]:
    p = _pinned.get()
    return current() if p is None else p


def _snap(digest: str) -> Path:
    return home_dir() / "snapshots" / "library" / f"{digest}.json"


def save_snapshot() -> str:
    """Store the current library by content and return its fingerprint."""
    import hashlib
    raw = json.dumps({k: p.dump() for k, p in sorted(reload_library().items())}, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(raw.encode()).hexdigest()[:12]
    f = _snap(digest)
    if not f.exists():
        write_atomic(f, raw)
    return digest


@lru_cache(maxsize=16)
def _read_snapshot(f: Path) -> dict[str, LibPart]:
    return {k: LibPart.model_validate(d) for k, d in json.loads(f.read_text(encoding="utf-8")).items()}


def pin(digest: str | None) -> None:
    """The current task (and the threads it starts) use this copy from now on."""
    if digest:
        _pinned.set(_read_snapshot(_snap(digest)))


@contextmanager
def pinned(digest: str | None) -> Iterator[None]:
    token = _pinned.set(_read_snapshot(_snap(digest)) if digest else _pinned.get())
    try:
        yield
    finally:
        _pinned.reset(token)


# ---------------------------------------------------------------- spec lookup
def _spec(category: str, size: str) -> dict[str, float] | None:
    for p in load_library().values():
        if p.kind == "standard" and p.category == category and size in (p.spec["size"], p.id):
            return p.spec
    return None


def screw_spec(size: str) -> dict[str, float]:
    """Screw spec. size is the size (M3); when one size has several entries, an entry id also works."""
    s = _spec("screw", size)
    if s is None:
        known = sorted({p.spec["size"] for p in load_library().values() if p.category == "screw"})
        raise KeyError(msg("The library has no {} screw. Available: {}", size, ', '.join(known)))
    return s


def nut_spec(size: str) -> dict[str, float] | None:
    return _spec("nut", size)
