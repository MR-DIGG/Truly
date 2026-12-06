"""L6 HTTP API + SSE (L6 §5). Loopback only. Stdlib server, one thread per connection.

GET  /api/status                 LiveState
GET  /api/traces?limit&class&q   trace summaries
GET  /api/traces/{id}            {trace, events, spans}
GET  /api/traces/{id}/events     NDJSON
GET  /api/artifacts/{hash}       artifact body
GET  /api/metrics                rolling p50/p95 of TTFP/TTFT/TTC per path
GET  /api/events/stream          SSE firehose (?request_id= to filter)
POST /api/control/kill           the kill switch (other controls: 501)
POST /api/control/quit           a normal, clean stop: the window's Quit button (ADR-0023)

Every request passes the local guard (ADR-0013 §1): Host must be this PC (no DNS rebinding), and a POST must come
from the dashboard's own page, so another website can't read traces or press the kill switch.
"""
from __future__ import annotations

import json
import mimetypes
import queue
import statistics
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from jason.l0_runtime import localguard
from jason.l0_runtime.artifacts import ArtifactStore

STATIC = Path(__file__).resolve().parent / "static"


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, int(round(q * (len(values) - 1)))))
    return round(values[k], 1)


class App:
    def __init__(self, store, live, broadcaster, artifacts: ArtifactStore, ingest):
        self.store, self.live, self.bc, self.art, self.ingest = store, live, broadcaster, artifacts, ingest

    def metrics(self) -> dict:
        series = self.store.metric_series(100)
        out = {}
        for path in ("fast", "deliberate"):
            rows = [r for r in series if r.get("path") == path]
            out[path] = {"n": len(rows)}
            for key in ("ttfp_ms", "ttft_ms", "ttc_ms"):
                vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
                out[path][key] = {"p50": _pct(vals, 0.5), "p95": _pct(vals, 0.95)}
        esc = [r for r in series if r.get("escalated")]
        out["escalation_rate"] = round(len(esc) / len(series), 3) if series else None
        return out


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "JasonObserve/0.1"

        def log_message(self, fmt, *args):  # quiet
            pass

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _guard(self, method: str) -> bool:
            port = self.server.server_address[1]
            why = localguard.check(self.headers, port=port, allowed_origins=localguard.dashboard_origins(port),
                                   method=method)
            if why:
                self._json({"error": why}, 403)
                return True
            return False

        def do_GET(self):  # noqa: N802
            if self._guard("GET"):
                return
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            parts = [p for p in u.path.split("/") if p]
            try:
                if u.path == "/api/status":
                    snap = app.live.snapshot()
                    snap["counts"] = app.store.counts()
                    return self._json(snap)
                if u.path == "/api/metrics":
                    return self._json(app.metrics())
                if u.path == "/api/traces":
                    try:
                        limit = max(1, min(500, int(qs.get("limit", 50))))
                    except ValueError:
                        limit = 50
                    return self._json(app.store.traces(limit, qs.get("class"), qs.get("q")))
                if len(parts) == 3 and parts[:2] == ["api", "traces"]:
                    t = app.store.trace(parts[2])
                    return self._json(t) if t else self._json({"error": "not found"}, 404)
                if len(parts) == 4 and parts[:2] == ["api", "traces"] and parts[3] == "events":
                    body = "".join(json.dumps(e) + "\n" for e in app.store.events_for(parts[2])).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if len(parts) == 3 and parts[:2] == ["api", "artifacts"]:
                    data = app.art.get(parts[2])
                    if data is None:
                        return self._json({"error": "not found"}, 404)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if u.path == "/api/events/stream":
                    return self._sse(qs.get("request_id"))
                if u.path.startswith("/api/"):
                    return self._json({"error": "unknown endpoint"}, 404)
                return self._static(u.path)
            except (BrokenPipeError, ConnectionResetError):
                return

        def do_POST(self):  # noqa: N802
            if self._guard("POST"):
                return
            if self.path.startswith("/api/control/"):
                action = self.path.rsplit("/", 1)[-1]
                app.ingest.own("observe.control.issued", {"action": action, "target": "-", "actor": "dashboard"})
                if action == "kill":
                    # L7 kill switch, dashboard trigger: same sentinel the core watches (works even if the core is wedged)
                    (app.ingest.log_dir.parent / "KILL").write_text("dashboard", encoding="utf-8")
                    return self._json({"ok": True, "message": "Kill switch triggered."})
                if action == "quit":
                    # The same clean stop as "Exit Truly" in the tray: the core shuts down, the window goes with it
                    (app.ingest.log_dir.parent / "STOP").write_text("quit from the window", encoding="utf-8")
                    return self._json({"ok": True, "message": "Truly is quitting."})
                return self._json({"error": f"'{action}' isn't available yet"}, 501)
            return self._json({"error": "unknown endpoint"}, 404)

        def _sse(self, request_id: str | None):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = app.bc.add()
            try:
                self.wfile.write(b"retry: 1500\n\n")
                self.wfile.flush()
                last = time.time()
                while True:
                    try:
                        e = q.get(timeout=1.0)
                    except queue.Empty:
                        if time.time() - last > 15:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            last = time.time()
                        continue
                    if request_id and e.get("request_id") != request_id:
                        continue
                    self.wfile.write(b"data: " + json.dumps(e, ensure_ascii=False).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
                    last = time.time()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.bc.remove(q)

        def _static(self, path: str):
            rel = path.lstrip("/") or "index.html"
            f = (STATIC / rel).resolve()
            if STATIC.resolve() not in f.parents or not f.is_file():
                f = STATIC / "index.html"
            if not f.is_file():
                return self._json({"error": "dashboard not built (run tools/build_dashboard.py)"}, 404)
            data = f.read_bytes()
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            if f.suffix == ".js":
                ctype = "text/javascript"
            self.send_response(200)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(app: App, host: str, port: int) -> Server:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("observe must bind to loopback only (ADR-0009)")
    return Server((host, port), make_handler(app))
