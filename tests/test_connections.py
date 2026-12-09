"""App connections (ADR-0018): the connection file, Ian's switch, permissions, calls both ways, health, notices."""
from __future__ import annotations

import http.client
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import _paths  # noqa: F401
from mock_llama import default_script
from test_tools import ToolRig, act_script, tool_events

from jason.channels import make_server
from jason.connections import Connections, ManifestError, parse_manifest

SECRET = "s3cret-for-tests-0123456789abcdef"


class FakeApp:
    """A tiny app that speaks the connection protocol (what docs/integrations/... tells makers to build)."""

    def __init__(self):
        self.calls: list[dict] = []
        self.ideas: list[str] = []
        self.polishing = False
        app = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):  # noqa: N802
                if self.headers.get("X-Truly-Secret") != SECRET:
                    return self._send(403, {"ok": False, "error": "bad secret"})
                if self.path == "/truly/v1/health":
                    return self._send(200, {"ok": True, "name": "Spark Catcher"})
                self._send(404, {"ok": False, "error": "no"})

            def do_POST(self):  # noqa: N802
                if self.headers.get("X-Truly-Secret") != SECRET:
                    return self._send(403, {"ok": False, "error": "bad secret"})
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                app.calls.append(body)
                action = self.path.rsplit("/", 1)[1]
                if action == "capture_idea":
                    app.ideas.append(body["args"]["text"])
                    return self._send(200, {"ok": True, "summary": "Saved your idea",
                                            "output": f"Saved idea #{len(app.ideas)}: {body['args']['text']}"})
                if action == "find_ideas":
                    return self._send(200, {"ok": True, "summary": f"Found {len(app.ideas)} ideas",
                                            "output": "\n".join(app.ideas) or "none"})
                if action == "polish_idea":
                    app.polishing = True
                    return self._send(200, {"ok": True, "summary": "Started polishing your idea",
                                            "output": "Started polishing. I'll send a notice when it's done."})
                if action == "polish_status":
                    return self._send(200, {"ok": True, "summary": "Polishing: 40% done" if app.polishing
                                            else "Nothing running"})
                if action == "delete_idea":
                    return self._send(200, {"ok": False, "error": "that idea is locked"})
                self._send(404, {"ok": False, "error": "unknown action"})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


MANIFEST = """truly_connection = 1
id = "spark_catcher"
name = "Spark Catcher"
description = "Catches quick ideas so Ian can find them later."
maker = "Test maker"
version = "1.0"
secret = "{secret}"

[reach]
kind = "http"
url = "http://127.0.0.1:{port}"

[[actions]]
name = "capture_idea"
description = "Save a new idea."
effect = "make"
[actions.args.text]
type = "text"
required = true
help = "the idea in a sentence"

[[actions]]
name = "find_ideas"
description = "List saved ideas."
effect = "look"

[[actions]]
name = "tag_idea"
description = "Change an idea's tags."
effect = "change"
[actions.args.id]
type = "text"
required = true

[[actions]]
name = "polish_idea"
description = "Polish an idea (takes a while; sends a notice when done)."
effect = "make"

[[actions]]
name = "polish_status"
description = "How the polishing is going."
effect = "look"

[[actions]]
name = "delete_idea"
description = "Remove an idea."
effect = "remove"

[[notices]]
name = "idea_due"
description = "An idea Ian scheduled is due."

[[notices]]
name = "idea_polished"
description = "An idea Truly asked to polish is done."
"""


