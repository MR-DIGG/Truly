"""Runs fake-brain scenarios on the live bus."""
from __future__ import annotations

import random
import threading

from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus

from .scenarios import SCENARIOS, Run


def run_one(bus: EventBus, art: ArtifactStore, key: str, stop: threading.Event | None = None,
            speed: float = 1.0) -> str:
    run = Run(bus=bus, art=art, stop=stop or threading.Event(), speed=speed)
    try:
        SCENARIOS[key](run)
    except StopIteration:
        bus.publish("brain.cancelled", {"request_id": run.request_id, "by": "user", "at_stage": "shutdown"},
                    request_id=run.request_id, thread_id=run.thread_id, span_id=run.root)
    return run.request_id


def run_forever(bus: EventBus, art: ArtifactStore, stop: threading.Event, interval_s: float = 4.0) -> None:
    order = list(SCENARIOS)
    i = 0
    while not stop.is_set():
        key = order[i % len(order)] if i < len(order) else random.choice(order)
        run_one(bus, art, key, stop)
        i += 1
        if stop.wait(interval_s):
            break
