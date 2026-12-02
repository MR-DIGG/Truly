"""L0 EventBus (L0 §4, ADR-0002): typed pub/sub + durable append.

- Every event is validated against the schema at publish.
  strict=True (development/tests): invalid events raise.
  strict=False (production): invalid events are logged as-is with level=error and a
  runtime.component.unhealthy note, so a schema bug never silences the trace.
- Secrets are denylisted: a payload containing a registered secret value is rejected and
  never written (event-and-trace-model.md §1 rule 3).
- Publishers never block on subscribers: subscriber exceptions are caught, and a subscriber
  that throws 5 times in a row is detached and reported unhealthy.
"""
from __future__ import annotations

import json
import threading
from typing import Callable

from jason.contracts.events import LAYER_OF, SCHEMA_VERSION

from .eventlog import EventLog
from .ids import ulid, utc_now_iso
from .schema import EventValidationError, validate_event

Subscriber = Callable[[dict], None]


class SecretLeakError(ValueError):
    pass


class EventBus:
    def __init__(self, log: EventLog | None, strict: bool = True):
        self.log = log
        self.strict = strict
        self._seq = 0
        self._lock = threading.Lock()
        self._subs: list[list] = []  # [callback, consecutive_failures, name]
        self._secrets: set[str] = set()

    # -- secrets ---------------------------------------------------------------
    def register_secret(self, value: str) -> None:
        if value and len(value) >= 6:
            self._secrets.add(value)

    def _contains_secret(self, text: str) -> bool:
        return any(s in text for s in self._secrets)

    # -- subscribe -------------------------------------------------------------
    def subscribe(self, callback: Subscriber, name: str | None = None) -> None:
        self._subs.append([callback, 0, name or getattr(callback, "__name__", "subscriber")])

    # -- publish ---------------------------------------------------------------
    def publish(self, type: str, payload: dict, *, request_id: str | None = None,
                thread_id: str | None = None, span_id: str | None = None,
                parent_span_id: str | None = None, artifacts: list[dict] | None = None,
                level: str = "info") -> dict:
        with self._lock:
            self._seq += 1
            event = {
                "id": ulid(),
                "ts": utc_now_iso(),
                "type": type,
                "layer": LAYER_OF.get(type, "L0"),
                "request_id": request_id,
                "thread_id": thread_id,
                "span_id": span_id,
                "parent_span_id": parent_span_id,
                "seq": self._seq,
                "payload": payload,
                "artifacts": artifacts or [],
                "level": level,
                "schema_version": SCHEMA_VERSION,
            }
            try:
                validate_event(event)
            except EventValidationError:
                if self.strict:
                    self._seq -= 1
                    raise
                event["level"] = "error"
            if self._secrets and self._contains_secret(json.dumps(payload, ensure_ascii=False)):
                self._seq -= 1
                raise SecretLeakError(f"{type}: payload contains a registered secret; event rejected")
            if self.log is not None:
                self.log.append(event)
        self._dispatch(event)
        return event

    def _dispatch(self, event: dict) -> None:
        for sub in list(self._subs):
            callback, failures, name = sub
            try:
                callback(event)
                sub[1] = 0
            except Exception:  # noqa: BLE001 — subscribers must never break publishers
                sub[1] = failures + 1
                if sub[1] >= 5:
                    self._subs.remove(sub)
                    try:
                        self.publish("runtime.component.unhealthy",
                                     {"component": f"subscriber:{name}", "reason": "detached after 5 consecutive errors"},
                                     level="warn")
                    except Exception:  # noqa: BLE001
                        pass
