"""Running checks and reading their reports."""
from __future__ import annotations

import time
import traceback
from dataclasses import asdict
from typing import Any

from ..ir import IRError
from ..msg import msg, pack
from ..sdk import AUTO_STAGES, STAGES, Check, Context, Item, Report


def run_check(c: Check, ctx: Context) -> dict:
    t = time.perf_counter()
    try:
        rep = c.fn(ctx)
        status = rep.status
    except IRError as e:
        rep, status = Report([Item("fail", e.message, where=e.where)]), "fail"
    except Exception as e:          # a broken check is not a failed design
        rep = Report([Item("fail", msg("Internal evaluator error: {}: {}", type(e).__name__, e), where={"traceback": traceback.format_exc(limit=6)})])
        status = "error"
    items = [{k: v for k, v in asdict(i).items() if v not in (None, "", {}, [])} | {"level": i.level, "message": i.message} for i in rep.items]
    for i, raw in zip(items, rep.items):                # asdict turns Msg into plain str
        i["message"] = raw.message
        if raw.suggest:
            i["suggest"] = raw.suggest
    return pack({"check": f"{c.module}.{c.id}", "module": c.module, "stage": c.stage, "title": c.title, "status": status,
                 "summary": rep.skip or rep.summary, "items": items, "metrics": rep.metrics, "ms": round((time.perf_counter() - t) * 1000)})


def funnel(reports: list[dict]) -> list[dict]:
    """One line per stage. A stage without any check is `off`, which is not the same as skipped or passed."""
    out = []
    for s, title in STAGES:
        st = [r["status"] for r in reports if r["stage"] == s]
        status = ("off" if not st else "error" if "error" in st else "fail" if "fail" in st else
                  "skip" if all(x == "skip" for x in st) else "warn" if "warn" in st else "pass")
        out.append({"stage": s, "title": title, "status": status, "checks": len(st)})
    return out


def passed(reports: list[dict], stages: list[str] = AUTO_STAGES) -> bool | None:
    """None means that nothing was checked, which is never a pass."""
    st = [r["status"] for r in reports if r["stage"] in stages]
    return None if not st else not any(x in ("fail", "error") for x in st)


def verdict(reports: list[dict]) -> str:
    """The status of a version: pass, fail, error or unchecked."""
    auto = [r for r in reports if r["stage"] in AUTO_STAGES]
    if any(r["status"] == "error" for r in auto):
        return "error"
    p = passed(auto)
    return "unchecked" if p is None else "pass" if p else "fail"


def for_model(reports: list[dict]) -> dict:
    """A short report for the model: failures and warnings in full, passed checks by name only."""
    out = []
    for r in reports:
        e: dict[str, Any] = {"check": r["check"], "status": r["status"]}
        if r["status"] == "skip":
            e["reason"] = r["summary"]
        items = []
        for i in r["items"]:
            if i["level"] == "info" and r["status"] == "pass":
                continue
            it = {k: v for k, v in i.items() if k != "tr" and v not in (None, "", {}, [])}
            if "where" in it:
                it["where"] = {k: v for k, v in it["where"].items() if k != "traceback"}
            for k in ("measured", "limit"):
                if isinstance(it.get(k), float):
                    it[k] = round(it[k], 4)
            items.append(it)
        if items:
            e["items"] = items[:12]
            if len(items) > 12:
                e["more"] = len(items) - 12
        out.append(e)
    return {"passed": bool(passed(reports)), "checks": out}
