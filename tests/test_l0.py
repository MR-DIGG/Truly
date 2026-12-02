"""L0 runtime tests (stdlib unittest). Run: python -m unittest discover -s tests"""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _paths  # noqa: F401

from jason.l0_runtime import egress
from jason.l0_runtime.artifacts import ArtifactStore
from jason.l0_runtime.bus import EventBus, SecretLeakError
from jason.l0_runtime.config import ConfigError, load
from jason.l0_runtime.eventlog import EventLog
from jason.l0_runtime.hardware import probe, profile_for
from jason.l0_runtime.ids import ulid, ulid_time_ms
from jason.l0_runtime.schema import EventValidationError, validate_event

ROOT = Path(__file__).resolve().parent.parent


class TestIds(unittest.TestCase):
    def test_ulid_shape_unique_sorted(self):
        ids = [ulid() for _ in range(10000)]
        self.assertTrue(all(len(i) == 26 for i in ids))
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(ids, sorted(ids), "IDs must sort in creation order")

    def test_ulid_time(self):
        future = int(time.time() * 1000) + 10_000_000  # monotonic IDs only honor times ahead of the last one
        self.assertEqual(ulid_time_ms(ulid(now_ms=future)), future)


class TestSchema(unittest.TestCase):
    def ev(self, **kw):
        e = {"id": ulid(), "ts": "2026-10-21T21:00:00.000000Z", "type": "runtime.component.healthy", "layer": "L0",
             "request_id": None, "thread_id": None, "span_id": None, "parent_span_id": None, "seq": 1,
             "payload": {"component": "x"}, "artifacts": [], "level": "info", "schema_version": 1}
        e.update(kw)
        return e

    def test_valid(self):
        validate_event(self.ev())

    def test_unknown_type(self):
        with self.assertRaises(EventValidationError):
            validate_event(self.ev(type="brain.telepathy"))

    def test_missing_payload_field(self):
        with self.assertRaises(EventValidationError):
            validate_event(self.ev(payload={}))

    def test_wrong_layer(self):
        with self.assertRaises(EventValidationError):
            validate_event(self.ev(layer="L3"))

    def test_enum(self):
        e = self.ev(type="brain.critique.completed", layer="L3",
                    payload={"request_id": "r", "verdict": "maybe", "checks": [], "loop_index": 0, "summary": "x"})
        with self.assertRaises(EventValidationError):
            validate_event(e)

    def test_completed_requires_short_summary(self):
        e = self.ev(type="tool.completed", layer="L4",
                    payload={"tool_request_id": "t", "ok": True, "duration_ms": 1, "output_summary": "o",
                             "artifacts": [], "usage": {}, "summary": "x" * 141})
        with self.assertRaises(EventValidationError):
            validate_event(e)


class TestBusAndLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = EventLog(self.tmp)
        self.bus = EventBus(self.log, strict=True)

    def tearDown(self):
        self.log.close()

    def test_10k_events_no_gaps_and_fast(self):
        times = []
        for _ in range(10000):
            t = time.perf_counter_ns()
            self.bus.publish("runtime.component.healthy", {"component": "x"})
            times.append(time.perf_counter_ns() - t)
        self.log.close()
        lines = self.log.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 10000)
        seqs = [json.loads(l)["seq"] for l in lines]
        self.assertEqual(seqs, list(range(1, 10001)), "seq must have no gaps")
        times.sort()
        p50, p99 = times[5000] / 1000, times[9900] / 1000
        print(f"\n  publish p50 {p50:.1f} µs, p99 {p99:.1f} µs (target on the 5900X: p99 < 50 µs)")
        self.assertLess(p50, 50)
        self.assertLess(p99, 250)  # headroom for shared CI machines

    def test_strict_rejects_invalid(self):
        with self.assertRaises(EventValidationError):
            self.bus.publish("runtime.component.healthy", {})
        self.assertEqual(self.bus._seq, 0, "a rejected event must not consume a seq number")

    def test_non_strict_logs_with_error_level(self):
        bus = EventBus(self.log, strict=False)
        e = bus.publish("runtime.component.healthy", {})
        self.assertEqual(e["level"], "error")

    def test_secret_denylist(self):
        self.bus.register_secret("sk-PLANTED-FAKE-KEY-123")
        with self.assertRaises(SecretLeakError):
            self.bus.publish("runtime.component.unhealthy", {"component": "x", "reason": "key sk-PLANTED-FAKE-KEY-123 bad"})
        self.log.close()
        self.assertNotIn("PLANTED", self.log.path.read_text(encoding="utf-8"))

    def test_bad_subscriber_is_detached_and_publisher_unaffected(self):
        calls = []

        def bad(_e):
            raise RuntimeError("boom")

        self.bus.subscribe(bad, "bad")
        self.bus.subscribe(lambda e: calls.append(e["type"]), "good")
        for _ in range(6):
            self.bus.publish("runtime.component.healthy", {"component": "x"})
        self.assertIn("runtime.component.unhealthy", calls)
        self.assertEqual(len(self.bus._subs), 1)

    def test_rotation(self):
        log = EventLog(self.tmp / "rot", rotate_bytes=2000)
        bus = EventBus(log, strict=True)
        for _ in range(100):
            bus.publish("runtime.component.healthy", {"component": "x"})
        log.close()
        files = sorted((self.tmp / "rot").glob("events-*.ndjson"))
        self.assertGreater(len(files), 1)
        total = sum(len(f.read_text().splitlines()) for f in files)
        self.assertEqual(total, 100)


