"""Local request guard (ADR-0013 §1): only Ian's own dashboard and terminal may talk to Jason's servers.

Binding to 127.0.0.1 keeps other machines out, but not other web pages in Ian's own browser:
  - a page anywhere can POST to http://127.0.0.1:<port>/ (CORS hides the reply, not the request), and
  - a DNS-rebinding page can make the browser treat 127.0.0.1 as its own origin and read the replies.

So every request is checked:
  1. Host must name this machine on the server's own port   (defeats DNS rebinding)
  2. a browser request that changes something must come from the dashboard origin
     (browsers always send Origin on POST and on WebSocket upgrades; the terminal chat and tests send none)
  3. state-changing JSON endpoints require Content-Type: application/json, which a foreign page can't send
     without a CORS preflight, and the preflight is only granted to the dashboard origin.
"""
from __future__ import annotations

LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
DASHBOARD_PORT = 7341
MAX_BODY_BYTES = 1_000_000


def dashboard_origins(port: int = DASHBOARD_PORT) -> set[str]:
    return {f"http://{h}:{port}" for h in LOCAL_HOSTS}


def host_ok(host_header: str | None, port: int) -> bool:
    """The Host header must be one of this machine's loopback names, on our port (or with no port for :80)."""
    if not host_header:
        return False  # HTTP/1.1 requires Host; browsers always send it
    h = host_header.strip().lower()
    return any(h == f"{name}:{port}" or (port == 80 and h == name) for name in LOCAL_HOSTS)


def origin_ok(origin: str | None, allowed: set[str]) -> bool:
    """No Origin = not a browser page (terminal chat, tests): allowed. Otherwise it must be the dashboard."""
    if origin is None:
        return True
    return origin in allowed


def json_content_type(ctype: str | None) -> bool:
    return (ctype or "").split(";", 1)[0].strip().lower() == "application/json"


def check(headers, *, port: int, allowed_origins: set[str], method: str, need_json: bool = False) -> str | None:
    """Return None if the request may proceed, or a short reason it may not."""
    if not host_ok(headers.get("Host"), port):
        return "unexpected Host header"
    if method != "GET" or headers.get("Upgrade", "").lower() == "websocket":
        if not origin_ok(headers.get("Origin"), allowed_origins):
            return "origin not allowed"
    if need_json and method == "POST" and not json_content_type(headers.get("Content-Type")):
        return "Content-Type must be application/json"
    return None
