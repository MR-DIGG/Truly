"""Text channel (L1 §4): a loopback HTTP API the dashboard and the CLI talk to.

POST /v1/say      {"text": "...", "thread_id": "main"}  → 202 {"request_id"}
GET  /v1/stream   ?thread_id=main                        → SSE: user / status / delta / done
GET  /v1/history  ?thread_id=main&limit=50
GET  /v1/status                                          → models, brain state, what's missing
POST /v1/cancel                                          → stop the request in progress
POST /v1/answer   {"tool_request_id"?, "answer": once|always|deny}   → answer a permission question
GET  /v1/tools                                           → places, drives, connections, changes, reminders, catalog…
POST /v1/places           {"path", "level": look|change|off|none}   (ADR-0017; none = back to the default)
POST /v1/apps             {"app", "allowed"}              apps she may open without asking
POST /v1/changes/undo     {"id"?}                         undo one of her changes (through L4, like she would)
POST /v1/connections/set  {"id", "on"}                    turn a connected app on or off (ADR-0018)
POST /v1/connections/notices {"id", "on"}                 let an app put notes in her window (off by default)
POST /v1/connections/rule {"id", "action", "rule": ask|always|default}
POST /v1/connections/rescan                               look for new connection files now
POST /v1/connections/<id>/notice  {"name", "message"}     an app telling Truly something; header X-Truly-Secret
POST /v1/reminders/cancel {"id"}

GET  /v1/memory           ?thread_id=main   what she remembers: facts, forgotten facts, conversations (ADR-0022)
POST /v1/memory/new       {"thread_id"?}     New conversation: end this one now
POST /v1/memory/remember  {"text"}           add a fact about Ian, as Ian
POST /v1/memory/forget    {"id"}             forget one fact
POST /v1/memory/restore   {"id"}             bring a forgotten fact back

GET  /v1/voice    (WebSocket)  mic audio in, Jason's voice out (ADR-0012)
GET  /v1/voice/status | /v1/voice/profile   (home voice, lock, presets, current voice, Jason's change history)
POST /v1/voice/preview {"description", "prefer"?, "text"?} → audio/wav (ADR-0014)
POST /v1/voice/home    {"description"}   → writes persona/voice.md (Ian's home voice)
POST /v1/voice/lock    {"locked"}        → whether Jason may change his voice
POST /v1/voice/revert  {"version"}       → back to one of Jason's earlier voices (0 = home)
POST /v1/voice/set     {"scope", "description"} → change the current voice now, like Jason would

GET  /v1/live                     live listening (ADR-0023): on/off, mic state, how much sound is kept, start-up mode
POST /v1/live  {"on"?, "keep_audio"?, "start_in"?: window|tray}
POST /v1/live/transcribe {"minutes"?}  → write out the kept sound as text (also posted in the chat)

While Truly is waiting on a permission question, typing "yes", "no" or "always" answers it.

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


def typed_answer(text: str) -> str | None:
    """Ian typing an answer to a pending permission question. None = it's a normal message."""
    t = text.strip()
    if len(t) > 80:
        return None
    if NO.match(t):
        return "deny"
    if ALWAYS.search(t) and not NO.match(t):
        return "always"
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
                reminders=None, voice=None, drives=None, connections=None, dashboard_port: int = localguard.DASHBOARD_PORT) -> ChannelServer:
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
            if u.path == "/v1/memory":
                return self._json(memory.overview(thread))
            if u.path == "/v1/voice":
                return self._voice_socket()
            if u.path == "/v1/voice/status":
                return self._json(voice.rt.status() if voice else {"state": "unavailable", "reason": "voice is off"})
            if u.path == "/v1/live":
                return self._json(live_view())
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
            if u.path.startswith("/v1/connections/") and u.path.endswith("/notice"):
                if connections is None:
                    return self._json({"ok": False, "error": "connections are off"}, 409)
                cid = u.path[len("/v1/connections/"):-len("/notice")]
                code, reply = connections.notice(cid, self.headers.get("X-Truly-Secret", ""), body)
                return self._json(reply, code)
            if u.path in ("/v1/places", "/v1/apps", "/v1/changes/undo") or u.path.startswith("/v1/connections/"):
                return self._settings(u.path, body)
            if u.path in ("/v1/live", "/v1/live/transcribe"):
                return self._live_post(u.path, body)
            if u.path.startswith("/v1/voice/") and u.path != "/v1/voice/status":
                return self._voice_post(u.path.rsplit("/", 1)[1], body)
            if u.path.startswith("/v1/memory/"):
                return self._memory_post(u.path.rsplit("/", 1)[1], body)
            if u.path == "/v1/reminders/cancel" and reminders is not None:
                r = reminders.cancel(str(body.get("id", "")))
                return self._json({"ok": bool(r)}, 200 if r else 404)
            return self._json({"error": "unknown endpoint"}, 404)

        def _memory_post(self, what: str, body: dict):
            """Ian's own memory choices from the History tab (ADR-0022). Each is audited and evented."""
            if what == "new":
                r = memory.new_session(str(body.get("thread_id", "main"))[:64] or "main", actor="ian")
                return self._json({"ok": True, **r})
            if what == "remember":
                text = str(body.get("text", "")).strip()
                if not text or len(text) > 300:
                    return self._json({"ok": False, "error": "a fact is 1 to 300 characters"}, 400)
                f = memory.save_fact(text, source="ian")
                if gov is not None:
                    gov.audit.append({"kind": "memory", "op": "remember", "fact": f["id"], "actor": "ian"})
                return self._json({"ok": True, "fact": f})
            if what in ("forget", "restore"):
                fid = str(body.get("id", ""))[:40]
                ok = (memory.forget_fact(fid, actor="ian", reason="Ian removed it in History") if what == "forget"
                      else memory.restore_fact(fid, actor="ian"))
                if ok and gov is not None:
                    gov.audit.append({"kind": "memory", "op": what, "fact": fid, "actor": "ian"})
                return self._json({"ok": ok}, 200 if ok else 404)
            return self._json({"error": "unknown endpoint"}, 404)

        def _settings(self, path: str, body: dict):
            """Ian's own choices from the Tools tab (ADR-0017, ADR-0018). Each is audited and evented."""
            try:
                if path == "/v1/places" and gov is not None:
                    level = str(body.get("level", ""))
                    e = gov.places.set(str(body.get("path", "")), level)
                    gov.audit.append({"kind": "place", "place": e["path"], "level": level, "actor": "ian"})
                    brain.bus.publish("policy.place.changed", {"place": e["path"], "level": level, "actor": "ian",
                                                               "summary": f"Ian set {e['path']} to {level}"[:140]})
                    return self._json({"ok": True, "place": e})
                if path == "/v1/apps" and gov is not None:
                    app, allowed = str(body.get("app", "")).strip().lower(), bool(body.get("allowed", True))
                    if not app or any(c in app for c in "/\\"):
                        return self._json({"error": "give an app name like notepad"}, 400)
                    gov.places.allow_app(app, allowed)
                    level = "open" if allowed else "none"
                    gov.audit.append({"kind": "place", "place": "app:" + app, "level": level, "actor": "ian"})
                    brain.bus.publish("policy.place.changed", {"place": "app:" + app, "level": level, "actor": "ian",
                                                               "summary": f"Ian set app {app} to {level}"[:140]})
                    return self._json({"ok": True})
                if path == "/v1/changes/undo" and actions is not None:
                    args = {"change_id": str(body["id"])} if body.get("id") else {}
                    import threading
                    from jason.l0_runtime.ids import ulid
                    threading.Thread(target=lambda: actions.invoke(
                        "fs.undo", args, goal="Ian pressed Undo in the Tools tab", request_id="ian-" + ulid(),
                        thread_id="main", step_id="tools-tab", step_span=ulid()), daemon=True).start()
                    return self._json({"ok": True}, 202)
                if connections is not None:
                    if path == "/v1/connections/rescan":
                        connections.scan()
                        return self._json({"ok": True, **connections.listing()})
                    cid = str(body.get("id", ""))
                    if path == "/v1/connections/set":
                        c = connections.set_enabled(cid, bool(body.get("on")))
                        gov and gov.audit.append({"kind": "connection", "connection": cid, "state": c.state,
                                                  "actor": "ian", "manifest": c.hash})
                        return self._json({"ok": True, "state": c.state})
                    if path == "/v1/connections/notices":
                        c = connections.set_notices(cid, bool(body.get("on")))
                        gov and gov.audit.append({"kind": "connection", "connection": cid, "notices": c.notices_on,
                                                  "actor": "ian"})
                        return self._json({"ok": True, "notices_on": c.notices_on})
                    if path == "/v1/connections/rule":
                        action, rule = str(body.get("action", "")), str(body.get("rule", ""))
                        connections.set_rule(cid, action, rule)
                        gov and gov.audit.append({"kind": "connection", "connection": cid, "action": action,
                                                  "rule": rule, "actor": "ian"})
                        return self._json({"ok": True})
            except KeyError:
                return self._json({"error": "not found"}, 404)
            except (ValueError, OSError) as exc:
                return self._json({"error": str(exc)}, 400)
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

        def _live_post(self, path: str, body: dict):
            """ADR-0023: Ian turning live listening on or off, or asking for the kept sound as text."""
            live = getattr(voice, "live", None) if voice else None
            settings = getattr(voice, "settings", None) if voice else None
            if body.get("start_in") in ("window", "tray") and settings is not None:
                settings.update(start_in=body["start_in"])
            if live is None:
                return self._json({**live_view(), "error": "voice is off"}, 409)
            if path == "/v1/live/transcribe":
                minutes = body.get("minutes")
                try:
                    minutes = None if minutes in (None, "") else max(0.1, min(float(minutes), live.keep_minutes))
                    return self._json(live.transcribe(minutes, by="ian", tell=True))
                except (TypeError, ValueError):
                    return self._json({"error": "minutes must be a number"}, 400)
                except RuntimeError as exc:
                    return self._json({"error": str(exc)}, 409)
            if "keep_audio" in body:
                live.set_keep(bool(body["keep_audio"]))
            if "on" in body:
                live.set(bool(body["on"]), by="ian")
            return self._json(live_view())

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

    def answer(tid, ans: str, typed: str | None = None, channel: str = "text_ui") -> bool:
        pending = {a["tool_request_id"]: a for a in actions.asks.pending()} if actions is not None else {}
        item = pending.get(tid) if tid else (list(pending.values())[-1] if pending else None)
        if not item or not actions.asks.answer(item["tool_request_id"], ans):
            return False
        th = item.get("thread_id") or "main"
        if typed:
            hub.send(th, {"type": "user", "request_id": item.get("request_id"), "text": typed, "channel": channel})
        hub.send(th, {"type": "answered", "request_id": item.get("request_id"),
                      "tool_request_id": item["tool_request_id"], "answer": ans})
        return True

    def spoken_answer(text: str) -> bool:
        """ADR-0031: "yes" / "no" said out loud answers her pending question, just like typing it."""
        if actions is None or not actions.asks.pending():
            return False
        ans = typed_answer(text)
        return bool(ans and answer(None, ans, typed=text, channel="voice"))

    if voice is not None and getattr(voice, "out", None) is not None:
        voice.out.answer_hook = spoken_answer

    def live_view() -> dict:
        live = getattr(voice, "live", None) if voice else None
        settings = getattr(voice, "settings", None) if voice else None
        out = live.status() if live is not None else {"on": False, "state": "unavailable",
                                                      "reason": "voice is off", "keep_audio": False}
        out["start_in"] = settings.get("start_in", "window") if settings is not None else "window"
        return out

    def tools_view() -> dict:
        from jason.l4_action import EFFECT_WORDS, INTERNAL
        reg = actions.registry() if actions is not None else {}
        catalog = [{"name": c.name, "effect": c.effect, "effect_words": EFFECT_WORDS.get(c.effect, c.effect),
                    "description": c.description, "source": c.source}
                   for c in reg.values() if c.name not in INTERNAL]
        drive_list = []
        if drives is not None and gov is not None:
            for d in drives.current():
                lvl, _ = gov.places.level_of(d["path"])
                drive_list.append({**d, "level": lvl or "ask"})
        return {
            "places": gov.places.listing() if gov is not None else [],
            "apps": gov.places.app_listing() if gov is not None else [],
            "drives": drive_list,
            "connections": connections.listing() if connections is not None else {"apps": [], "problems": []},
            "changes": actions.journal.recent(20) if actions is not None else [],
            "catalog": catalog,
            "pending": [{k: v for k, v in p.items() if k != "offer"} for p in actions.asks.pending()]
            if actions is not None else [],
            "reminders": {"upcoming": reminders.upcoming(), "recent": reminders.recent(8)} if reminders is not None else
            {"upcoming": [], "recent": []},
            "recent_actions": gov.audit.tail(40) if gov is not None else [],
        }

    return ChannelServer((host, port), H)
