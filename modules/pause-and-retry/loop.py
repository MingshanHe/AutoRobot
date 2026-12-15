"""Errors of the model service: wait and try again when that helps, otherwise pause and say why."""
from autorobot.msg import error_text
from autorobot.sdk import LoopContext, hook, pause


@hook("on_error")
def service(ctx: LoopContext):
    kind, tries = getattr(ctx.error, "kind", "server"), ctx.attempt
    wait = getattr(ctx.error, "retry_after", None) or min(300, 10 * 2 ** tries)
    if kind in ("rate_limit", "offline", "server") and tries < ctx.settings["tries"]:
        text = {"rate_limit": "The provider is limiting requests", "offline": "No connection to the provider", "server": "The provider has a problem"}[kind]
        return pause(text, wait, kind)
    return pause(error_text(ctx.error), None, kind)
