"""API keys and sign-in tokens. On Windows they live in Credential Manager, on macOS in the login keychain, encrypted for the signed-in user.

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


class MacVault:
    """Every key is a generic password of the service "AutoRobot" in the login keychain. Keychain Access shows them under that name."""
    kind = "mac"
    SERVICE = "AutoRobot"
    NOT_FOUND = -25300

    def __init__(self) -> None:
        import ctypes
        from ctypes import c_char_p, c_int32, c_long, c_uint32, c_void_p
        self.ct = ctypes
        cf = self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        sec = self.sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        for fn, res, args in ((cf.CFStringCreateWithCString, c_void_p, [c_void_p, c_char_p, c_uint32]), (cf.CFDataCreate, c_void_p, [c_void_p, c_char_p, c_long]),
                              (cf.CFDataGetLength, c_long, [c_void_p]), (cf.CFDataGetBytePtr, c_void_p, [c_void_p]), (cf.CFRelease, None, [c_void_p]),
                              (cf.CFDictionaryCreateMutable, c_void_p, [c_void_p, c_long, c_void_p, c_void_p]), (cf.CFDictionarySetValue, None, [c_void_p, c_void_p, c_void_p]),
                              (sec.SecItemAdd, c_int32, [c_void_p, c_void_p]), (sec.SecItemCopyMatching, c_int32, [c_void_p, ctypes.POINTER(c_void_p)]),
                              (sec.SecItemUpdate, c_int32, [c_void_p, c_void_p]), (sec.SecItemDelete, c_int32, [c_void_p])):
            fn.restype, fn.argtypes = res, args
        self.k = {n: c_void_p.in_dll(sec, n) for n in ("kSecClass", "kSecClassGenericPassword", "kSecAttrService", "kSecAttrAccount", "kSecValueData", "kSecReturnData", "kSecMatchLimit", "kSecMatchLimitOne")}
        self.true = c_void_p.in_dll(cf, "kCFBooleanTrue")
        self.calls = [ctypes.byref(c_void_p.in_dll(cf, n)) for n in ("kCFTypeDictionaryKeyCallBacks", "kCFTypeDictionaryValueCallBacks")]

    def _dict(self, name: str | None = None, **more) -> int:
        """A dictionary for the keychain. Without a name it holds only what is in more. The caller releases it."""
        d = self.cf.CFDictionaryCreateMutable(None, 0, *self.calls)
        pairs = {"kSecClass": self.k["kSecClassGenericPassword"], "kSecAttrService": self.SERVICE, "kSecAttrAccount": name} if name is not None else {}
        for key, v in {**pairs, **more}.items():
            own = self.cf.CFStringCreateWithCString(None, v.encode("utf-8"), 0x08000100) if isinstance(v, str) else self.cf.CFDataCreate(None, v, len(v)) if isinstance(v, bytes) else None
            self.cf.CFDictionarySetValue(d, self.k[key], own or v)
            if own:
                self.cf.CFRelease(own)          # the dictionary keeps it
        return d

    def get(self, name: str) -> str | None:
        q, out = self._dict(name, kSecReturnData=self.true, kSecMatchLimit=self.k["kSecMatchLimitOne"]), self.ct.c_void_p()
        try:
            if self.sec.SecItemCopyMatching(q, self.ct.byref(out)) or not out.value:
                return None
            try:
                return self.ct.string_at(self.cf.CFDataGetBytePtr(out), self.cf.CFDataGetLength(out)).decode("utf-8")
            finally:
                self.cf.CFRelease(out)
        finally:
            self.cf.CFRelease(q)

    def set(self, name: str, secret: str) -> None:
        raw = secret.encode("utf-8")
        q, new, both = self._dict(name), self._dict(kSecValueData=raw), self._dict(name, kSecValueData=raw)
        try:
            e = self.sec.SecItemUpdate(q, new)
            if e == self.NOT_FOUND:
                e = self.sec.SecItemAdd(both, None)
            if e:
                raise OSError(e, "macOS could not save the key")
        finally:
            for d in (q, new, both):
                self.cf.CFRelease(d)

    def delete(self, name: str) -> None:
        q = self._dict(name)
        self.sec.SecItemDelete(q)
        self.cf.CFRelease(q)


Vault = MemoryVault | WindowsVault | MacVault
_vault: Vault | None = None


def vault() -> Vault:
    global _vault
    if _vault is None:
        kind = {"win32": WindowsVault, "darwin": MacVault}.get(sys.platform, MemoryVault)
        _vault = MemoryVault() if os.environ.get("AUTOROBOT_VAULT") == "memory" else kind()
    return _vault
