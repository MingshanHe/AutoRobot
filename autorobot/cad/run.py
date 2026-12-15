"""Run a part script in a design tool and take back the solid."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..ir import IRError
from ..library import load_library
from ..msg import msg
from . import assets, guard
from .fusion_client import Fusion, FusionError
from .guard import ScriptError
from .meshes import solid_from_stl

HERE = Path(__file__).parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SECONDS = 240           # Fusion drops a call after about five minutes; stay well below

# tool -> (file with the eight primitives, modules a script may import besides math)
TOOLS: dict[str, tuple[str, tuple[str, ...]]] = {"kernel": ("kit_kernel.py", ()), "fusion": ("kit_fusion.py", ("adsk",))}

# Fusion wraps the output streams of a script once per call and never unwraps them. After many calls a print gets lost in the layers.
UNWRAP = '''import sys as _sys
for _n in ("stdout", "stderr"):
    _w, _k = getattr(_sys, _n), 0
    while hasattr(_w, "_original") and _k < 100000:
        _w, _k = _w._original, _k + 1
    setattr(_sys, _n, _w)
'''


@dataclass
class Made:
    tool: str
    mesh: str                       # id of the stored mesh
    volume_mm3: float
    bbox: list[float]
    interfaces: dict[str, dict]
    up: str
    triangles: int
    seconds: float
    printed: str = ""               # what the script printed itself
    text: str = field(default="", repr=False)       # the complete script that ran, kit included


def tables(rules: dict) -> dict:
    """What a script needs from the library and the printer: screw sizes, the screw patterns of interfaces, and the fit corrections."""
    lib = load_library()
    screws: dict[str, dict] = {}
    for p in lib.values():
        if p.category == "screw" and p.spec.get("size"):
            screws.setdefault(str(p.spec["size"]), {k: v for k, v in p.spec.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
    patterns = {f"{p.id}:{n}": {"screw": i.holes.screw, "at": [[float(u), float(v)] for u, v in i.holes.at], "center_relief_d": float(i.holes.center_relief_d or 0)}
                for p in lib.values() for n, i in p.interfaces.items() if i.holes is not None}
    return {"RULES": {k: float(rules.get(k, 0)) for k in ("hole_compensation", "clearance_slide", "clearance_press")}, "SCREWS": screws, "PATTERNS": patterns}


def assemble(tool: str, script: str, out: Path, rules: dict) -> str:
    """The complete text that runs: data, the tool's primitives, the kit, and a start line. The model's own script travels as a string and is
    compiled under the name part.py, so the line numbers in an error are the model's own."""
    head = "".join(f"{k} = {v!r}\n" for k, v in {"SRC": script, "OUT": str(out), "TOOL": tool, **tables(rules)}.items())
    kit = (HERE / TOOLS[tool][0]).read_text(encoding="utf-8") + "\n\n" + (HERE / "kit_common.py").read_text(encoding="utf-8")
    if tool == "fusion":
        return "# -*- coding: utf-8 -*-\n" + UNWRAP + head + kit + "\n\ndef run(_context: str):\n    _ar_main()\n"
    return "# -*- coding: utf-8 -*-\n" + head + kit + "\n\n_ar_main()\n"


def pick(tool: str = "auto", port: int = 0) -> str:
    """auto: Fusion when it is open with its MCP server, otherwise the built-in kernel."""
    if tool != "auto":
        if tool not in TOOLS:
            raise ValueError(msg("There is no design tool {}. Available: {}", tool, ", ".join(TOOLS)))
        return tool
    try:
        Fusion(port)
        return "fusion"
    except FusionError:
        return "kernel"


def _run_kernel(text: str, folder: Path, seconds: float) -> str:
    from ..core.evaluate import child_env
    f = folder / "run_part.py"
    f.write_text(text, encoding="utf-8", newline="\n")
    try:
        # -I: no user site and no PYTHON* variables. The environment carries no keys.
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(f)], capture_output=True, timeout=seconds, cwd=folder, env=child_env(), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise ScriptError(msg("The script ran longer than {} s and was stopped", f"{seconds:.0f}")) from e
    out = p.stdout.decode("utf-8", "replace")
    if p.returncode != 0 and "AR_ERROR " not in out and "AR_RESULT " not in out:
        raise ScriptError(msg("The script stopped: {}", p.stderr.decode("utf-8", "replace").strip()[-800:] or f"exit code {p.returncode}"))
    return out


def make(script: str, tool: str = "kernel", rules: dict | None = None, port: int = 0, seconds: float = SECONDS) -> Made:
    """Check the script, run it, and store the solid it hands over. Raises ScriptError for anything wrong with the script and FusionError when
    Fusion cannot be reached."""
    if tool not in TOOLS:
        raise ValueError(msg("There is no design tool {}. Available: {}", tool, ", ".join(TOOLS)))
    guard.check(script, TOOLS[tool][1])
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="autorobot-part-") as tmp:
        out = Path(tmp) / "part.stl"
        text = assemble(tool, script, out, rules or {})
        printed = Fusion(port).run(text, read_only=True, timeout=seconds) if tool == "fusion" else _run_kernel(text, Path(tmp), seconds)
        lines = printed.splitlines()
        said = "\n".join(x for x in lines if not x.startswith(("AR_RESULT ", "AR_ERROR ")))[-2000:]
        err = next((x for x in lines if x.startswith("AR_ERROR ")), None)
        if err:
            e = json.loads(err[9:])
            raise ScriptError(f"{e['type']}: {e['message']}" + (f"\nPrinted before that:\n{said}" if said else ""), e.get("line"))
        res = next((x for x in lines if x.startswith("AR_RESULT ")), None)
        if res is None or not out.exists():
            raise ScriptError(msg("The script gave no result: {}", printed.strip()[-800:] or "it printed nothing"))
        r, data = json.loads(res[10:]), out.read_bytes()
    try:
        solid_from_stl(data)
    except IRError as e:
        raise ScriptError(e.message) from e
    return Made(tool, assets.put(data), r["volume_mm3"], r["bbox"], r["interfaces"], r["up"], r["triangles"], round(time.monotonic() - start, 2), said, text)
