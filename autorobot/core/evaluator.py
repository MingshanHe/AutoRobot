"""The evaluator: a process of its own. It reads one request from stdin and writes one JSON line per result.

Neither the model nor the process that runs it can reach the checks. A crash or a timeout here does not take anything else down.
Request: {design, task, modules, rules, library, stages, out, extra, artifacts}
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path


def _emit(**kw) -> None:
    sys.stdout.write(json.dumps(kw, ensure_ascii=False, default=float) + "\n")
    sys.stdout.flush()


def scene(asm) -> dict:
    """What the 3D view needs: which mesh goes where, and which joints there are."""
    from ..geometry.frames import quat
    from ..sim.mjcf import mesh_name
    home = asm.home()
    pose = asm.fk(home)
    r = lambda t: [*t[:3, 3].round(4).tolist(), *quat(t).round(6).tolist()]  # noqa: E731
    out = {"instances": [], "joints": [], "home": home}
    for i, inst in asm.design.instances.items():
        b = asm.bodies[i]
        out["instances"].append({"id": i, "mesh": f"meshes/{mesh_name(inst)}.stl", "part": inst.part, "lib": inst.lib, "group": asm.group[i],
                                 "kind": asm.lib[i].category if i in asm.lib else "printed", "pose": r(pose[i]), "size": (b.bbox[1] - b.bbox[0]).round(1).tolist(),
                                 "title": asm.lib[i].title if i in asm.lib else asm.design.parts[inst.part].title or inst.part, "frames": {k: f[:3, 3].round(2).tolist() for k, f in b.frames.items()}})
    for j in asm.joints.values():
        if j.conn.type == "revolute":
            f = pose[j.a] @ j.fa
            out["joints"].append({"id": j.id, "a": j.a, "b": j.b, "actuator": j.conn.actuator, "limits": j.limits, "closure": j in asm.closures, "home": home.get(j.id),
                                  "at": f[:3, 3].round(3).tolist(), "axis": f[:3, 2].round(5).tolist()})
    return out


def write_artifacts(ctx) -> None:
    """Meshes, MJCF, assembly steps and the replay of this version."""
    from ..geometry.build import stl_bytes
    from ..geometry.making import plan
    from ..sim.mjcf import build_mjcf, mesh_files
    from ..sim.run import to_replay

    asm, out = ctx.asm, ctx.out
    (out / "meshes").mkdir(parents=True, exist_ok=True)
    for n, b in mesh_files(asm).items():
        (out / "meshes" / n).write_bytes(stl_bytes(b.solid, scale=1e-3))
    (out / "model.xml").write_text(build_mjcf(asm, ctx.rules, ctx.resolved["payload"]), encoding="utf-8")
    (out / "scene.json").write_text(json.dumps(scene(asm), ensure_ascii=False), encoding="utf-8")
    (out / "making.json").write_text(json.dumps(plan(asm, ctx.rules), ensure_ascii=False), encoding="utf-8")
    if "sim" in ctx.shared and ctx.shared["sim"].ok:
        (out / "replay.json").write_text(json.dumps(to_replay(asm, ctx.sim), ensure_ascii=False), encoding="utf-8")


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    req = json.loads(sys.stdin.read())
    from ..library import pin
    from ..sdk import STAGE_INDEX, Context
    from .checks import run_check
    from .modules import Frozen

    pin(req.get("library"))
    base = Context(req["design"], req["task"], req["rules"], Path(req["out"]), extra=req.get("extra") or {})
    every = sorted(((c, s) for c, s in Frozen(req["modules"], ("checks", "after")).each("checks") if c.stage in req["stages"]), key=lambda x: STAGE_INDEX[x[0].stage])
    failed: str | None = None
    for c, settings in every:
        if failed is not None and c.stage != failed:
            _emit(report={"check": f"{c.module}.{c.id}", "module": c.module, "stage": c.stage, "title": c.title, "status": "skip",
                          "summary": "Not run because an earlier stage failed", "items": [], "metrics": {}, "ms": 0})
            continue
        _emit(running=f"{c.module}.{c.id}", title=c.title, stage=c.stage)
        r = run_check(c, replace(base, settings=settings))
        _emit(report=r)
        if r["status"] in ("fail", "error") and failed is None:
            failed = c.stage
    if req.get("artifacts", True):
        try:
            write_artifacts(base)
            _emit(artifacts=True)
        except Exception as e:          # a design that cannot be built has no files. That is not an error of the evaluator
            _emit(artifacts=False, reason=str(e))
    _emit(done=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
