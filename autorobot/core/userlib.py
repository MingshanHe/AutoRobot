"""Library editing: check, save and delete user entries, and convert between print templates and self-drawn parts.

Only the user can change the library. The model can only look things up and copy a template into its own draft.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Callable

import numpy as np
import yaml
from pydantic import ValidationError

from ..geometry.build import NEUTRAL_RULES, Body, build_part, compile_lib, has_mating_face
from ..ir import Design, IRError
from ..library import KINDS, LibPart, builtin, current, load_library, reload_library, user_dir, why
from ..msg import msg
from ..paths import home_dir
from .backup import discard

HEAD = "# AutoRobot library entry. You can edit this file by hand, then press Reload on the Library page. Lengths in mm, mass in g, torque in N·m.\n"


# ---------------------------------------------------------------- print templates
_LISTS, _NUMS = ("at", "z", "x", "size"), ("r", "d", "h", "length", "width", "thickness", "depth")
_NAME = re.compile(r"[^\W\d]\w*")


def _map(part: dict, f: Callable[[str], str]) -> dict:
    """Rename the names in all expressions of a part."""
    sub = lambda v: _NAME.sub(lambda m: f(m[0]), v) if isinstance(v, str) else v  # noqa: E731
    out = copy.deepcopy(part)
    for o in [*out.get("features", []), *out.get("interfaces", {}).values()]:
        for k in _LISTS:
            if o.get(k) is not None:
                o[k] = [sub(v) for v in o[k]]
        for k in _NUMS:
            if o.get(k) is not None:
                o[k] = sub(o[k])
    return out


def instantiate(p: LibPart, part_id: str, values: dict[str, Any] | None = None) -> tuple[dict, dict]:
    """template -> (prefixed params, self-drawn part). Param names get the part id added, so placing it twice does not collide."""
    if p.template is None:
        raise IRError(msg("{} is not a print template. Place it with lib in put_instance", p.id))
    if not re.fullmatch(r"[A-Za-z_]\w*", part_id):
        raise IRError("A part ID can only use letters, digits and underscores, because it becomes the prefix of parameter names")
    names = p.template.params
    bad = set(values or {}) - set(names)
    if bad:
        raise IRError(msg("{} has no parameter {}. You can change: {}", p.id, ', '.join(sorted(bad)), ', '.join(names)))
    ren = lambda n: f"{part_id}_{n}" if n in names else n  # noqa: E731
    params = {ren(k): (_NAME.sub(lambda m: ren(m[0]), v) if isinstance(v, str) else v) for k, v in names.items()}
    params.update({ren(k): v for k, v in (values or {}).items()})          # values the user gives may refer to design params, so they are not renamed
    part = _map(p.template.part.model_dump(mode="json", by_alias=True, exclude_defaults=True), ren)
    part.setdefault("title", p.title)
    return params, part


def extract(design: dict, part_id: str) -> dict:
    """A self-drawn part in a design -> mechanical library entry draft, with the params it uses."""
    d = Design.model_validate(design)
    if part_id not in d.parts:
        raise ValueError(msg("This design has no part {}", repr(part_id)))
    part, used, todo = d.dump()["parts"][part_id], set(), set()
    _map(part, lambda n: (todo.add(n), n)[1])
    while todo:
        n = todo.pop()
        if n in d.params and n not in used:
            used.add(n)
            if isinstance(d.params[n], str):
                todo |= set(_NAME.findall(d.params[n]))
    slug = re.sub(r"[^a-z0-9._-]+", "-", part_id.lower()).strip("-._") or "part"
    return {"id": f"my/{slug}", "title": part.get("title") or part_id, "kind": "mechanical", "category": "other", "dims_source": "measured",
            "template": {"params": {k: v for k, v in d.params.items() if k in used}, "part": part}}


# ---------------------------------------------------------------- checking
def build_entry(p: LibPart) -> Body | None:
    if p.template:
        env = Design(params=p.template.params, parts={}).env()
        return build_part(p.id, p.template.part, env, NEUTRAL_RULES)
    return compile_lib(p) if p.features else None


def check(data: dict | str, original: str | None = None) -> tuple[LibPart | None, Body | None, list[str], list[str]]:
    """Return (entry, solid, errors, warnings). With errors it cannot be saved. `original` is the id the entry being edited had."""
    try:
        if isinstance(data, str):
            data = yaml.safe_load(data)
        if not isinstance(data, dict):
            return None, None, ["Write the entry as “key: value” pairs"], []
        errors = [] if str(data.get("title") or "").strip() else ["Enter a name"]
        p = LibPart.model_validate({**data, "title": "Untitled"} if errors else data)      # compute the shape even without a name, to show it
    except (ValidationError, yaml.YAMLError) as e:
        return None, None, why(e).split("; "), []
    warns, body = [], None
    lib = current()
    if p.id in lib.mine and p.id != original:
        errors.append(msg("ID {} is already used by another of your entries", p.id))
    elif p.id in builtin() and p.id != original:
        warns.append(msg("Same ID as the built-in entry {}. Once saved, your version is used", p.id))
    screws = {x for q in load_library().values() if q.category == "screw" for x in (q.id, q.spec["size"])}
    for n, i in p.interfaces.items():
        if i.holes and i.holes.screw not in screws:
            errors.append(msg("Interface {} uses screw {}, which is not in the library. Add it under Standard first", n, i.holes.screw))
    try:
        body = build_entry(p)
    except IRError as e:
        errors.append(e.message)
    if body is not None:
        if body.solid.is_empty() or body.solid.volume() < 0.1:
            errors.append("The shape is empty")
            body = None
        else:
            n = len(body.solid.decompose())
            if n > 1:
                (errors if p.template else warns).append(msg("The shape is in {} separate pieces", n))
            loose = [k for k, f in body.frames.items() if not has_mating_face(body, f) and not _hole_face(p, k, body, f)]
            if loose:
                warns.append(msg("Interface {} is not on the surface of the shape. Check its position and direction", ", ".join(loose)))
    if p.sim and p.mass_g and p.sim.stall_torque_nm / (p.mass_g / 1000) > 100:
        warns.append(msg("A stall torque of {1} N·m is unlikely for a {0} g servo. Is that value in kg·cm? (1 kg·cm = 0.098 N·m)", f"{p.mass_g:g}", f"{p.sim.stall_torque_nm:g}"))
    if p.features and p.mass_g is None:
        warns.append(msg("No mass given. It will be estimated from the volume at {} g/cm³", f"{p.guess_density:g}"))
    return p, body, errors, warns


def _hole_face(p: LibPart, name: str, body: Body, f: np.ndarray) -> bool:
    """For interfaces such as eared servos the centre is empty and the mounting face is around the screw holes."""
    i = p.interfaces.get(name)
    if not i or not i.holes:
        return False
    return all(has_mating_face(body, f @ _shift(u, v)) for u, v in i.holes.at)


def _shift(u: float, v: float) -> np.ndarray:
    t = np.eye(4)
    t[:2, 3] = u, v
    return t


# ---------------------------------------------------------------- writing files
def to_yaml(p: LibPart) -> str:
    class D(yaml.SafeDumper):
        pass
    D.add_representer(list, lambda d, v: d.represent_sequence("tag:yaml.org,2002:seq", v, flow_style=all(not isinstance(x, (dict, list)) for x in v)))
    d = p.dump()
    keys = ["id", "title", "kind", "category", "mass_g", "dims_source", "verified", "features", "interfaces", "template", "sim", "electrical", "spec", "notes", "sources", "color"]
    return yaml.dump({k: d[k] for k in keys if k in d}, Dumper=D, allow_unicode=True, sort_keys=False, width=140)


def _drop(entry_id: str, keep: bool = False) -> None:
    """Take an entry out of its file. `keep` puts the file into the trash when nothing else is in it."""
    f = current().mine.get(entry_id)
    if f is None:
        return
    rest = [d for d in yaml.safe_load_all(f.read_text(encoding="utf-8")) if d and d.get("id") != entry_id]
    if rest:
        f.write_text(HEAD + yaml.safe_dump_all(rest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    elif not keep or discard(f.relative_to(home_dir()).as_posix()) is None:
        f.unlink()


def save(data: dict | str, original: str | None = None) -> LibPart:
    """Write into the user library. When `original` is given this is an edit (the id may change too)."""
    reload_library()
    p, _, errors, _ = check(data, original)
    if errors:
        raise ValueError("; ".join(errors))
    if original in current().mine:
        _drop(original)
    f: Path = user_dir() / p.kind / (p.id.replace("/", "__") + ".yaml")
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(HEAD + to_yaml(p), encoding="utf-8")
    tmp.replace(f)
    reload_library()
    return p


def delete(entry_id: str) -> None:
    lib = reload_library()
    if entry_id not in lib.mine:
        raise ValueError("Built-in entries cannot be deleted" if entry_id in lib else msg("{} is not in the library", repr(entry_id)))
    _drop(entry_id, keep=True)
    reload_library()


# ---------------------------------------------------------------- one-line summary
def facts(p: LibPart) -> list[str]:
    """Key numbers for lists and search results, to help choosing."""
    s, out = p.spec, []
    if p.sim:
        out += [msg("stall {} N·m", f"{p.sim.stall_torque_nm:g}"), msg("continuous {} N·m", f"{p.sim.stall_torque_nm * p.sim.continuous_ratio:.3g}"), f"{p.sim.no_load_rpm:g} rpm"]
    if p.category in ("screw", "nut"):
        out.append(msg("clearance hole {}, pilot hole {}, head {} mm", f"{s['clear_d']:g}", f"{s['tap_plastic_d']:g}", f"{s['head_d']:g}") if p.category == "screw" else msg("{} across flats, {} mm thick", f"{s['width']:g}", f"{s['height']:g}"))
    if p.category == "bearing":
        out.append(f"{s['bore_d']:g} × {s['outer_d']:g} × {s['width']:g} mm")
    if p.category == "pin":
        out.append(msg("{} mm diameter, {} mm long", f"{s['d']:g}", f"{s['length']:g}"))
    if p.template:
        out.append(msg("print template with {}", ", ".join(p.template.params)))
    if p.mass_g is not None:
        out.append(f"{p.mass_g:g} g")
    return out


def brief(p: LibPart) -> str:
    return ", ".join(facts(p))


def kind_title(p: LibPart) -> str:
    return KINDS[p.kind]["title"]
