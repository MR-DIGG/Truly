"""Text channel (L1 §4): a loopback HTTP API the dashboard and the CLI talk to.

POST /v1/say      {"text": "...", "thread_id": "main"}  → 202 {"request_id"}
GET  /v1/stream   ?thread_id=main                        → SSE: user / status / delta / done
GET  /v1/history  ?thread_id=main&limit=50
GET  /v1/status                                          → models, brain state, what's missing
POST /v1/cancel                                          → stop the request in progress
POST /v1/answer   {"tool_request_id"?, "answer": once|session|standing|deny}   → answer a permission question
GET  /v1/tools                                           → catalog, grants, pending questions, reminders, recent actions
POST /v1/grants/revoke    {"capability", "scope"}
POST /v1/reminders/cancel {"id"}

GET  /v1/voice    (WebSocket)  mic audio in, Jason's voice out (ADR-0012)
GET  /v1/voice/status | /v1/voice/profile   (home voice, lock, presets, current voice, Jason's change history)
POST /v1/voice/preview {"description", "prefer"?, "text"?} → audio/wav (ADR-0014)
POST /v1/voice/home    {"description"}   → writes persona/voice.md (Ian's home voice)
POST /v1/voice/lock    {"locked"}        → whether Jason may change his voice
POST /v1/voice/revert  {"version"}       → back to one of Jason's earlier voices (0 = home)
POST /v1/voice/set     {"scope", "description"} → change the current voice now, like Jason would

While Jason is waiting on a permission question, typing "yes", "no", "always" or "for this session" answers it.

Loopback only (ADR-0009). Every request passes the local guard (ADR-0013 §1): the Host must be this PC, a
browser POST or WebSocket must come from the dashboard, and POST bodies must be JSON. CORS allows only the dashboard.
"""
from __future__ import annotations

import json
import queue
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from jason.l0_runtime import localguard

ALLOWED_ORIGINS = localguard.dashboard_origins()
YES = re.compile(r"^\s*(y|yes|yeah|yep|yup|sure|ok|okay|go ahead|go for it|do it|allow( it)?|fine|please do|approved?)\b", re.I)
NO = re.compile(r"^\s*(n|no|nope|nah|don'?t|do not|stop|deny|cancel|never mind|nevermind)\b", re.I)
ALWAYS = re.compile(r"\balways\b|\bfrom now on\b|\bdon'?t ask (me )?again\b", re.I)
SESSION = re.compile(r"\b(for )?(this|the) session\b|\bfor now\b|\buntil (you )?restart", re.I)


def typed_answer(text: str) -> str | None:
    """Ian typing an answer to a pending permission question. None = it's a normal message."""
    t = text.strip()
    if len(t) > 80:
        return None
    if NO.match(t):
        return "deny"
    if ALWAYS.search(t) and not NO.match(t):
        return "standing"
    if SESSION.search(t):
        return "session"
    if YES.match(t):
        return "once"
    return None


class ChannelServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def make_server(host: str, port: int, *, perception, brain, hub, memory, status_fn, actions=None, gov=None,
                reminders=None, voice=None, dashboard_port: int = localguard.DASHBOARD_PORT) -> ChannelServer:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("the chat channel must bind to loopback only (ADR-0009)")
    origins = localguard.dashboard_origins(dashboard_port)

    class H(BaseHTTPRequestHandler):
        server_version = "JasonChannel/0.2"

        def log_message(self, *a):
            pass

        def _guard(self, method: str) -> bool:
            """ADR-0013 §1. True = refused (and answered)."""
            why = localguard.check(self.headers, port=self.server.server_address[1], allowed_origins=origins,
                                   method=method, need_json=True)
            if why:
                self._json({"error": why}, 403)
                return True
            return False

        def _cors(self):
            origin = self.headers.get("Origin", "")
            if origin in origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Expose-Headers", "X-Voice-Engine, X-Voice-Label, X-Voice-Approximate")

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):  # noqa: N802 — CORS preflight for the dashboard's POSTs
            if not localguard.host_ok(self.headers.get("Host"), self.server.server_address[1]):
                return self._json({"error": "unexpected Host header"}, 403)
            self.send_response(204)
            self._cors()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_GET(self):  # noqa: N802
            if self._guard("GET"):
                return
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            thread = qs.get("thread_id", "main")[:64]
            if u.path == "/v1/status":
                return self._json(status_fn())
            if u.path == "/v1/history":
                return self._json(memory.history(thread, _int(qs.get("limit"), 50, 1, 500)))
            if u.path == "/v1/stream":
                return self._stream(thread)
            if u.path == "/v1/tools":
                return self._json(tools_view())
            if u.path == "/v1/voice":
                return self._voice_socket()
            if u.path == "/v1/voice/status":
                return self._json(voice.rt.status() if voice else {"state": "unavailable", "reason": "voice is off"})
            if u.path in ("/v1/voice/profile", "/v1/voice/catalog"):
                if not voice:
                    return self._json({"error": "voice is off"}, 404)
                return self._json({**voice.designer.profile(), "status": voice.rt.status()})
            return self._json({"error": "unknown endpoint"}, 404)

        def do_POST(self):  # noqa: N802
            if self._guard("POST"):
                return
            u = urlparse(self.path)
            n = _int(self.headers.get("Content-Length"), -1, -1, 1 << 40)
            if n < 0 or n > localguard.MAX_BODY_BYTES:
                return self._json({"error": "body missing or too large"}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self._json({"error": "body must be JSON"}, 400)
            if not isinstance(body, dict):
                return self._json({"error": "body must be a JSON object"}, 400)
            if u.path == "/v1/say":
                text = str(body.get("text", ""))
                thread = str(body.get("thread_id", "main"))[:64] or "main"
                if actions is not None and actions.asks.pending():
                    ans = typed_answer(text)
                    if ans and answer(None, ans, typed=text):
                        return self._json({"answered": ans}, 200)
                p = perception.perceive(text, thread_id=thread, channel=str(body.get("channel", "text_ui")))
                if p is None:
                    return self._json({"error": "empty or too long"}, 400)
                brain.submit(p)
                return self._json({"request_id": p.request_id, "queued": brain.queue.qsize()}, 202)
            if u.path == "/v1/cancel":
                brain.cancel_current()
                return self._json({"ok": True})
            if u.path == "/v1/answer":
                ok = answer(body.get("tool_request_id"), str(body.get("answer", "")))
                return self._json({"ok": ok}, 200 if ok else 409)
            if u.path == "/v1/grants/revoke" and gov is not None:
                cap, scope = str(body.get("capability", "")), str(body.get("scope", ""))
                ok = gov.grants.revoke(cap, scope)
                if ok:
                    gov.audit.append({"kind": "revoke", "capability": cap, "scope": scope, "actor": "ian"})
                    brain.bus.publish("policy.grant.revoked", {"capability": cap, "scope": scope, "actor": "ian"})
                return self._json({"ok": ok}, 200 if ok else 404)
            if u.path.startswith("/v1/voice/") and u.path != "/v1/voice/status":
                return self._voice_post(u.path.rsplit("/", 1)[1], body)
            if u.path == "/v1/reminders/cancel" and reminders is not None:
                r = reminders.cancel(str(body.get("id", "")))
                return self._json({"ok": bool(r)}, 200 if r else 404)
            return self._json({"error": "unknown endpoint"}, 404)

        def _voice_post(self, what: str, body: dict):
            """ADR-0014: the Voice tab. Ian's actions; Jason's own changes go through L4 jason.voice.edit."""
            from jason.voice.profile import VoiceRejected
            if not voice:
                return self._json({"error": "voice is off"}, 409)
            d = voice.designer
            try:
                if what == "preview":
                    if voice.rt.state != "ready":
                        return self._json({"error": voice.rt.reason or "voice is still loading"}, 409)
                    wav, info = d.preview(str(body.get("description", "")), prefer=str(body.get("prefer", "auto")),
                                          text=body.get("text"))
                    return self._bytes(wav, "audio/wav", {"X-Voice-Engine": info["engine"],
                                                          "X-Voice-Label": info["voice"][:120],
                                                          "X-Voice-Approximate": ", ".join(info["approximate"])})
                if what in ("home", "choose"):
                    return self._json(d.set_home(str(body.get("description", ""))))
                if what == "lock":
                    return self._json(d.set_lock(bool(body.get("locked"))))
                if what == "revert":
                    return self._json(d.revert(_int(body.get("version"), -1, -1, 1 << 30)))
                if what == "set":       # Ian changing the current voice the way Jason would ("for now" etc.)
                    msg = voice.ctl.change(str(body.get("scope", "session")), str(body.get("description", "")),
                                           by="ian", reason="from the Voice tab")
                    return self._json({"ok": True, "summary": msg})
            except (VoiceRejected, ValueError) as exc:
                return self._json({"error": str(exc)}, 400)
            return self._json({"error": "unknown endpoint"}, 404)

        def _bytes(self, data: bytes, ctype: str, headers: dict | None = None):
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, "".join(c for c in str(v) if 32 <= ord(c) < 127))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _voice_socket(self):
            from jason import ws as wsmod
            # do_GET's guard already checked Host and Origin (a WebSocket upgrade always carries Origin from a browser)
            if not voice or voice.rt.state != "ready":
                return self._json({"error": voice.rt.reason if voice else "voice is off",
                                   "state": voice.rt.state if voice else "off"}, 409)
            try:
                sock = wsmod.handshake(self)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            from jason.voice.live import VoiceSession
            VoiceSession(sock, voice.rt, voice.out, perception, brain, brain.bus).run()

        def _stream(self, thread: str):
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            q = hub.subscribe(thread)
            try:
                self.wfile.write(b"retry: 1500\n\n")
                self.wfile.flush()
                last = time.time()
                while True:
                    try:
                        msg = q.get(timeout=1.0)
                    except queue.Empty:
                        if time.time() - last > 15:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            last = time.time()
                        continue
                    self.wfile.write(b"data: " + json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
                    last = time.time()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                hub.unsubscribe(thread, q)

    def answer(tid, ans: str, typed: str | None = None) -> bool:
        pending = {a["tool_request_id"]: a for a in actions.asks.pending()} if actions is not None else {}
        item = pending.get(tid) if tid else (list(pending.values())[-1] if pending else None)
        if not item or not actions.asks.answer(item["tool_request_id"], ans):
            return False
        th = item.get("thread_id") or "main"
        if typed:
            hub.send(th, {"type": "user", "request_id": item.get("request_id"), "text": typed})
        hub.send(th, {"type": "answered", "request_id": item.get("request_id"),
                      "tool_request_id": item["tool_request_id"], "answer": ans})
        return True

    def tools_view() -> dict:
        from jason.l4_action import INTERNAL, REGISTRY
        pol = gov.policy if gov is not None else {}
        default_max = int(pol.get("tiers", {}).get("default_max", 2))
        confirm = set(pol.get("escalation", {}).get("always_confirm_capabilities", []))
        catalog = [{"name": c.name, "tier": c.tier, "side_effects": c.side_effects, "description": c.description,
                    "asks": c.tier > default_max or c.name in confirm}  # inside the allowed folders
                   for c in REGISTRY.values() if c.name not in INTERNAL]
        return {
            "catalog": catalog,
            "grants": gov.grants.listing() if gov is not None else [],
            "pending": actions.asks.pending() if actions is not None else [],
            "reminders": {"upcoming": reminders.upcoming(), "recent": reminders.recent(8)} if reminders is not None else
            {"upcoming": [], "recent": []},
            "recent_actions": gov.audit.tail(40) if gov is not None else [],
        }

    return ChannelServer((host, port), H)
