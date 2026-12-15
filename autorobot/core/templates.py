"""Starting points for new modules. @ID@, @NAME@ and @TITLE@ are filled in when one is created. Every template works and passes its own tests."""


def _yaml(place: str, extra: str = "") -> str:
    return f"id: @ID@\nversion: 1.0.0\napi: 1\nplace: {place}\ntitle: \"@TITLE@\"\nsummary: \"\"\n{extra}"


TEMPLATES: dict[str, dict] = {
    "check": {"title": "Check", "summary": "Tests every version that is submitted", "files": {
        "module.yaml": _yaml("checks", "needs: [assembly-geometry]\nsettings:\n  max_grams: {type: number, title: Heaviest robot, default: 300, unit: g}\n"),
        "checks.py": '''from autorobot.sdk import Context, Report, check, msg


@check("@NAME@", stage="print", title="@TITLE@")
def weight(ctx: Context) -> Report:
    """Runs in its own process. The model sees only the report."""
    r, limit = Report(), ctx.settings["max_grams"]
    if ctx.total_mass_g > limit:
        r.fail(msg("The robot is too heavy"), measured=ctx.total_mass_g, limit=limit, unit="g", suggest="Shorten the longest part or use a lighter servo")
    r.summary = msg("{} g", f"{ctx.total_mass_g:.0f}")
    return r
''',
        "test_module.py": '''from autorobot.sdk.testing import sample


def test_light_enough():
    assert sample("swing-link").check("@NAME@", max_grams=1000).status == "pass"


def test_too_heavy():
    assert sample("swing-link").check("@NAME@", max_grams=1).status == "fail"
'''}},
    "tool": {"title": "Tool", "summary": "Gives the model something new to do", "files": {
        "module.yaml": _yaml("design", "needs: [assembly-geometry]\n"),
        "tools.py": '''from autorobot.sdk import ToolContext, ToolError, tool


@tool("@NAME@", "Say here what the tool does and when the model should use it.",
      {"part": {"type": "string", "description": "id of a printed part"}}, ["part"])
def run(ctx: ToolContext, part: str) -> dict:
    """Tools change only the draft. They have no other effect."""
    if part not in ctx.draft.get("parts", {}):
        raise ToolError(f"There is no part {part}")
    return {"features": len(ctx.draft["parts"][part]["features"])}
''',
        "test_module.py": '''from autorobot.sdk.testing import sample


def test_counts_features():
    assert sample("swing-link").tool("@NAME@", part="link")["features"] > 0
'''}},
    "context": {"title": "Context", "summary": "Text that the model reads at the start", "files": {
        "module.yaml": _yaml("context", "settings:\n  style: {type: text, title: Style, default: rounded corners}\n"),
        "prompt.md": "# @TITLE@\n\nWrite here what the model should always know. Use {settings.style} to insert a setting.\n"}},
    "loop": {"title": "Loop rule", "summary": "Decides when a run goes on, asks or stops", "files": {
        "module.yaml": _yaml("loop", "settings:\n  after: {type: number, title: Ask after this many versions, default: 3}\n"),
        "loop.py": '''from autorobot.sdk import LoopContext, ask, hook


@hook("after_version")
def check_in(ctx: LoopContext):
    """Return go, ask(...), pause(...) or stop(...). Returning nothing means go."""
    if not ctx.passed and ctx.counts["versions"] == ctx.settings["after"]:
        return ask("Several versions have failed. Go on?", ["Go on", "Stop here"])
''',
        "test_module.py": '''from autorobot.sdk.testing import loop


def test_asks_after_three():
    assert loop("after_version", versions=3, passed=False, after=3).kind == "ask"
    assert loop("after_version", versions=2, passed=False, after=3).kind == "go"
'''}},
    "action": {"title": "After a pass", "summary": "A button that does something with a passed design", "files": {
        "module.yaml": _yaml("after", "needs: [assembly-geometry]\n"),
        "actions.py": '''import json

from autorobot.sdk import ActionContext, ActionResult, action


@action("run", "@TITLE@", "Say here what the button does.", needs_pass=True)
def run(ctx: ActionContext, values: dict) -> ActionResult:
    out = ctx.dir / "@ID@.json"
    out.write_text(json.dumps({"parts": list(ctx.design["parts"])}), encoding="utf-8")
    return ActionResult("File written", [out.name])
''',
        "test_module.py": '''from autorobot.sdk.testing import sample


def test_writes_file():
    assert sample("swing-link").action("run").files == ["@ID@.json"]
'''}},
    "panel": {"title": "Panel", "summary": "Shows a design in its own way, next to the model", "files": {
        "module.yaml": _yaml("design"),
        "panel/index.html": '''<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>@TITLE@</title>
<style>
  body { font: 14px system-ui, sans-serif; margin: 0; color: #1a1a1a; }
  body.dark { color: #ececec; }
  td { padding: 3px 12px 3px 0; }
  td + td { text-align: right; }
</style>
<table id="t"></table>
<script>
// One file with everything in it. It has no access to the network, your files or the app.
// The app sends the design on screen each time it changes: { design, params, reports, scene, dark, language }
addEventListener('message', (e) => {
  if (e.data?.type !== 'design') return;
  document.body.className = e.data.dark ? 'dark' : '';
  const t = document.getElementById('t');
  t.textContent = '';
  for (const [id, p] of Object.entries(e.data.design.parts)) {
    const row = t.insertRow();
    row.insertCell().textContent = p.title || id;
    row.insertCell().textContent = p.features.length;
  }
});
parent.postMessage({ type: 'ready' }, '*');
</script>
</html>
'''}},
}
