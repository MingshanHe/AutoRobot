"""Never spend more than the limit of the run. The app also shortens the last answer so that a turn cannot go over it."""
from autorobot.sdk import LoopContext, ask, hook, msg


@hook("before_turn")
def cost(ctx: LoopContext):
    used, limit = ctx.counts["usd"], ctx.limits["usd_per_run"]
    if used is None:                        # no price is known for this model, so tokens are the only limit
        return None
    if used >= limit:
        return ask(msg("This run has cost ${} of ${}. Allow more?", f"{used:.2f}", f"{limit:.2f}"), ["Allow $1 more", "Stop here"], "usd")
    if ctx.next_turn_usd is not None and used + ctx.next_turn_usd > limit:
        return ask(msg("This run has cost ${}. The next turn could go over the limit of ${}. Allow more?", f"{used:.2f}", f"{limit:.2f}"), ["Allow $1 more", "Stop here"], "usd")