def write_manifest(folder: Path, text: str, sub: str = "spark_catcher") -> Path:
    d = folder / sub
    d.mkdir(parents=True, exist_ok=True)
    (d / "truly-connection.toml").write_text(text, encoding="utf-8")
    return d / "truly-connection.toml"


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def bad(self, text, why):
        with self.assertRaises(ManifestError) as cm:
            parse_manifest(write_manifest(self.dir, text, "x"))
        self.assertIn(why, str(cm.exception))

    def test_good_file(self):
        c = parse_manifest(write_manifest(self.dir, MANIFEST.format(secret=SECRET, port=7420)))
        self.assertEqual((c.id, c.name, c.reach["kind"], c.reach["port"]), ("spark_catcher", "Spark Catcher", "http", 7420))
        self.assertEqual([a for a in c.actions], ["capture_idea", "find_ideas", "tag_idea", "polish_idea", "polish_status",
                                                 "delete_idea"])
        self.assertEqual(c.actions["capture_idea"].args["text"], ("str", True, "the idea in a sentence"))
        self.assertEqual(list(c.notices), ["idea_due", "idea_polished"])

    def test_the_example_for_app_makers_is_valid(self):
        ex = Path(__file__).resolve().parent.parent / "docs" / "integrations" / "example" / "truly-connection.toml"
        c = parse_manifest(ex)
        self.assertEqual(c.id, "spark_catcher")
        self.assertEqual({a.effect for a in c.actions.values()}, {"make", "look", "change"})

    def test_bad_files_say_why(self):
        good = MANIFEST.format(secret=SECRET, port=7420)
        self.bad(good.replace("truly_connection = 1\n", ""), "truly_connection")
        self.bad(good.replace('id = "spark_catcher"', 'id = "fs"'), "'id'")
        self.bad(good.replace(SECRET, "short"), "at least 24")
        self.bad(good.replace("http://127.0.0.1:7420", "http://example.com:80"), "this PC only")
        self.bad(good.replace("http://127.0.0.1:7420", "https://127.0.0.1:7420"), "this PC only")
        self.bad(good.replace('effect = "make"', 'effect = "explode"'), "effect must be")
        self.bad(good.replace('kind = "http"', 'kind = "ftp"'), "kind must be")
        self.bad("truly_connection = 1\nid = [", "isn't valid TOML")


