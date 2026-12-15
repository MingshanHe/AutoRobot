"""Build a version in Autodesk Fusion."""
from __future__ import annotations

import json

from autorobot.sdk import ActionContext, ActionError, ActionResult, action
from autorobot.core import draft

from .client import Fusion, FusionError
from .script import build_script, payload
from autorobot.msg import msg


@action("realize", "Build in Fusion", "Builds this version’s native features and assembly in the blank document open in Fusion, exports f3d, STEP and STL, then compares it with the reference geometry. It does not save your document or touch documents it has not marked.", stage="fusion", needs_pass=True, exclusive="Fusion")
def realize(ctx: ActionContext, values: dict) -> ActionResult:
    drawn = [i for i, p in (ctx.design.get("parts") or {}).items() if p.get("shape")]
    if drawn:
        raise ActionError(msg("{} came from a script, and this action only rebuilds parts made of features", ", ".join(drawn)))
    asm = draft.design_assembly(ctx.design, ctx.task, ctx.rules)
    script = build_script(payload(asm, ctx.rules, f"AutoRobot {ctx.version['run']} v{ctx.version['seq']}", ctx.dir))
    (ctx.dir / "fusion").mkdir(exist_ok=True)
    (ctx.dir / "fusion" / "script.py").write_text(script, encoding="utf-8")
    try:
        ctx.say("Connecting to Fusion")
        fx = Fusion(int(ctx.settings["port"]))
        ctx.say("Modelling in Fusion")
        text = fx.run(script)
        line = next((x for x in text.splitlines() if x.startswith("RESULT ")), None)
        if line is None:
            raise ActionError(msg("Fusion returned no result: {}", text[:800]))
        r = json.loads(line[7:])
        files = ["fusion/script.py", *r["files"]]
        try:
            if fx.screenshot(ctx.dir / "fusion" / "view.png"):
                files.append("fusion/view.png")
        except (FusionError, OSError, ValueError) as e:
            ctx.say(msg("The screenshot failed: {}", e))
    except FusionError as e:
        raise ActionError(str(e)) from e
    return ActionResult(msg("Built in document “{}”. The document has not been saved", r['document']), files, {"fusion": {"parts": r["parts"], "problems": r["problems"]}})
