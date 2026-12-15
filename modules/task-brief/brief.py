"""The task in words and numbers. It comes first in the conversation and is different for every project."""
from autorobot.goals import describe, roles
from autorobot.library import load_library
from autorobot.sdk import PromptContext, context

ROLES = {"ground": "the mounting face. It lies on the plane z = 0 of the world", "tip": "the tip", "jaw": "the fixed fingertip"}


@context("brief", "Task brief", where="first")
def brief(ctx: PromptContext) -> str:
    t = ctx.task
    out = [f"# Task: {t['title']}", "", t["prompt"].strip(), ""]
    goals = t.get("goals") or []
    if goals:
        out += ["Goals. All of them are measured on the simulated motion:", *[f"- {describe(g)}" for g in goals], ""]
    if t.get("notes"):
        out += ["Wishes that cannot be measured. Follow them where you can:", *[f"- {n}" for n in t["notes"]], ""]
    if t.get("made"):
        out += ["What happened when earlier versions were printed:", *[f"- {n}" for n in t["made"]], ""]
    out += ["Interfaces that must exist, each on exactly one instance:"]
    for role, ref in roles(t).items():
        name = f"an interface called `{ref[2:]}`" if ref.startswith("*.") else f"`{ref}`"
        out.append(f"- {name}: {ROLES.get(role, role)}")
    if t.get("use"):
        lib = load_library()
        out += ["", "The user wants these parts and no other servo: " + ", ".join(f"{i} ({lib[i].title})" if i in lib else i for i in t["use"])]
    return "\n".join(out)


@context("limits", "Limits", where="first")
def limits(ctx: PromptContext) -> str:
    a = ctx.limits
    return f"You can submit {a['versions']:g} versions at most and have {a['turns']:g} turns and {a['minutes']:g} minutes."


@context("parent", "Earlier version", where="first")
def parent(ctx: PromptContext) -> str:
    """When the run continues from a version: its report and what the user said."""
    import json
    out = []
    if ctx.parent:
        out += [f"You continue from version {ctx.parent['seq']}. Its design is already in the draft; read it with get_design."]
        if ctx.parent.get("report"):
            out += ["The report of that version:", json.dumps(ctx.parent["report"], ensure_ascii=False, default=float)]
    if ctx.feedback:
        out += ["", "The user asks: " + ctx.feedback.strip()]
    return "\n".join(out)
