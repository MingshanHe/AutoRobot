import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from autorobot import library, vault  # noqa: E402

PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY",
                 "DASHSCOPE_API_KEY", "OPENROUTER_API_KEY", "FUSION_MCP_PORT")
SAMPLES = ["swing-link", "planar-arm", "gripper"]


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Every test gets its own workspace folder and an in-memory vault, and never sees a real key."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AUTOROBOT_HOME", str(home))
    monkeypatch.setenv("AUTOROBOT_VAULT", "memory")
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "anthropic"))       # a sign-in made with `ant auth login` on this computer is a key too
    for k in PROVIDER_KEYS:
        monkeypatch.delenv(k, raising=False)
    library.current.cache_clear()
    monkeypatch.setattr(vault, "_vault", None)
    yield home
    library.current.cache_clear()


@pytest.fixture
async def manager(sandbox, monkeypatch):
    """A Manager whose scripted model does not wait between turns. Runs are real processes. Shut down at the end."""
    from autorobot.core.manager import Manager
    from autorobot.models.catalog import Catalog
    m = Manager()
    orig = Catalog.models
    monkeypatch.setattr(Catalog, "models", lambda self: {k: {**v, "delay_s": 0} if v["adapter"] == "scripted" else v for k, v in orig(self).items()})
    yield m
    await m.shutdown()


def sample(name: str) -> dict:
    """A finished design with its task: {design, task}. It passes every built-in check."""
    return json.loads((ROOT / "tasks" / "samples" / f"{name}.json").read_text(encoding="utf-8"))


def rules(printer: str = "bambu-x1c_0.4mm_pla") -> dict:
    from autorobot import printers
    return printers.rules(printers.load(printer))


def assembly(name: str):
    """(Assembly, rules) of a sample design, standing on its ground interface."""
    from autorobot.core.draft import design_assembly
    s = sample(name)
    r = rules()
    return design_assembly(s["design"], s["task"], r), r


def run(coro):
    return asyncio.run(coro)


async def passed_version(m, name: str = "swing-link", model: str = "claude-opus-5-5", **choices) -> tuple[dict, dict]:
    """(project, version): a finished sample design, checked by the real evaluator as if the user had made it. No model is run."""
    s = sample(name)
    p = m.new_project(s["task"].get("title") or name, s["task"].get("prompt") or "Make it.", name, model=model, **choices)
    v = await m.check(p["id"], s["design"], "A finished sample", wait=True)
    return p, v
