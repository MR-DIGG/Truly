"""L6 retention (ADR-0009 §6, ADR-0013 §9): keep data/ under its cap on a nearly full drive.

Every pass (10 minutes by default) it measures data/ and publishes observe.data.usage (a warning at 80% of the
cap). Above the cap it frees space, oldest first, until data/ is back under 90% of the cap:

  1. event log files the dashboard has already read in full (never the file the core is writing);
  2. the oldest 10% of stored events and traces, then compacts the store;
  3. artifacts (prompts, model outputs) older than the oldest event still stored;
  4. overwrite backups older than 30 days.

Never touched: memory (Jason's mind), the audit log (its hash chain is the point), grants, reminders, persona
history, and anything outside data/.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

GB = 1024 ** 3
WARN_AT = 0.80
TARGET = 0.90
BACKUP_KEEP_DAYS = 30


def _size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.stat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


class Retention:
    def __init__(self, data_dir: Path, cap_gb: float, store, own, interval_s: float = 600.0):
        """own(type, payload, level=...) publishes an L6 event (Ingest.own)."""
        self.data = Path(data_dir)
        self.cap = int(cap_gb * GB)
        self.store, self.own, self.interval_s = store, own, interval_s
        self.stop = threading.Event()

    # ------------------------------------------------------------------ measure
    def usage(self) -> dict:
        areas = {"eventlog": self.data / "eventlog", "artifacts": self.data / "artifacts",
                 "backups": self.data / "backups", "logs": self.data / "logs"}
        by = {k: _size(v) for k, v in areas.items() if v.exists()}
        by["observe"] = sum(_size(p) for p in self.data.glob("observe.sqlite*"))
        total = _size(self.data) if self.data.exists() else 0
        by["other"] = max(0, total - sum(by.values()))
        return {"used_bytes": total, "cap_bytes": self.cap, "pct": round(100.0 * total / self.cap, 1) if self.cap else 0.0,
                "by_area": by}

    # ------------------------------------------------------------------ prune
    def _eventlogs(self) -> int:
        files = sorted((self.data / "eventlog").glob("events-*.ndjson"))
        removed = 0
        for f in files[:-1]:                       # never the newest: the core may be writing it
            offset, _seq = self.store.get_offset(f.name)
            try:
                if offset < f.stat().st_size:
                    continue                       # not fully read into the store yet
                f.unlink()
                removed += 1
            except OSError:
                continue
            if self._used() <= self._target():
                break
        return removed

    def _artifacts(self, older_than: float) -> int:
        items = []
        for p in (self.data / "artifacts").glob("*/*"):
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if m < older_than:
                items.append((m, p))
        removed = 0
        for _m, p in sorted(items):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
            if removed % 200 == 0 and self._used() <= self._target():
                break
        return removed

    def _backups(self) -> int:
        cutoff = time.time() - BACKUP_KEEP_DAYS * 86400
        removed = 0
        for p in sorted((self.data / "backups").glob("*/*")):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
                    removed += 1
            except OSError:
                pass
        return removed

    def _used(self) -> int:
        return _size(self.data)

    def _target(self) -> int:
        return int(self.cap * TARGET)

    def run_once(self) -> dict:
        u = self.usage()
        level = "warn" if u["used_bytes"] >= self.cap * WARN_AT else "debug"
        self.own("observe.data.usage", u, level=level)
        if u["used_bytes"] <= self.cap:
            return u
        before = u["used_bytes"]
        removed = {"eventlog_files": self._eventlogs(), "events": 0, "artifacts": 0, "backups": 0}
        for _ in range(10):
            if self._used() <= self._target():
                break
            n, _cut = self.store.prune_oldest(0.1)
            removed["events"] += n
            if not n:
                break
        if removed["events"]:
            self.store.compact()
        if self._used() > self._target():
            oldest = self.store.oldest_ts()
            older_than = (datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()
                          if oldest else time.time() - 86400)
            removed["artifacts"] = self._artifacts(older_than)
        if self._used() > self._target():
            removed["backups"] = self._backups()
        after = self._used()
        freed = max(0, before - after)
        self.own("observe.retention.pruned", {
            "freed_bytes": freed, "used_bytes": after, "cap_bytes": self.cap, "removed": removed,
            "summary": f"data/ was over its {self.cap / GB:.0f} GB cap; freed {freed / GB:.2f} GB, oldest first"},
            level="warn")
        return self.usage()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001 — retention must never take the dashboard down
                try:
                    self.own("observe.data.usage", {"used_bytes": 0, "cap_bytes": self.cap, "pct": 0.0,
                                                    "error": repr(exc)[:200]}, level="error")
                except Exception:  # noqa: BLE001
                    pass
            self.stop.wait(self.interval_s)
