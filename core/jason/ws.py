"""A small RFC 6455 WebSocket for the loopback channel (standard library only; ADR-0005, ADR-0012).

Enough for one dashboard tab streaming microphone audio in and Jason's voice out: text and binary frames,
fragmentation, ping/pong, close. Not a general-purpose server.
"""
from __future__ import annotations

import base64
import hashlib
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 4 * 1024 * 1024


class Closed(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def handshake(handler) -> "WebSocket":
    """Upgrade a BaseHTTPRequestHandler's connection. The caller has already checked path and origin."""
    key = handler.headers.get("Sec-WebSocket-Key", "")
    if handler.headers.get("Upgrade", "").lower() != "websocket" or not key:
        raise ValueError("not a WebSocket request")
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept_key(key))
    handler.end_headers()
    handler.wfile.flush()
    handler.close_connection = True
    return WebSocket(handler.rfile, handler.wfile)


class WebSocket:
    def __init__(self, rfile, wfile):
        self.rfile, self.wfile = rfile, wfile
        self._send_lock = threading.Lock()
        self.closed = False

    # ---------------------------------------------------------------- reading
    def _read(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.rfile.read(n - len(buf))
            if not chunk:
                raise Closed()
            buf += chunk
        return buf

    def _frame(self) -> tuple[bool, int, bytes]:
        b1, b2 = self._read(2)
        fin, op = bool(b1 & 0x80), b1 & 0x0F
        masked, n = bool(b2 & 0x80), b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._read(8))[0]
        if n > MAX_FRAME:
            raise Closed()
        mask = self._read(4) if masked else b""
        data = self._read(n)
        if masked:
            data = bytes(c ^ mask[i % 4] for i, c in enumerate(data)) if n < 64 else _unmask(data, mask)
        return fin, op, data

    def recv(self) -> tuple[str, bytes]:
        """Next whole message: ("text", bytes) or ("binary", bytes). Raises Closed."""
        parts, kind = [], None
        while True:
            fin, op, data = self._frame()
            if op == 0x8:
                self.close()
                raise Closed()
            if op == 0x9:
                self._send(0xA, data)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                kind, parts = ("text" if op == 0x1 else "binary"), [data]
            elif op == 0x0:
                parts.append(data)
            if fin and kind:
                return kind, b"".join(parts)

    # ---------------------------------------------------------------- writing
    def _send(self, op: int, data: bytes) -> None:
        if self.closed:
            raise Closed()
        n = len(data)
        head = bytes([0x80 | op])
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack(">H", n)
        else:
            head += bytes([127]) + struct.pack(">Q", n)
        with self._send_lock:
            try:
                self.wfile.write(head + data)
                self.wfile.flush()
            except (OSError, ValueError):
                self.closed = True
                raise Closed() from None

    def send_text(self, text: str) -> None:
        self._send(0x1, text.encode("utf-8"))

    def send_bytes(self, data: bytes) -> None:
        self._send(0x2, data)

    def close(self) -> None:
        if not self.closed:
            try:
                self._send(0x8, b"")
            except Closed:
                pass
        self.closed = True


def _unmask(data: bytes, mask: bytes) -> bytes:
    """XOR-unmask quickly: whole 8-byte words through int arithmetic."""
    n = len(data)
    whole = n - n % 8
    out = bytearray(n)
    if whole:
        a = int.from_bytes(data[:whole], "little")
        reps = int.from_bytes(mask * (whole // 4), "little")
        out[:whole] = (a ^ reps).to_bytes(whole, "little")
    for i in range(whole, n):
        out[i] = data[i] ^ mask[i % 4]
    return bytes(out)
