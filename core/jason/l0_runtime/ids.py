"""L0 IdGen and Clock (L0 §4).

ULIDs: 48-bit millisecond timestamp + 80 bits of randomness, Crockford base32, 26 chars.
Monotonic within a process: IDs generated in the same millisecond increment the random part,
so sorting by ID preserves creation order (event-and-trace-model.md §1).
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_lock = threading.Lock()
_last_ms = -1
_last_rand = 0


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def ulid(now_ms: int | None = None) -> str:
    global _last_ms, _last_rand
    with _lock:
        ms = int(time.time() * 1000) if now_ms is None else now_ms
        if ms <= _last_ms:
            ms = _last_ms
            _last_rand = (_last_rand + 1) & ((1 << 80) - 1)
        else:
            _last_ms = ms
            _last_rand = int.from_bytes(os.urandom(10), "big")
        return _encode(ms, 10) + _encode(_last_rand, 16)


def ulid_time_ms(value: str) -> int:
    n = 0
    for ch in value[:10]:
        n = (n << 5) | _CROCKFORD.index(ch)
    return n


def utc_now_iso() -> str:
    """UTC, microsecond precision, 'Z' suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def monotonic_ms() -> float:
    return time.perf_counter_ns() / 1e6
