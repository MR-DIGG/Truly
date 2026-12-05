"""Ian telling Truly to remember or forget something, in plain words (ADR-0022 §4).

"remember that my sister is called Ana"   → save a fact now, before she answers, so her "got it" is true.
"don't forget I'm off on Fridays"         → same.
"forget that my sister is called Ana"     → find the closest fact and forget it.
"remember to call Ana" / "remind me to…"  → not a fact: that's a reminder (L4), so it's left alone.
"do you remember…?"                       → a question, left alone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_LEAD = r"^\s*(?:(?:hey|ok|okay|so|and|also)[,\s]+)?(?:truly[,\s]+)?(?:please\s+|can you\s+|could you\s+)?"
REMEMBER = re.compile(_LEAD + r"(?:remember|don'?t forget|do not forget|keep in mind|make a note|note)\s*(?:that|this|:|,)?\s+"
                      r"(?!to\b)(?P<what>.{3,400}?)[\s.!]*$", re.I | re.S)
FORGET = re.compile(_LEAD + r"forget\s+(?:that|about|what i said about)?\s*(?P<what>.{3,300}?)[\s.!]*$", re.I | re.S)
_QUESTION = re.compile(r"\?\s*$|^\s*(do|did|can|could|will|would)\s+you\s+(still\s+)?remember\b", re.I)
_FORGET_IT = re.compile(r"^\s*(?:never\s?mind|forget it)\b", re.I)


@dataclass
class Instruction:
    kind: str     # "remember" | "forget"
    what: str     # in Ian's words, already turned to third person for "remember"


def third_person(text: str) -> str:
    """'my sister is Ana' → "Ian's sister is Ana". Rough, but a fact list reads better about Ian than as 'I'."""
    t = text.strip().rstrip(".!")
    subs = [(r"\bI am\b", "Ian is"), (r"\bI'm\b", "Ian is"), (r"\bIm\b", "Ian is"), (r"\bI've\b", "Ian has"),
            (r"\bI'd\b", "Ian would"), (r"\bI'll\b", "Ian will"), (r"\bI was\b", "Ian was"), (r"\bmyself\b", "himself"),
            (r"\bmine\b", "Ian's"), (r"\bmy\b", "Ian's"), (r"\bme\b", "Ian"), (r"\bI\b", "Ian")]
    for pat, rep in subs:
        t = re.sub(pat, rep, t, flags=re.I)
    t = re.sub(r"^Ian (\w+)", lambda m: "Ian " + _verb(m.group(1)), t)
    return t[:1].upper() + t[1:] if t else t


def _verb(v: str) -> str:
    """'Ian like coffee' → 'Ian likes coffee' for the common present-tense verbs."""
    low = v.lower()
    if low in ("is", "was", "has", "had", "will", "would", "can", "could", "should", "did", "does", "might", "must"):
        return v
    if low in ("have",):
        return "has"
    if low in ("do",):
        return "does"
    if low in ("go",):
        return "goes"
    if re.fullmatch(r"(like|love|hate|prefer|work|live|use|want|need|own|drive|play|watch|eat|drink|wake|sleep|"
                    r"get|run|make|take|know|think|feel|keep|start|finish|call|read|write|listen|enjoy|study)", low):
        return v + "s"
    return v


def parse(text: str) -> Instruction | None:
    t = text.strip()
    if not t or len(t) > 420 or _QUESTION.search(t) or _FORGET_IT.match(t):
        return None
    m = REMEMBER.match(t)
    if m:
        what = m.group("what").strip()
        if re.match(r"^(to|about)\b", what, re.I) or len(what) < 3:
            return None
        return Instruction("remember", third_person(what))
    m = FORGET.match(t)
    if m:
        what = m.group("what").strip()
        if re.match(r"^(to|it|everything|all)\b", what, re.I):
            return None
        return Instruction("forget", what)
    return None
