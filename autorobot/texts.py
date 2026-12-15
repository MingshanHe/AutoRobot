"""Text for files that people read: parts list and assembly notes. Uses the same dictionaries as the interface."""
from __future__ import annotations

import json
from functools import lru_cache

from .msg import Msg, fill
from .paths import LOCALES_DIR


@lru_cache(maxsize=8)
def words(language: str) -> dict[str, str]:
    f = LOCALES_DIR / f"{language}.json"
    return json.loads(f.read_text(encoding="utf-8")) if language != "en" and f.exists() else {}


class Texts:
    """t(msg("Clamps {} mm", 3)) or t("Screw") in the chosen language. Text without a translation stays English."""

    def __init__(self, language: str = "en"):
        self.language, self.words = language, words(language)

    def __call__(self, text: str) -> str:
        if isinstance(text, Msg):
            return fill(self.words.get(text.key) or text.key, [self(a) if isinstance(a, str) else a for a in text.args])
        return self.words.get(text) or text
