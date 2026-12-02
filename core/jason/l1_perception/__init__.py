"""L1 Perception (L1 spec): turn raw input into one normalized Percept.

Phase 2 channel: text (dashboard chat + CLI). Voice arrives in Phase 4 through the same Percept.
Hints are cheap regex signals for the router; they never decide anything themselves.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from jason.l0_runtime.bus import EventBus
from jason.l0_runtime.ids import ulid, utc_now_iso

MAX_CHARS = 8000

_HINTS = [
    ("has_question", re.compile(r"\?\s*$|^(what|why|how|when|where|who|which|is|are|can|could|should|does|do|did)\b", re.I)),
    ("mentions_path", re.compile(r"[A-Za-z]:\\|\\\\|/[\w.-]+/|\b[\w-]+\.(md|txt|py|json|toml|csv|pdf|docx?|xlsx?)\b|\bfolder\b|\bfile\b", re.I)),
    ("greeting", re.compile(r"^(hi|hey|hello|yo|morning|good (morning|afternoon|evening)|sup|evening)\b[\s!.,]*$", re.I)),
    ("thanks", re.compile(r"^(thanks|thank you|thx|cheers|ty)\b", re.I)),
    ("persona_feedback", re.compile(
        r"\b(stop|quit|don'?t|do not|never|always|please always|i (like|love|hate|prefer) (it )?when you|"
        r"you (always|keep)|less|more) .{0,60}\b(explain|say|saying|use|using|ask|asking|talk|talking|be|being|tell|telling|apolog|emoji|"
        r"verbose|wordy|formal|casual|short|long|preamble|sign.?off|joke|jokes)", re.I)),
    # "be funnier", "more blunt", "wit at 75%", "new setting: sarcasm", "from now on keep it short"
    ("persona_feedback", re.compile(
        r"(?<!i'll )(?<!i will )(?<!i'd )(?<!i'm )(?<!to )\b(be|sound|act|get)\s+(a\s+(bit|little|lot)\s+|way\s+|much\s+)?(more|less|wittier|funnier|nicer|meaner|"
        r"shorter|warmer|blunter|snarkier|chattier|sillier|nerdier|cheekier|edgier|weirder|briefer)\b|"
        r"\b(more|less)\s+(witty|wit|funny|humou?r|sarcastic|sarcasm|snark|snarky|serious|formal|casual|blunt|direct|"
        r"chatty|playful|dry|polite|personality|opinionated|enthusiastic)\b|"
        r"\b(wit|humou?r|sarcasm|snark|formality|verbosity|personality|honesty|sass)\b[^.?!]{0,30}\b\d{1,3}\s*%|"
        r"\b(new|change|set|turn|crank|dial)\s+(your\s+)?(setting|wit|humou?r|sarcasm|snark|tone|personality)\b|"
        r"\bfrom now on\b", re.I)),
    ("multi_step", re.compile(r"\b(and then|step by step|plan|compare|first .* then|walk me through|break (it|this) down|pros and cons)\b", re.I)),
    ("follow_up", re.compile(r"^(and|also|what about|how about|same|actually|ok so|then|but)\b|\b(that|it|those|them|again)\b\W*$", re.I)),
]


@dataclass
class Percept:
    request_id: str
    thread_id: str
    channel: str
    modality: str
    text: str
    received_at: str
    hints: list[dict] = field(default_factory=list)

    def hint(self, name: str) -> bool:
        return any(h["name"] == name and h["value"] for h in self.hints)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    return text.strip()


class Perception:
    def __init__(self, bus: EventBus):
        self.bus = bus

    def perceive(self, raw: str, *, thread_id: str = "main", channel: str = "text_ui",
                 request_id: str | None = None) -> Percept | None:
        rid = request_id or ulid()   # voice turns get their id when speech starts, so partials share it
        root = ulid()
        span = ulid()
        self.bus.publish("percept.received", {"request_id": rid, "channel": channel,
                                              "modality": "speech" if channel == "voice" else "text",
                                              "byte_len": len(raw.encode("utf-8"))},
                         request_id=rid, thread_id=thread_id, span_id=span, parent_span_id=root)
        text = normalize(raw)
        if not text or len(text) > MAX_CHARS:
            self.bus.publish("percept.rejected", {"channel": channel,
                                                  "reason": "empty" if not text else f"longer than {MAX_CHARS} characters"},
                             request_id=rid, thread_id=thread_id, span_id=span, parent_span_id=root, level="warn")
            return None
        hints: list[dict] = []
        for name, rx in _HINTS:
            if rx.search(text) and not any(h["name"] == name for h in hints):
                hints.append({"name": name, "value": True})
        hints.append({"name": "words", "value": len(text.split())})
        p = Percept(request_id=rid, thread_id=thread_id, channel=channel,
                    modality="speech" if channel == "voice" else "text", text=text,
                    received_at=utc_now_iso(), hints=hints)
        p.root_span = root  # type: ignore[attr-defined]
        self.bus.publish("percept.normalized", {"request_id": rid, "percept_summary": text[:200], "hints": hints},
                         request_id=rid, thread_id=thread_id, span_id=span, parent_span_id=root)
        return p
