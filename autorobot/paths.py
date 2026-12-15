"""Where things live. The program folder is replaced by updates. Everything the user owns is in the workspace folder."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES_DIR = ROOT / "modules"
TASKS_DIR = ROOT / "tasks"
PRINTERS_DIR = ROOT / "printers"
RENDERER_DIR = ROOT / "app" / "renderer"
LOCALES_DIR = ROOT / "app" / "locales"


def home_dir() -> Path:
    """The workspace folder. Tests and a second workspace point AUTOROBOT_HOME somewhere else."""
    return Path(os.environ.get("AUTOROBOT_HOME") or Path.home() / ".autorobot")


def sub(*names: str) -> Path:
    """A folder inside the workspace, created when needed."""
    p = home_dir().joinpath(*names)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_atomic(path: Path, data: str | bytes) -> None:
    """Write next to the target, then swap, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    for i in range(20):                     # Windows refuses while another process is reading the file
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 19:
                raise
            import time
            time.sleep(0.02)


def load_dotenv() -> None:
    """Keys from <workspace>/.env (KEY=value). Variables that are already set win."""
    f = home_dir() / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'"))