class TestArtifacts(unittest.TestCase):
    def test_content_addressed_dedupe(self):
        store = ArtifactStore(Path(tempfile.mkdtemp()))
        a = store.put("hello", "prompt")
        b = store.put("hello", "prompt")
        self.assertEqual(a["hash"], b["hash"])
        self.assertEqual(store.get(a["hash"]), b"hello")
        self.assertIsNone(store.get("sha256:../../etc/passwd"))


class TestEgressGuard(unittest.TestCase):
    def setUp(self):
        self.blocked = []
        egress.install(lambda dest, caller: self.blocked.append(dest))

    def tearDown(self):
        egress.uninstall()

    def test_blocks_outbound_ip(self):
        s = socket.socket()
        try:
            with self.assertRaises(egress.EgressBlocked):
                s.connect(("1.1.1.1", 443))
        finally:
            s.close()
        self.assertTrue(self.blocked and self.blocked[0].startswith("1.1.1.1"))

    def test_blocks_dns(self):
        with self.assertRaises(egress.EgressBlocked):
            socket.getaddrinfo("example.com", 443)

    def test_blocks_high_level_clients(self):
        # even with a proxy configured (as many PCs have), urllib must not get out
        import os
        import urllib.request
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
        egress.install(lambda dest, caller: self.blocked.append(dest))
        self.assertNotIn("HTTPS_PROXY", os.environ)
        with self.assertRaises(Exception) as cm:
            urllib.request.urlopen("https://example.com", timeout=2)
        self.assertIn("offline", repr(cm.exception).lower() + str(getattr(cm.exception, "reason", "")).lower())

    def test_allows_loopback(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        threading.Thread(target=lambda: srv.accept()[0].close(), daemon=True).start()
        c = socket.socket()
        c.connect(("127.0.0.1", port))
        c.close()
        srv.close()
        socket.getaddrinfo("localhost", port)
        self.assertEqual(self.blocked, [])


class TestConfigAndHardware(unittest.TestCase):
    def test_loads_project_config(self):
        cfg = load(ROOT)
        self.assertEqual(cfg.observe_host, "127.0.0.1")
        self.assertTrue(str(cfg.data_dir).startswith(str(ROOT)))

    def test_path_escape_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "config").mkdir()
        (tmp / "config" / "jason.toml").write_text('[runtime]\ndata_dir = "../../elsewhere"\n')
        with self.assertRaises(ConfigError):
            load(tmp)

    def test_non_loopback_dashboard_rejected(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "config").mkdir()
        (tmp / "config" / "jason.toml").write_text('[observe]\nhost = "0.0.0.0"\n')
        with self.assertRaises(ConfigError):
            load(tmp)

    def test_profiles(self):
        self.assertEqual(profile_for("nvidia", 15.9), "gpu-16")   # RTX 5070 Ti
        self.assertEqual(profile_for("nvidia", 11.9), "gpu-12")
        self.assertEqual(profile_for("nvidia", 24.0), "gpu-24")
        self.assertEqual(profile_for("nvidia", 6.0), "cpu")
        self.assertEqual(profile_for("none", 0), "cpu")

    def test_probe_runs_locally(self):
        info = probe(ROOT)
        self.assertIn(info.profile, {"cpu", "gpu-8", "gpu-12", "gpu-16", "gpu-24"})
        self.assertGreater(info.disk_total_gb, 0)


class TestGeneratedTypes(unittest.TestCase):
    def test_not_stale(self):
        import subprocess, sys
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_types.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
