"""Load one module and run its own tests, in a process of its own. Prints one JSON line with the result.

Only plain test functions are supported, so the installed app does not need pytest.
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import io
import json
import sys
import time
from pathlib import Path


def main(path: Path) -> dict:
    from ..sdk import testing
    from .modules import load, short_error
    bad = {"ok": False, "file": "", "line": None, "tests": []}
    try:
        testing.current = load(path)
    except Exception as e:
        return {**bad, "step": "load", "error": short_error(e, path)}
    got = testing.current[1]
    tests = []
    for f in sorted(path.glob("test_*.py")):
        try:
            mod = importlib.import_module(f"{got.package}.{f.stem}")
        except Exception as e:
            return {**bad, "step": "tests", "error": short_error(e, path), "file": f.name}
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if not name.startswith("test_") or fn.__module__ != mod.__name__:
                continue
            t, err = time.perf_counter(), ""
            try:
                fn()
            except AssertionError as e:
                err = short_error(e, path) if str(e) else short_error(AssertionError("the assertion is not true").with_traceback(e.__traceback__), path)
            except Exception as e:
                err = short_error(e, path)
            tests.append({"name": name, "ok": not err, "error": err, "ms": round((time.perf_counter() - t) * 1000)})
    failed = [t for t in tests if not t["ok"]]
    return {"ok": not failed, "step": "tests" if failed else "", "error": failed[0]["error"] if failed else "", "file": "", "line": None, "tests": tests,
            "offers": {k: len(getattr(got, k)) for k in ("tools", "checks", "context", "hooks", "actions")}}


if __name__ == "__main__":
    quiet = io.StringIO()                       # what the module prints must not mix with the result
    with contextlib.redirect_stdout(quiet):
        out = main(Path(sys.argv[1]))
    sys.stdout.write("\n" + json.dumps(out, ensure_ascii=False) + "\n")
