"""Play the scripted examples to the end and save the finished designs in tasks/samples/. Run this after the design format changes."""
import asyncio
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from autorobot import sdk  # noqa: E402
from autorobot.core.calls import call_tool  # noqa: E402
from autorobot.core.modules import load  # noqa: E402
from autorobot.models.demos import DEMOS  # noqa: E402
from autorobot.printers import load as printer, rules  # noqa: E402


async def play(id: str) -> dict:
    task = yaml.safe_load((ROOT / "tasks" / f"{id}.yaml").read_text(encoding="utf-8"))
    tools = {t.name: t for m in ("parametric", "library-catalog", "print-rules") for t in load(ROOT / "modules" / m)[1].tools}
    ctx = sdk.ToolContext({"name": id}, task, rules(printer("bambu-x1c_0.4mm_pla")))
    for _, calls in DEMOS[id]():
        for name, args in calls:
            if name != "submit_design":
                await call_tool(tools[name], args, ctx)
    return {"design": ctx.draft, "task": {k: task[k] for k in ("id", "title", "prompt", "contract", "goals")}}


if __name__ == "__main__":
    out = ROOT / "tasks" / "samples"
    out.mkdir(exist_ok=True)
    for k in DEMOS:
        (out / f"{k}.json").write_text(json.dumps(asyncio.run(play(k)), ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(k)
