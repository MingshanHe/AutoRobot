"""API keys and sign-in tokens. On Windows they live in Credential Manager, encrypted for the signed-in user.

Elsewhere (development only) they are kept in memory until the app closes. Keys are never logged, synced or sent back to the interface.
"""
from __future__ import annotations

import os
import sys

PREFIX = "AutoRobot/"


class MemoryVault:
    kind = "memory"

    def __init__(self) -> None:
        self._d: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._d.get(name)

    def set(self, name: str, secret: str) -> None:
        self._d[name] = secret

    def delete(self, name: str) -> None:
        self._d.pop(name, None)


class WindowsVault:
    kind = "windows"

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class CRED(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]
        self.ct, self.CRED = ctypes, CRED
        self.dll = ctypes.WinDLL("advapi32", use_last_error=True)
        self.dll.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CRED))]
        self.dll.CredWriteW.argtypes = [ctypes.POINTER(CRED), wintypes.DWORD]
        self.dll.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.dll.CredFree.argtypes = [ctypes.c_void_p]
        self.dll.CredFree.restype = None

    def get(self, name: str) -> str | None:
        p = self.ct.POINTER(self.CRED)()
        if not self.dll.CredReadW(PREFIX + name, 1, 0, self.ct.byref(p)):
            return None
        try:
            return self.ct.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode("utf-8")
        finally:
            self.dll.CredFree(p)

    def set(self, name: str, secret: str) -> None:
        raw = secret.encode("utf-8")
        buf = (self.ct.c_ubyte * len(raw)).from_buffer_copy(raw)
        c = self.CRED(Type=1, TargetName=PREFIX + name, CredentialBlobSize=len(raw), CredentialBlob=buf, Persist=2, UserName="AutoRobot")
        if not self.dll.CredWriteW(self.ct.byref(c), 0):
            raise OSError(self.ct.get_last_error(), "Windows could not save the key")

    def delete(self, name: str) -> None:
        self.dll.CredDeleteW(PREFIX + name, 1, 0)


_vault: MemoryVault | WindowsVault | None = None


def vault() -> MemoryVault | WindowsVault:
    global _vault
    if _vault is None:
        _vault = WindowsVault() if sys.platform == "win32" and os.environ.get("AUTOROBOT_VAULT") != "memory" else MemoryVault()
    return _vault
