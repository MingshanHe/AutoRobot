"""Keep going until every check passes, within the limits of the run."""
from autorobot.sdk import LoopContext, ask, hook, msg, remind, stop

MORE = ["Give it more", "Stop here"]


@hook("after_version")
def passed(ctx: LoopContext):
    if ctx.passed:
        return stop("All checks passed", "passed")
    if not ctx.checked:
        return stop("Saved. No check is switched on, so this version counts as not checked", "unchecked")


@hook("before_turn")
def limits(ctx: LoopContext):
    c, a = ctx.counts, ctx.limits
    if c["versions"] >= a["versions"]:
        return ask(msg("All {} versions are used. Allow more?", f"{a['versions']:g}"), MORE, "versions")
    if c["turns"] >= a["turns"]:
        return ask(msg("All {} turns are used. Allow more?", f"{a['turns']:g}"), MORE, "turns")
    if c["seconds"] >= a["minutes"] * 60:
        return ask(msg("The {} minutes are over. Allow more?", f"{a['minutes']:g}"), MORE, "minutes")
    if c["output_tokens"] >= a["output_tokens"]:
        return ask(msg("The model has written {} tokens, the limit of this run. Allow more?", f"{a['output_tokens']:,.0f}"), MORE, "output_tokens")


@hook("after_turn")
def keep_going(ctx: LoopContext):
    """The model answered with text only. Remind it, and stop when that does not help."""
    if ctx.called_tools:
        ctx.memory["reminders"] = 0
        return None
    n = ctx.memory["reminders"] = ctx.memory.get("reminders", 0) + 1
    if n > ctx.settings["reminders"]:
        return stop(ctx.text.strip()[:500] or "The model stopped without a design that passes", "gave_up")
    return remind("Not every check has passed yet. Go on and call submit_design. If it cannot be done, say which limit is in the way and by how much, then stop.")
