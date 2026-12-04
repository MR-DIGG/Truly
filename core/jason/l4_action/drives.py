"""Drives on Ian's PC (ADR-0017 §2): what's plugged in, how big, how full.

Only the Windows drive table and each local volume's own label and size are read. Network drives are listed by
letter (so Truly can say what they are) but never touched: no label, no size, nothing that would talk to the
network (ADR-0009).
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from jason.l7_governance import drive_type


@dataclass
class Drive:
    letter: str          # "C"; "/" off Windows
    kind: str            # fixed | removable | cd | network | ramdisk | unknown
    label: str = ""
    filesystem: str = ""
    total: int = 0
    free: int = 0
    ready: bool = True   # False: an empty card reader or CD drive


def _letters() -> list[str]:
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [chr(65 + i) for i in range(26) if mask >> i & 1]


def _volume_info(letter: str) -> tuple[str, str, bool]:
    """(label, filesystem, ready). Asks Windows not to show 'insert a disk' boxes for empty drives."""
    import ctypes
    k32 = ctypes.windll.kernel32
    old = k32.SetErrorMode(0x0001 | 0x8000)          # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
    try:
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        ok = k32.GetVolumeInformationW(f"{letter}:\\", name, 261, None, None, None, fs, 261)
        return (name.value, fs.value, True) if ok else ("", "", False)
    finally:
        k32.SetErrorMode(old)


def list_drives() -> list[Drive]:
    if os.name != "nt":
        u = shutil.disk_usage("/")
        return [Drive("/", "fixed", "root", "", u.total, u.free)]
    out = []
    for letter in _letters():
        kind = drive_type(letter)
        if kind == "none":
            continue
        d = Drive(letter, kind)
        if kind == "network":
            d.ready = False                               # never touched: Truly is offline
            out.append(d)
            continue
        d.label, d.filesystem, d.ready = _volume_info(letter)
        if d.ready:
            try:
                u = shutil.disk_usage(f"{letter}:\\")
                d.total, d.free = u.total, u.free
            except OSError:
                d.ready = False
        out.append(d)
    return out


def network_drives() -> list[str]:
    """Letters of mapped network drives. The sandbox refuses them (it can't call Windows itself)."""
    if os.name != "nt":
        return []
    return [x for x in _letters() if drive_type(x) == "network"]
