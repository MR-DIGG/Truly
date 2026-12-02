"""Performance markup in Jason's replies (ADR-0014 §4).

Jason can direct his own delivery inline:
    <tone>dry, deadpan</tone> Sure, the folder's fine.     a delivery cue for this sentence and the ones after it
    Well, <laugh> that's one way to do it.               a sound where it happens

Accepted sounds: laugh, sigh, breath, cough, hmm, yawn, um. Common spellings are normalized ([laughs], *sighs*,
<chuckle>, (laughs)). Ian never sees any of it: `strip_markup` is applied to everything shown or remembered,
and the voice gets the rest through the Director.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SOUNDS = ("laugh", "sigh", "breath", "cough", "hmm", "yawn", "um")
_ALIASES = {"laugh": "laugh", "laughs": "laugh", "laughing": "laugh", "chuckle": "laugh", "chuckles": "laugh",
            "giggle": "laugh", "giggles": "laugh", "snort": "laugh", "sigh": "sigh", "sighs": "sigh",
            "sighing": "sigh", "breath": "breath", "breathes": "breath", "inhales": "breath", "exhales": "sigh",
            "cough": "cough", "coughs": "cough", "clears throat": "cough", "hmm": "hmm", "hm": "hmm", "mm": "hmm",
            "yawn": "yawn", "yawns": "yawn", "um": "um", "uh": "um", "er": "um"}
_ALIAS_ALT = "|".join(sorted((re.escape(a) for a in _ALIASES), key=len, reverse=True))
TONE = re.compile(r"<tone>\s*(.*?)\s*</tone>|<tone\s*[:=]\s*\"?([^>\"]*?)\"?\s*/?>", re.I | re.S)
SOUND = re.compile(rf"<\s*({_ALIAS_ALT})\s*/?>|\[\s*({_ALIAS_ALT})\s*\]|\*\s*({_ALIAS_ALT})\s*\*|"
                   rf"\(\s*({_ALIAS_ALT})\s*\)", re.I)
# anything else that looks like a performance tag (<whisper>, </tone>, <tone> without a close) never reaches the screen
STRAY = re.compile(r"</?\s*(tone|whisper|shout|pause|emphasis|voice|break|prosody|speak)\b[^>]*>", re.I)


@dataclass
class Line:
    text: str                     # no markup
    tone: str = ""
    sounds: list[str] = field(default_factory=list)
    tagged: str = ""              # the text with normalized <sound> tags in place

    def tagged_keep(self, keep: set[str]) -> str:
        """The tagged text with only the sounds in `keep` (at most once each, in order)."""
        used: set[str] = set()

        def sub(m: re.Match) -> str:
            s = m.group(1)
            if s in keep and s not in used:
                used.add(s)
                return f"<{s}>"
            return ""
        return _tidy(re.sub(r"<(laugh|sigh|breath|cough|hmm|yawn|um)>", sub, self.tagged))


def _sound_name(m: re.Match) -> str:
    raw = next(g for g in m.groups() if g)
    return _ALIASES.get(raw.lower().strip(), "")


def _tidy(s: str) -> str:
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r" +([,.!?;:])", r"\1", s)
    return s.strip()


def parse_line(s: str) -> Line:
    tones = [next((g for g in m.groups() if g is not None), "").strip() for m in TONE.finditer(s)]
    body = TONE.sub(" ", s)
    sounds: list[str] = []

    def keep(m: re.Match) -> str:
        name = _sound_name(m)
        if name:
            sounds.append(name)
            return f" <{name}> "
        return " "
    tagged = SOUND.sub(keep, body)
    tagged = STRAY.sub(" ", tagged)
    text = re.sub(r"<(laugh|sigh|breath|cough|hmm|yawn|um)>", " ", tagged)
    return Line(text=_tidy(text), tone=next((t for t in reversed(tones) if t), ""), sounds=sounds,
                tagged=_tidy(tagged))


def strip_markup(s: str) -> str:
    """What Ian sees and what's remembered: no cues, no sound tags. Keeps the original line breaks."""
    if "<" not in s and "[" not in s and "*" not in s and "(" not in s:
        return s
    out = TONE.sub("", s)
    out = SOUND.sub("", out)
    out = STRAY.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"[ \t]+([,.!?;:])", r"\1", out)
    out = re.sub(r"(^|\n)[ \t]+", r"\1", out)
    return out.strip()


def has_markup(s: str) -> bool:
    return bool(TONE.search(s) or SOUND.search(s) or STRAY.search(s))
