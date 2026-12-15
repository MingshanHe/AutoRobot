"""The whole way in one call: a description goes in; a designed, checked and simulated robot and its print files come out.

    description -> design (the model, with the design tools and the library) -> checks and simulation -> print files

Every step is a set of Harness modules, so each can be changed or replaced. This file only strings them together.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .core.manager import Manager
from .msg import msg

EXPORT = "print-files.export"
DESIGN_TOOL = ("script-design", "tool")


async def create(m: Manager, prompt: str, title: str = "", model: str | None = None, tool: str | None = None, demo: str = "", **choices: Any) -> dict:
    """Design, check and export. Returns where it ended and, when the design passed, the folder with the print files.

    tool: auto, fusion or kernel. demo: the id of a scripted demo, for the scripted model only.
    """
    if tool:
        m.modules.set_value(None, *DESIGN_TOOL, tool)
    p = m.new_project(title, prompt, demo, model=model, **choices)
    r = await m.start(p["id"])
    r = await m.wait(p["id"], r["id"])
    versions = m.store.versions(p["id"], r["id"])
    passed = [v for v in versions if v["status"] == "pass"]
    v = (passed or versions or [None])[-1]
    out = {"project": p["id"], "run": r["id"], "status": r["status"], "outcome": r["outcome"], "detail": r.get("detail", ""), "versions": len(versions),
           "version": v["n"] if v else None, "reports": m.store.reports(p["id"], r["id"], v["n"]) if v else [], "usage": r.get("usage"),
           "tools": sorted({x["shape"]["tool"] for x in (m.store.design(p["id"], r["id"], v["n"]).get("parts") or {}).values() if x.get("shape")}) if v else [],
           "folder": None, "files": []}
    if passed:
        res = await m.act(p["id"], r["id"], v["n"], EXPORT, {})
        out["folder"], out["files"] = str(Path(m.store.version_dir(p["id"], r["id"], v["n"])) / "print"), res["files"]
    elif not out["detail"]:
        out["detail"] = msg("No version passed the checks")
    return out
