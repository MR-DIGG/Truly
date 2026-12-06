"""L5 Shaper (voice-contract.md §2): the hard voice rules, applied mechanically after generation.

Deterministic, no model calls. Works on a whole text or as a stream (sentence by sentence), so the
fast path can deliver the first sentence while the model is still writing the rest.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from jason.l5_expression.markup import TONE, strip_markup

PREAMBLE = [re.compile(p, re.I) for p in (
    r"^(great|good|excellent|interesting|awesome|nice|fantastic)\s+(question|point|idea|thought)\b",
    r"^(sure|certainly|absolutely|of course|okay|ok|alright|got it|no problem)\s*[,!.]?\s*(i('|’)d be|i('|’)ll|i can|let me|here('|’)s)?",
    r"^(i('|’)d|i would|i('|’)ll|i will|i('|’)m)\s+(be\s+)?(happy|glad|delighted)\s+to\b",
    r"^as an ai\b",
    r"^(so|well),?\s+(you('|’)re|you are|you)\s+(asking|wondering|want|looking)\b",
    r"^(let me|allow me to)\s+(help|assist)\b",
    r"^(thanks|thank you)\s+for\s+(asking|the question|reaching out)\b",
)]
# Only whole-sentence acknowledgments are stripped; "Sure, here's the file" keeps "here's the file".
ACK_ONLY = re.compile(r"^(sure|certainly|absolutely|of course|okay|ok|alright|got it|no problem|great question)[\s!.,]*$", re.I)

SIGNOFF = [re.compile(p, re.I) for p in (
    r"\blet me know if\b", r"\bfeel free to\b", r"\bhope (this|that) helps\b", r"\b(happy|glad) to help\b",
    r"\b(don('|’)t|do not) hesitate\b", r"\b(is there )?anything else (i can|you need)\b", r"\bhave a (great|good|nice|wonderful) (day|one|night)\b",
    r"^(so,? )?(what('|’)s on your mind|how can i help( you)?( today)?|what can i do for you|what do you need( from me)?|"
    r"what else can i do|anything else)\??$",
)]
# Stock-assistant disclaimers that aren't Jason (voice-contract §1a): dropped when they aren't the whole answer.
DISCLAIMER = [re.compile(p, re.I) for p in (
    r"\bmy (responses|answers) are (based on|generated (from|by))\b",
    r"\bbased on (my )?programming and data\b",
    r"\bI('|’)?m (just|only|merely) (a|an) (program|ai|language model|computer program|machine)\b",
    r"\bas an ai( language model)?\b",
    r"\bI (don('|’)t|do not) have (personal )?(opinions|personality( traits)?|preferences|a personality)\b",
    r"\bnot personality traits\b",
)]


def is_disclaimer(sentence: str) -> bool:
    return any(p.search(sentence) for p in DISCLAIMER)


def norm_sentence(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", s.lower().replace("’", "'"))).strip()


def recent_sentences(replies: list[str] | None) -> set[str]:
    """Normalized sentences from Jason's recent replies, for the no_repeat rule."""
    return {n for r in (replies or []) for s in split_sentences(r) if len((n := norm_sentence(s)).split()) >= 4}


META = re.compile(r"\b(after|upon|based on)\s+(careful|my|a)\s+(analysis|consideration|review)\b,?\s*", re.I)

# Word ceilings per request class: none since ADR-0027 (Ian, 2026-12-06): cutting her answers could drop what he
# asked for. Length is the prompt's job ("only include what he needs"), never a cut after the fact.
CEILINGS: dict[str, int | None] = {}

# A sentence boundary: end punctuation, any closing quotes/brackets (they stay with the sentence), whitespace,
# then something that starts a sentence; or a paragraph break. The whitespace is kept as the separator, so line
# breaks in lists and code survive shaping (ADR-0013 §7).
_SENT_END = re.compile(r"(?<=[.!?])([\"')\]]*)(\s+)(?=[A-Z0-9\"'(`*_\-<\[])|(\n{2,})")


class Sentence(str):
    """A sentence plus the whitespace that came before it: "" (first), " ", "\n" or "\n\n"."""
    sep: str = " "

    def __new__(cls, text: str, sep: str = " "):
        obj = super().__new__(cls, text)
        obj.sep = sep
        return obj


def _sep_of(ws: str) -> str:
    n = ws.count("\n")
    return "\n\n" if n >= 2 else "\n" if n == 1 else " "


_SEP_RANK = {"": 0, " ": 1, "\n": 2, "\n\n": 3}


def _stronger(a: str, b: str) -> str:
    """When a sentence is dropped, the break around it is kept at its strongest (a paragraph beats a line beats a space)."""
    return a if _SEP_RANK.get(a, 1) >= _SEP_RANK.get(b, 1) else b


