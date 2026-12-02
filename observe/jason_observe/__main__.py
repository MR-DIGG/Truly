"""python -m jason_observe — L6 observability backend (separate process from the core).

Starts ingest (tailing data/eventlog) and the loopback HTTP server for the API + dashboard.
"""
from __future__ import annotations

import threading
import webbrowser

from jason.l0_runtime import egress
from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.config import load

from .api import App, serve
from .ingest import Broadcaster, Ingest
from .live import LiveState
from .retention import Retention
from .store import Store


def build(cfg=None):
    cfg = cfg or load()
    store = Store(cfg.observe_db)
    live = LiveState()
    bc = Broadcaster()
    ingest = Ingest(cfg.eventlog_dir, store, live, bc)
    app = App(store, live, bc, ArtifactStore(cfg.artifacts_dir), ingest)
    return cfg, app, ingest


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true", help="open the dashboard in the default browser")
    args = ap.parse_args()
    egress.install()
    cfg, app, ingest = build()
    threading.Thread(target=ingest.run, name="ingest", daemon=True).start()
    retention = Retention(cfg.data_dir, cfg.data_cap_gb, app.store, ingest.own)   # ADR-0009 §6, ADR-0013 §9
    threading.Thread(target=retention.run, name="retention", daemon=True).start()
    server = serve(app, cfg.observe_host, cfg.observe_port)
    url = f"http://{cfg.observe_host}:{cfg.observe_port}/"
    print(f"Jason observe: dashboard at {url}")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        ingest.stop.set()
        retention.stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
