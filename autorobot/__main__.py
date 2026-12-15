"""Command line. Everything works without the interface:

  autorobot serve                                start the core and the web interface
  autorobot create "a small gripper"             describe a robot: it is designed, checked, simulated and exported
  autorobot run swing-link --model scripted      run an example
  autorobot check design.json --task swing-link  only check one design
  autorobot modules                              list the Harness modules
  autorobot lock                                 remember the current checks and say when they change
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from . import __version__
from .paths import home_dir, load_dotenv

MARK = {"pass": "ok  ", "warn": "warn", "fail": "FAIL", "error": "ERR ", "skip": "skip"}


def print_reports(reports: list[dict]) -> None:
    for r in reports:
        print(f"    {MARK[r['status']]}  {r['title']}{': ' + r['summary'] if r['summary'] else ''}")
        for i in r["items"]:
            if i["level"] != "info":
                print(f"            {i['message']}{'. ' + i['suggest'] if i.get('suggest') else ''}")


async def _printer(kind: str, d: dict) -> None:
    if kind == "event":
        if d["kind"] == "assistant" and d["text"]:
            print(f"\n{d['text']}")
        elif d["kind"] == "tool_call":
            print(f"  - {d['name']}")
        elif d["kind"] == "tool_result" and d["error"]:
            print(f"    error: {d['content'][:300]}")
        elif d["kind"] in ("ask", "pause"):
            print(f"\n{d['text']}")
        elif d["kind"] == "finish":
            print(f"\nFinished: {d['status']} ({d['outcome']}) {d['detail']}")
    elif kind == "check" and "report" in d:
        print_reports([d["report"]])
    elif kind == "version" and d["status"] == "running":
        print(f"  Version {d['n']}: {d['summary']}")


async def _run(a) -> int:
    from .core.manager import Manager
    m = Manager()
    if not a.quiet:
        m.listeners.append(_printer)
    ex = m.examples.get(a.task)
    if ex is None:
        raise ValueError(f"There is no example {a.task}. Available: {', '.join(m.examples)}")
    p = m.new_project(ex["title"], ex["prompt"], a.task, ex.get("goals"), contract=ex.get("contract"), model=a.model, setup=a.setup)
    try:
        r = await m.start(p["id"])
        r = await m.wait(p["id"], r["id"])
    finally:
        await m.shutdown()
    print(json.dumps({"project": p["id"], "run": r["id"], "status": r["status"], "outcome": r["outcome"], "usage": r.get("usage")}, ensure_ascii=False))
    return 0 if r["status"] == "passed" else 1


async def _create(a) -> int:
    from .core.manager import Manager
    from .pipeline import create
    m = Manager()
    if not a.quiet:
        m.listeners.append(_printer)
    try:
        r = await create(m, a.prompt, a.title or "", a.model, a.tool, a.demo or "")
    finally:
        await m.shutdown()
    print(f"\nDesign    {r['versions']} version(s), tools: {', '.join(r['tools']) or 'features only'}")
    print(f"Checks    {r['status']} ({r['outcome']}) {r['detail']}")
    if r["folder"]:
        print(f"Print     {len(r['files'])} files in {r['folder']}")
        for f in r["files"]:
            print(f"            {f}")
    else:
        print("Print     nothing exported, because no version passed")
    return 0 if r["folder"] else 1


def _evolve(a) -> int:
    from .evolve import IMPROVERS, propose, records
    print(f"{len(records())} finished runs, {len(IMPROVERS)} improvers installed")
    for p in propose():
        print(f"  {p.by}: {p.module} {json.dumps(p.change, ensure_ascii=False)}  because {p.reason}")
    return 0


async def _check(a) -> int:
    from .core.checks import passed
    from .core.evaluate import evaluate
    from .core.manager import Manager
    from .sdk import AUTO_STAGES
    m = Manager()
    task = m.examples[a.task] if a.task else {"id": "check", "title": "check"}
    snap = m.snapshot({"printer": a.printer or m.settings.get("printer"), "setup": a.setup or m.settings.get("setup")})
    out = Path(a.out) if a.out else home_dir() / "cache" / "check"
    reports = await evaluate(json.loads(Path(a.design).read_text(encoding="utf-8")), task, snap, AUTO_STAGES, out)
    print_reports(reports)
    print(f"Files: {out}")
    return 0 if passed(reports) else 1


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv()
    p = argparse.ArgumentParser(prog="autorobot", description="AutoRobot core")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="start the core and the interface")
    s.add_argument("--port", type=int, default=8737, help="0 takes any free port")
    s.add_argument("--token")
    s.add_argument("--ready-line", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--watch-stdin", action="store_true", help=argparse.SUPPRESS)
    s = sub.add_parser("run", help="run an example")
    s.add_argument("task")
    s.add_argument("--model")
    s.add_argument("--setup")
    s.add_argument("--quiet", action="store_true")
    s = sub.add_parser("create", help="describe a robot; it is designed, checked, simulated and exported for printing")
    s.add_argument("prompt")
    s.add_argument("--title")
    s.add_argument("--model")
    s.add_argument("--tool", choices=["auto", "fusion", "kernel"], help="design tool for parts drawn by a script")
    s.add_argument("--demo", help=argparse.SUPPRESS)
    s.add_argument("--quiet", action="store_true")
    sub.add_parser("evolve", help="ask the installed improvers for changes to the Harness (nothing is applied)")
    s = sub.add_parser("check", help="check a design file")
    s.add_argument("design")
    s.add_argument("--task")
    s.add_argument("--setup")
    s.add_argument("--printer")
    s.add_argument("--out")
    s = sub.add_parser("modules", help="list the Harness modules")
    s.add_argument("--setup")
    s = sub.add_parser("test-module", help="load a module folder and run its tests")
    s.add_argument("path")
    s = sub.add_parser("lock", help="lock the current checks")
    s.add_argument("--off", action="store_true")
    a = p.parse_args()
    try:
        if a.cmd == "serve":
            from .server import serve
            return asyncio.run(serve(a.port, a.token, a.ready_line, a.watch_stdin))
        if a.cmd in ("run", "create", "check"):
            return asyncio.run({"run": _run, "create": _create, "check": _check}[a.cmd](a))
        if a.cmd == "evolve":
            return _evolve(a)
        from .core.modules import Modules, read_manifest, verify
        from .settings import Settings
        if a.cmd == "modules":
            for d in Modules(Settings()).describe(a.setup)["modules"]:
                print(f"{d['place']:<9}{'on ' if d['active'] else 'plan' if d['status'] == 'planned' else 'off'}  {d['id']:<18}{d['title']}{'  (' + d['why'] + ')' if d['why'] else ''}")
        elif a.cmd == "test-module":
            path = Path(a.path).resolve()
            r = verify(path, read_manifest(path).id)
            for t in r["tests"]:
                print(f"{'ok  ' if t['ok'] else 'FAIL'}  {t['name']}{': ' + t['error'] if t['error'] else ''}")
            print("The module works" if r["ok"] else f"Not usable: {r['error']}")
            return 0 if r["ok"] else 1
        elif a.cmd == "lock":
            from .core.manager import Manager
            print(json.dumps(Manager().lock_checks(not a.off)))
    except KeyboardInterrupt:
        return 130
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
