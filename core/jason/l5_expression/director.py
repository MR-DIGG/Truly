"""L5 Director (ADR-0008 §3, ADR-0014 §4): how each spoken sentence is performed.

Two sources of direction, merged per sentence:
  - Jason's own: a <tone>…</tone> cue he writes before a sentence (it carries on until he changes it) and sounds
    he places where they happen (<laugh>, <sigh>, <breath>, <hmm>, …);
  - the Director's rules, from the content (concerned on bad news, warm on greetings, slower on numbers).
Jason's cue wins; the rules fill in when he gives none.

The note is rendered for the engine that's speaking:
  - engines that take written direction (Qwen3-TTS) get one instruction: "<voice description> Delivery: <how>";
  - engines with sound tags (Supertonic) get the tags in the text, and speed for pace;
  - the rest get speed and pauses, and the trace marks what couldn't be performed (`unrendered`).
Deterministic, no model call (30 ms budget). The words are never changed; screen formatting becomes something a
voice can say (voice-contract §2 `no_markdown_in_speech`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from jason.l5_expression.markup import SOUNDS, parse_line

EMOTIONS = ("neutral", "warm", "dry", "amused", "concerned", "focused", "tired", "pleased")
PACE_SPEED = {"slow": 0.9, "normal": 1.0, "brisk": 1.07}

_CONCERN = re.compile(r"\b(can'?t|cannot|can not|couldn'?t|could not|won'?t|will not|failed|fails|error|broke|"
                      r"broken|denied|not allowed|missing|lost|sorry|unfortunately|didn'?t work|did not work|"
                      r"doesn'?t exist|does not exist|no such|not find|n'?t find|crash\w*|bad news)\b", re.I)
_WARM = re.compile(r"^(morning|evening|hey|hi|hello|anytime|welcome back|good (morning|night|evening))\b|\bthanks\b", re.I)
_PLEASED = re.compile(r"\b(done|finished|all set|worked|passed|fixed|sorted|nice)\b", re.I)
_AMUSED = re.compile(r"\b(ha|heh|joke|funny|always wins|of course it did)\b", re.I)
_FOCUSED = re.compile(r"\b(go ahead\?|first|then|step|need to|careful)\b", re.I)
_TURN = re.compile(r"^(but|still|although|though|however|honestly|actually|which|so)\b", re.I)
_EMPH = re.compile(r"\*\*([^*]+)\*\*|\*([^*]+)\*|_([^_]+)_|\b([A-Z]{2,})\b")


@dataclass
class PerformanceNote:
    seq: int
    text: str                 # what's spoken (speech-safe, no markup)
    emotion: str = "dry"
    energy: float = 0.5
    pace: str = "normal"
    emphasis: list[str] = field(default_factory=list)
    pause_before_ms: int = 0
    nonverbal: str = "none"   # first sound in the line (trace field)
    sounds: list[str] = field(default_factory=list)
    tone: str = ""            # Jason's own cue, if any
    speed: float = 1.0        # rendered for the engine
    instruct: str = ""        # rendered for engines that take written direction
    tagged: str = ""          # text with sound tags, for engines that perform them
    unrendered: list[str] = field(default_factory=list)   # parts of the note this engine can't perform


EMOTION_PHRASE = {"dry": "dry and matter-of-fact, with a hint of amusement", "warm": "warm and easy",
                  "concerned": "concerned and gentle, a little lower", "pleased": "pleased, a smile in the voice",
                  "amused": "amused, close to laughing", "focused": "clear and focused", "neutral": "natural",
                  "tired": "tired and slow"}
PACE_PHRASE = {"slow": "taking his time", "normal": "", "brisk": "a little quicker"}
SOUND_PHRASE = {"laugh": "with a short laugh", "sigh": "with a sigh", "breath": "taking a breath first",
                "cough": "clearing his throat", "hmm": "with a thoughtful hmm", "yawn": "through a yawn",
                "um": "hesitating"}
_TONE_EMOTION = [(re.compile(r"amus|laugh|grin|playful|teas|cheek|wry", re.I), "amused"),
                 (re.compile(r"warm|kind|soft|gentle|fond|friendly", re.I), "warm"),
                 (re.compile(r"sad|sorry|concern|worr|serious|grave|sombre|somber", re.I), "concerned"),
                 (re.compile(r"excit|happy|pleased|proud|bright|delight", re.I), "pleased"),
                 (re.compile(r"tired|sleepy|weary|exhaust", re.I), "tired"),
                 (re.compile(r"dry|deadpan|flat|sardonic|ironic", re.I), "dry"),
                 (re.compile(r"focus|clear|firm|matter|calm", re.I), "focused")]
_TONE_SLOW = re.compile(r"slow|quiet|soft|whisper|hush|gentle|tired|sleepy|measured|deliberate|deadpan", re.I)
_TONE_FAST = re.compile(r"fast|quick|brisk|excit|energetic|rapid|hurried|urgent", re.I)
MAX_SOUNDS_PER_REPLY = 2


def speech_text(s: str) -> str:
    """Screen text → something a voice can say."""
    t = s
    t = re.sub(r"```.*?```", " The code's on screen. ", t, flags=re.S)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)                         # links → their text
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)                             # headings
    t = re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", t, flags=re.M)                # list markers
    t = re.sub(r"\*\*([^*]+)\*\*|\*([^*]+)\*|__([^_]+)__",
               lambda m: next(g for g in m.groups() if g), t)
    # full paths → "name in Folder"
    def path(m):
        raw = m.group(0)
        tail = raw[len(raw.rstrip(".,;: ")):]          # sentence punctuation isn't part of the path
        parts = [p for p in re.split(r"[\\/]", raw.rstrip(".,;: ")) if p]
        if len(parts) >= 2:
            return f"{parts[-1]} in {parts[-2]}{tail}"
        return (parts[-1] if parts else raw) + tail
    t = re.sub(r"(?:[A-Za-z]:)?(?:[\\/][\w .()&'-]+){2,}", path, t)
    t = t.replace("&", " and ").replace("%", " percent").replace("~", "about ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


class Director:
    def __init__(self, engine_caps: dict | None = None, base_speed: float = 1.0, voice: str = "",
                 delivery_notes: str = ""):
        self.caps = engine_caps or {}
        self.base_speed = base_speed
        self.voice = voice                    # the voice description, for engines that take written direction
        self.delivery_notes = delivery_notes  # the Delivery section of Jason's living persona
        self.seq = 0
        self.tone = ""                        # Jason's cue carries on until he gives a new one
        self.sounds_used = 0
        self._since_nonverbal = 99

    def reset(self) -> None:
        self.seq, self.tone, self.sounds_used, self._since_nonverbal = 0, "", 0, 99

    def note(self, sentence: str, *, kind: str = "reply", request_class: str = "") -> PerformanceNote:
        """kind: reply | ask | reminder | thinking | error | system"""
        line = parse_line(sentence)
        if line.tone:
            self.tone = line.tone
        text = speech_text(line.text)
        n = PerformanceNote(seq=self.seq, text=text, tone=self.tone)
        words = len(text.split())
        n.emphasis = [next(g for g in m.groups() if g) for m in _EMPH.finditer(line.text)][:3]
        # --- emotion: Jason's cue first, then the content rules
        # a cue written on this sentence always counts; one carried from earlier yields to bad news
        carried = bool(self.tone) and not line.tone
        active_tone = "" if carried and _CONCERN.search(text) else self.tone
        n.tone = active_tone
        tone_emotion = next((e for rx, e in _TONE_EMOTION if active_tone and rx.search(active_tone)), None)
        if kind in ("ask", "error"):
            n.emotion, n.energy = ("focused", 0.45) if kind == "ask" else ("concerned", 0.4)
        elif tone_emotion:
            n.emotion, n.energy = tone_emotion, 0.6 if tone_emotion in ("amused", "pleased") else 0.5
        elif _CONCERN.search(text):
            n.emotion, n.energy = "concerned", 0.4
        elif kind == "reminder" or (self.seq == 0 and _WARM.search(text)):
            n.emotion, n.energy = "warm", 0.6
        elif _AMUSED.search(text):
            n.emotion, n.energy = "amused", 0.6
        elif _PLEASED.search(text) and self.seq == 0:
            n.emotion, n.energy = "pleased", 0.6
        elif _FOCUSED.search(text):
            n.emotion, n.energy = "focused", 0.5
        else:
            n.emotion, n.energy = "dry", 0.5                          # Jason's baseline: relaxed, dry
        # --- pace
        if kind == "thinking":
            n.pace, n.energy = "brisk", 0.45
        elif active_tone and _TONE_SLOW.search(active_tone):
            n.pace = "slow"
        elif active_tone and _TONE_FAST.search(active_tone):
            n.pace = "brisk"
        elif words > 24 or re.search(r"\d", text) and words > 10:
            n.pace = "slow"                                             # numbers and long lines: give room
        elif words <= 5 and request_class == "chit_chat":
            n.pace = "brisk"
        if self.seq > 0:
            n.pause_before_ms = 260 if _TURN.match(text) else 90
        if text.endswith("?") and self.seq > 0:
            n.pause_before_ms = max(n.pause_before_ms, 180)
        # --- sounds: Jason's own, capped; never on permission questions or errors (ADR-0008 §3)
        sounds = [s for s in line.sounds if s in SOUNDS]
        if kind in ("ask", "error", "system"):
            sounds = []
        room = MAX_SOUNDS_PER_REPLY - self.sounds_used
        sounds = sounds[:max(0, room)]
        if (not sounds and not line.sounds and self.caps.get("tags") and n.emotion == "amused"
                and self._since_nonverbal >= 4 and kind == "reply" and room > 0 and not active_tone):
            sounds = ["laugh"]                                         # rare, and only when he gave no direction
            line.tagged = "<laugh> " + line.tagged
        self.sounds_used += len(sounds)
        self._since_nonverbal = 0 if sounds else self._since_nonverbal + 1
        n.sounds = sounds
        n.nonverbal = sounds[0] if sounds else "none"
        # --- render
        n.speed = round(self.base_speed * PACE_SPEED[n.pace], 3)
        keep = set(sounds)
        n.tagged = speech_text(line.tagged_keep(keep)) if self.caps.get("tags") else text
        how = active_tone or EMOTION_PHRASE.get(n.emotion, "")
        bits = [b for b in (how, PACE_PHRASE.get(n.pace, ""), *(SOUND_PHRASE[s] for s in sounds)) if b]
        if self.delivery_notes:
            bits.append(self.delivery_notes)
        n.instruct = (f"{self.voice.rstrip('.')}. Delivery: {', '.join(bits)}." if self.voice
                      else f"Delivery: {', '.join(bits)}.")
        if self.caps.get("nl_direction"):
            n.unrendered = []
        elif self.caps.get("tags"):
            n.unrendered = ["emotion", "emphasis"] + (["tone"] if active_tone else [])
        else:
            n.unrendered = ["emotion", "emphasis"] + (["tone"] if active_tone else []) + (["sounds"] if sounds else [])
        self.seq += 1
        return n
