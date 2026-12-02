"""L0 EventLog (L0 §4, ADR-0005): append-only NDJSON, rotated by size.

Appends are asynchronous (L0 §4: "async append to the durable log"): publish() only enqueues;
a writer thread serializes and writes in batches, flushing at least every 50 ms. close() drains
the queue, so a clean shutdown never loses events.

Files are named events-<ULID>.ndjson so lexical order == creation order; L6 tails them in order.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

from .ids import ulid

_STOP = object()


class EventLog:
    def __init__(self, directory: Path, rotate_bytes: int = 256 * 1024 * 1024):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.rotate_bytes = rotate_bytes
        self.on_rotate = None  # callback(old_path, new_path), called from the writer thread
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._fh = None
        self._path: Path | None = None
        self._size = 0
        self.write_errors = 0
        self._open_new(notify=False)
        self._thread = threading.Thread(target=self._writer, name="EventLogWriter", daemon=True)
        self._thread.start()

    @property
    def path(self) -> Path:
        assert self._path is not None
        return self._path

    def _open_new(self, notify: bool = True) -> None:
        old = self._path
        if self._fh:
            self._fh.close()
        self._path = self.directory / f"events-{ulid()}.ndjson"
        self._fh = open(self._path, "a", encoding="utf-8", newline="\n")
        self._size = 0
        if notify and old is not None and self.on_rotate:
            try:
                self.on_rotate(old, self._path)
            except Exception:  # noqa: BLE001
                pass

    def append(self, event: dict) -> None:
        self._q.put(event)

    def _writer(self) -> None:
        while True:
            try:
                item = self._q.get(timeout=0.05)
            except queue.Empty:
                continue
            batch = [item]
            while len(batch) < 512:
                try:
                    batch.append(self._q.get_nowait())
                except queue.Empty:
                    break
            stop = False
            for ev in batch:
                if ev is _STOP:
                    stop = True
                    continue
                try:
                    line = json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
                    self._fh.write(line)
                    self._size += len(line.encode("utf-8"))
                except OSError:
                    self.write_errors += 1
            try:
                self._fh.flush()
            except OSError:
                self.write_errors += 1
            if self._size >= self.rotate_bytes:
                self._open_new()
            if stop:
                return

    def flush(self, timeout: float = 2.0) -> None:
        """Block until everything enqueued so far is on disk (tests, shutdown)."""
        deadline = time.time() + timeout
        while not self._q.empty() and time.time() < deadline:
            time.sleep(0.005)
        time.sleep(0.07)  # let the writer finish the batch it already took

    def writable_check(self) -> bool:
        return self.write_errors == 0

    def close(self) -> None:
        self._q.put(_STOP)
        self._thread.join(timeout=5.0)
        if self._fh:
            self._fh.close()
            self._fh = None
