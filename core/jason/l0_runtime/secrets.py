"""L0 SecretStore (L0 §4).

Reads secrets from Windows Credential Manager (target name "Jason/<name>") via the Win32 API,
so they never sit in plaintext config. Every secret read is registered with the EventBus
denylist so it can't leak into an event. Phase 1 needs no secrets; this is the interface.
"""
from __future__ import annotations

import ctypes
import sys


class SecretMissing(KeyError):
    pass


class SecretStore:
    def __init__(self, bus=None):
        self.bus = bus

    def get(self, name: str) -> str:
        value = self._read_windows(name) if sys.platform == "win32" else None
        if value is None:
            raise SecretMissing(f"secret {name!r} not found in Windows Credential Manager (target 'Jason/{name}')")
        if self.bus is not None:
            self.bus.register_secret(value)
        return value

    @staticmethod
    def _read_windows(name: str) -> str | None:
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)), ("Persist", wintypes.DWORD),
                        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

        advapi = ctypes.windll.advapi32  # type: ignore[attr-defined]
        pcred = ctypes.POINTER(CREDENTIAL)()
        if not advapi.CredReadW(f"Jason/{name}", 1, 0, ctypes.byref(pcred)):  # CRED_TYPE_GENERIC
            return None
        try:
            blob = ctypes.string_at(pcred.contents.CredentialBlob, pcred.contents.CredentialBlobSize)
            try:
                return blob.decode("utf-16-le")
            except UnicodeDecodeError:
                return blob.decode("utf-8", "replace")
        finally:
            advapi.CredFree(pcred)
