"""What arrives while Truly works (ADR-0032): notices from connected apps, and a poke when Ian writes or
presses stop. clock.wait sleeps on it, so a long job can wait for an app's "done" instead of ending.

Notices land here whether or not Ian lets an app put notes in her window (ADR-0024 is about the window,
not about Truly hearing back from work she started).
"""
from __future__ import annotations

import threading
import time

KEEP = 500   # the newest notices kept in memory


class Inbox:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._items: list[dict] = []
        self._seq = 0
        self._pokes = 0
        self._poke_note = ""

    @property
    def last_seq(self) -> int:
        with self._cond:
            return self._seq

    def post(self, source: str, source_name: str, name: str, message: str) -> dict:
        with self._cond:
            self._seq += 1
            item = {"seq": self._seq, "at": time.time(), "source": source, "source_name": source_name,
                    "name": name, "message": message}
            self._items.append(item)
            del self._items[:-KEEP]
            self._cond.notify_all()
            return item

    def poke(self, note: str = "") -> None:
        """Ian wrote something, or pressed stop: any wait ends now."""
        with self._cond:
            self._pokes += 1
            self._poke_note = note
            self._cond.notify_all()

    def since(self, seq: int, source: str | None = None) -> list[dict]:
        with self._cond:
            return [i for i in self._items if i["seq"] > seq and (source is None or i["source"] == source)]

    def wait(self, seconds: float, since_seq: int, source: str | None = None,
             cancel: threading.Event | None = None) -> tuple[list[dict], str | None]:
        """Wait until a notice newer than since_seq arrives (from `source` if given), Ian pokes, or time passes.
        Returns (new notices, the poke note or None)."""
        deadline = time.monotonic() + max(0.0, seconds)
        with self._cond:
            pokes = self._pokes
            while True:
                found = [i for i in self._items if i["seq"] > since_seq and (source is None or i["source"] == source)]
                if found:
                    return found, None
                if self._pokes != pokes:
                    return [], self._poke_note
                if cancel is not None and cancel.is_set():
                    return [], "stopped"
                left = deadline - time.monotonic()
                if left <= 0:
                    return [], None
                self._cond.wait(min(left, 1.0))
