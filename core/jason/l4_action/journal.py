"""The change journal (ADR-0017 §3): every change Truly makes to Ian's files, and how to take it back.

data/journal.ndjson, one record per change, newest last:
    {"id", "at", "action", "summary", "undo": {...} | null, "undone": false}

Undo kinds:
    move_back       {"now": path, "was": path}           move or rename: put it back
    restore         {"path": path, "backup": path}       edit: the old version comes back (the current one is backed up)
    set_aside       {"path": path}                       a new file or copy: moved to workspace/undone/, never deleted
    remove_folder   {"path": path}                       a new folder: removed if it's still empty
    recreate_folder {"path": path}                       a removed empty folder: made again
Undoing is itself a change and goes through the same permission check (L4 pipeline, capability fs.undo).
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from jason.l0_runtime.ids import ulid, utc_now_iso


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _all(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def record(self, action: str, summary: str, undo: dict | None) -> dict:
        rec = {"id": "c-" + ulid()[-8:].lower(), "at": utc_now_iso(), "action": action, "summary": summary[:300],
               "undo": undo, "undone": False}
        with self._lock, open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def recent(self, n: int = 20) -> list[dict]:
        """Newest first. 'undone' reflects later undo records."""
        with self._lock:
            recs = self._all()
        undone = {r["undid"] for r in recs if r.get("undid")}
        out = []
        for r in reversed(recs):
            if r.get("undid"):
                continue
            out.append(dict(r, undone=r["id"] in undone))
            if len(out) >= n:
                break
        return out

    def get(self, entry_id: str | None) -> dict | None:
        """An entry by id, or the newest change that can still be undone."""
        items = self.recent(500)
        if entry_id:
            return next((r for r in items if r["id"] == entry_id), None)
        return next((r for r in items if r["undo"] and not r["undone"]), None)

    def mark_undone(self, entry_id: str, summary: str) -> None:
        rec = {"id": "c-" + ulid()[-8:].lower(), "at": utc_now_iso(), "action": "fs.undo", "summary": summary[:300],
               "undo": None, "undid": entry_id}
        with self._lock, open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
