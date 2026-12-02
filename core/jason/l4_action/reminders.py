"""Reminders (ADR-0011 §5): Jason's clock.

Stored in data/reminders.json, checked every second. When one is due it's published as `clock.reminder.fired`,
sent to the chat and dashboard, and (on Windows) shown as a topmost message box so it reaches Ian even with the
dashboard closed. Reminders that came due while Jason was off fire at startup, marked as missed.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from jason.l0_runtime.ids import ulid

MAX_AHEAD_DAYS = 366


def parse_when(at: str | None, in_minutes, now: datetime | None = None) -> datetime:
    """'2026-10-22 09:00', '9:00', '21:30', '9pm', '9:15 am' (local) or minutes from now."""
    now = now or datetime.now()
    if in_minutes not in (None, ""):
        try:
            mins = float(in_minutes)
        except (TypeError, ValueError):
            raise ValueError("in_minutes must be a number") from None
        if mins <= 0:
            raise ValueError("in_minutes must be more than 0")
        return now + timedelta(minutes=mins)
    if not at:
        raise ValueError("give 'at' (a local time) or 'in_minutes'")
    s = re.sub(r"^(\d{4}-\d\d-\d\d)[tT]", r"\1 ", str(at).strip()).lower()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I%p", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s.upper(), fmt)
            return d.replace(hour=9) if fmt == "%Y-%m-%d" else d
        except ValueError:
            continue
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)?", s)
    if not m:
        raise ValueError(f"I can't read the time '{at}' (use YYYY-MM-DD HH:MM or HH:MM)")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        raise ValueError(f"'{at}' isn't a valid time")
    d = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if d <= now:
        d += timedelta(days=1)  # "9:00" means the next 9:00
    return d


def in_words(seconds: float) -> str:
    m = round(seconds / 60)
    if m < 1:
        return "in under a minute"
    if m < 60:
        return f"in {m} minute{'s' if m != 1 else ''}"
    h, m = divmod(m, 60)
    if h < 24:
        return f"in {h} hour{'s' if h != 1 else ''}" + (f" {m} min" if m else "")
    d = round(h / 24)
    return f"in {d} day{'s' if d != 1 else ''}"


class Reminders:
    def __init__(self, path: Path, on_fire: Callable[[dict], None] | None = None, popup: bool | None = None):
        self.path = Path(path)
        self.on_fire = on_fire
        self.popup = (os.name == "nt") if popup is None else popup
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        try:
            self.items: list[dict] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []
        except (OSError, ValueError):
            self.items = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, text: str, *, at: str | None = None, in_minutes=None) -> dict:
        try:
            due = parse_when(at, in_minutes)
        except ValueError as exc:
            from jason.l4_action import ToolError
            raise ToolError(str(exc)) from None
        now = datetime.now()
        if due <= now - timedelta(minutes=1):
            from jason.l4_action import ToolError
            raise ToolError(f"{due:%Y-%m-%d %H:%M} is in the past")
        if due > now + timedelta(days=MAX_AHEAD_DAYS):
            from jason.l4_action import ToolError
            raise ToolError("that's more than a year away")
        r = {"id": "r-" + ulid()[-6:].lower(), "text": text.strip()[:300], "due": due.timestamp(),
             "created": time.time(), "status": "pending"}
        with self._lock:
            self.items.append(r)
            self._save()
        return {**r, "in_words": in_words(r["due"] - time.time())}

    def upcoming(self) -> list[dict]:
        with self._lock:
            return sorted((dict(r) for r in self.items if r["status"] == "pending"), key=lambda r: r["due"])

    def recent(self, n: int = 10) -> list[dict]:
        with self._lock:
            done = [dict(r) for r in self.items if r["status"] != "pending"]
        return sorted(done, key=lambda r: r.get("fired_at", r["due"]), reverse=True)[:n]

    def cancel(self, rid: str) -> dict | None:
        with self._lock:
            for r in self.items:
                if r["id"] == rid.strip().lower() and r["status"] == "pending":
                    r["status"] = "cancelled"
                    self._save()
                    return dict(r)
        return None

    def check(self, now: float | None = None) -> list[dict]:
        """Fire everything due. Called every second by the loop; callable directly in tests."""
        now = now or time.time()
        fired = []
        with self._lock:
            for r in self.items:
                if r["status"] == "pending" and r["due"] <= now:
                    r["status"] = "fired"
                    r["fired_at"] = now
                    r["missed"] = now - r["due"] > 120
                    fired.append(dict(r))
            if fired:
                cutoff = now - 30 * 86400  # keep a month of history
                self.items = [r for r in self.items if r["status"] == "pending" or r.get("fired_at", r["due"]) > cutoff]
                self._save()
        for r in fired:
            if self.on_fire:
                try:
                    self.on_fire(r)
                except Exception:  # noqa: BLE001
                    pass
            if self.popup:
                threading.Thread(target=_popup, args=(r,), daemon=True).start()
        return fired

    def start(self) -> None:
        def loop() -> None:
            while not self._stop.wait(1.0):
                self.check()
        self.check()  # anything missed while Jason was off
        self._thread = threading.Thread(target=loop, name="Reminders", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def _popup(r: dict) -> None:
    try:
        import ctypes
        when = datetime.fromtimestamp(r["due"]).strftime("%H:%M")
        note = f"\n\n(This was due at {when}; I was off then.)" if r.get("missed") else ""
        # MB_OK | MB_ICONINFORMATION | MB_SYSTEMMODAL | MB_SETFOREGROUND | MB_TOPMOST
        ctypes.windll.user32.MessageBoxW(0, r["text"] + note, "Jason: reminder", 0x0 | 0x40 | 0x1000 | 0x10000 | 0x40000)
    except Exception:  # noqa: BLE001
        pass
