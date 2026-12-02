"""python -m jason.fake_brain --scenario all|a..g [--loop] [--speed 1.0]

Emits fake-brain events into data/eventlog without starting the full host.
"""
from __future__ import annotations

import argparse
import threading

from jason.l0_runtime import egress
from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.config import load
from jason.l0_runtime.eventlog import EventLog

from .runner import run_forever, run_one
from .scenarios import SCENARIOS


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="all")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--speed", type=float, default=1.0)
    args = ap.parse_args()
    egress.install()
    cfg = load()
    bus = EventBus(EventLog(cfg.eventlog_dir), strict=True)
    art = ArtifactStore(cfg.artifacts_dir)
    stop = threading.Event()
    if args.loop:
        run_forever(bus, art, stop)
        return
    keys = list(SCENARIOS) if args.scenario == "all" else list(args.scenario)
    for k in keys:
        rid = run_one(bus, art, k, stop, args.speed)
        print(f"scenario {k}: {rid}")


if __name__ == "__main__":
    main()
