"""Fake brain + L6 tests: every scenario validates, traces build correctly, API and SSE serve."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

import _paths  # noqa: F401

from jason.fake_brain.runner import run_one
from jason.fake_brain.scenarios import SCENARIOS
from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.eventlog import EventLog
from jason_observe.api import App, serve
from jason_observe.ingest import Broadcaster, Ingest
from jason_observe.live import LiveState
from jason_observe.store import Store


class TestFakeBrainAndObserve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.log = EventLog(cls.tmp / "eventlog")
        cls.bus = EventBus(cls.log, strict=True)   # strict: any schema slip in a scenario fails here
        cls.art = ArtifactStore(cls.tmp / "artifacts")
        cls.ids = {k: run_one(cls.bus, cls.art, k, speed=0.002) for k in SCENARIOS}
        cls.log.flush()
        cls.store = Store(cls.tmp / "observe.sqlite")
        cls.live = LiveState()
        cls.bc = Broadcaster()
        cls.ingest = Ingest(cls.tmp / "eventlog", cls.store, cls.live, cls.bc)
        cls.ingested = cls.ingest.poll_once()

    @classmethod
    def tearDownClass(cls):
        cls.log.close()

    def trace(self, key):
        return self.store.trace(self.ids[key])

    def test_all_events_ingested_valid_no_gaps(self):
        self.assertEqual(self.ingested, self.bus._seq)
        self.assertEqual(self.ingest.invalid, 0)
        self.assertEqual(self.ingest.seq_gaps, 0)

    def test_every_scenario_commits(self):
        for k in SCENARIOS:
            t = self.trace(k)["trace"]
            self.assertEqual(t["outcome"], "committed", k)
            self.assertIsNotNone(t["metrics"].get("ttft_ms"), k)
            self.assertIsNotNone(t["metrics"].get("ttc_ms"), k)

    def test_paths_and_flags(self):
        self.assertEqual(self.trace("a")["trace"]["path"], "fast")
        b = self.trace("b")["trace"]
        self.assertEqual(b["path"], "deliberate")
        self.assertTrue(b["metrics"]["escalated"])
        self.assertEqual(self.trace("d")["trace"]["metrics"]["revisions"], 1)
        self.assertIn("partial_tool_failure", self.trace("f")["trace"]["metrics"]["flags"])

    def test_spans_form_a_tree(self):
        t = self.trace("c")
        spans = {s["span_id"]: s for s in t["spans"]}
        roots = [s for s in spans.values() if not s["parent_span_id"]]
        self.assertEqual(len(roots), 1)
        for s in spans.values():
            if s["parent_span_id"]:
                self.assertIn(s["parent_span_id"], spans, "every parent span exists")
        names = {s["name"] for s in spans.values()}
        for expected in ("perceive", "recall", "route", "plan", "draft", "commit", "express", "remember"):
            self.assertIn(expected, names)
        self.assertTrue(any(n.startswith("tool:fs.list_dir") for n in names))

    def test_permission_ask_flow_recorded(self):
        types = [e["type"] for e in self.trace("e")["events"]]
        for t in ("tool.confirm.needed", "brain.waiting_for_user", "brain.resumed", "tool.permitted"):
            self.assertIn(t, types)

    def test_persona_edit_recorded(self):
        types = [e["type"] for e in self.trace("g")["events"]]
        self.assertEqual([t for t in types if t.startswith("persona.")],
                         ["persona.edit.proposed", "persona.edit.checked", "persona.edit.applied"])
        self.assertEqual(self.live.persona_version, 2)

    def test_artifacts_referenced_exist(self):
        for e in self.trace("d")["events"]:
            for a in e.get("artifacts", []):
                self.assertIsNotNone(self.art.get(a["hash"]), a)

    def test_api_and_sse(self):
        app = App(self.store, self.live, self.bc, self.art, self.ingest)
        server = serve(app, "127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        try:
            st = json.loads(urllib.request.urlopen(base + "/api/status").read())
            self.assertEqual(set(st["layers"]), {f"L{i}" for i in range(8)})
            rows = json.loads(urllib.request.urlopen(base + "/api/traces?limit=20").read())
            self.assertEqual(len(rows), len(SCENARIOS))
            one = json.loads(urllib.request.urlopen(f"{base}/api/traces/{self.ids['c']}").read())
            self.assertTrue(one["events"] and one["spans"])
            m = json.loads(urllib.request.urlopen(base + "/api/metrics").read())
            self.assertGreater(m["deliberate"]["n"], 0)
            art = next(a for e in one["events"] for a in e.get("artifacts", []))
            body = urllib.request.urlopen(f"{base}/api/artifacts/{art['hash']}").read()
            self.assertEqual(len(body), art["bytes"])
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(urllib.request.Request(base + "/api/control/pause", method="POST", data=b"{}"))
            self.assertEqual(cm.exception.code, 501)
            # SSE: open the stream, publish one event through the broadcaster, read it back
            resp = urllib.request.urlopen(base + "/api/events/stream", timeout=5)
            self.assertEqual(resp.headers["Content-Type"], "text/event-stream")
            resp.readline(); resp.readline()  # retry line + blank
            threading.Timer(0.2, lambda: self.bc.send({"type": "runtime.component.healthy", "payload": {"component": "sse-test"}})).start()
            line = resp.readline().decode()
            self.assertTrue(line.startswith("data: ") and "sse-test" in line, line)
            resp.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_server_refuses_non_loopback(self):
        app = App(self.store, self.live, self.bc, self.art, self.ingest)
        with self.assertRaises(ValueError):
            serve(app, "0.0.0.0", 0)


if __name__ == "__main__":
    unittest.main()