def _boundary(m: re.Match) -> tuple[int, str]:
    """(where the sentence ends, the separator after it) for a _SENT_END match."""
    if m.group(3) is not None:
        return m.start(), _sep_of(m.group(3))
    return m.start() + len(m.group(1)), _sep_of(m.group(2))


def split_with_seps(text: str) -> list[Sentence]:
    out: list[Sentence] = []
    pos, sep = 0, ""
    for m in _SENT_END.finditer(text):
        end, after = _boundary(m)
        part = text[pos:end].strip()
        if part:
            out.append(Sentence(part, sep if out else ""))
            sep = after
        else:
            sep = _stronger(sep, after)
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        out.append(Sentence(tail, sep if out else ""))
    return out


def join_sentences(sents: list[str]) -> str:
    """Inverse of split_with_seps: each sentence after the first keeps its own separator (plain strings get a space)."""
    return "".join((getattr(s, "sep", " ") if i else "") + s for i, s in enumerate(sents))


def _drop(sents: list[Sentence], i: int) -> None:
    """Remove sentence i, handing its separator on to the next one so a line break isn't lost."""
    gone = sents.pop(i)
    if 0 < i < len(sents):
        sents[i] = Sentence(sents[i], _stronger(gone.sep, sents[i].sep))


def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF) or cp in (0xFE0F, 0x200D) or (0x1F000 <= cp <= 0x1F2FF)


def split_sentences(text: str) -> list[str]:
    return split_with_seps(text)


@dataclass
class ShapeResult:
    text: str
    rules_applied: list[str] = field(default_factory=list)
    trimmed: bool = False
    conflict: str | None = None


def is_preamble(sentence: str) -> bool:
    s = sentence.strip().lstrip("*_\"' ")
    if ACK_ONLY.match(s):
        return True
    return any(p.match(s) for p in PREAMBLE[2:]) or bool(PREAMBLE[0].match(s) and len(s.split()) <= 6)


def is_signoff(sentence: str) -> bool:
    return any(p.search(sentence) for p in SIGNOFF)


def strip_emoji(text: str) -> str:
    out = "".join(ch for ch in text if not _is_emoji(ch))
    return re.sub(r"[ \t]{2,}", " ", out).replace(" .", ".").strip() if out != text else text


def shape(text: str, request_class: str, *, user_uses_emoji: bool = False, recent: list[str] | None = None) -> ShapeResult:
    rules: list[str] = []
    sents = split_with_seps(text)
    seen = recent_sentences(recent)
    i = 1                          # never drop the first sentence: something must remain
    while i < len(sents):
        if norm_sentence(sents[i]) in seen:
            rules.append("no_repeat")
            _drop(sents, i)
        elif is_disclaimer(sents[i]):
            rules.append("no_disclaimer")
            _drop(sents, i)
        else:
            i += 1
    # preamble: up to two leading sentences
    for _ in range(2):
        if len(sents) > 1 and is_preamble(sents[0]):
            _drop(sents, 0)
            rules.append("no_preamble")
        else:
            break
    if sents:  # "Sure! Here's X" in one sentence: strip the leading acknowledgment words
        m = re.match(r"^(sure|certainly|absolutely|of course|okay|ok|alright|great question)[!,.]\s+", sents[0], re.I)
        if m and len(sents[0]) > len(m.group(0)) + 2:
            rest = sents[0][len(m.group(0)):]
            sents[0] = Sentence(rest[0].upper() + rest[1:], "")
            rules.append("no_preamble")
    for _ in range(2):
        if len(sents) > 1 and is_signoff(sents[-1]):
            sents.pop()
            rules.append("no_signoff")
        else:
            break
    out: list[Sentence] = []
    for k, s in enumerate(sents):
        new = META.sub("", s)
        if new != s:
            rules.append("no_meta")
            new = new[:1].upper() + new[1:]
        out.append(Sentence(new, s.sep if k else ""))
    result = ShapeResult(text=join_sentences(out), rules_applied=rules)
    if not user_uses_emoji:
        stripped = strip_emoji(result.text)
        if stripped != result.text:
            result.text = stripped
            rules.append("no_emoji")
    ceiling = CEILINGS.get(request_class)
    if ceiling and len(result.text.split()) > ceiling and not _looks_structured(text):
        kept, words = [], 0
        for s in split_with_seps(result.text):
            w = len(s.split())
            if kept and words + w > ceiling:
                break
            kept.append(s)
            words += w
        if len(kept) >= 1 and len(kept) < len(split_with_seps(result.text)):
            result.text = join_sentences(kept)
            result.trimmed = True
            rules.append("length_ceiling")
        elif len(kept) <= 1:
            result.conflict = "length_ceiling"
    result.rules_applied = list(dict.fromkeys(rules))
    return result


