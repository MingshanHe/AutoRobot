"""Stop after every version and let the user decide."""
from autorobot.sdk import LoopContext, ask, hook


@hook("after_version")
def your_turn(ctx: LoopContext):
    if not ctx.passed:
        return ask("This version did not pass. Let the model fix it, or say what it should do.", ["Fix it", "Stop here"], "version")
