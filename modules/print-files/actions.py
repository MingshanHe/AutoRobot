"""Export print files and record how the print turned out."""
from __future__ import annotations

from autorobot.core import draft
from autorobot.sdk import ActionContext, ActionResult, Field, action
from autorobot.texts import Texts

from .export import export


@action("export", "Export print files", "STL files in their recommended orientation, one 3MF plate, a parts list and assembly notes in the language of the app.", needs_pass=True)
def export_files(ctx: ActionContext, values: dict) -> ActionResult:
    t = Texts(ctx.language)
    asm = draft.design_assembly(ctx.design, ctx.task, ctx.rules)
    files = export(asm, ctx.rules, ctx.printer.get("title", ""), ctx.dir, f"{ctx.task['title']} v{ctx.version['seq']}", t)
    return ActionResult("Print files exported", files)


RESULTS = ["It all fits", "Something does not fit", "A part broke", "The print failed"]


@action("record", "Record the result", "How did it turn out? This goes into the history and into the next design.",
        [Field("result", "Result", "choice", options=RESULTS, required=True), Field("part", "Which part"), Field("notes", "What happened", help="Say which part and where. The model reads this when you continue"),
         Field("minutes", "Real print time (min)", "number"), Field("mass_g", "Real material (g)", "number")], stage="made", needs_pass=True)
def record(ctx: ActionContext, values: dict) -> ActionResult:
    return ActionResult("Recorded", [], {"print": values})