def _looks_structured(text: str) -> bool:
    """Lists and code are inherently long; don't trim them mid-structure (substance wins, L5 §2)."""
    return "```" in text or bool(re.search(r"^\s*([-*]|\d+[.)])\s+", text, re.M))


class StreamShaper:
    """Feeds model deltas, emits shaped sentences the moment each one is complete.

    The first sentence must be complete before it can be judged as a preamble. A sentence that
    looks like a sign-off is held until we know whether more text follows it.
    """

    def __init__(self, request_class: str, user_uses_emoji: bool = False, recent: list[str] | None = None):
        self.request_class = request_class
        self.seen = recent_sentences(recent)
        self.user_uses_emoji = user_uses_emoji
        self.buf = ""
        self.pending: Sentence | None = None    # last complete sentence, held back one step
        self.emitted: list[Sentence] = []
        self._next_sep = ""                     # the break before the next sentence in the stream
        self._carry = ""                        # the break before a dropped sentence, handed to the next one
        self.rules: list[str] = []
        self.words = 0
        self.ceiling = CEILINGS.get(request_class)
        self.trimmed = False
        self._markup, self._markup_sep = "", ""

    def _accept(self, sentence: str, sep: str = " ") -> list[str]:
        """Rules judge what Ian will see (markup stripped); what's emitted keeps Jason's performance markup
        (ADR-0014) for the voice. A piece that is only markup (a lone <laugh>) rides on the next sentence."""
        out: list[str] = []
        if self._markup:
            sentence, sep = self._markup + " " + sentence, self._markup_sep
            self._markup = ""
        plain = strip_markup(sentence)
        if not plain.strip():
            self._markup, self._markup_sep = sentence, sep
            return out
        sep = _stronger(self._carry, sep) if self._carry else sep
        if not self.emitted and self.pending is None and is_preamble(plain):
            self.rules.append("no_preamble")
            self._keep_cues(sentence, sep)
            return out
        started = bool(self.emitted) or self.pending is not None
        if started and norm_sentence(plain) in self.seen:
            self.rules.append("no_repeat")
            self._carry = sep
            self._keep_cues(sentence, sep)
            return out
        if started and is_disclaimer(plain):
            self.rules.append("no_disclaimer")
            self._carry = sep
            self._keep_cues(sentence, sep)
            return out
        self._carry = ""
        s = META.sub("", sentence)
        if s != sentence:
            self.rules.append("no_meta")
            s = s[:1].upper() + s[1:]
        if not self.user_uses_emoji:
            e = strip_emoji(s)
            if e != s:
                self.rules.append("no_emoji")
                s = e
        # A sentence that looks like a sign-off is held: if more text follows, it wasn't one.
        if self.pending is not None:
            out.append(self._emit(self.pending))
            self.pending = None
        if is_signoff(strip_markup(s)):
            self.pending = Sentence(s, sep)
        else:
            out.append(self._emit(Sentence(s, sep)))
        return [o for o in out if o]

    def _keep_cues(self, sentence: str, sep: str) -> None:
        """A dropped sentence's <tone> cue still applies to what follows."""
        cues = " ".join(m.group(0) for m in TONE.finditer(sentence))
        if cues:
            self._markup, self._markup_sep = (self._markup + " " + cues).strip(), self._markup_sep or sep

    def _emit(self, s: Sentence) -> str:
        if self.trimmed:
            return ""
        w = len(strip_markup(s).split())
        if self.ceiling and self.emitted and self.words + w > self.ceiling:
            self.trimmed = True
            self.rules.append("length_ceiling")
            return ""
        self.words += w
        s = Sentence(s, getattr(s, "sep", " ") if self.emitted else "")
        self.emitted.append(s)
        return s

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            m = _SENT_END.search(self.buf)
            if not m:
                break
            end, after = _boundary(m)
            sentence, self.buf = self.buf[:end].strip(), self.buf[m.end():]
            if sentence:
                out += self._accept(sentence, self._next_sep)
                self._next_sep = after
            else:
                self._next_sep = _stronger(self._next_sep, after)
        return out

    def finish(self) -> list[str]:
        out: list[str] = []
        tail = self.buf.strip()
        self.buf = ""
        if tail:
            out += self._accept(tail, self._next_sep)
        if self.pending is not None:
            if is_signoff(strip_markup(self.pending)) and self.emitted:
                self.rules.append("no_signoff")
            else:
                e = self._emit(self.pending)
                if e:
                    out.append(e)
            self.pending = None
        return out

    @property
    def text(self) -> str:
        """With Jason's performance markup (for the voice)."""
        return join_sentences(self.emitted)

    @property
    def plain(self) -> str:
        """What Ian sees and what's remembered."""
        return strip_markup(join_sentences(self.emitted))
