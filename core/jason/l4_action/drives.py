"""Drive watcher (ADR-0017 §4): Truly notices when a drive is plugged in or taken out.

It checks every few seconds (policy [drives].check_every_s). The first check is the baseline, so only
changes after startup are announced. A new drive is in no place, so she asks before looking in it, until
Ian gives it a level (dashboard, or answering "always").

Network drives are listed but never touched: their real path is a network path, which L7 refuses (ADR-0009).
"""
from __future__ import annotations

import os
import shutil
import string
import threading
from typing import Callable

KINDS = {2: "removable", 3: "fixed", 4: "network", 5: "cd/dvd", 6: "ram disk"}


def windows_drives() -> list[dict]:
    import ctypes
    k32 = ctypes.windll.kernel32
    old = ctypes.c_uint()
    k32.SetThreadErrorMode(0x0001 | 0x8000, ctypes.byref(old))  # no "insert a disk" pop-ups
    try:
        mask = k32.GetLogicalDrives()
        out = []
        for i, letter in enumerate(string.ascii_uppercase):
            if not mask & (1 << i):
                continue
            root = f"{letter}:\\"
            kind = KINDS.get(k32.GetDriveTypeW(root), "other")
            label, total, free = "", 0, 0
            if kind != "network":   # asking a network drive anything would reach the network
                buf = ctypes.create_unicode_buffer(261)
                if k32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
                    label = buf.value
                else:
                    if kind in ("removable", "cd/dvd"):
                        continue        # an empty card reader or disc drive: nothing plugged in
                try:
                    u = shutil.disk_usage(root)
                    total, free = u.total, u.free
                except OSError:
                    pass
            out.append({"path": f"{letter}:", "label": label, "kind": kind, "total": total, "free": free})
        return out
    finally:
        k32.SetThreadErrorMode(old.value, None)


def posix_drives() -> list[dict]:
    """Not Ian's PC (tests, development): / plus anything mounted under /media or /mnt."""
    out = []
    for base in ("/", *(os.path.join(b, n) for b in ("/media", "/mnt") if os.path.isdir(b)
                        for n in sorted(os.listdir(b)))):
        if os.path.ismount(base) or base == "/":
            try:
                u = shutil.disk_usage(base)
                out.append({"path": base, "label": os.path.basename(base), "kind": "fixed", "total": u.total,
                            "free": u.free})
            except OSError:
                continue
    return out


class DriveWatcher:
    def __init__(self, publish: Callable[[str, dict], None], *, lister: Callable[[], list[dict]] | None = None,
                 every_s: float = 5.0, on_added: Callable[[dict], None] | None = None):
        self.publish = publish
        self.lister = lister or (windows_drives if os.name == "nt" else posix_drives)
        self.every_s = max(1.0, float(every_s))
        self.on_added = on_added
        self._known: dict[str, dict] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def current(self) -> list[dict]:
        with self._lock:
            known = self._known
        return list(known.values()) if known is not None else self.check()

    def check(self) -> list[dict]:
        """One look at the drives; announces what changed since the last look."""
        try:
            now = {d["path"].upper(): d for d in self.lister()}
        except Exception:  # noqa: BLE001 — a flaky drive API must never stop Truly
            return list((self._known or {}).values())
        with self._lock:
            before, self._known = self._known, now
        if before is not None:
            for key in now.keys() - before.keys():
                d = now[key]
                name = f"{d['path']} ({d['label']})" if d.get("label") else d["path"]
                self.publish("fs.drive.added", {"drive": d["path"], "label": d.get("label", ""), "kind": d["kind"],
                                                "summary": f"Drive plugged in: {name}, {d['kind']}"[:140]})
                if self.on_added:
                    self.on_added(d)
            for key in before.keys() - now.keys():
                d = before[key]
                self.publish("fs.drive.removed", {"drive": d["path"], "label": d.get("label", ""),
                                                  "summary": f"Drive taken out: {d['path']}"[:140]})
        return list(now.values())

    def start(self) -> None:
        def loop() -> None:
            self.check()
            while not self._stop.wait(self.every_s):
                self.check()
        threading.Thread(target=loop, name="DriveWatcher", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
