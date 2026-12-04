"""Truly's window (ADR-0019): offline engine flags, loopback-only pages, and the no-engine fallback."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))
import truly_window  # noqa: E402


class WindowTests(unittest.TestCase):
    def test_engine_is_pinned_offline(self):
        env = truly_window.engine_env({})
        args = env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]
        self.assertIn("--disable-background-networking", args)
        self.assertIn("--disable-component-update", args)
        self.assertIn('--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1', args)

    def test_engine_keeps_existing_args_after_ours(self):
        env = truly_window.engine_env({"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--foo"})
        self.assertTrue(env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"].startswith("--disable-background-networking"))
        self.assertTrue(env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"].endswith("--foo"))

    def test_only_loopback_pages(self):
        self.assertTrue(truly_window.is_loopback("http://127.0.0.1:7341/"))
        self.assertTrue(truly_window.is_loopback("http://localhost:7341/#/tools"))
        self.assertFalse(truly_window.is_loopback("https://example.com/"))
        self.assertFalse(truly_window.is_loopback("http://127.0.0.1.example.com/"))
        self.assertEqual(truly_window.run("https://example.com/", Path(".")), 2)

    def test_no_engine_means_fallback_code(self):
        with mock.patch.dict(sys.modules, {"webview": None}):
            self.assertEqual(truly_window.run("http://127.0.0.1:1/", Path(".")), truly_window.NO_WINDOW)


if __name__ == "__main__":
    unittest.main()
