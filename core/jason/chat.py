"""python -m jason.chat — talk to Jason from a terminal (the core must be running).

Uses only the loopback chat channel; prints Jason's reply as it streams in.
"""
from __future__ import annotations

import http.client
import json
import sys
import threading

HOST, PORT = "127.0.0.1", 7342


def _listen(done: threading.Event, state: dict) -> None:
    conn = http.client.HTTPConnection(HOST, PORT, timeout=None)
    conn.request("GET", "/v1/stream?thread_id=main")
    resp = conn.getresponse()
    while True:
        line = resp.readline()
        if not line:
            break
        if not line.startswith(b"data: "):
            continue
        msg = json.loads(line[6:])
        if msg.get("request_id") != state.get("rid"):
            continue
        kind = msg.get("type")
        if kind == "status" and msg.get("text"):
            print(f"  ({msg['text']})", flush=True)
        elif kind == "delta":
            print((msg.get("sep", " ") if state.get("started") else "Jason: ") + msg["text"], end="", flush=True)
            state["started"] = True
        elif kind == "done":
            if not state.get("started"):
                print("Jason: " + msg.get("text", ""), end="")
            print(f"\n  [{msg.get('path', '')} {msg.get('ms', '')} ms]" if msg.get("ms") else "", flush=True)
            done.set()


def main() -> None:
    try:
        c = http.client.HTTPConnection(HOST, PORT, timeout=3)
        c.request("GET", "/v1/status")
        status = json.loads(c.getresponse().read())
    except OSError:
        print("Jason isn't running. Start him with start-jason.cmd first.")
        sys.exit(1)
    if status.get("brain") != "real":
        print("Note: Jason's model isn't loaded yet:", ", ".join(status.get("missing") or [status.get("brain", "")]))
    print("Talk to Jason. Ctrl+C to quit.\n")
    state: dict = {}
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        done = threading.Event()
        state.clear()
        t = threading.Thread(target=_listen, args=(done, state), daemon=True)
        t.start()
        import time
        time.sleep(0.15)  # let the stream attach before the request starts
        c = http.client.HTTPConnection(HOST, PORT, timeout=5)
        c.request("POST", "/v1/say", body=json.dumps({"text": text, "channel": "cli"}),
                  headers={"Content-Type": "application/json"})
        state["rid"] = json.loads(c.getresponse().read()).get("request_id")
        done.wait(300)


if __name__ == "__main__":
    main()