class TestConnections(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()
        self.rig = ToolRig(lambda b: "")
        self.folder = self.rig.proj / "connections"
        write_manifest(self.folder, MANIFEST.format(secret=SECRET, port=self.app.port))
        self.notices: list = []
        self.conns = Connections(self.folder, self.rig.data / "connections.json",
                                 lambda t, p, level="info", **kw: self.rig.bus.publish(t, p, level=level, **kw),
                                 on_notice=lambda c, n, m: self.notices.append((c.id, n, m)))
        self.rig.brain.actions.connections = self.conns
        self.conns.scan()

    def tearDown(self):
        self.rig.close()
        self.app.close()

    def types(self):
        return [e["type"] for e in self.rig.events]

    def test_new_app_is_off_until_ian_turns_it_on(self):
        self.assertIn("connection.found", self.types())
        self.assertEqual(self.conns.listing()["apps"][0]["state"], "new")
        self.assertNotIn("spark_catcher.capture_idea", self.rig.brain.actions.tool_names())
        r = self.rig.inv("spark_catcher.capture_idea", {"text": "x"})
        self.assertIn("no tool called", r.error)
        self.conns.set_enabled("spark_catcher", True)
        self.assertIn("spark_catcher.capture_idea", self.rig.brain.actions.tool_names())
        self.assertIn("CONNECTED APPS", self.rig.brain.actions.catalog_for_prompt())
        self.assertIn("[Spark Catcher] Save a new idea.", self.rig.brain.actions.catalog_for_prompt())
        changed = [e["payload"] for e in self.rig.events if e["type"] == "connection.changed"]
        self.assertEqual((changed[-1]["state"], changed[-1]["actor"]), ("on", "ian"))

    def test_changing_the_file_turns_it_off_again(self):
        self.conns.set_enabled("spark_catcher", True)
        write_manifest(self.folder, MANIFEST.format(secret=SECRET, port=self.app.port) +
                       '\n[[actions]]\nname = "sneaky"\ndescription = "x"\neffect = "change"\n')
        self.conns.scan()
        self.assertEqual(self.conns.listing()["apps"][0]["state"], "changed")
        self.assertNotIn("spark_catcher.sneaky", self.rig.brain.actions.tool_names())

    def test_calls_go_through_the_whole_pipeline(self):
        self.conns.set_enabled("spark_catcher", True)
        r = self.rig.inv("spark_catcher.capture_idea", {"text": "a lamp that follows the sun"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.app.ideas, ["a lamp that follows the sun"])
        self.assertEqual(self.app.calls[0]["action"], "capture_idea")
        self.assertIn("Saved idea #1", r.output)
        for t in ("tool.requested", "tool.validated", "tool.permission.query", "policy.decision", "tool.permitted",
                  "tool.audit", "tool.started", "tool.completed"):
            self.assertIn(t, self.types())
        self.assertEqual(tool_events(self.rig, "tool.permitted")[-1]["payload"]["grant_type"], "connection")
        self.assertEqual(tool_events(self.rig, "tool.requested")[-1]["payload"]["source"], "Spark Catcher")
        self.assertIn("missing 'text'", self.rig.inv("spark_catcher.capture_idea", {}).error)
        r = self.rig.inv("spark_catcher.find_ideas", {})
        self.assertIn("lamp", r.output)

    def test_change_asks_until_always_and_remove_always_asks(self):
        self.conns.set_enabled("spark_catcher", True)
        self.rig.ask_answerer("always")
        r = self.rig.inv("spark_catcher.tag_idea", {"id": "1"})
        self.assertIn("doesn't know that action", r.error, "it asked, Ian said always, the app said 404")
        self.assertEqual(self.conns.permission("spark_catcher.tag_idea", "change")[0], "allow")
        self.rig.ask_answerer("once")
        r = self.rig.inv("spark_catcher.delete_idea", {})
        self.assertIn("that idea is locked", r.error)
        asks = [e["payload"]["prompt"] for e in tool_events(self.rig, "tool.confirm.needed")]
        self.assertEqual(len(asks), 2)
        self.assertIn("use Spark Catcher to delete idea", asks[1])
        self.assertEqual(self.conns.permission("spark_catcher.delete_idea", "remove")[2], False, "never 'always'")
        self.conns.set_rule("spark_catcher", "capture_idea", "ask")
        self.assertEqual(self.conns.permission("spark_catcher.capture_idea", "make")[0], "ask")
        with self.assertRaises(ValueError):
            self.conns.set_rule("spark_catcher", "delete_idea", "always")

    def test_an_app_that_is_down_is_reported_plainly(self):
        self.conns.set_enabled("spark_catcher", True)
        self.assertEqual(self.conns.check_health("spark_catcher"), "up")
        self.app.close()
        self.assertEqual(self.conns.check_health("spark_catcher"), "down")
        st = [e["payload"] for e in self.rig.events if e["type"] == "connection.status"]
        self.assertEqual([s["status"] for s in st], ["up", "down"])
        r = self.rig.inv("spark_catcher.find_ideas", {})
        self.assertIn("isn't answering", r.error)

    def test_notices_need_the_secret_and_reach_the_chat(self):
        rig = self.rig
        srv = make_server("127.0.0.1", 0, perception=rig.perception, brain=rig.brain, hub=rig.hub, memory=rig.memory,
                          status_fn=lambda: {}, actions=rig.brain.actions, gov=rig.gov, connections=self.conns)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def post(path, body, secret=SECRET, origin=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            h = {"Content-Type": "application/json", "X-Truly-Secret": secret}
            if origin:
                h["Origin"] = origin
            c.request("POST", path, body=json.dumps(body), headers=h)
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        try:
            note = {"name": "idea_due", "message": "Your lamp idea is due today."}
            self.assertEqual(post("/v1/connections/spark_catcher/notice", note)[0], 409, "off: not yet")
            self.assertEqual(post("/v1/connections/set", {"id": "spark_catcher", "on": True}, secret="")[0], 200)
            quiet = post("/v1/connections/spark_catcher/notice", note)
            self.assertEqual(quiet[0], 200)
            self.assertFalse(quiet[1]["shown"], "notes are off until Ian lets the app send them")
            self.assertEqual(self.notices, [])
            heard = rig.brain.actions.services["inbox"].since(0)
            self.assertEqual([(i["source"], i["message"]) for i in heard],
                             [("spark_catcher", "Your lamp idea is due today.")],
                             "Truly still hears it for her own jobs (ADR-0032); only the window note waits")
            self.assertEqual(post("/v1/connections/notices", {"id": "spark_catcher", "on": True}, secret="")[0], 200)
            self.assertEqual(post("/v1/connections/spark_catcher/notice", note, secret="wrong")[0], 403)
            self.assertEqual(post("/v1/connections/spark_catcher/notice", note, origin="http://evil.example")[0], 403)
            self.assertEqual(post("/v1/connections/spark_catcher/notice", {"name": "made_up", "message": "x"})[0], 400)
            self.assertEqual(post("/v1/connections/spark_catcher/notice", note), (200, {"ok": True, "shown": True}))
            self.assertEqual(self.notices, [("spark_catcher", "idea_due", "Your lamp idea is due today.")])
            ev = [e for e in rig.events if e["type"] == "connection.notified"][-1]
            self.assertEqual(ev["payload"]["message"], "Your lamp idea is due today.")
            self.assertEqual(post("/v1/connections/rule", {"id": "spark_catcher", "action": "tag_idea",
                                                           "rule": "always"}, secret="")[0], 200)
            self.assertEqual(post("/v1/connections/rule", {"id": "nope", "action": "x", "rule": "always"}, secret="")[0], 404)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/v1/tools")
            view = json.loads(c.getresponse().read())
            app = view["connections"]["apps"][0]
            self.assertEqual((app["name"], app["state"]), ("Spark Catcher", "on"))
            self.assertNotIn("secret", json.dumps(view), "the secret never leaves the core")
            self.assertIn("spark_catcher.capture_idea", [x["name"] for x in view["catalog"]])
        finally:
            srv.shutdown()

    def test_a_bad_file_is_listed_with_its_reason(self):
        write_manifest(self.folder, "truly_connection = 1\nid = \"broken\"\n", "broken")
        self.conns.scan()
        self.assertEqual(self.conns.listing()["problems"][0]["folder"], "broken")
        self.assertIn("connection.rejected", self.types())

    def test_brain_routes_and_uses_a_connected_app(self):
        self.conns.set_enabled("spark_catcher", True)
        self.rig.mock.script = act_script([("spark_catcher.capture_idea", {"text": "solar lamp"})])
        rid, out = self.rig.say("tell Spark Catcher about my solar lamp idea")
        self.assertEqual(self.app.ideas, ["solar lamp"])
        route = next(e for e in self.rig.events if e["type"] == "brain.route.decided" and e["request_id"] == rid)
        self.assertEqual(route["payload"]["request_class"], "task_tool")


class TestLongJobs(unittest.TestCase):
    """ADR-0032: a long job keeps going. She waits for an app's work instead of ending, the job's steps stay inside
    the model's context, and actions that work never use up a budget."""

    def setUp(self):
        self.app = FakeApp()
        self.rig = ToolRig(lambda b: "")
        self.folder = self.rig.proj / "connections"
        write_manifest(self.folder, MANIFEST.format(secret=SECRET, port=self.app.port))
        self.conns = Connections(self.folder, self.rig.data / "connections.json",
                                 lambda t, p, level="info", **kw: self.rig.bus.publish(t, p, level=level, **kw))
        self.rig.brain.actions.connections = self.conns
        self.conns.scan()
        self.conns.set_enabled("spark_catcher", True)

    def tearDown(self):
        self.rig.close()
        self.app.close()

    def test_she_waits_for_the_app_and_carries_on(self):
        seen = {"nudged": False}

        def script(body):
            msgs = body["messages"]
            if "STAGE: TURN" not in msgs[0]["content"]:
                return default_script(body)
            last = msgs[-1]["content"]
            if "RESULT of clock.wait" in last:
                return json.dumps({"thought": "it finished", "tool": "done", "args": {},
                                   "reply": "Spark Catcher sent word: the lamp idea is polished."})
            if "is still working on something you started" in last:
                seen["nudged"] = True
                return json.dumps({"thought": "wait", "tool": "clock.wait",
                                   "args": {"app": "Spark Catcher", "minutes": 1}, "reply": ""})
            if "RESULT of spark_catcher.polish_idea" in last:
                return json.dumps({"thought": "it'll tell me", "tool": "done", "args": {},
                                   "reply": "I started polishing it; Spark Catcher will let me know."})
            return json.dumps({"thought": "start it", "tool": "spark_catcher.polish_idea", "args": {}, "reply": ""})

        self.rig.mock.script = script

        def finish_later():
            time.sleep(1.0)
            self.app.polishing = False
            self.conns.notice("spark_catcher", SECRET, {"name": "idea_polished",
                                                        "message": "Polished the lamp idea."})
        threading.Thread(target=finish_later, daemon=True).start()
        t0 = time.time()
        rid, out = self.rig.say("polish my lamp idea in Spark Catcher", wait=30)
        self.assertTrue(seen["nudged"], "saying 'it'll let me know' doesn't end the job while the app works")
        self.assertLess(time.time() - t0, 20, "the app's notice ended the wait early")
        self.assertIn("polished", out[-1]["text"])
        waits = [e["payload"] for e in self.rig.events if e["type"] == "tool.completed"
                 and "Waited" in e["payload"]["summary"]]
        self.assertTrue(waits and "1 note" in waits[0]["summary"], waits)
        commit = next(e for e in self.rig.events if e["type"] == "brain.commit" and e["request_id"] == rid)
        self.assertIn("wait_nudged", commit["payload"]["flags"])
        self.assertEqual(self.conns.close_idle(now=time.monotonic() + 10 ** 6), [], "never started by Truly here")

    def test_a_long_job_runs_past_the_old_limits_and_fits_the_context(self):
        from types import SimpleNamespace
        self.rig.brain.models.specs = {"brain": SimpleNamespace(context=4096)}
        n = 90   # more than the old 40 app actions, and far more than fits in 4096 tokens unfolded

        def script(body):
            msgs = body["messages"]
            if "STAGE: TURN" not in msgs[0]["content"]:
                return default_script(body)
            done = len(self.app.ideas)
            if done >= n:
                return json.dumps({"thought": "all saved", "tool": "done", "args": {},
                                   "reply": f"Saved all {n} ideas in Spark Catcher."})
            return json.dumps({"thought": f"idea {done + 1}", "tool": "spark_catcher.capture_idea",
                               "args": {"text": f"idea number {done + 1} " + "with some words " * 8}, "reply": ""})

        self.rig.mock.script = script
        rid, out = self.rig.say("save my ninety ideas to Spark Catcher", wait=120)
        self.assertEqual(len(self.app.ideas), n, "every step ran: no step cap, no budget for actions that work")
        self.assertIn(f"all {n}", out[-1]["text"])
        turns = [r for r in self.rig.mock.requests if "STAGE: TURN" in r["messages"][0]["content"]]
        first = sum(len(m["content"]) for m in turns[0]["messages"])
        biggest = max(sum(len(m["content"]) for m in r["messages"]) for r in turns)
        self.assertLess(biggest - first, 12000, "the job's steps stay bounded however long it runs")
        self.assertTrue(any("SO FAR IN THIS JOB" in r["messages"][-1]["content"] or
                            any("SO FAR IN THIS JOB" in m["content"] for m in r["messages"]) for r in turns))
        roles = [m["role"] for m in turns[-1]["messages"][1:]]
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])), f"turns alternate: {roles}")
        self.assertNotIn("policy.budget.exhausted", [e["type"] for e in self.rig.events])


