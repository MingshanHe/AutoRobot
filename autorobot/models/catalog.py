"""Providers and models: the built-in list, what the user changed, and where the key comes from."""
from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ..msg import msg
from ..settings import Settings
from ..vault import vault
from .base import Adapter, Attachment, ModelError, Usage
from .demos import DEMOS

FILE = Path(__file__).with_name("models.yaml")
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
LOCAL = ("127.0.0.1", "localhost", "::1")


def _builtin() -> dict:
    return yaml.safe_load(FILE.read_text(encoding="utf-8"))


class Catalog:
    """Read through this every time. Settings can change while the app runs."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._doc = _builtin()

    # ------------------------------------------------------------ providers
    def providers(self) -> dict[str, dict]:
        own = self.settings.get("providers") or {}
        out = {}
        for p in self._doc["providers"]:
            o = own.get(p["id"]) or {}
            out[p["id"]] = {**p, "base_url": o.get("base_url") or p.get("base_url"), "off": bool(o.get("off"))}
        return out

    def key(self, provider: str) -> str | None:
        p = self.providers()[provider]
        return vault().get(f"key/{provider}") or next((os.environ[k] for k in p.get("env", []) if os.environ.get(k)), None)

    def key_source(self, provider: str) -> str:
        """saved, env, signin, or nothing."""
        p = self.providers()[provider]
        if vault().get(f"key/{provider}"):
            return "saved"
        if any(os.environ.get(k) for k in p.get("env", [])):
            return "env"
        if p["adapter"] == "anthropic":
            try:
                from .claude import signed_in
                return "signin" if signed_in() else ""
            except Exception:
                return ""
        return ""

    def save_key(self, provider: str, key: str) -> None:
        if provider not in self.providers():
            raise ValueError(msg("There is no provider {}", provider))
        key = key.strip()
        if not key or any(c.isspace() for c in key) or not key.isascii():
            raise ValueError(msg("This does not look like a key. Copy it again without spaces"))
        vault().set(f"key/{provider}", key)

    def delete_key(self, provider: str) -> None:
        vault().delete(f"key/{provider}")

    # ------------------------------------------------------------ models
    def models(self) -> dict[str, dict]:
        own, ps = self.settings.get("models") or {}, self.providers()
        out = {}
        for m in [*self._doc["models"], *(self.settings.get("custom_models") or [])]:
            if m["provider"] not in ps:
                continue
            p, o = ps[m["provider"]], own.get(m["key"]) or {}
            e = {"context": 200_000, "verified": True, "note": "", **m, "adapter": p["adapter"], "base_url": p.get("base_url"), "custom": m not in self._doc["models"]}
            out[m["key"]] = {**e, **{k: o[k] for k in ("effort", "price", "max_output", "off") if k in o}}
        return out

    def get(self, key: str) -> dict:
        m = self.models().get(key)
        if m is None:
            raise ValueError(msg("There is no model {}", key))
        return m

    def ready(self, key: str) -> tuple[bool, str]:
        """Can this model be used now? Looks only at this computer, not at the network."""
        m = self.get(key)
        p = self.providers()[m["provider"]]
        if m["adapter"] == "scripted":
            return True, ""
        if p["off"] or m.get("off"):
            return False, msg("{} is switched off in Settings", p["title"] if p["off"] else m["title"])
        url = p.get("base_url") or ""
        if p.get("local"):
            u = urlsplit(url)
            if u.hostname not in LOCAL:
                return True, ""
            try:
                socket.create_connection((u.hostname, u.port or 80), timeout=0.25).close()
                return True, ""
            except OSError:
                return False, msg("Nothing answers at {}. Start the local model server first", url)
        if p.get("needs_url") and not url:
            return False, msg("Enter the address of {} in Settings", p["title"])
        return (True, "") if self.key_source(m["provider"]) else (False, msg("Add a key for {} in Settings", p["title"]))

    def add(self, provider: str, model: str, title: str = "", price: dict | None = None, effort: str | None = None) -> str:
        if provider not in self.providers():
            raise ValueError(msg("There is no provider {}", provider))
        model = model.strip()
        if not model:
            raise ValueError(msg("Enter the name of the model"))
        key = model if model not in self.models() else f"{provider}:{model}"
        if key in self.models():
            raise ValueError(msg("{} is already in the list", model))
        row: dict[str, Any] = {"key": key, "title": title.strip() or model, "provider": provider, "model": model, "verified": True}
        row |= {k: v for k, v in (("price", price), ("effort", effort)) if v}
        self.settings.set("custom_models", [*(self.settings.get("custom_models") or []), row])
        return key

    def remove(self, key: str) -> None:
        self.settings.set("custom_models", [m for m in self.settings.get("custom_models") or [] if m["key"] != key])

    def describe(self) -> dict:
        ms = []
        for k, m in self.models().items():
            ok, why = self.ready(k)
            ms.append({**{f: m.get(f) for f in ("key", "title", "provider", "model", "effort", "price", "verified", "note", "context", "custom", "off", "adapter")}, "ready": ok, "why": why})
        ps = [{**{f: p.get(f) for f in ("id", "title", "adapter", "base_url", "local", "needs_url", "site", "off", "efforts")}, "key": self.key_source(i)} for i, p in self.providers().items() if i != "scripted"]
        return {"models": ms, "providers": ps, "model": self.settings.get("model")}

    # ------------------------------------------------------------ talking to a provider
    async def test(self, provider: str) -> list[str]:
        """Ask the provider for its models. Costs nothing and shows whether the key works."""
        p = self.providers()[provider]
        f = {"anthropic": "claude", "google": "google_"}.get(p["adapter"], "openai_")
        if not p.get("local") and not self.key_source(provider):
            raise ModelError(msg("Add a key first"), "auth")
        mod = __import__(f"autorobot.models.{f}", fromlist=["models"])
        return await mod.models(self.key(provider), p.get("base_url"))

    async def structured(self, key: str, system: str, text: str, files: list[Attachment], schema: dict) -> tuple[str, Usage]:
        m = self.get(key)
        ok, why = self.ready(key)
        if not ok:
            raise ModelError(why, "auth")
        if m["adapter"] == "scripted":
            raise ModelError(msg("Scripted replay is not a model and cannot read text"), "bad_request")
        f = {"anthropic": "claude", "google": "google_"}.get(m["adapter"], "openai_")
        mod = __import__(f"autorobot.models.{f}", fromlist=["structured"])
        return await mod.structured(m, self.key(m["provider"]), system, text, files, schema)


def supports(entry: dict, example: str | None) -> bool:
    return entry["adapter"] != "scripted" or example in DEMOS


def create(entry: dict, system: str, tools: list[dict], key: str | None) -> Adapter:
    """Only the SDK that is needed gets imported."""
    a = entry["adapter"]
    if a == "scripted":
        from .scripted import ScriptedAdapter as A
    elif a == "anthropic":
        from .claude import ClaudeAdapter as A
    elif a == "google":
        from .google_ import GoogleAdapter as A
    elif a == "openai":
        from .openai_ import ResponsesAdapter as A
    else:
        from .openai_ import CompatAdapter as A
    return A(entry, system, tools, key)
