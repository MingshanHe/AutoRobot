"""Where keys are kept. The stores of Windows and macOS themselves are not touched by a test."""
import sys

from autorobot import vault


def test_memory_vault_keeps_and_forgets():
    v = vault.vault()
    assert v.kind == "memory" and v.get("key/x") is None
    v.set("key/x", "one")
    v.set("key/x", "two")
    assert v.get("key/x") == "two" and vault.vault() is v
    v.delete("key/x")
    v.delete("key/x")
    assert v.get("key/x") is None


def test_each_system_uses_its_own_store(monkeypatch):
    monkeypatch.delenv("AUTOROBOT_VAULT")
    assert vault.vault().kind == {"win32": "windows", "darwin": "mac"}.get(sys.platform, "memory")      # made, but nothing is read or written
