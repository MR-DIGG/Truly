"""Truly's own window (ADR-0019): shows the dashboard in a desktop window instead of the web browser.

Runs as its own windowless process (`Truly.exe --window`), so the GUI loop never shares a thread with the core.
It uses pywebview on Windows' built-in WebView2 engine, bundled inside Truly.exe. The page it shows is the
local dashboard on 127.0.0.1; the engine is started with flags that switch off its background networking and
make every non-loopback host name unresolvable, so the window can't reach the internet (ADR-0009).
Its browser profile (cache, local storage) lives in data/window in the app folder, never in the user profile.

Since ADR-0023 this process also owns Truly's tray icon (truly_tray.py). Closing the window only hides it; Truly
keeps running, listening if live listening is on, until "Exit Truly" in the tray menu. It can start hidden (tray
only). Another double-click on Truly.exe writes data/SHOW, which brings this window back.

Exit codes: 0 = Ian exited Truly; 3 = no window engine here (the launcher falls back to the browser).
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import time
from pathlib import Path

NO_WINDOW = 3

# Chromium switches for the WebView2 engine. Loopback stays reachable; everything else fails to resolve.
ENGINE_ARGS = " ".join([
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-domain-reliability",
    "--disable-sync",
    "--no-pings",
    "--disable-breakpad",
    "--disable-features=msSmartScreenProtection,AutofillServerCommunication,SpareRendererForSitePerProcess",
    '--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1 , EXCLUDE localhost"',
])

BACKGROUND = "#16211C"   # Forest page colour, shown while the page loads


def engine_env(environ: dict[str, str]) -> dict[str, str]:
    """The environment variables that pin WebView2 to offline, loopback-only behaviour."""
    out = dict(environ)
    extra = out.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    out["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"{ENGINE_ARGS} {extra}".strip()
    return out


def is_loopback(url: str) -> bool:
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def wait_until_up(host: str, port: int, timeout: float = 45.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            c = http.client.HTTPConnection(host, port, timeout=1.5)
            c.request("GET", "/api/status")
            ok = c.getresponse().status == 200
            c.close()
            if ok:
                return True
        except OSError:
            pass
        time.sleep(0.4)
    return False


def call(port: int, path: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    """The core's local API (channels.py), like the dashboard uses it. No Origin header: not a web page."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        if body is None:
            c.request("GET", path)
        else:
            c.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        return json.loads(r.read() or b"{}")
    finally:
        c.close()


class Controls:
    """What the tray menu does. Separate from Win32 so it can be tested anywhere."""

    def __init__(self, root: Path, channel_port: int, window=None, tray=None):
        self.root, self.port, self.window, self.tray = Path(root), channel_port, window, tray
        from jason.l0_runtime.appsettings import for_root
        self.settings = for_root(self.root)
        self.exiting = False
        self.minimized = False

    def poll(self) -> dict:
        try:
            st = call(self.port, "/v1/live", timeout=2.0)
        except (OSError, ValueError):
            st = {"on": False, "state": "unavailable", "keep_audio": False}
        return {"listening": bool(st.get("on")), "keep_audio": bool(st.get("keep_audio")),
                "available": st.get("state") not in ("unavailable", None),
                "keep_minutes": st.get("keep_minutes", 10),
                "start_in_tray": self.settings.get("start_in") == "tray"}

    def open(self) -> None:
        if self.window is not None:
            self.window.show()
            if self.minimized:
                self.window.restore()
                self.minimized = False

    def toggle_listening(self) -> None:
        on = not self.poll()["listening"]
        try:
            st = call(self.port, "/v1/live", {"on": on})
        except (OSError, ValueError):
            st = {}
        self._refresh()
        if on and self.tray is not None:
            self.tray.balloon("Truly is listening", "Say \"Truly\" and then your question. "
                              "The tray icon shows when the mic is on." if not st.get("error") else st["error"])

    def toggle_keep(self) -> None:
        try:
            call(self.port, "/v1/live", {"keep_audio": not self.poll()["keep_audio"]})
        except (OSError, ValueError):
            pass
        self._refresh()

    def transcribe(self) -> None:
        if self.tray is not None:
            self.tray.balloon("Truly", "Writing out the last few minutes. It'll be in the chat in a moment.")
        try:
            r = call(self.port, "/v1/live/transcribe", {}, timeout=600)
        except (OSError, ValueError) as exc:
            r = {"error": str(exc)}
        if r.get("error") and self.tray is not None:
            self.tray.balloon("Truly", r["error"])
        else:
            self.open()                    # the transcript is in the chat

    def toggle_start(self) -> None:
        tray_now = self.settings.get("start_in") == "tray"
        self.settings.update(start_in="window" if tray_now else "tray")
        self._refresh()

    def exit(self) -> None:
        """Stop Truly for real: the core's normal clean stop, then the window and the icon go."""
        self.exiting = True
        stop = self.root / "data" / "STOP"
        stop.parent.mkdir(parents=True, exist_ok=True)
        stop.write_text("exit from the tray", encoding="utf-8")
        if self.tray is not None:
            self.tray.stop()
        if self.window is not None:
            self.window.destroy()

    def tick(self) -> None:
        """Another Truly.exe asked this window to show itself (data/SHOW)."""
        show = self.root / "data" / "SHOW"
        if show.exists():
            try:
                show.unlink()
            except OSError:
                pass
            self.open()

    def on_closing(self) -> bool:
        """Closing the window hides it; Truly keeps running in the tray. False = don't close."""
        if self.exiting or self.tray is None or not self.core_up():
            return True                    # no tray to come back to, or Truly already stopped: really close
        import threading
        threading.Thread(target=self.window.hide, daemon=True).start()
        if self.tray.told_hidden():
            self.tray.balloon("Truly is still running", "She's in the tray (under ^ by the clock). To close her completely, use Quit Truly in her window, or right-click her icon.")
        return False

    def core_up(self) -> bool:
        try:
            call(self.port, "/v1/live", timeout=0.8)
            return True
        except (OSError, ValueError):
            return False

    def _refresh(self) -> None:
        if self.tray is not None:
            self.tray.refresh()


