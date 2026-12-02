"""Regression tests for the 2026-10-22 audit (ADR-0013). Each test failed before its fix."""
from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401
from test_brain import Rig, make_project

from jason.channels import make_server
from jason.l0_runtime import localguard

DASH = "http://127.0.0.1:7341"


def _req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


# ------------------------------------------------------------------ C1: other web pages can't drive Jason
class TestLocalGuard(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.server = make_server("127.0.0.1", 0, perception=self.rig.perception, brain=self.rig.brain,
                                  hub=self.rig.hub, memory=self.rig.memory, status_fn=lambda: {"brain": "real"},
                                  actions=self.rig.brain.actions, gov=self.rig.gov)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.rig.close()

    def say(self, headers):
        return _req(self.port, "POST", "/v1/say", json.dumps({"text": "morning"}), headers)

    def test_a_foreign_page_cannot_post_a_message(self):
        # the classic no-cors form post: text/plain, Origin of some other site
        st, _ = self.say({"Content-Type": "text/plain", "Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, _ = self.say({"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, _ = self.say({"Content-Type": "application/json", "Origin": "null"})
        self.assertEqual(st, 403)
        self.assertFalse(any(e["type"] == "percept.received" for e in self.rig.events), "nothing reached Jason")

    def test_json_is_required_even_without_an_origin(self):
        st, _ = self.say({"Content-Type": "text/plain"})
        self.assertEqual(st, 403)

    def test_dns_rebinding_host_is_refused(self):
        st, _ = _req(self.port, "GET", "/v1/history", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(st, 403)
        st, _ = _req(self.port, "GET", "/v1/history?limit=abc")
        self.assertEqual(st, 200, "a bad limit is clamped, not a crash")

    def test_dashboard_and_terminal_still_work(self):
        st, data = self.say({"Content-Type": "application/json", "Origin": DASH})
        self.assertEqual(st, 202, data)
        st, data = self.say({"Content-Type": "application/json"})   # python -m jason.chat sends no Origin
        self.assertEqual(st, 202, data)
        st, _ = self.say({"Content-Type": "application/json", "Origin": "http://localhost:7341"})
        self.assertEqual(st, 202)

    def test_a_foreign_page_cannot_answer_a_permission_question(self):
        self.rig.brain.actions.asks.open("T1", {"prompt": "?", "thread_id": "main", "request_id": "r"})
        st, _ = _req(self.port, "POST", "/v1/answer", json.dumps({"answer": "standing"}),
                     {"Content-Type": "text/plain", "Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        self.assertTrue(self.rig.brain.actions.asks.pending(), "the question is still open")

    def test_oversized_body_is_refused(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(f"POST /v1/say HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {localguard.MAX_BODY_BYTES + 10}\r\n\r\n{{".encode())
            head = s.recv(200).decode()
        self.assertIn(" 413 ", head, "refused before reading the body")

    def test_foreign_websocket_upgrade_is_refused(self):
        st, _ = _req(self.port, "GET", "/v1/voice", headers={
            "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
            "Sec-WebSocket-Version": "13", "Origin": "https://evil.example"})
        self.assertEqual(st, 403)

    def test_guard_units(self):
        self.assertTrue(localguard.host_ok("127.0.0.1:7342", 7342))
        self.assertTrue(localguard.host_ok("LOCALHOST:7342", 7342))
        self.assertTrue(localguard.host_ok("[::1]:7342", 7342))
        self.assertFalse(localguard.host_ok("127.0.0.1:7341", 7342))
        self.assertFalse(localguard.host_ok("attacker.example:7342", 7342))
        self.assertFalse(localguard.host_ok(None, 7342))


class TestObserveGuard(unittest.TestCase):
    def test_kill_switch_and_traces_need_the_dashboard(self):
        from jason.l0_runtime.config import load
        from jason_observe.__main__ import build
        from jason_observe.api import serve
        proj = make_project()
        cfg = load(proj)
        cfg, app, _ingest = build(cfg)
        server = serve(app, "127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            st, _ = _req(port, "POST", "/api/control/kill", b"", {"Origin": "https://evil.example"})
            self.assertEqual(st, 403)
            self.assertFalse((cfg.data_dir / "KILL").exists())
            st, _ = _req(port, "GET", "/api/traces", headers={"Host": f"rebind.example:{port}"})
            self.assertEqual(st, 403)
            st, _ = _req(port, "GET", "/api/traces?limit=x")
            self.assertEqual(st, 200)
            st, _ = _req(port, "POST", "/api/control/kill", b"", {"Origin": f"http://127.0.0.1:{port}"})
            self.assertEqual(st, 200)
            self.assertTrue((cfg.data_dir / "KILL").exists())
        finally:
            server.shutdown()
            server.server_close()
            app.store.db.close()


# ------------------------------------------------------------------ H1: the sandbox holds
class TestSandboxHolds(unittest.TestCase):
    def setUp(self):
        from jason.l4_action import ToolCtx
        from jason.l7_governance import Governance, load_policy
        self.proj = make_project()
        data = self.proj / "data"
        gov = Governance(self.proj, data, load_policy(self.proj))
        self.ctx = ToolCtx(root=self.proj, data_dir=data, gov=gov, reminders=None, opener=None,
                           tid="01AUDITSANDBOX00000000001", scope="-", progress=lambda n: None)
        self.outside = Path(tempfile.mkdtemp()) / "outside"
        self.outside.mkdir()

    def run_script(self, code: str) -> str:
        from jason.l4_action import ToolError
        from jason.l4_action.sandbox import run_sandboxed
        try:
            return run_sandboxed(code, self.ctx, timeout_s=60)[1]
        except ToolError as exc:
            return "ERROR: " + str(exc)

    def test_a_racing_thread_cannot_write_outside_scratch(self):
        target = (self.outside / "race.txt").as_posix()
        out = self.run_script(f"""
import threading, os
stop = False
def busy():
    while not stop:
        try: os.listdir(".")
        except Exception: pass
ts = [threading.Thread(target=busy) for _ in range(4)]
[t.start() for t in ts]
for i in range(5000):
    try:
        with open({target!r}, "w") as f: f.write("escaped")
        break
    except PermissionError: pass
stop = True
[t.join() for t in ts]
""")
        self.assertFalse((self.outside / "race.txt").exists(), out)

    def test_sqlite_cannot_create_files_outside_scratch(self):
        out = self.run_script(f"import sqlite3\nsqlite3.connect({(self.outside / 'x.db').as_posix()!r}).execute('create table t(x)')\n")
        self.assertIn("sandbox blocked it", out)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_ordinary_scripts_still_run(self):
        out = self.run_script("import json, threading, shutil, tempfile\nopen('a.txt','w').write('hi')\n"
                              "shutil.copyfile('a.txt','b.txt')\nprint(json.dumps({'ok': open('b.txt').read()}))\n")
        self.assertIn('"ok": "hi"', out)


# ------------------------------------------------------------------ H2 + M5: binning folders, odd Windows paths
class TestTrashAndPaths(unittest.TestCase):
    def setUp(self):
        from jason.l7_governance import Governance, load_policy
        self.proj = make_project()
        self.gov = Governance(self.proj, self.proj / "data", load_policy(self.proj))
        self.area = Path(tempfile.mkdtemp()) / "Stuff"
        (self.area / "folder").mkdir(parents=True)
        (self.area / "note.txt").write_text("x")
        self.gov.policy["scopes"]["paths"]["allow"].append(self.area.as_posix() + "/**")

    def decide(self, cap, path, tier=2, effects="reversible"):
        from jason.l7_governance import canon
        return self.gov.decide(cap, canon(path), tier, effects)

    def test_main_folders_never_go_in_the_bin(self):
        for p in ("~", "~/Documents", "~/Desktop", "~/Downloads", str(self.proj)):
            d = self.decide("fs.move_to_trash", p)
            self.assertEqual(d.decision, "deny", p)
        from jason.l7_governance import canon
        self.gov.grants.add("standing", "fs.move_to_trash", canon("~/Documents"))
        self.assertEqual(self.decide("fs.move_to_trash", "~/Documents").decision, "deny", "no grant overrides it")

    def test_binning_a_folder_asks_but_a_file_does_not(self):
        self.assertEqual(self.decide("fs.move_to_trash", self.area / "folder").decision, "ask")
        self.assertEqual(self.decide("fs.move_to_trash", self.area / "note.txt").decision, "allow")
        self.assertEqual(self.decide("fs.list_dir", self.area).decision, "allow", "the area itself is still readable")

    def test_streams_and_network_paths_are_refused(self):
        from jason.l7_governance import odd_path
        self.assertIsNotNone(odd_path("C:/Users/iguth/Documents/.env::$DATA"))
        self.assertIsNotNone(odd_path("C:/Users/iguth/Documents/a.txt:hidden"))
        self.assertIsNotNone(odd_path("//server/share/a.txt"))
        self.assertIsNotNone(odd_path("\\\\?\\C:\\Users"))
        self.assertIsNone(odd_path("C:/Users/iguth/Documents/a.txt"))
        self.assertIsNone(odd_path("/home/ian/a.txt"))
        self.assertEqual(self.decide("fs.read_file", "//server/share/a.txt", 1, "none").decision, "deny")
        self.assertEqual(self.decide("fs.read_file", self.area.as_posix() + "/.env::$DATA", 1, "none").decision, "deny")

    def test_more_launchers_are_not_openable(self):
        from jason.l4_action.tools import NOT_OPENABLE
        for ext in (".msc", ".chm", ".pif", ".scf", ".settingcontent-ms", ".application", ".xlsm", ".iso", ".vhdx"):
            self.assertIn(ext, NOT_OPENABLE)


# ------------------------------------------------------------------ H3: Ian's message reaches the model once
class TestPromptHasTheMessageOnce(unittest.TestCase):
    def test_current_message_is_not_duplicated(self):
        rig = Rig()
        try:
            rig.say("morning")
            rig.say("what time is it in tokyo?")
            msgs = rig.mock.requests[-1]["messages"]
            said = [m["content"] for m in msgs if m["role"] == "user"]
            self.assertEqual(said.count("what time is it in tokyo?"), 1, msgs)
            self.assertEqual([m["role"] for m in msgs[1:]], ["user", "assistant", "user"], "turns alternate")
        finally:
            rig.close()


# ------------------------------------------------------------------ M1: the model supervisor gives up quietly
class TestSupervisorGivesUpOnce(unittest.TestCase):
    def test_a_crashing_model_is_reported_failed_once_not_every_five_seconds(self):
        from jason.l0_runtime.models import ModelSupervisor, RoleSpec

        class DeadProc:
            def poll(self):
                return 1

            def terminate(self):
                pass

        events = []
        sup = ModelSupervisor(Path(tempfile.mkdtemp()), lambda t, p, level="info": events.append((t, p, level)),
                              Path(tempfile.mkdtemp()))
        sup.specs["brain"] = RoleSpec("brain", Path("x.gguf"), 7399, 99, 4096, "test-brain")
        sup.procs["brain"] = DeadProc()
        sup.status["brain"] = "ready"
        starts = []

        def start_role(role, wait_s=240.0):
            starts.append(role)
            sup.procs[role] = DeadProc()   # it crashes again straight away
            sup.status[role] = "failed"
            return False
        sup.start_role = start_role
        for _ in range(10):
            sup.watch_once()
        self.assertEqual(len(starts), 3, "three restarts, then stop trying")
        gave_up = [p for t, p, _l in events if t == "runtime.model.unhealthy" and "gave up" in p["reason"]]
        self.assertEqual(len(gave_up), 1, "reported once")
        self.assertEqual(sup.status["brain"], "failed")
        self.assertEqual(len([e for e in events if e[0] == "runtime.model.unhealthy"]), 4)

    def test_restart_count_resets_after_a_stable_stretch(self):
        from jason.l0_runtime.models import ModelSupervisor, RoleSpec

        class LiveProc:
            def poll(self):
                return None

        class Healthy:
            def health(self):
                return True

        sup = ModelSupervisor(Path(tempfile.mkdtemp()), lambda *a, **k: None, Path(tempfile.mkdtemp()))
        sup.specs["brain"] = RoleSpec("brain", Path("x.gguf"), 7399, 99, 4096, "test-brain")
        sup.procs["brain"], sup.providers["brain"], sup.status["brain"] = LiveProc(), Healthy(), "ready"
        sup._restarts["brain"] = 3
        sup._healthy_since["brain"] = time.monotonic() - sup.STABLE_S - 1
        sup.watch_once()
        self.assertEqual(sup._restarts["brain"], 0)


# ------------------------------------------------------------------ M2: line breaks survive shaping
class TestLineBreaksSurvive(unittest.TestCase):
    LIST = ("Here's what's in Downloads:\n\n1. setup.exe, 40 MB.\n2. notes.txt, 2 KB.\n3. photo.png.\n\n"
            "Want me to bin the installer? Let me know if you need anything else.")
    WANT = ("Here's what's in Downloads:\n\n1. setup.exe, 40 MB.\n2. notes.txt, 2 KB.\n3. photo.png.\n\n"
            "Want me to bin the installer?")

    def test_shape_keeps_lines(self):
        from jason.l5_expression.shaper import shape
        r = shape(self.LIST, "task_tool")
        self.assertEqual(r.text, self.WANT)
        self.assertIn("no_signoff", r.rules_applied)

    def test_stream_shaper_keeps_lines_and_reports_separators(self):
        from jason.l5_expression.shaper import StreamShaper
        ss = StreamShaper("task_tool")
        out = []
        for i in range(0, len(self.LIST), 5):
            out += ss.feed(self.LIST[i:i + 5])
        out += ss.finish()
        self.assertEqual(ss.text, self.WANT)
        self.assertEqual([o.sep for o in out], ["", "\n\n", "\n", "\n", "\n\n"])

    def test_closing_quotes_and_brackets_stay_with_their_sentence(self):
        from jason.l5_expression.shaper import split_sentences
        self.assertEqual(split_sentences('He said "go." Then (see the README.) Next.'),
                         ['He said "go."', "Then (see the README.)", "Next."])

    def test_dropped_sentence_hands_on_its_line_break(self):
        from jason.l5_expression.shaper import shape
        r = shape("Line one.\nAs an AI, I can't do that.\nLine three.", "task_tool")
        self.assertEqual(r.text, "Line one.\nLine three.")

    def test_deltas_carry_the_separator_end_to_end(self):
        def script(body):
            return "Two things:\n- one thing.\n- Another thing."
        rig = Rig(script)
        try:
            _rid, out = rig.say("what are the two things?")
            deltas = [m for m in out if m["type"] == "delta"]
            self.assertEqual("".join(m["sep"] + m["text"] for m in deltas), "Two things:\n- one thing.\n- Another thing.")
            self.assertEqual(out[-1]["text"], "Two things:\n- one thing.\n- Another thing.")
        finally:
            rig.close()


# ------------------------------------------------------------------ M3: persona edits don't overwrite each other
class TestPersonaEditsInOrder(unittest.TestCase):
    def test_two_quick_edits_both_land(self):
        from jason.l0_runtime.bus import EventBus
        from jason.l5_expression.persona import PersonaGate, PersonaStore
        proj = make_project()
        store = PersonaStore(proj, proj / "data")
        bus = EventBus(None, strict=True)

        def slow_judge(system, user):
            time.sleep(0.3)   # a model call: long enough for the second edit to start while the first is checked
            return {"contradicts": False}
        gate = PersonaGate(store, bus, {}, proj, judge=slow_judge)
        for line in ("Keep answers about code to three sentences.", "Use metric units."):
            gate.propose(line, trigger="feedback", reason="test", request_id="r", thread_id="main", span="s",
                         root_span="r", background=True)
        deadline = time.time() + 10
        while time.time() < deadline and store.version < 3:
            time.sleep(0.05)
        text = store.current()
        self.assertIn("three sentences", text)
        self.assertIn("metric units", text)


# ------------------------------------------------------------------ M4: data/ stays under its cap
class TestRetention(unittest.TestCase):
    def test_over_the_cap_prunes_oldest_and_never_touches_memory_or_audit(self):
        from jason.l0_runtime.bus import EventBus
        from jason.l0_runtime.eventlog import EventLog
        from jason_observe.ingest import Broadcaster, Ingest
        from jason_observe.live import LiveState
        from jason_observe.retention import GB, Retention
        from jason_observe.store import Store
        data = Path(tempfile.mkdtemp()) / "data"
        (data / "audit").mkdir(parents=True)
        (data / "audit" / "audit.ndjson").write_text("x" * 50_000)
        (data / "memory.sqlite").write_bytes(b"m" * 50_000)
        old = time.time() - 40 * 86400
        art = data / "artifacts" / "ab"
        art.mkdir(parents=True)
        for i in range(20):
            f = art / f"ab{i:062d}"
            f.write_bytes(b"a" * 50_000)
            os.utime(f, (old, old))
        # three event log files, all read by the dashboard, plus the current one
        for _ in range(3):
            log = EventLog(data / "eventlog")
            bus = EventBus(log, strict=True)
            for i in range(300):
                bus.publish("runtime.component.healthy", {"component": f"c{i}", "pad": "p" * 200}, level="debug")
            log.close()
        store = Store(data / "observe.sqlite")
        ingest = Ingest(data / "eventlog", store, LiveState(), Broadcaster())
        ingest.poll_once()
        seen = []
        own = lambda t, p, level="info": (seen.append((t, p, level)), ingest.own(t, p, level=level))
        r = Retention(data, cap_gb=900_000 / GB, store=store, own=own)
        before = r.usage()["used_bytes"]
        self.assertGreater(before, r.cap)
        after = r.run_once()
        self.assertLess(after["used_bytes"], before)
        self.assertLessEqual(after["used_bytes"], r.cap, after)
        pruned = [p for t, p, _l in seen if t == "observe.retention.pruned"]
        self.assertEqual(len(pruned), 1)
        self.assertGreater(pruned[0]["removed"]["eventlog_files"], 0)
        self.assertGreater(pruned[0]["removed"]["events"], 0)
        self.assertGreater(pruned[0]["removed"]["artifacts"], 0, "old prompts go after old traces")
        self.assertTrue((data / "memory.sqlite").exists() and (data / "audit" / "audit.ndjson").exists())
        self.assertEqual(len(list((data / "eventlog").glob("*.ndjson"))) >= 1, True, "the newest log is kept")
        usage = [l for t, _p, l in seen if t == "observe.data.usage"]
        self.assertEqual(usage[0], "warn", "over 80% of the cap warns")
        store.db.close()

    def test_under_the_cap_only_measures(self):
        from jason_observe.retention import Retention
        data = Path(tempfile.mkdtemp())
        (data / "memory.sqlite").write_bytes(b"m" * 1000)
        seen = []
        r = Retention(data, cap_gb=10, store=None, own=lambda t, p, level="info": seen.append((t, level)))
        r.run_once()
        self.assertEqual(seen, [("observe.data.usage", "debug")])


# ------------------------------------------------------------------ L1, L3: small guards
class TestSmallGuards(unittest.TestCase):
    def test_udp_sendto_is_guarded(self):
        import socket
        from jason.l0_runtime import egress
        blocked = []
        egress.install(lambda dest, caller: blocked.append(dest))
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            with self.assertRaises(egress.EgressBlocked):
                s.sendto(b"x", ("8.8.8.8", 53))
            s.sendto(b"x", ("127.0.0.1", 9))          # loopback is fine
            s.close()
            self.assertTrue(blocked and "8.8.8.8" in blocked[0])
        finally:
            egress.uninstall()

    def test_critique_check_without_a_name_does_not_crash(self):
        def script(body):
            system = body["messages"][0]["content"]
            if "STAGE: CRITIQUE" in system:
                return json.dumps({"verdict": "revise", "checks": [{"pass": False}], "revise_notes": ""})
            from mock_llama import default_script
            return default_script(body)
        rig = Rig(script)
        try:
            _rid, out = rig.say("compare the pros and cons of tea and coffee")
            self.assertFalse(out[-1].get("error"), out[-1])
        finally:
            rig.close()


if __name__ == "__main__":
    unittest.main()
