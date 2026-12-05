"""Ian's app choices that Truly.exe, her tray icon and the core all read (ADR-0023): data/app-settings.json.

    start_in        "window" | "tray"   how Truly.exe opens when double-clicked
    live_listening  bool                the mic was on when Truly last stopped: turn it back on at start-up
    keep_audio      bool                keep the last few minutes of mic sound in memory, to transcribe on request

Small, boring JSON in the data folder (never the registry or the user profile). Unknown keys are kept.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DEFAULTS = {"start_in": "window", "live_listening": False, "keep_audio": True}


class AppSettings:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        out = dict(DEFAULTS)
        out.update(data)
        if out.get("start_in") not in ("window", "tray"):
            out["start_in"] = "window"
        return out

    def get(self, key: str, default=None):
        return self.load().get(key, default)

    def update(self, **changes) -> dict:
        with self._lock:
            data = self.load()
            data.update(changes)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            return data


def for_root(root: Path) -> AppSettings:
    return AppSettings(Path(root) / "data" / "app-settings.json")