def run(url: str, root: Path, title: str = "Truly", hidden: bool = False) -> int:
    if not is_loopback(url):
        print(f"refusing to show a non-local page: {url}", file=sys.stderr)
        return 2
    try:
        import webview   # pywebview, bundled in Truly.exe (ADR-0019)
    except Exception as exc:  # noqa: BLE001
        print(f"no window engine: {exc}", file=sys.stderr)
        return NO_WINDOW
    os.environ.update(engine_env(os.environ))
    from urllib.parse import urlsplit
    u = urlsplit(url)
    wait_until_up(u.hostname or "127.0.0.1", u.port or 80)
    profile = root / "data" / "window"
    profile.mkdir(parents=True, exist_ok=True)
    tray = None
    try:
        win = webview.create_window(title, url, width=1280, height=820, min_size=(900, 600),
                                    background_color=BACKGROUND, text_select=True, confirm_close=False,
                                    hidden=hidden)
        controls = Controls(root, channel_port(), window=win)
        tray = start_tray(controls)
        if tray is None:
            hidden = False
            win.hidden = False
        win.events.closing += controls.on_closing
        win.events.minimized += lambda: setattr(controls, "minimized", True)
        win.events.restored += lambda: setattr(controls, "minimized", False)
        win.events.maximized += lambda: setattr(controls, "minimized", False)
        # The icon is passed explicitly: without it pywebview falls back to pulling the exe's icon with ExtractIconW,
        # and Ian saw a blank window and taskbar icon (1.0.21).
        icon = icon_paths()[0]
        webview.start(gui="edgechromium" if os.name == "nt" else None, private_mode=False,
                      storage_path=str(profile), debug=False, icon=icon if Path(icon).is_file() else None)
    except Exception as exc:  # noqa: BLE001  (WebView2 missing or broken: fall back to the browser)
        print(f"window engine failed: {exc}", file=sys.stderr)
        return NO_WINDOW
    finally:
        if tray is not None:
            tray.stop()
    return 0


def channel_port() -> int:
    try:
        from jason.l0_runtime.config import load
        return load().channel_port
    except Exception:  # noqa: BLE001
        return 7342


def icon_paths() -> tuple[str, str]:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    folder = base / "assets"
    return str(folder / "truly.ico"), str(folder / "truly-listening.ico")


def start_tray(controls: Controls):
    """The tray icon, or None if it can't be made (then closing the window stops Truly, as before)."""
    if os.name != "nt":
        return None
    try:
        from truly_tray import Tray
        icon, listening = icon_paths()
        tray = Tray(icon, listening, {"open": controls.open, "toggle_listening": controls.toggle_listening,
                                      "transcribe": controls.transcribe, "toggle_keep": controls.toggle_keep,
                                      "toggle_start": controls.toggle_start, "exit": controls.exit,
                                      "poll": controls.poll, "tick": controls.tick})
        controls.tray = tray.start()
        if not (tray.ready.is_set() and tray.ok):
            controls.tray = None          # no icon to exit from: closing the window quits, as before ADR-0023
            tray.stop()
            return None
        return tray
    except Exception as exc:  # noqa: BLE001
        print(f"no tray icon: {exc}", file=sys.stderr)
        controls.tray = None
        return None
