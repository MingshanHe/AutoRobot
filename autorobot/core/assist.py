"""Two small jobs for a model outside a run: turn a description into goals, and read a datasheet into a library entry.

Both return a draft. The user sees it and confirms it, and nothing a model read is ever marked better than an estimate.
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any

from .. import goals
from ..library import load_library
from ..models.base import Attachment, Usage
from ..models.catalog import Catalog
from ..msg import msg

GOALS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["title", "goals", "wishes", "missing"],
    "properties": {
        "title": {"type": "string", "description": "two or three words"},
        "goals": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["kind", "values"], "properties": {
            "kind": {"type": "string", "enum": list(goals.FORMS)},
            "values": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["field", "value"],
                                                  "properties": {"field": {"type": "string"}, "value": {"type": "string", "description": "a number, a word, or numbers separated by commas"}}}}}}},
        "wishes": {"type": "array", "items": {"type": "string"}, "description": "what the user wants but cannot be measured, one short sentence each"},
        "missing": {"type": "array", "items": {"type": "string"}, "description": "numbers you had to make up, one short sentence each"},
    },
}


def _forms() -> str:
    out = []
    for k, f in goals.FORMS.items():
        fields = [f"{x['id']} ({x['title']}{', ' + x['unit'] if x['unit'] else ''}{', one of ' + '/'.join(x['options']) if x.get('options') else ''}; default {json.dumps(x['default'])})" for x in f["fields"]]
        out.append(f"- {k}: {f['title']}. " + "; ".join(fields))
    return "\n".join(out)


def _parse(kind: str, rows: list[dict]) -> dict:
    """Text values back into the types of the form."""
    types = {x["id"]: x["type"] for x in goals.FORMS[kind]["fields"]}
    g: dict[str, Any] = {"kind": kind}
    for r in rows:
        t = types.get(r["field"])
        if t is None:
            continue
        v: Any = r["value"].strip()
        if t in ("number", "pair", "triple", "points"):
            xs = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", v)]
            v = (xs[0] if xs else None) if t == "number" else [xs[i:i + 2] for i in range(0, len(xs) - 1, 2)] if t == "points" else xs
        if v in (None, "", []):
            continue
        *up, last = r["field"].split(".")
        x = g
        for k in up:
            x = x.setdefault(k, {})
        x[last] = v
    return g


async def draft_goals(models: Catalog, model: str, text: str, files: list[Attachment]) -> tuple[dict, Usage]:
    """{title, goals, wishes, missing}. A goal that makes no sense becomes a wish instead of an error."""
    system = ("You turn a description of a small robot into goals that a simulation can measure. The robot is made of 3D-printed parts and hobby servos. The world origin is the mounting face of the base, z points up, "
              "lengths are in mm. Use only the kinds of goals below and only what the description says or clearly implies. When the description gives a goal but no number, choose a sensible one and list it in `missing`. "
              "Roles for the field `frame`: tip is the moving end, jaw is the fixed fingertip of a gripper. Answer in English.\n\nKinds of goals and their fields:\n" + _forms())
    raw, usage = await models.structured(model, system, text, files, GOALS_SCHEMA)
    d = _json(raw)
    good, wishes = [], [str(w) for w in d.get("wishes") or []]
    for g in d.get("goals") or []:
        try:
            good += goals.validate([_parse(g["kind"], g.get("values") or [])])
        except (ValueError, KeyError, TypeError) as e:
            wishes.append(str(e))
    return {"title": str(d.get("title") or "")[:48], "goals": good, "wishes": wishes[:12], "missing": [str(m) for m in d.get("missing") or []][:12]}, usage


# ---------------------------------------------------------------- datasheets
VALUES = {
    "mass_g": "mass in g", "sim.stall_torque_nm": "stall torque in N·m at the nominal voltage (1 kg·cm = 0.0981 N·m)", "sim.no_load_rpm": "no-load speed in rpm (0.1 s per 60° = 100 rpm)",
    "electrical.voltage_v": "nominal voltage in V", "electrical.stall_current_a": "stall current in A", "electrical.no_load_current_a": "no-load current in A", "electrical.bus": "how it is controlled: pwm, ttl, rs485, i2c, ...",
    "spec.range": "measuring range", "spec.resolution": "resolution", "spec.rate_hz": "sample or control rate in Hz", "spec.capacity_mah": "battery capacity in mAh",
}
SHEET_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["title", "maker", "category", "size_mm", "values", "notes"],
    "properties": {
        "title": {"type": "string"}, "maker": {"type": "string"}, "category": {"type": "string", "enum": ["servo", "motor", "board", "sensor", "power", "other"]},
        "size_mm": {"type": "array", "items": {"type": "number"}, "description": "outer size of the housing: width, length, height. Empty when the document does not say"},
        "values": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "value", "where"],
                                              "properties": {"name": {"type": "string", "enum": list(VALUES)}, "value": {"type": "string"}, "where": {"type": "string", "description": "page or table, and the words of the document"}}}},
        "notes": {"type": "string", "description": "anything a builder must know, in one or two sentences"},
    },
}


async def read_datasheet(models: Catalog, model: str, name: str, data: bytes, kind: str) -> tuple[dict, Usage]:
    """A draft library entry with placeholder geometry: a box of the stated size. Every value says where it was found."""
    system = ("You read datasheets of robot parts. Return only values that are in the document, converted to the units below. Leave out everything the document does not say. Never guess.\n\n"
              + "\n".join(f"- {k}: {v}" for k, v in VALUES.items()))
    raw, usage = await models.structured(model, system, "Read this datasheet.", [Attachment(name, kind, base64.b64encode(data).decode())], SHEET_SCHEMA)
    d = _json(raw)
    slug = re.sub(r"[^a-z0-9]+", "-", str(d.get("title") or name).lower()).strip("-")[:40] or "part"
    entry: dict[str, Any] = {"id": f"my/{slug}", "title": str(d.get("title") or name)[:80], "kind": "hardware", "category": d["category"], "dims_source": "estimate", "notes": str(d.get("notes") or "")}
    found = []
    for v in d.get("values") or []:
        if v["name"] not in VALUES:
            continue
        n = re.search(r"-?\d+(?:\.\d+)?", v["value"])
        value: Any = float(n[0]) if n and v["name"] not in ("electrical.bus", "spec.range", "spec.resolution") else v["value"].strip()
        *up, last = v["name"].split(".")
        x = entry
        for k in up:
            x = x.setdefault(k, {})
        x[last] = value
        found.append({"name": v["name"], "value": value, "where": v["where"]})
    entry["sources"] = [{"what": f["name"], "ref": f"{name}: {f['where']}"[:200]} for f in found] or [{"what": "datasheet", "ref": name}]
    size = [float(s) for s in d.get("size_mm") or []]
    if len(size) == 3 and min(size) > 0:
        w, l, h = size  # noqa: E741
        entry["features"] = [{"id": "body", "shape": "box", "size": [w, l, h], "at": [0, 0, -h]}]
        entry["interfaces"] = {"bottom": {"title": "Bottom", "at": [0, 0, -h], "z": [0, 0, -1]}}
        if d["category"] in ("servo", "motor"):
            entry["interfaces"] = {"output": {"title": "Output horn", "at": [0, 0, 0], "z": [0, 0, 1], "rotates": True}, "back": {"title": "Back", "at": [0, 0, -h], "z": [0, 0, -1]}}
    sim = entry.get("sim") or {}
    if d["category"] not in ("servo", "motor") or not ({"stall_torque_nm", "no_load_rpm"} <= set(sim)):
        entry.pop("sim", None)
    while entry["id"] in load_library():
        entry["id"] += "-2"
    return {"entry": entry, "found": found}, usage


def _json(raw: str) -> dict:
    try:
        d = json.loads(raw)
        if isinstance(d, dict):
            return d
    except json.JSONDecodeError:
        pass
    raise ValueError(msg("The model did not answer in the expected form. Try again, or use another model"))
