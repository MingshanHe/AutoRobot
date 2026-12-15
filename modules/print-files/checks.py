"""How the real print turned out. This does not change whether a design passes."""
from autorobot.sdk import Context, Report, check, msg


@check("print_result", "made", "Real print")
def print_result(ctx: Context) -> Report:
    r, d = Report(), ctx.extra.get("print")
    if not d:
        r.skip = "Nothing recorded yet"
        return r
    note = d.get("notes") or ""
    if d["result"] != "It all fits":
        r.fail(msg("{}: {}", d["result"], note) if note else d["result"], where={"part": d["part"]} if d.get("part") else {})
    r.metrics = {k: d[k] for k in ("minutes", "mass_g") if d.get(k) is not None}
    r.summary = d["result"]
    return r
