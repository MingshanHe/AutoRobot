"""This side of the evaluator: start the process and collect its reports."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable

from ..msg import msg
from ..paths import ROOT, TASKS_DIR, home_dir

TIMEOUT_S = 180
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class EvaluatorError(RuntimeError):
    """The evaluator itself broke: a crash, a timeout or incomplete output. Never counted as a failed design."""


async def evaluate(design: dict, task: dict, snapshot: dict, stages: list[str], out: Path, extra: dict | None = None, artifacts: bool = True,
                   on_event: Callable[[dict], Awaitable[None] | None] | None = None) -> list[dict]:
    """snapshot: {modules, rules, library} of the run."""
    out.mkdir(parents=True, exist_ok=True)
    req = json.dumps({"design": design, "task": task, "modules": snapshot["modules"], "rules": snapshot["rules"], "library": snapshot.get("library"), "stages": stages,
                      "out": str(out), "extra": extra or {}, "artifacts": artifacts}, ensure_ascii=False, default=str).encode()
    p = await asyncio.create_subprocess_exec(sys.executable, "-m", "autorobot.core.evaluator", cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.PIPE, limit=64 * 1024 * 1024, creationflags=NO_WINDOW, env=child_env())
    reports: list[dict] = []
    done = False

    async def pump() -> None:
        nonlocal done
        p.stdin.write(req)
        await p.stdin.drain()
        p.stdin.close()
        async for line in p.stdout:
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "report" in m:
                reports.append(m["report"])
            done = done or bool(m.get("done"))
            if on_event:
                r = on_event(m)
                if asyncio.iscoroutine(r):
                    await r

    err = asyncio.create_task(p.stderr.read())
    try:
        await asyncio.wait_for(pump(), TIMEOUT_S)
        await p.wait()
    except asyncio.TimeoutError as e:
        raise EvaluatorError(msg("Evaluation took longer than {} s", TIMEOUT_S)) from e
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()
    if not done:
        raise EvaluatorError(msg("The checks stopped before the end: {}", (await err).decode("utf-8", "replace")[-1500:]))
    return reports


def child_env() -> dict[str, str]:
    """Child processes get no API keys. Only the process that talks to a provider receives its key, through its start message."""
    secret = ("KEY", "TOKEN", "SECRET", "PASSWORD")
    return {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in secret)} | {"PYTHONUTF8": "1"}


def load_tasks() -> dict[str, dict]:
    """Example projects, built in and the user's own."""
    import yaml
    out = {}
    for d in (TASKS_DIR, home_dir() / "tasks"):
        for f in sorted(d.glob("*.yaml")):
            t = yaml.safe_load(f.read_text(encoding="utf-8"))
            out[t["id"]] = t
    return out
