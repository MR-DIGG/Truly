"""Finding a file or folder from Ian's own words (ADR-0030).

Ian, 2026-12-06: "take any string of words and find the files even if they are out of order spelled wrong all spaces
etc" — and "her thinking those words were a folder name exactly with no second guessing or alternative possibilities
is fundamental". So nothing here assumes the words are one exact name. Every candidate path is scored on how well
ALL the words are covered anywhere along it:

  * word order never matters, nor capitals, spaces, dashes, underscores or camelCase;
  * a word may be misspelled (one or two letters, by length), shortened ("rec"), plural, or joined/split
    ("rawaudio" = "raw audio");
  * words may sit in the item's own name or in the folders above it — "manifest studio backups" is covered by
    Manifest Studio\\Backups — with the item's own name counting most;
  * a folder is never a match only because it holds part of the words: the item's own name must match;
  * words in the name that Ian didn't say cost a little; "folder"/"file" and file types steer the kind.

So every reading of the words ("one name", "a folder inside a folder", any order) is tried at once, and only what
really exists on disk can score. `decide` then applies the clear-winner rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePath

FILLER = {
    "a", "an", "the", "my", "our", "your", "his", "her", "their", "me", "i", "you", "we", "it", "its", "that", "this",
    "those", "these", "there", "here", "some", "any", "all", "please", "pls", "can", "could", "would", "will", "should",
    "do", "does", "did", "find", "locate", "search", "look", "looking", "open", "show", "get", "grab", "where", "whats",
    "what", "which", "is", "are", "was", "be", "for", "of", "to", "and", "or", "in", "inside", "into", "under", "within",
    "from", "on", "at", "with", "called", "named", "name", "thing", "things", "one", "ones", "up", "out",
    "go", "goto", "put", "add", "move", "copy", "rename", "use", "using", "just", "like", "kind", "sort", "about",
    "folder", "folders", "directory", "directories", "dir", "file", "files",
    # everyday talk around the words that matter (Ian's log, 2026-12-06: "hey truly…", "whats in there")
    "program", "programs", "app", "application", "launch", "start", "run",
    "hey", "hi", "hello", "truly", "ok", "okay", "well", "so", "now", "then", "also", "too", "cause", "because",
    "want", "wanna", "need", "needs", "like", "love", "babe", "mate", "thanks", "thank", "whats", "where's", "wheres",
    "how", "why", "when", "who", "if", "but", "not", "no", "yes", "yeah", "every", "each", "piece", "pieces", "them",
    "they", "him", "she", "he", "us", "am", "im", "i'm", "dont", "don't", "cant", "can't", "gets", "got", "make",
    "made", "place", "new", "address", "path", "location", "tell", "give", "send", "let", "know", "again",
}
WANT_DIR = {"folder", "folders", "directory", "directories", "dir"}
WANT_FILE = {"file", "files", "document"}
TYPE_EXTS = {
    "pdf": {"pdf"}, "word": {"doc", "docx"}, "excel": {"xls", "xlsx", "csv"}, "spreadsheet": {"xls", "xlsx", "csv"},
    "text": {"txt", "md"}, "note": {"txt", "md"}, "notes": {"txt", "md"},
    "song": {"mp3", "wav", "flac", "m4a", "aac", "ogg"}, "audio": {"mp3", "wav", "flac", "m4a", "aac", "ogg"},
    "track": {"mp3", "wav", "flac", "m4a"}, "video": {"mp4", "mov", "mkv", "avi", "webm"},
    "movie": {"mp4", "mov", "mkv", "avi"}, "photo": {"jpg", "jpeg", "png", "heic", "webp"},
    "picture": {"jpg", "jpeg", "png", "heic", "webp", "gif"}, "image": {"jpg", "jpeg", "png", "gif", "webp", "heic"},
    "zip": {"zip", "7z", "rar"}, "mp3": {"mp3"}, "wav": {"wav"}, "png": {"png"}, "jpg": {"jpg", "jpeg"},
    "mp4": {"mp4"}, "txt": {"txt"}, "docx": {"docx"}, "csv": {"csv"}, "exe": {"exe"},
    "program": {"exe", "lnk"}, "programs": {"exe", "lnk"}, "app": {"exe", "lnk"}, "application": {"exe", "lnk"},
}
SEG_WEIGHT = (1.0, 0.85, 0.72, 0.6, 0.5)   # the item itself, its folder, the one above, …
MAX_SEGS = len(SEG_WEIGHT)

_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")


def words_of(text: str) -> list[str]:
    """'Recording_Data-2026' → ['recording', 'data', '2026']; 'RawAudio' → ['raw', 'audio']."""
    out = []
    for chunk in re.split(r"[^0-9A-Za-z]+", _CAMEL.sub(" ", text)):
        for w in chunk.split():
            if w:
                out.append(w.lower())
    return out


def name_words(name: str, is_dir: bool) -> tuple[list[str], str]:
    """A real name's words and its extension (files only)."""
    if not is_dir and "." in name.strip(".") and len(name.rsplit(".", 1)[1]) <= 5:
        stem, ext = name.rsplit(".", 1)
        return words_of(stem), ext.lower()
    return words_of(name), ""


