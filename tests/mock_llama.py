"""A stand-in llama-server for tests: same HTTP protocol (/health, /v1/chat/completions with SSE).

The `script` function decides the reply from the request, so tests can drive every stage of the
brain (route, plan, reason, draft, critique, persona checks) deterministically, with no GPU.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

Script = Callable[[dict], str]


def default_script(body: dict) -> str:
    msgs = body.get("messages", [])
    system = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
    last = msgs[-1]["content"] if msgs else ""
    if "STAGE: ROUTE" in system:
        return json.dumps({"request_class": "factual_q", "path": "fast", "confidence": 0.8, "reason": "mock"})
    if "STAGE: PLAN" in system:
        return json.dumps({"rationale": "two steps", "steps": [
            {"id": "s1", "goal": "work out the answer", "done_when": "answer known"},
            {"id": "s2", "goal": "say it briefly", "done_when": "two sentences"}]})
    if "STAGE: CRITIQUE" in system:
        return json.dumps({"verdict": "accept", "checks": [{"name": "answers_the_question", "pass": True, "note": ""}],
                           "revise_notes": "", "tone": "neutral"})
    if "STAGE: PERSONA_CHECK" in system:
        return json.dumps({"contradicts": False, "why": ""})
    if "STAGE: DRAFT" in system:
        return "Here's the answer in one line."
    if "STAGE: REASON_STEP" in system:
        return "Step done."
    if "STAGE: TURN" in system:  # ADR-0027: one path; a plain reply is "done" with the words in "reply"
        reply = "Morning. What are we doing?" if "morning" in last.lower() else "Sure thing, here you go."
        return json.dumps({"thought": "just answer", "tool": "done", "args": {}, "reply": reply})
    if "STAGE: ACT" in system:
        return json.dumps({"thought": "no tools needed", "tool": "done", "args": {}, "notes": "Step done."})
    return "Morning. What are we doing?" if "morning" in last.lower() else "Sure thing — done."


def as_turn(body: dict, text: str) -> str:
    """ADR-0027: the TURN stage replies in JSON. A test script that returns plain words is wrapped as a finished
    reply, so tests can keep scripting what Truly says."""
    msgs = body.get("messages", [])
    system = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
    if "STAGE: TURN" not in system:
        return text
    try:
        d = json.loads(text)
        if isinstance(d, dict) and "tool" in d:
            return text
    except ValueError:
        pass
    return json.dumps({"thought": "answer", "tool": "done", "args": {}, "reply": text})


class MockLlama:
    def __init__(self, script: Script = default_script, chunk_delay_s: float = 0.0, prefill_delay_s: float = 0.0):
        self.script = script
        self.chunk_delay_s = chunk_delay_s
        self.prefill_delay_s = prefill_delay_s
        self.requests: list[dict] = []
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                if self.path == "/health":
                    body = b'{"status":"ok"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):  # noqa: N802
                try:
                    self._post()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client hung up (e.g. Jason cancelled mid-answer)

            def _post(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n))
                mock.requests.append(body)
                text = as_turn(body, mock.script(body))
                time.sleep(mock.prefill_delay_s)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                words = []
                cur = ""
                for ch in text:
                    cur += ch
                    if ch in " \n":
                        words.append(cur)
                        cur = ""
                if cur:
                    words.append(cur)
                for w in words:
                    chunk = {"choices": [{"delta": {"content": w}, "finish_reason": None}]}
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.flush()
                    if mock.chunk_delay_s:
                        time.sleep(mock.chunk_delay_s)
                final = {"choices": [{"delta": {}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 1200, "completion_tokens": len(words)},
                         "timings": {"cache_n": 1100}}
                self.wfile.write(b"data: " + json.dumps(final).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
