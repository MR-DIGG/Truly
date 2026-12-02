"""L0 EgressGuard (ADR-0009 §1): Jason makes no network connections except to this machine.

Installed at boot in every Jason process. Patches the socket layer so any outbound connection
to a non-loopback address raises EgressBlocked and reports runtime.egress.blocked.
Loopback (127.0.0.0/8, ::1, 'localhost') and local IPC (AF_UNIX) stay allowed, because the
model runtimes and the dashboard live on localhost.
"""
from __future__ import annotations

import ipaddress
import socket
import traceback
from typing import Callable

_installed = False
_reporter: Callable[[str, str], None] | None = None
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_sendto = socket.socket.sendto
_orig_getaddrinfo = socket.getaddrinfo


class EgressBlocked(PermissionError):
    """Raised when code inside Jason tries to reach the network."""


def _is_loopback_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    host = str(host).strip("[]")
    if host in ("", "localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False  # a hostname that isn't 'localhost' — would need DNS, which is network


def _caller() -> str:
    for frame in reversed(traceback.extract_stack()[:-3]):
        if "egress.py" not in frame.filename:
            return f"{frame.filename}:{frame.lineno}"
    return "unknown"


def _block(destination: str) -> None:
    if _reporter is not None:
        try:
            _reporter(destination, _caller())
        except Exception:  # noqa: BLE001
            pass
    raise EgressBlocked(f"Truly is offline (ADR-0009): blocked connection to {destination}")


def _address_host(sock: socket.socket, address) -> str | None:
    if sock.family == getattr(socket, "AF_UNIX", object()):
        return None
    if isinstance(address, tuple) and address:
        return address[0]
    return str(address)


def _guarded_connect(self, address):
    host = _address_host(self, address)
    if host is not None and not _is_loopback_host(host):
        _block(f"{host}:{address[1] if isinstance(address, tuple) and len(address) > 1 else '?'}")
    return _orig_connect(self, address)


def _guarded_connect_ex(self, address):
    host = _address_host(self, address)
    if host is not None and not _is_loopback_host(host):
        _block(f"{host}:{address[1] if isinstance(address, tuple) and len(address) > 1 else '?'}")
    return _orig_connect_ex(self, address)


def _guarded_sendto(self, data, *args):
    """UDP can send without connect(): sendto(data, addr) or sendto(data, flags, addr) (ADR-0013 §10)."""
    address = args[-1] if args else None
    host = _address_host(self, address) if address is not None else None
    if host is not None and not _is_loopback_host(host):
        _block(f"{host}:{address[1] if isinstance(address, tuple) and len(address) > 1 else '?'} (UDP)")
    return _orig_sendto(self, data, *args)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    if not _is_loopback_host(host):
        _block(f"{host}:{port} (DNS lookup)")
    return _orig_getaddrinfo(host, port, *args, **kwargs)


_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY", "http_proxy", "https_proxy",
               "all_proxy", "ftp_proxy")


def _neutralize_proxies() -> None:
    """A proxy on this machine would be 'loopback' to the socket guard but would tunnel traffic out.
    Remove proxy settings from the environment and stop urllib reading the Windows registry proxy."""
    import os
    for var in _PROXY_VARS:
        os.environ.pop(var, None)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"
    try:
        import urllib.request
        urllib.request.getproxies = lambda: {}
        if hasattr(urllib.request, "getproxies_registry"):
            urllib.request.getproxies_registry = lambda: {}
    except Exception:  # noqa: BLE001
        pass


def install(reporter: Callable[[str, str], None] | None = None) -> None:
    """Install the guard. reporter(destination, caller) is called for every blocked attempt."""
    global _installed, _reporter
    _reporter = reporter
    _neutralize_proxies()
    if _installed:
        return
    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
    socket.socket.sendto = _guarded_sendto
    socket.getaddrinfo = _guarded_getaddrinfo
    _installed = True


def uninstall() -> None:
    """Tests only."""
    global _installed, _reporter
    socket.socket.connect = _orig_connect
    socket.socket.connect_ex = _orig_connect_ex
    socket.socket.sendto = _orig_sendto
    socket.getaddrinfo = _orig_getaddrinfo
    _installed = False
    _reporter = None


def is_installed() -> bool:
    return _installed
