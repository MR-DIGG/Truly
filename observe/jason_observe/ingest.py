"""L6 ingest (L6 §2): tails data/eventlog/*.ndjson, validates, stores, and feeds live state + SSE.

L6 only reads. It never writes the core's log. Its own events (observe.*) go straight into
its store and the live stream.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

from jason.l0_runtime.ids import ulid, utc_now_iso
from jason.l0_runtime.schema import EventValidationError, validate_event

from .live import LiveState
from .store import Store


class Broadcaster:
    def __init__(self) -> None:
        self._clients: list[queue.Queue] = []
        self._lock = threading.Lock()

    def add(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=5000)
        with self._lock:
            self._clients.append(q)
        return q

    def remove(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def send(self, event: dict) -> None:
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass  # slow client: drop; it can refetch the trace


class Ingest:
    def __init__(self, log_dir: Path, store: Store, live: LiveState, bus: Broadcaster):
        self.log_dir = Path(log_dir)
        self.store, self.live, self.bus = store, live, bus
        self.stop = threading.Event()
        self.invalid = 0
        self.seq_gaps = 0
        self._own_seq = 0

    # L6's own events
    def own(self, type: str, payload: dict, request_id: str | None = None, level: str = "info") -> None:
        self._own_seq += 1
        e = {"id": ulid(), "ts": utc_now_iso(), "type": type, "layer": "L6", "request_id": request_id,
             "thread_id": None, "span_id": None, "parent_span_id": None, "seq": self._own_seq,
             "payload": payload, "artifacts": [], "level": level, "schema_version": 1}
        self.store.add(e, "observe")
        self.live.apply(e)
        self.bus.send(e)

    def _files(self) -> list[Path]:
        return sorted(self.log_dir.glob("events-*.ndjson")) if self.log_dir.exists() else []

    def poll_once(self) -> int:
        n = 0
        for f in self._files():
            offset, last_seq = self.store.get_offset(f.name)
            size = f.stat().st_size
            if size <= offset:
                continue
            with open(f, "rb") as fh:
                fh.seek(offset)
                chunk = fh.read()
            end = chunk.rfind(b"\n")
            if end < 0:
                continue
            for raw in chunk[: end + 1].splitlines():
                if not raw.strip():
                    continue
                try:
                    e = json.loads(raw)
                except json.JSONDecodeError:
                    self.invalid += 1
                    continue
                try:
                    validate_event(e)
                except EventValidationError:
                    self.invalid += 1
                    e["level"] = "error"
                seq = int(e.get("seq") or 0)
                if seq == 1 and last_seq > 1:
                    last_seq = 0  # core restarted; seq restarts per process
                if last_seq and seq != last_seq + 1:
                    self.seq_gaps += 1
                last_seq = seq
                if self.store.add(e, f.name):
                    opened = self.live.apply(e)
                    if opened:
                        self.own("observe.trace.opened", {"request_id": e["request_id"]}, e["request_id"])
                    self.bus.send(e)
                    closed = self.live.closed_trace(e)
                    if closed:
                        self.own("observe.trace.closed", closed, e["request_id"])
                    n += 1
            self.store.set_offset(f.name, offset + end + 1, last_seq)
            self.store.commit()
        return n

    def replay_store_into_live(self) -> None:
        for e in self.store.recent_events(2000):
            self.live.apply(e, replay=True)

    def run(self) -> None:
        self.replay_store_into_live()
        last_lag_report = 0.0
        while not self.stop.is_set():
            t0 = time.time()
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 — never let ingest die
                self.live.note_error(f"ingest: {exc!r}")
            self.live.ingest = {"invalid": self.invalid, "seq_gaps": self.seq_gaps,
                                "lag_ms": round((time.time() - t0) * 1000, 1)}
            if time.time() - last_lag_report > 30:
                self.own("observe.ingest.lag", {"lag_ms": self.live.ingest["lag_ms"], "backlog": 0}, level="debug")
                last_lag_report = time.time()
            self.stop.wait(0.1)
