"""L1 TurnDetector (ADR-0008 §5): has Ian finished talking, or just paused?

Silence alone is a bad signal: "so the thing is…" followed by a breath isn't the end of a turn. The detector
combines how long it's been quiet with what was said so far:
  - sounds finished (a question, or a complete-looking sentence)  → end after SHORT ms of silence
  - trails off ("and", "but", "um", "the", a comma)               → wait up to LONG ms
  - nothing understood yet                                          → wait up to LONG ms, then drop it
"""
from __future__ import annotations

import re

SHORT_MS = 650
LONG_MS = 1700
_TRAILING = re.compile(r"\b(and|but|or|so|because|cause|um+|uh+|er+|like|the|a|an|to|of|with|for|my|your|is|are|"
                       r"was|then|if|that|which|when|about|in|on|at|i|i'm|we|it's|just|maybe|also|plus|well)$", re.I)


class TurnDetector:
    def __init__(self, short_ms: int = SHORT_MS, long_ms: int = LONG_MS):
        self.short_ms, self.long_ms = short_ms, long_ms

    def wait_ms(self, partial: str) -> tuple[int, float]:
        """How much silence to wait before ending the turn, and how sure we are it's the end (0..1)."""
        t = partial.strip().lower().rstrip(".!")
        if not t:
            return self.long_ms, 0.2
        if t.endswith("?"):
            return self.short_ms, 0.9
        if t.endswith(",") or _TRAILING.search(t):
            return self.long_ms, 0.4
        if len(t.split()) == 1 and t in ("so", "okay", "ok", "hmm", "well", "jason", "hey"):
            return self.long_ms, 0.4
        return self.short_ms, 0.8

    def ended(self, partial: str, silence_ms: float) -> tuple[bool, float]:
        need, conf = self.wait_ms(partial)
        return silence_ms >= need, conf
