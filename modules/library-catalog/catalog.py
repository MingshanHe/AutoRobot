"""A short list of the library for the start of a run. Details come from library_search and library_get."""
from autorobot.core.userlib import brief
from autorobot.library import KINDS, load_library
from autorobot.sdk import PromptContext, context


@context("catalog", "Library")
def catalog(ctx: PromptContext) -> str:
    out = ["# Library", "", "Use library_get for real sizes and interfaces. Do not write dimensions from memory."]
    parts = list(load_library().values())
    for kind, k in KINDS.items():
        rows = [p for p in parts if p.kind == kind]
        if not rows:
            continue
        out += ["", f"## {k['title']}"]
        shown = rows[:int(ctx.settings["entries_per_kind"])]
        out += [f"- {p.id}: {p.title}. {brief(p)}" + (" (estimated sizes)" if p.dims_source == "estimate" else "") for p in shown]
        if len(rows) > len(shown):
            out.append(f"- {len(rows) - len(shown)} more. Find them with library_search")
    return "\n".join(out)