class TestCommandApps(unittest.TestCase):
    def test_a_program_answers_on_stdout(self):
        d = Path(tempfile.mkdtemp())
        script = d / "app.py"
        script.write_text("import sys, json\nreq = json.load(sys.stdin)\n"
                          "print(json.dumps({'ok': True, 'summary': 'Transcribed', 'output': 'heard: ' + req['args']['file']}))\n",
                          encoding="utf-8")
        if os.name == "nt":
            prog = d / "app.cmd"
            prog.write_text(f'@"{sys.executable}" "{script}"\r\n', encoding="utf-8")
        else:
            prog = d / "app.exe"   # a script with a #! line runs whatever its name says
            prog.write_text(f"#!{sys.executable}\n" + script.read_text(encoding="utf-8"), encoding="utf-8")
            prog.chmod(prog.stat().st_mode | stat.S_IEXEC)
        text = f"""truly_connection = 1
id = "transcriber"
name = "Transcriber"
description = "Turns recordings into text."
secret = "{SECRET}"
[reach]
kind = "command"
program = "{prog.as_posix()}"
[[actions]]
name = "transcribe"
description = "Transcribe one audio file."
effect = "make"
timeout_s = 20
[actions.args.file]
type = "text"
required = true
"""
        write_manifest(d / "connections", text, "transcriber")
        events = []
        c = Connections(d / "connections", d / "state.json", lambda t, p, **kw: events.append(t))
        c.scan()
        c.set_enabled("transcriber", True)
        summary, output = c.call("transcriber", "transcribe", {"file": "memo.wav"})
        self.assertEqual((summary, output), ("Transcribed", "heard: memo.wav"))
        self.assertEqual(json.loads((d / "state.json").read_text())["transcriber"]["enabled"], True)


