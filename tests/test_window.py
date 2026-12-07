"""Truly's window (ADR-0019): offline engine flags, loopback-only pages, and the no-engine fallback.
The tray side (ADR-0023): closing hides, Exit stops, a second start shows the window, the menu."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))
import truly_main  # noqa: E402
import truly_tray  # noqa: E402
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


class FakeWin:
    def __init__(self):
        self.calls: list[str] = []

    def show(self):
        self.calls.append("show")

    def hide(self):
        self.calls.append("hide")

    def restore(self):
        self.calls.append("restore")

    def destroy(self):
        self.calls.append("destroy")


class FakeTray:
    def __init__(self):
        self.balloons, self.stopped, self.refreshed, self._told = [], False, 0, False

    def balloon(self, title, text):
        self.balloons.append((title, text))

    def told_hidden(self):
        first, self._told = not self._told, True
        return first

    def stop(self):
        self.stopped = True

    def refresh(self):
        self.refreshed += 1


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.win, self.tray = FakeWin(), FakeTray()
        self.c = truly_window.Controls(self.root, 1, window=self.win, tray=self.tray)
        self.posts: list[tuple[str, dict]] = []
        self.live = {"on": False, "state": "off", "keep_audio": True, "keep_minutes": 10}

        def call(port, path, body=None, timeout=5.0):
            if body is not None:
                self.posts.append((path, body))
                if "on" in body:
                    self.live["on"] = body["on"]
            return dict(self.live)
        p = mock.patch.object(truly_window, "call", call)
        p.start()
        self.addCleanup(p.stop)

    def test_closing_hides_and_says_so_once(self):
        self.assertFalse(self.c.on_closing())
        self.assertFalse(self.c.on_closing())
        time.sleep(0.1)
        self.assertEqual(self.win.calls, ["hide", "hide"])
        self.assertEqual(len(self.tray.balloons), 1)
        self.assertFalse((self.root / "data" / "STOP").exists(), "closing doesn't stop Truly")

    def test_once_truly_has_stopped_closing_closes(self):
        def down(*a, **k):
            raise ConnectionRefusedError()
        with mock.patch.object(truly_window, "call", down):
            self.assertTrue(self.c.on_closing(), "no Truly to come back to: the window really closes")

    def test_without_a_tray_closing_closes(self):
        self.assertTrue(truly_window.Controls(self.root, 1, window=self.win, tray=None).on_closing())

    def test_exit_stops_truly(self):
        self.c.exit()
        self.assertTrue((self.root / "data" / "STOP").exists())
        self.assertTrue(self.tray.stopped)
        self.assertEqual(self.win.calls, ["destroy"])
        self.assertTrue(self.c.on_closing(), "and the window really closes")

    def test_second_start_shows_the_window(self):
        (self.root / "data").mkdir()
        (self.root / "data" / "SHOW").write_text("x")
        self.c.tick()
        self.assertEqual(self.win.calls, ["show"])
        self.assertFalse((self.root / "data" / "SHOW").exists())

    def test_listening_and_start_up_choices(self):
        self.c.toggle_listening()
        self.assertEqual(self.posts[-1], ("/v1/live", {"on": True}))
        self.assertTrue(self.c.poll()["listening"])
        self.assertIn("listening", self.tray.balloons[-1][0])
        self.c.toggle_listening()
        self.assertEqual(self.posts[-1], ("/v1/live", {"on": False}))
        self.assertFalse(self.c.poll()["start_in_tray"])
        self.c.toggle_start()
        self.assertTrue(self.c.poll()["start_in_tray"])
        with mock.patch.object(truly_main, "ROOT", self.root):
            self.assertTrue(truly_main.start_hidden(False), "the next double-click starts in the tray")
        self.c.toggle_start()
        with mock.patch.object(truly_main, "ROOT", self.root):
            self.assertFalse(truly_main.start_hidden(False))
            self.assertTrue(truly_main.start_hidden(True), "--tray always does")

    def test_menu(self):
        items = [i for i in truly_tray.menu_items(True, True, False, True, 10) if i]
        labels = [i[1] for i in items]
        self.assertEqual(labels[0], "Open Truly")
        self.assertEqual(labels[-1], "Exit Truly")
        self.assertIn("Listen for \"Truly\" (mic on)", labels)
        self.assertIn("Write out the last 10 minutes", labels)
        off = {i[1]: i[2] for i in truly_tray.menu_items(False, True, True, True, 10) if i}
        self.assertTrue(off["Write out the last 10 minutes"] & truly_tray.MF_GRAYED, "nothing kept while the mic is off")
        self.assertTrue(off["Start Truly in the tray"] & truly_tray.MF_CHECKED)


if __name__ == "__main__":
    unittest.main()
