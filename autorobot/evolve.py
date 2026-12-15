"""Where self-improvement plugs in. Nothing here changes how the platform designs yet.

Every finished run leaves a record: what was asked, which Harness designed it (modules, their versions and settings), which model, how far the
design got and where it stopped. An improver reads such records and proposes changes to the Harness. Proposals are stored and nothing more:
applying one and judging whether it helped is the later work.

    from autorobot.evolve import improver, Proposal

    @improver("my-idea")
    def propose(records):
        return [Proposal("script-design", {"settings": {"tool": "fusion"}}, "Parts made in Fusion passed more often")]
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Callable

from .core.store import Store
from .paths import sub


@dataclass
class Record:
    """One finished run, as an improver sees it."""
    project: str
    run: str
    prompt: str
    model: str
    harness: list[dict]             # the modules of the run: id, version, digest, settings
    status: str                     # passed, stopped, failed ...
    outcome: str
    versions: int
    stopped_at: str                 # the first check that failed in the last version, or ""
    reports: list[dict] = field(default_factory=list, repr=False)
    usage: dict = field(default_factory=dict)


@dataclass
class Proposal:
    """One suggested change to the Harness. change: {"settings": {...}} or {"files": {name: text}} or {"on": bool}."""
    module: str
    change: dict
    reason: str
    by: str = ""


Improver = Callable[[list[Record]], list[Proposal]]
IMPROVERS: dict[str, Improver] = {}


def improver(name: str):
    def deco(fn: Improver) -> Improver:
        IMPROVERS[name] = fn
        return fn
    return deco


def records(store: Store | None = None) -> list[Record]:
    """Every finished run in the workspace, oldest first."""
    store, out = store or Store(), []
    for p in store.projects():
        for r in store.runs(p["id"]):
            if not r.get("ended"):
                continue
            vs = store.versions(p["id"], r["id"])
            reports = store.reports(p["id"], r["id"], vs[-1]["n"]) if vs else []
            first_bad = next((x["check"] for x in reports if x["status"] in ("fail", "error")), "")
            out.append(Record(p["id"], r["id"], (r.get("task") or {}).get("prompt", ""), r.get("model", ""),
                              [{k: m.get(k) for k in ("id", "version", "digest", "settings")} for m in (r.get("snapshot") or {}).get("modules", [])],
                              r.get("status", ""), r.get("outcome", ""), len(vs), first_bad, reports, r.get("usage") or {}))
    return sorted(out, key=lambda x: x.run)


def propose(store: Store | None = None) -> list[Proposal]:
    """Ask every installed improver, and keep what they say in <workspace>/evolve/proposals.jsonl. Nothing is applied."""
    recs, out = records(store), []
    for name, fn in IMPROVERS.items():
        for p in fn(recs) or []:
            p.by = p.by or name
            out.append(p)
    if out:
        with (sub("evolve") / "proposals.jsonl").open("a", encoding="utf-8") as f:
            for p in out:
                f.write(json.dumps({"at": round(time.time()), "records": len(recs), **asdict(p)}, ensure_ascii=False) + "\n")
    return out