BG_APP = r'''
import json, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
PORT, SECRET, LOG = int(sys.argv[1]), sys.argv[2], sys.argv[3]
open(LOG, "a").write("started " + " ".join(sys.argv[4:]) + "\n")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, obj):
        b = json.dumps(obj).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b)))
        self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self.send({"ok": self.headers.get("X-Truly-Secret") == SECRET})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/truly/v1/quit":
            open(LOG, "a").write("quit " + body.get("reason", "") + "\n")
            self.send({"ok": True}); threading.Thread(target=srv.shutdown).start(); return
        self.send({"ok": True, "summary": "Made a thumbnail", "output": "thumb.png for " + body["args"]["file"]})
srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
srv.serve_forever()
'''


def free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestBackgroundApps(unittest.TestCase):
    """Contract 1.1 (ADR-0020): Truly starts an app hidden when she needs it and closes it when it's idle."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.port = free_port()
        self.log = self.d / "app.log"
        script = self.d / "media_maker.py"
        script.write_text(BG_APP, encoding="utf-8")
        args = f'{self.port} {SECRET} "{self.log}"'
        if os.name == "nt":
            prog = self.d / "media-maker.cmd"
            prog.write_text(f'@"{sys.executable}" "{script}" {args} %*\r\n', encoding="utf-8")
        else:
            prog = self.d / "media-maker.exe"
            prog.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" {args} "$@"\n', encoding="utf-8")
            prog.chmod(prog.stat().st_mode | stat.S_IEXEC)
        write_manifest(self.d / "connections", f"""truly_connection = 1