@dataclass
class Query:
    raw: str
    tokens: list[str]                       # the words that name the thing, filler removed
    want_dir: bool | None = None
    exts: set[str] = field(default_factory=set)


def same_name(a: str, b: str) -> bool:
    """The same name give or take capitals, spaces, dashes, underscores and camelCase."""
    return "".join(words_of(a)) == "".join(words_of(b)) and bool(words_of(a))


def parse(text: str) -> Query:
    words = words_of(text)
    want_dir = True if any(w in WANT_DIR for w in words) else False if any(w in WANT_FILE for w in words) else None
    exts: set[str] = set()
    for w in words:
        exts |= TYPE_EXTS.get(w, set())
    tokens = [w for w in words if w not in FILLER]
    if not tokens:                            # "the folder" alone: keep what there is
        tokens = [w for w in words if w not in WANT_DIR | WANT_FILE] or words
    return Query(text, tokens, want_dir, exts)


def _osa(a: str, b: str, limit: int) -> int:
    """Edit distance with swaps (optimal string alignment), stopping early past `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
            best = min(best, cur[j])
        if best > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def word_match(t: str, w: str) -> float:
    """How well a word Ian said matches a word in a real name: 1 same … 0 no."""
    if t == w:
        return 1.0
    if t.isdigit() or w.isdigit():            # 2025 is not a typo of 2026
        return 0.0
    if t.rstrip("s") == w.rstrip("s") or t + "es" == w or w + "es" == t:
        return 0.95
    if len(t) >= 3 and w.startswith(t):       # "rec" → recording
        return 0.8 if len(t) >= 4 else 0.7
    if len(w) >= 3 and t.startswith(w) and len(w) >= 0.6 * len(t):
        return 0.7
    n = min(len(t), len(w))
    limit = 0 if n < 4 else 1 if n < 7 else 2
    if limit:
        d = _osa(t, w, limit)
        if d <= limit:
            return 0.85 if d == 1 else 0.72
    return 0.0


def _segments(path: str, is_dir: bool, base: str = "") -> list[tuple[list[str], str]]:
    """The item and up to MAX_SEGS-1 folders above it (never above `base`), nearest first: (words, ext)."""
    parts = list(PurePath(path.replace("\\", "/")).parts)
    if base:
        nb = len(PurePath(base.replace("\\", "/")).parts)
        parts = parts[min(nb, len(parts) - 1):]
    parts = parts[-MAX_SEGS:]
    out = []
    for k, part in enumerate(reversed(parts)):
        out.append(name_words(part, is_dir) if k == 0 else (words_of(part), ""))
    return out


def score(q: Query, path: str, is_dir: bool, base: str = "") -> float:
    """0..1: how well everything Ian said is covered along this real path."""
    if not q.tokens:
        return 0.0
    segs = [(ws, ex, k == 0) for k, (ws, ex) in enumerate(_segments(path, is_dir, base))]
    if not segs:
        return 0.0
    own_words, ext, _ = segs[0]
    best = [0.0] * len(q.tokens)
    own_hit = [False] * len(own_words)
    own_any = False
    for i, t in enumerate(q.tokens):
        for s, (ws, ex, is_item) in enumerate(segs):
            wgt = SEG_WEIGHT[s]
            for j, w in enumerate(ws):
                m = word_match(t, w)
                if m:
                    if m * wgt > best[i]:
                        best[i] = m * wgt
                    if is_item and m >= 0.7:
                        own_hit[j] = True
                        own_any = True
            # a word said as two ("raw audio") or two words said as one ("rawaudio")
            for j in range(len(ws) - 1):
                if t == ws[j] + ws[j + 1]:
                    best[i] = max(best[i], 0.95 * wgt)
                    if is_item:
                        own_hit[j] = own_hit[j + 1] = own_any = True
            if is_item and ex and t == ex:
                best[i] = max(best[i], 0.9)
    for i in range(len(q.tokens) - 1):        # "raw audio" said, "RawAudio" is one word on disk
        joined = q.tokens[i] + q.tokens[i + 1]
        for s, (ws, _ex, is_item) in enumerate(segs):
            for j, w in enumerate(ws):
                if w == joined:
                    v = 0.95 * SEG_WEIGHT[s]
                    best[i], best[i + 1] = max(best[i], v), max(best[i + 1], v)
                    if is_item:
                        own_hit[j] = own_any = True
    for i, t in enumerate(q.tokens):          # "stormpresets": one word said for two, maybe in two folders
        if best[i] >= 0.9 or len(t) < 6:
            continue
        for k in range(3, len(t) - 2):
            a, b = t[:k], t[k:]
            ma = mb = 0.0
            ha = hb = False
            for s, (ws, _ex, is_item) in enumerate(segs):
                for w in ws:
                    if w == a and SEG_WEIGHT[s] > ma:
                        ma, ha = SEG_WEIGHT[s], is_item
                    if w == b and SEG_WEIGHT[s] > mb:
                        mb, hb = SEG_WEIGHT[s], is_item
            if ma and mb:
                best[i] = max(best[i], 0.95 * (ma + mb) / 2)
                if ha or hb:
                    own_any = True
                    for j, w in enumerate(own_words):
                        if w in (a, b):
                            own_hit[j] = True
    coverage = sum(best) / len(best)
    if not own_any:
        coverage *= 0.5                       # only a folder above matched: it isn't the thing itself
    if own_words:
        unsaid = own_hit.count(False) / len(own_words)
        coverage -= 0.2 * unsaid             # "Recording Data 2026" a little below "Recording Data"
    if q.want_dir is not None and q.want_dir != is_dir:
        coverage -= 0.1                       # people say "file" for folders and back: a nudge, not a rule
    if q.exts and not is_dir:
        coverage += 0.05 if ext in q.exts else -0.05
    return max(0.0, min(1.0, coverage))


@dataclass
class Verdict:
    kind: str                     # "one" | "choose" | "none"
    best: list[tuple[float, str]]  # (score, path), best first
    note: str = ""


CLEAR = 0.72     # a score this high covers essentially all of what Ian said
GAP = 0.06       # …and this far ahead of the next one
FLOOR = 0.45     # below this, nothing really fits


def decide(ranked: list[tuple[float, str]]) -> Verdict:
    """The clear-winner rule. A folder above a close rival never wins over the thing inside it."""
    ranked = [r for r in ranked if r[0] >= FLOOR]
    if not ranked:
        return Verdict("none", [])
    top = ranked[0][0]
    close = [r for r in ranked if top - r[0] < GAP]
    # a close rival that sits inside the leader is the more specific answer: prefer it (never stop one step short)
    if len(close) > 1:
        lead = close[0][1].rstrip("/") + "/"
        inner = [r for r in close[1:] if r[1].startswith(lead)]
        if inner and len(close) == 1 + len(inner) and len(inner) == 1:
            return Verdict("one", [inner[0]] + [close[0]], "the more specific of two")
    if len(close) == 1 and top >= CLEAR:
        return Verdict("one", ranked[:5])
    if len(close) == 1:
        return Verdict("one", ranked[:5], "best guess") if top >= 0.6 else Verdict("choose", ranked[:5])
    return Verdict("choose", close[:5])
