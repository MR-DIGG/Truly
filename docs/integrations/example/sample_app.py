"""A complete example app that connects to Truly over http (contract 1.1). Standard library only.

    python sample_app.py                       the app as Ian would open it (here: a console that says so)
    python sample_app.py --truly-background    what Truly runs: no window, just serve her requests
    python sample_app.py notify "text"         send Truly a notice

In background mode a real app shows only its tray icon and no main window, answers Truly on 127.0.0.1,
and exits when Truly sends /truly/v1/quit. A GUI app would also open its window if Ian clicks the tray icon.

It reads its secret from truly-connection.toml next to it. Keep ideas in memory; a real app would save them.
"""
import json
import sys
import threading
import tomllib
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF = tomllib.loads((Path(__file__).with_name("truly-connection.toml")).read_text(encoding="utf-8"))
SECRET = CONF["secret"]
PORT = int(CONF["reach"]["url"].rsplit(":", 1)[1])
IDEAS: list[dict] = []


def capture_idea(args):
    IDEAS.append({"id": len(IDEAS) + 1, "text": args["text"], "tags": args.get("tags", "")})
    i = IDEAS[-1]
    return {"ok": True, "summary": "Saved your idea", "output": f"Saved idea #{i['id']}: {i['text']}"}


def find_ideas(args):
    words = (args.get("words") or "").lower()
    hits = [i for i in IDEAS if words in i["text"].lower() or words in i["tags"].lower()][-20:]
    lines = [f"#{i['id']} {i['text']} [{i['tags']}]" for i in reversed(hits)]
    return {"ok": True, "summary": f"Found {len(hits)} ideas", "output": "\n".join(lines) or "No ideas found."}


def retag_idea(args):
    idea = next((i for i in IDEAS if i["id"] == int(args["id"])), None)
    if idea is None:
        return {"ok": False, "error": f"there's no idea #{args['id']}"}
    old, idea["tags"] = idea["tags"], args["tags"]
    return {"ok": True, "summary": f"Retagged idea #{idea['id']}",
            "output": f"Idea #{idea['id']} tags changed from [{old}] to [{idea['tags']}]. To undo, retag it with [{old}]."}


ACTIONS = {"capture_idea": capture_idea, "find_ideas": find_ideas, "retag_idea": retag_idea}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if self.headers.get("X-Truly-Secret") != SECRET:
            self.reply(403, {"ok": False, "error": "wrong secret"})
            return False
        return True

    def do_GET(self):
        if self.allowed():
            if self.path == "/truly/v1/health":
                return self.reply(200, {"ok": True})
            self.reply(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        if self.path == "/truly/v1/quit":                     # Truly is done with us: save, then exit
            self.reply(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        prefix = "/truly/v1/actions/"
        fn = ACTIONS.get(self.path[len(prefix):]) if self.path.startswith(prefix) else None
        if fn is None:
            return self.reply(404, {"ok": False, "error": "I don't have that action"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            self.reply(200, fn(req.get("args", {})))
        except Exception as exc:  # report, don't crash
            self.reply(200, {"ok": False, "error": f"something went wrong: {exc}"})

    def log_message(self, *a):
        pass


def notify(message: str) -> None:
    req = urllib.request.Request(
        f"http://127.0.0.1:7342/v1/connections/{CONF['id']}/notice",
        data=json.dumps({"name": "idea_due", "message": message}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Truly-Secret": SECRET}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        print(r.status, r.read().decode())


if __name__ == "__main__":
    if sys.argv[1:2] == ["notify"]:
        notify(" ".join(sys.argv[2:]) or "Your idea is due today.")
    else:
        background = "--truly-background" in sys.argv
        if not background:   # a real app would open its main window here
            print(f"{CONF['name']} is open, and answering Truly on 127.0.0.1:{PORT}. Ctrl+C to stop.")
        # a real app would add its tray icon here, in both modes
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