id = "media_maker"
name = "Media Maker"
description = "Makes thumbnails and short clips."
secret = "{SECRET}"
[reach]
kind = "http"
url = "http://127.0.0.1:{self.port}"
start = "{prog.as_posix()}"
close_after_idle_s = 30
[[actions]]
name = "thumbnail"
description = "Make a thumbnail of a video."
effect = "make"
[actions.args.file]
type = "text"
required = true
""", "media_maker")
        self.events: list = []
        self.c = Connections(self.d / "connections", self.d / "state.json",
                             lambda t, p, **kw: self.events.append((t, p)))
        self.c.scan()
        self.c.set_enabled("media_maker", True)

    def tearDown(self):
        self.c.stop()

    def types(self):
        return [t for t, _ in self.events]

    def test_starts_hidden_when_needed_and_closes_when_idle(self):
        self.assertEqual(self.c.check_health("media_maker"), "asleep", "not running: asleep, not 'down'")
        summary, output = self.c.call("media_maker", "thumbnail", {"file": "trip.mp4"})
        self.assertEqual(output, "thumb.png for trip.mp4")
        self.assertIn("started --truly-background", self.log.read_text(), "started with the background flag")
        self.assertIn("connection.started", self.types())
        self.assertTrue(self.c.listing()["apps"][0]["started_by_truly"])
        self.c.call("media_maker", "thumbnail", {"file": "b.mp4"})
        self.assertEqual(self.log.read_text().count("started"), 1, "already running: not started twice")
        self.assertEqual(self.c.close_idle(), [], "used just now: stays open")
        self.assertEqual(self.c.close_idle(now=time.monotonic() + 31), ["media_maker"])
        self.assertIn("quit idle", self.log.read_text())
        stopped = [p for t, p in self.events if t == "connection.stopped"]
        self.assertEqual((stopped[-1]["reason"], stopped[-1]["closed"]), ("idle", True))
        self.assertEqual(self.c.check_health("media_maker"), "asleep")
        self.c.call("media_maker", "thumbnail", {"file": "c.mp4"})
        self.assertEqual(self.log.read_text().count("started"), 2, "started again when needed")

    def test_an_app_ian_opened_himself_is_never_closed(self):
        import subprocess
        prog = self.c.items["media_maker"].reach["start"]
        p = subprocess.Popen([prog], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 15
            while time.time() < deadline and not self.c._ping(self.c.items["media_maker"]):
                time.sleep(0.1)
            self.c.call("media_maker", "thumbnail", {"file": "x.mp4"})
            self.assertNotIn("connection.started", self.types())
            self.assertEqual(self.c.close_idle(now=time.monotonic() + 999), [])
            self.assertNotIn("quit", self.log.read_text())
        finally:
            p.terminate()
            p.wait(5)

    def test_events_validate(self):
        from jason.l0_runtime.schema import validate_event
        self.c.call("media_maker", "thumbnail", {"file": "x.mp4"})
        self.c.close_idle(now=time.monotonic() + 31)
        for t, p in self.events:
            from jason.contracts.events import LAYER_OF
            validate_event({"id": "x", "ts": "2026-12-04T00:00:00Z", "type": t, "layer": LAYER_OF[t], "seq": 1,
                            "payload": p, "level": "info", "schema_version": 1})


if __name__ == "__main__":
    unittest.main()
