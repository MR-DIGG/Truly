"""ModelSupervisor end to end: start llama-server processes from installed.toml, health-check, talk, stop.
Uses tests/fake_llama_server.py in place of llama-server.exe, so it runs anywhere without a GPU."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401

from jason.l0_runtime.models import ModelSupervisor

HERE = Path(__file__).resolve().parent


class TestSupervisor(unittest.TestCase):
    def test_start_talk_stop(self):
        root = Path(tempfile.mkdtemp())
        (root / "models" / "llm").mkdir(parents=True)
        (root / "models" / "llm" / "brain.gguf").write_bytes(b"\0" * 2048)
        (root / "models" / "installed.toml").write_text(
            "﻿[runtime]\n"  # a BOM, as Windows PowerShell 5 writes it
            f'llama_server = "{(HERE / "fake_llama_server.py").as_posix()}"\n'
            '[models.brain]\nfile = "models/llm/brain.gguf"\nlabel = "test-brain"\nport = 7391\n', encoding="utf-8")
        events = []
        sup = ModelSupervisor(root, lambda t, p, level="info": events.append((t, p)), root / "logs")
        self.assertTrue(sup.load_installed())
        self.assertEqual(sup.missing(), [])
        try:
            self.assertEqual(sup.start_all(), {"brain": True})
            self.assertEqual(sup.status["brain"], "ready")
            loaded = [p for t, p in events if t == "runtime.model.loaded"]
            self.assertEqual(loaded[0]["device"], "gpu")
            res = sup.provider("brain").complete([{"role": "system", "content": "STAGE: REASON (fast)"},
                                                  {"role": "user", "content": "morning"}])
            self.assertEqual(res.text, "Morning. What are we doing?")
            self.assertIs(sup.provider("router"), sup.provider("brain"), "no router model: fall back to the brain")
        finally:
            sup.stop()
        self.assertTrue(all(p.poll() is not None for p in sup.procs.values()), "servers are stopped")

    def test_leftover_server_from_a_crashed_run_is_cleaned_up(self):
        root = Path(tempfile.mkdtemp())
        (root / "models" / "llm").mkdir(parents=True)
        (root / "models" / "llm" / "brain.gguf").write_bytes(b"\0" * 2048)
        (root / "models" / "installed.toml").write_text(
            "[runtime]\n"
            f'llama_server = "{(HERE / "fake_llama_server.py").as_posix()}"\n'
            '[models.brain]\nfile = "models/llm/brain.gguf"\nlabel = "test-brain"\nport = 7392\n', encoding="utf-8")
        crashed = ModelSupervisor(root, lambda *a, **k: None, root / "logs")
        crashed.load_installed()
        self.assertTrue(crashed.start_role("brain", wait_s=20))
        orphan = crashed.procs["brain"]          # the core "dies" here without calling stop()
        events = []
        fresh = ModelSupervisor(root, lambda t, p, level="info": events.append((t, p)), root / "logs")
        fresh.load_installed()
        try:
            self.assertTrue(fresh.start_role("brain", wait_s=20), "the new server gets the port")
            orphan.wait(timeout=5)
            self.assertIsNotNone(orphan.poll(), "the leftover was stopped")
            self.assertTrue(any(t == "runtime.model.restarted" and "leftover" in p["reason"] for t, p in events))
        finally:
            fresh.stop()
            if orphan.poll() is None:
                orphan.kill()

    def test_missing_install_is_reported(self):
        sup = ModelSupervisor(Path(tempfile.mkdtemp()), lambda *a, **k: None, Path(tempfile.mkdtemp()))
        self.assertFalse(sup.load_installed())
        self.assertIn("install-jason.cmd", " ".join(sup.missing()))


if __name__ == "__main__":
    unittest.main()
