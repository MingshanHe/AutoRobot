"""settings.yaml: every choice the user makes in the app. Saved at once, so there is no Save button."""
from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any

import yaml

from .paths import home_dir, write_atomic

LANGUAGES = {"en": "English", "ja": "日本語", "zh": "中文", "ko": "한국어"}
DEFAULTS: dict[str, Any] = {
    "version": 1,
    "language": "en",
    "theme": "light",                       # light, dark
    "text_size": 100,                       # 100, 110, 125
    "notify": True,
    "check_updates": True,
    "first_start_done": False,
    "model": "claude-opus-5-5",
    "limits": {"usd_per_run": 3.0, "usd_per_month": 40.0, "versions": 12, "turns": 100, "minutes": 45, "output_tokens": 200_000},
    "models": {},                           # key -> {effort, price, off}
    "custom_models": [],                    # entries the user added
    "providers": {},                        # id -> {off: true}
    "printer": "bambu-x1c_0.4mm_pla",
    "slicer": "",
    "setup": "Standard",
    "setups": {},
    "github": {"client_id": "", "repo": "", "when": "auto", "traces": False},
}
HEAD = "# AutoRobot settings. The app writes this file. You can edit it while the app is closed. Keys are never stored here.\n"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or home_dir() / "settings.yaml"
        self.lock = threading.RLock()
        self.problem = ""
        self.own: dict = {}
        self.reload()

    def reload(self) -> None:
        with self.lock:
            self.problem = ""
            try:
                self.own = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {} if self.path.exists() else {}
                if not isinstance(self.own, dict):
                    raise ValueError("not a list of settings")
            except (OSError, ValueError, yaml.YAMLError) as e:      # keep the broken file for the user and start with defaults
                self.own, self.problem = {}, f"{type(e).__name__}: {e}"
                try:
                    self.path.replace(self.path.with_suffix(".broken.yaml"))
                except OSError:
                    pass

    @property
    def data(self) -> dict:
        return _merge(DEFAULTS, self.own)

    def get(self, key: str, default: Any = None) -> Any:
        x: Any = self.data
        for k in key.split("/"):
            if not isinstance(x, dict) or k not in x:
                return default
            x = x[k]
        return x

    def set(self, key: str, value: Any) -> None:
        """Keys are paths with slashes, because model and printer names contain dots. None removes the entry."""
        with self.lock:
            x, *rest = [self.own, *key.split("/")]
            for k in rest[:-1]:
                if not isinstance(x.get(k), dict):
                    x[k] = {}
                x = x[k]
            if value is None:
                x.pop(rest[-1], None)
            else:
                x[rest[-1]] = copy.deepcopy(value)
            write_atomic(self.path, HEAD + yaml.safe_dump(self.own, allow_unicode=True, sort_keys=False))
