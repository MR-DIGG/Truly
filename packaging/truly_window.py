"""Truly's own window (ADR-0019): shows the dashboard in a desktop window instead of the web browser.

Runs as its own windowless process (`Truly.exe --window`), so the GUI loop never shares a thread with the core.
It uses pywebview on Windows' built-in WebView2 engine, bundled inside Truly.exe. The page it shows is the
local dashboard on 127.0.0.1; the engine is started with flags that switch off its background networking and
make every non-loopback host name unresolvable, so the window can't reach the internet (ADR-0009).
Its browser profile (cache, local storage) lives in data/window in the app folder, never in the user profile.

Exit codes: 0 = Ian closed the window; 3 = no window engine here (the launcher falls back to the browser).
"""
from __future__ import annotations

import http.client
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


def run(url: str, root: Path, title: str = "Truly") -> int:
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
    try:
        webview.create_window(title, url, width=1280, height=820, min_size=(900, 600), background_color=BACKGROUND,
                              text_select=True, confirm_close=False)
        webview.start(gui="edgechromium" if os.name == "nt" else None, private_mode=False,
                      storage_path=str(profile), debug=False)
    except Exception as exc:  # noqa: BLE001  (WebView2 missing or broken: fall back to the browser)
        print(f"window engine failed: {exc}", file=sys.stderr)
        return NO_WINDOW
    return 0
